"""
12306 API 封装模块
负责与12306服务器交互：Cookie提取、站点查询、车票查询

Cookie提取使用 Playwright（CDP协议），浏览器运行时也可读取，无需关闭浏览器。
"""
import json
import os
import re
import time
import hashlib
import atexit
from typing import Optional
from datetime import datetime, timedelta

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


# ============================================================
# 常量
# ============================================================

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

BASE_URL = "https://kyfw.12306.cn"
STATION_URL = f"{BASE_URL}/otn/resources/js/framework/station_name.js"
CHECK_LOGIN_URL = f"{BASE_URL}/otn/login/checkUser"

# 查询端点候选列表（按顺序尝试）
QUERY_ENDPOINT_LETTERS = list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")

# 座位类型映射（响应中常见的位置）
# 不同端点/版本座位字段位置可能不同，这里提供常见映射
SEAT_TYPE_MAP = {
    "swz": "商务座",
    "tz": "特等座",
    "zy": "一等座",
    "ze": "二等座",
    "gr": "高级软卧",
    "rw": "软卧",
    "yw": "硬卧",
    "rz": "软座",
    "yz": "硬座",
    "wz": "无座",
    "dw": "动卧",
    "qt": "其他",
    "yb": "硬包",
    "gg": "高包",
}

# 座位类型对应的结果字段位置（新版 12306 API 字段索引）
# 参考: otn/leftTicket/queryX 返回的 data.result
SEAT_FIELD_POSITIONS = {
    "swz": 25,  # 商务座/特等座
    "tz": 25,   # 特等座
    "zy": 31,   # 一等座
    "ze": 30,   # 二等座
    "gr": 24,   # 高级软卧/动卧
    "rw": 23,   # 软卧/一人软包
    "yw": 28,   # 硬卧
    "rz": 37,   # 软座（兼容）
    "yz": 29,   # 硬座
    "wz": 26,   # 无座
    "dw": 33,   # 动卧
    "qt": 41,   # 其他
}

# 请求超时（秒）
REQUEST_TIMEOUT = 15

# 站点缓存文件
STATION_CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stations_cache.json")


# ============================================================
# Cookie提取（Playwright CDP方式）
# ============================================================

# 浏览器 profile 目录（持久化登录状态）
_BROWSER_PROFILE_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "browser_profile"
)

# 全局 Playwright 引用，确保进程退出时清理
_playwright_instance = None
_browser_context = None
_playwright_page = None


def _get_channel(browser: str) -> Optional[str]:
    """将配置中的浏览器名映射为 Playwright channel"""
    channel_map = {
        "edge": "msedge",
        "chrome": "chrome",
        "chromium": None,       # Playwright 自带的 Chromium
        "opera": None,          # 不支持 channel，用自带 Chromium
        "brave": None,          # 同上
        "firefox": "firefox",   # Firefox 仅当用户安装后可用
    }
    return channel_map.get(browser.lower())


def extract_cookies_via_playwright(browser: str = "edge", minimize: bool = True) -> dict:
    """
    通过 Playwright 启动/连接浏览器，用 CDP 协议提取 12306 Cookie。

    浏览器保持运行，Session Cookie 不会丢失。多次调用复用同一浏览器实例。
    浏览器的登录状态持久化到 browser_profile/ 目录，重启程序也不会丢失。

    Args:
        browser: 浏览器名称 (edge, chrome, chromium)
        minimize: 是否自动最小化浏览器窗口

    Returns:
        dict: Cookie名称到值的映射

    Raises:
        ImportError: playwright 未安装
        RuntimeError: Cookie提取失败
    """
    global _playwright_instance, _browser_context, _playwright_page

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise ImportError(
            "请先安装 playwright:\n"
            "  pip install playwright\n"
            "  playwright install chromium"
        )

    # 如果已有浏览器上下文在运行，直接复用
    if _browser_context is not None:
        try:
            # 验证浏览器仍在运行
            _browser_context.pages
        except Exception:
            # 浏览器已关闭，清理后重新启动
            _browser_context = None
            _playwright_page = None

    if _browser_context is None:
        # 启动新的 Playwright 和持久化浏览器上下文
        os.makedirs(_BROWSER_PROFILE_DIR, exist_ok=True)

        _playwright_instance = sync_playwright().start()

        channel = _get_channel(browser)

        launch_kwargs = {
            "user_data_dir": _BROWSER_PROFILE_DIR,
            "headless": False,
            "args": [
                "--disable-blink-features=AutomationControlled",
                "--no-first-run",
                "--no-default-browser-check",
            ],
        }
        if channel:
            launch_kwargs["channel"] = channel

        _browser_context = _playwright_instance.chromium.launch_persistent_context(
            **launch_kwargs
        )

        # 打开 12306 页面
        _playwright_page = (
            _browser_context.pages[0]
            if _browser_context.pages
            else _browser_context.new_page()
        )
        _playwright_page.goto(
            "https://kyfw.12306.cn/otn/leftTicket/init",
            wait_until="domcontentloaded",
            timeout=30000,
        )

        # 自动最小化浏览器窗口到任务栏
        if minimize:
            _minimize_browser_window()

        # 注册退出清理
        atexit.register(_close_playwright)

    else:
        # 复用已有浏览器，刷新页面确保 Cookie 最新
        try:
            _playwright_page.reload(wait_until="domcontentloaded", timeout=15000)
        except Exception:
            pass  # 页面可能在加载中，忽略

    # 通过 CDP 提取 Cookie（浏览器运行中直接读取，无文件锁问题）
    all_cookies = _browser_context.cookies()

    cookies = {}
    target_domains = ("12306.cn", "kyfw.12306.cn", ".12306.cn", "www.12306.cn")
    for cookie in all_cookies:
        domain = cookie.get("domain", "")
        if any(d in domain for d in target_domains):
            cookies[cookie["name"]] = cookie["value"]

    return cookies


def _minimize_browser_window():
    """
    通过 CDP 协议最小化 Playwright 浏览器窗口。
    失败时不抛出异常，最小化是非关键功能。
    """
    global _browser_context, _playwright_page
    if not _playwright_page:
        return
    try:
        cdp = _browser_context.new_cdp_session(_playwright_page)
        window_info = cdp.send("Browser.getWindowForTarget")
        if "windowId" in window_info:
            cdp.send("Browser.setWindowBounds", {
                "windowId": window_info["windowId"],
                "bounds": {"windowState": "minimized"},
            })
    except Exception:
        pass  # 最小化失败不影响程序运行


def _close_playwright():
    """关闭 Playwright 浏览器（供 atexit 和手动调用）"""
    global _playwright_instance, _browser_context, _playwright_page
    try:
        if _browser_context:
            _browser_context.close()
    except Exception:
        pass
    try:
        if _playwright_instance:
            _playwright_instance.stop()
    except Exception:
        pass
    _browser_context = None
    _playwright_page = None
    _playwright_instance = None


# ============================================================
# 主API类
# ============================================================

class TicketAPI:
    """12306火车票查询API"""

    def __init__(self, browser: str = "edge"):
        """
        初始化API客户端

        Args:
            browser: 用于提取Cookie的浏览器名称
        """
        self.browser = browser
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip, deflate, br",
            "Referer": "https://kyfw.12306.cn/otn/leftTicket/init",
            "Origin": "https://kyfw.12306.cn",
            "Connection": "keep-alive",
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
            "X-Requested-With": "XMLHttpRequest",
        })

        # 配置重试策略
        retry = Retry(
            total=3,
            backoff_factor=0.5,
            status_forcelist=[500, 502, 503, 504],
        )
        adapter = HTTPAdapter(max_retries=retry)
        self.session.mount("https://", adapter)

        # 状态
        self._logged_in: Optional[bool] = None
        self._stations: dict = {}        # {站名: 电报码}
        self._stations_reverse: dict = {}  # {电报码: 站名}
        self._query_endpoint: str = ""   # 可用的查询端点
        self._seat_positions: dict = {}  # 探测到的座位位置映射

        # 加载站点
        self._load_stations()

    # ================================================================
    # Cookie 与 登录
    # ================================================================

    def load_cookies(self, minimize: bool = True) -> bool:
        """
        从 Playwright 浏览器提取 Cookie 并加载到 requests Session。

        浏览器会保持运行，无需关闭。多次调用复用同一实例。

        Args:
            minimize: 是否自动最小化浏览器窗口

        Returns:
            bool: 是否成功加载到Cookie

        Raises:
            ImportError: playwright 未安装
            RuntimeError: Cookie提取失败或未找到12306 Cookie
        """
        try:
            cookies = extract_cookies_via_playwright(self.browser, minimize=minimize)
        except ImportError as e:
            raise ImportError(str(e))
        except Exception as e:
            raise RuntimeError(
                f"无法提取Cookie: {e}\n"
                "请确保:\n"
                "1. 已安装 playwright: pip install playwright && playwright install chromium\n"
                "2. 在弹出的浏览器窗口中登录 https://kyfw.12306.cn/"
            )

        if not cookies:
            raise RuntimeError(
                "未找到12306的登录Cookie。\n"
                "请在打开的浏览器窗口中登录 https://kyfw.12306.cn/\n"
                "登录后回到程序，再次点击「加载Cookie」。"
            )

        # 设置Cookie到session
        for name, value in cookies.items():
            self.session.cookies.set(name, value, domain="kyfw.12306.cn")

        return True

    @staticmethod
    def close_browser():
        """关闭 Playwright 管理的浏览器窗口"""
        _close_playwright()

    def check_login(self) -> bool:
        """
        检查当前Cookie是否有效（是否已登录）

        Returns:
            bool: 是否已登录
        """
        try:
            resp = self.session.post(
                CHECK_LOGIN_URL,
                data={"_json_att": ""},
                timeout=REQUEST_TIMEOUT,
                headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
            )
            data = resp.json()
            if data.get("data", {}).get("flag", False):
                self._logged_in = True
                return True
            self._logged_in = False
            return False
        except Exception:
            self._logged_in = False
            return False

    # ================================================================
    # 站点查询
    # ================================================================

    def _load_stations(self):
        """加载站点列表（优先从缓存，否则从12306下载）"""
        # 先尝试从缓存加载
        if os.path.exists(STATION_CACHE_FILE):
            cache_time = os.path.getmtime(STATION_CACHE_FILE)
            if time.time() - cache_time < 86400 * 7:  # 7天内有效
                try:
                    with open(STATION_CACHE_FILE, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    self._stations = data.get("stations", {})
                    self._stations_reverse = {v: k for k, v in self._stations.items()}
                    if self._stations:
                        return
                except (json.JSONDecodeError, IOError):
                    pass

        # 从12306下载
        self._download_stations()

    def _download_stations(self):
        """从12306下载站点列表并解析"""
        try:
            resp = self.session.get(STATION_URL, timeout=REQUEST_TIMEOUT)
            resp.encoding = "utf-8"
            text = resp.text

            # 解析 station_names 变量
            # 格式: var station_names = '@bjb|北京北|VAP|beijingbei|bjb|0@...'
            match = re.search(r"station_names\s*=\s*'([^']+)'", text)
            if not match:
                raise RuntimeError("无法解析站点列表，12306页面格式可能已变更")

            stations_str = match.group(1)
            stations = {}
            entries = stations_str.split("@")
            for entry in entries:
                if not entry:
                    continue
                parts = entry.split("|")
                if len(parts) >= 3:
                    name = parts[1]   # 站名（中文）
                    code = parts[2]   # 电报码
                    stations[name] = code

            self._stations = stations
            self._stations_reverse = {v: k for k, v in stations.items()}

            # 缓存到本地
            with open(STATION_CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump({"stations": stations, "updated_at": time.time()}, f, ensure_ascii=False)

        except requests.RequestException as e:
            raise RuntimeError(f"下载站点列表失败: {e}")

    def get_stations(self) -> dict:
        """获取所有站点 {站名: 电报码}"""
        return dict(self._stations)

    def get_station_code(self, name: str) -> Optional[str]:
        """根据站名获取电报码"""
        return self._stations.get(name)

    def get_station_name(self, code: str) -> Optional[str]:
        """根据电报码获取站名"""
        return self._stations_reverse.get(code)

    def search_stations(self, keyword: str, limit: int = 20) -> list[dict]:
        """
        模糊搜索站点（支持中文和拼音首字母）

        Args:
            keyword: 搜索关键词
            limit: 返回结果数量上限

        Returns:
            list[dict]: 匹配的站点列表 [{"name": "...", "code": "...", "pinyin": "..."}]
        """
        if not keyword:
            return []

        keyword_lower = keyword.lower()
        results = []

        for name, code in self._stations.items():
            # 中文匹配
            if keyword in name:
                # 生成拼音首字母（简化版：取站名每个字的拼音首字母）
                pinyin_abbr = self._get_pinyin_abbr(name)
                results.append({"name": name, "code": code, "pinyin": pinyin_abbr})
                if len(results) >= limit:
                    return results
            # 拼音首字母匹配
            elif keyword_lower in self._get_pinyin_abbr(name).lower():
                results.append({"name": name, "code": code, "pinyin": self._get_pinyin_abbr(name)})
                if len(results) >= limit:
                    return results

        # 按匹配优先级排序：完全匹配 > 前缀匹配 > 包含匹配
        results.sort(key=lambda x: (
            0 if x["name"] == keyword else 1 if x["name"].startswith(keyword) else 2,
            x["name"],
        ))
        return results[:limit]

    @staticmethod
    def _get_pinyin_abbr(name: str) -> str:
        """
        获取站名的拼音首字母缩写
        使用简单的查找表方式，覆盖常用汉字
        """
        # 常用的拼音首字母映射表（覆盖铁路相关常见汉字）
        pinyin_map = {
            "北": "B", "京": "J", "南": "N", "西": "X", "东": "D",
            "上": "S", "海": "H", "天": "T", "津": "J", "重": "C",
            "庆": "Q", "广": "G", "州": "Z", "深": "S", "圳": "Z",
            "成": "C", "都": "D", "武": "W", "汉": "H", "杭": "H",
            "长": "C", "春": "C", "沈": "S", "阳": "Y", "哈": "H",
            "尔": "E", "滨": "B", "济": "J", "青": "Q", "岛": "D",
            "大": "D", "连": "L", "郑": "Z", "石": "S", "家": "J",
            "庄": "Z", "太": "T", "原": "Y", "兰": "L", "西": "X",
            "安": "A", "合": "H", "肥": "F", "福": "F", "南": "N",
            "昌": "C", "贵": "G", "昆": "K", "明": "M", "拉": "L",
            "萨": "S", "银": "Y", "川": "C", "呼": "H", "和": "H",
            "浩": "H", "特": "T", "乌": "W", "鲁": "L", "木": "M",
            "齐": "Q", "厦": "X", "门": "M", "宁": "N", "波": "B",
            "温": "W", "徐": "X", "淄": "Z", "博": "B", "潍": "W",
            "坊": "F", "烟": "Y", "台": "T", "无": "W", "锡": "X",
            "苏": "S", "常": "C", "镇": "Z", "江": "J", "扬": "Y",
            "南": "N", "通": "T", "绍": "S", "兴": "X", "嘉": "J",
            "湖": "H", "义": "Y", "金": "J", "华": "H", "台": "T",
            "衢": "Q", "丽": "L", "水": "S", "黄": "H", "山": "S",
            "蚌": "B", "埠": "B", "芜": "W", "马": "M", "鞍": "A",
            "淮": "H", "宿": "S", "滁": "C", "六": "L", "宣": "X",
            "铜": "T", "陵": "L", "池": "C", "安": "A", "阜": "F",
            "亳": "B", "赣": "G", "九": "J", "景": "J", "德": "D",
            "鹰": "Y", "潭": "T", "新": "X", "余": "Y", "萍": "P",
            "宜": "Y", "吉": "J", "抚": "F", "饶": "R", "淄": "Z",
            "泰": "T", "聊": "L", "德": "D", "菏": "H", "枣": "Z",
            "临": "L", "沂": "Y", "日": "R", "照": "Z", "莱": "L",
            "威": "W", "蓬": "P", "龙": "L", "口": "K", "荣": "R",
            "文": "W", "登": "D", "乳": "R", "平": "P", "度": "D",
            "胶": "J", "即": "J", "墨": "M", "昌": "C", "邑": "Y",
            "高": "G", "密": "M", "诸": "Z", "城": "C", "寿": "S",
            "光": "G", "安": "A", "丘": "Q", "临": "L", "朐": "Q",
            "青": "Q", "邹": "Z", "曲": "Q", "阜": "F", "兖": "Y",
            "济": "J", "嘉": "J", "祥": "X", "汶": "W", "泗": "S",
            "梁": "L", "东": "D", "平": "P", "宁": "N", "肥": "F",
            "新": "X", "岱": "D", "岳": "Y", "蒙": "M", "阴": "Y",
            "沂": "Y", "源": "Y", "莒": "J", "郯": "T", "兰": "L",
            "费": "F", "苍": "C", "郓": "Y", "鄄": "J", "东": "D",
            "明": "M", "曹": "C", "单": "S", "巨": "J", "野": "Y",
            "定": "D", "陶": "T", "牡": "M", "丹": "D",
            "张": "Z", "家": "J", "口": "K", "承": "C", "秦": "Q",
            "皇": "H", "唐": "T", "廊": "L", "坊": "F", "保": "B",
            "定": "D", "沧": "C", "衡": "H", "邢": "X", "邯": "H",
            "郸": "D", "洛": "L", "开": "K", "封": "F", "平": "P",
            "顶": "D", "安": "A", "鹤": "H", "壁": "B", "新": "X",
            "乡": "X", "焦": "J", "作": "Z", "濮": "P", "许": "X",
            "漯": "L", "河": "H", "三": "S", "门": "M", "峡": "X",
            "商": "S", "丘": "Q", "周": "Z", "驻": "Z", "马": "M",
            "店": "D", "信": "X", "南": "N", "襄": "X", "樊": "F",
            "宜": "Y", "荆": "J", "十": "S", "堰": "Y", "随": "S",
            "孝": "X", "感": "G", "黄": "H", "冈": "G", "鄂": "E",
            "黄": "H", "石": "S", "咸": "X", "恩": "E", "施": "S",
            "岳": "Y", "株": "Z", "湘": "X", "潭": "T", "衡": "H",
            "邵": "S", "岳": "Y", "常": "C", "张": "Z", "家": "J",
            "界": "J", "益": "Y", "郴": "C", "永": "Y", "怀": "H",
            "化": "H", "娄": "L", "底": "D", "珠": "Z", "韶": "S",
            "关": "G", "汕": "S", "头": "T", "佛": "F", "湛": "Z",
            "茂": "M", "肇": "Z", "惠": "H", "梅": "M", "汕": "S",
            "河": "H", "源": "Y", "清": "Q", "远": "Y", "东": "D",
            "莞": "G", "中": "Z", "潮": "C", "揭": "J", "云": "Y",
            "浮": "F", "桂": "G", "林": "L", "柳": "L", "梧": "W",
            "北": "B", "海": "H", "钦": "Q", "防": "F", "城": "C",
            "玉": "Y", "百": "B", "色": "S", "贺": "H", "河": "H",
            "池": "C", "来": "L", "宾": "B", "崇": "C", "左": "Z",
            "琼": "Q", "三": "S", "亚": "Y", "儋": "D",
            "遵": "Z", "义": "Y", "六": "L", "盘": "P", "毕": "B",
            "节": "J", "安": "A", "顺": "S", "铜": "T", "仁": "R",
            "黔": "Q", "西": "X", "兴": "X",
            "丽": "L", "大": "D", "理": "L", "保": "B", "普": "P",
            "洱": "E", "玉": "Y", "溪": "X", "昭": "Z", "通": "T",
            "曲": "Q", "靖": "J", "楚": "C", "雄": "X", "红": "H",
            "文": "W", "版": "B", "纳": "N",
            "拉": "L", "日": "R", "喀": "K", "则": "Z", "昌": "C",
            "都": "D", "那": "N", "阿": "A", "里": "L",
            "延": "Y", "榆": "Y", "宝": "B", "鸡": "J", "汉": "H",
            "铜": "T", "川": "C", "渭": "W", "商": "S", "洛": "L",
            "安": "A", "康": "K", "杨": "Y", "凌": "L",
            "嘉": "J", "峪": "Y", "金": "J", "白": "B", "天": "T",
            "酒": "J", "泉": "Q", "张": "Z", "掖": "Y", "平": "P",
            "凉": "L", "庆": "Q", "定": "D", "陇": "L", "甘": "G",
            "临": "L", "夏": "X",
            "格": "G", "尔": "E", "德": "D", "令": "L", "哈": "H",
            "海": "H", "玉": "Y", "树": "S", "果": "G",
            "银": "Y", "石": "S", "嘴": "Z", "吴": "W", "忠": "Z",
            "固": "G", "中": "Z",
            "克": "K", "拉": "L", "玛": "M", "依": "Y", "吐": "T",
            "鲁": "L", "番": "F", "哈": "H", "密": "M", "昌": "C",
            "伊": "Y", "犁": "L", "塔": "T", "阿": "A", "勒": "L",
            "博": "B", "巴": "B", "音": "Y", "郭": "G", "楞": "L",
            "阿": "A", "苏": "S", "克": "K", "孜": "Z", "喀": "K",
            "什": "S", "和": "H", "田": "T",
            "营": "Y", "盘": "P", "锦": "J", "铁": "T", "岭": "L",
            "朝": "C", "葫": "H", "芦": "L", "鞍": "A", "抚": "F",
            "本": "B", "溪": "X", "丹": "D", "辽": "L", "阜": "F",
            "锦": "J", "白": "B", "山": "S", "通": "T", "化": "H",
            "松": "S", "原": "Y", "延": "Y", "吉": "J", "图": "T",
            "们": "M", "珲": "H", "敦": "D", "龙": "L", "井": "J",
            "和": "H", "汪": "W", "清": "Q", "安": "A",
            "齐": "Q", "齐": "Q", "哈": "H", "牡": "M", "丹": "D",
            "佳": "J", "木": "M", "斯": "S", "大": "D", "庆": "Q",
            "鹤": "H", "岗": "G", "双": "S", "鸭": "Y", "鸡": "J",
            "七": "Q", "台": "T", "绥": "S", "化": "H", "黑": "H",
            "伊": "Y", "春": "C", "大": "D", "兴": "X",
            "包": "B", "头": "T", "赤": "C", "峰": "F", "通": "T",
            "辽": "L", "鄂": "E", "尔": "E", "多": "D", "斯": "S",
            "呼": "H", "伦": "L", "贝": "B", "巴": "B", "彦": "Y",
            "淖": "N", "乌": "W", "兰": "L", "察": "C", "布": "B",
            "锡": "X", "林": "L", "郭": "G", "勒": "L",
            "山": "S", "大": "D", "同": "T", "朔": "S", "忻": "X",
            "吕": "L", "梁": "L", "阳": "Y", "泉": "Q", "长": "C",
            "治": "Z", "晋": "J", "城": "C", "临": "L", "汾": "F",
            "运": "Y",
        }

        result = []
        for ch in name:
            if ch in pinyin_map:
                result.append(pinyin_map[ch])
            else:
                result.append(ch)
        return "".join(result)

    # ================================================================
    # 车票查询
    # ================================================================

    def _find_query_endpoint(self) -> str:
        """
        探测可用的查询端点（12306的端点字母会轮换）

        Returns:
            str: 可用的查询端点URL模板
        """
        if self._query_endpoint:
            return self._query_endpoint

        # 先尝试不带字母的原始端点
        test_url = f"{BASE_URL}/otn/leftTicket/query"
        try:
            params = {
                "leftTicketDTO.train_date": (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d"),
                "leftTicketDTO.from_station": "BJP",
                "leftTicketDTO.to_station": "SHH",
                "purpose_codes": "ADULT",
            }
            resp = self.session.get(test_url, params=params, timeout=REQUEST_TIMEOUT)
            if resp.status_code == 200 and resp.json().get("status", False):
                self._query_endpoint = test_url
                return test_url
        except Exception:
            pass

        # 尝试带字母的端点 A-Z
        for letter in QUERY_ENDPOINT_LETTERS:
            test_url = f"{BASE_URL}/otn/leftTicket/query{letter}"
            try:
                params = {
                    "leftTicketDTO.train_date": (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d"),
                    "leftTicketDTO.from_station": "BJP",
                    "leftTicketDTO.to_station": "SHH",
                    "purpose_codes": "ADULT",
                }
                resp = self.session.get(test_url, params=params, timeout=REQUEST_TIMEOUT)
                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("status", False) and data.get("httpstatus") == 200:
                        self._query_endpoint = test_url
                        return test_url
            except Exception:
                continue

        # 全部失败，使用默认的
        self._query_endpoint = f"{BASE_URL}/otn/leftTicket/queryX"
        return self._query_endpoint

    def query_tickets(
        self,
        date: str,
        from_code: str,
        to_code: str,
        purpose: str = "ADULT",
    ) -> dict:
        """
        查询指定日期和区间的车票

        Args:
            date: 日期 (YYYY-MM-DD)
            from_code: 出发站电报码
            to_code: 到达站电报码
            purpose: 票种 (ADULT=成人票, 0X00=学生票)

        Returns:
            dict: {
                "success": bool,
                "error": str (if failed),
                "trains": [TrainInfo, ...],
                "station_map": {code: name},
                "query_time": str,
            }
        """
        endpoint = self._find_query_endpoint()

        params = {
            "leftTicketDTO.train_date": date,
            "leftTicketDTO.from_station": from_code,
            "leftTicketDTO.to_station": to_code,
            "purpose_codes": purpose,
        }

        try:
            resp = self.session.get(endpoint, params=params, timeout=REQUEST_TIMEOUT)
            if resp.status_code != 200:
                return {"success": False, "error": f"HTTP {resp.status_code}", "trains": [], "station_map": {}}

            data = resp.json()
            if not data.get("status", False):
                return {
                    "success": False,
                    "error": data.get("messages", ["查询失败"])[0] if data.get("messages") else "未知错误",
                    "trains": [],
                    "station_map": {},
                }

            # 解析结果
            result = data.get("data", {}).get("result", [])
            station_map = data.get("data", {}).get("map", {})

            trains = []
            for line in result:
                train = self._parse_train_result(line)
                if train:
                    trains.append(train)

            return {
                "success": True,
                "error": "",
                "trains": trains,
                "station_map": station_map,
                "query_time": datetime.now().strftime("%H:%M:%S"),
            }

        except requests.RequestException as e:
            return {"success": False, "error": f"网络错误: {e}", "trains": [], "station_map": {}}
        except json.JSONDecodeError:
            return {"success": False, "error": "响应解析失败", "trains": [], "station_map": {}}

    def _parse_train_result(self, result_str: str) -> Optional[dict]:
        """
        解析单条车次结果（管道分隔字符串）

        结果字段参考 (新版 12306 API):
        0:  secretStr
        1:  预订标识
        2:  train_no (内部编码)
        3:  station_train_code (显示车次号)
        4:  start_station_telecode (始发站)
        5:  end_station_telecode (终到站)
        6:  from_station_telecode (出发站-上车)
        7:  to_station_telecode (到达站-下车)
        8:  start_time (出发时间)
        9:  arrive_time (到达时间)
        10: duration (历时)
        11: can_buy (能否购买)
        12: 是否显示预订按钮
        13: 校验字符串
        14: 列车始发日期
        ...

        Args:
            result_str: 管道分隔的结果字符串

        Returns:
            dict or None: 解析后的车次信息
        """
        fields = result_str.split("|")
        if len(fields) < 30:
            return None

        try:
            # 基本信息
            secret = fields[0]
            train_no = fields[3] if len(fields) > 3 else ""
            from_code = fields[6] if len(fields) > 6 else ""
            to_code = fields[7] if len(fields) > 7 else ""
            start_time = fields[8] if len(fields) > 8 else ""
            arrive_time = fields[9] if len(fields) > 9 else ""
            duration = fields[10] if len(fields) > 10 else ""
            can_buy = fields[11] if len(fields) > 11 else ""

            # 始发站和终到站
            start_station_code = fields[4] if len(fields) > 4 else ""
            end_station_code = fields[5] if len(fields) > 5 else ""

            # 历时格式调整（如 "04:30" -> "4小时30分"）
            duration_str = self._format_duration(duration)

            # 获取始发站和终到站的名称
            start_station_name = self.get_station_name(start_station_code) or start_station_code
            end_station_name = self.get_station_name(end_station_code) or end_station_code
            from_station_name = self.get_station_name(from_code) or from_code
            to_station_name = self.get_station_name(to_code) or to_code

            # 车次类型
            train_type_char = train_no[0] if train_no else ""
            train_type_name = self._get_train_type_name(train_type_char)

            # 解析座位信息
            seats = self._parse_seats(fields)

            return {
                "secret": secret,
                "train_no": train_no,
                "from_code": from_code,
                "to_code": to_code,
                "from_station": from_station_name,
                "to_station": to_station_name,
                "start_station": start_station_name,
                "end_station": end_station_name,
                "start_time": start_time,
                "arrive_time": arrive_time,
                "duration": duration,
                "duration_str": duration_str,
                "can_buy": can_buy == "Y",
                "train_type": train_type_char,
                "train_type_name": train_type_name,
                "seats": seats,
            }
        except Exception:
            return None

    def _parse_seats(self, fields: list) -> dict:
        """
        从结果字段中解析座位余票信息
        座位字段在结果的末尾部分

        Args:
            fields: 管道分隔的所有字段

        Returns:
            dict: {座位类型: {"count": str, "available": bool}}
        """
        seats = {}
        n = len(fields)

        for seat_key, pos in SEAT_FIELD_POSITIONS.items():
            if pos < n:
                val = fields[pos]
                if val and val not in ("", "*"):
                    seat_name = SEAT_TYPE_MAP.get(seat_key, seat_key)
                    # 判断是否有票：数字表示剩余票数，"有"表示有票但未显示数量
                    if val == "有":
                        seats[seat_key] = {"name": seat_name, "count": "有", "available": True, "num": 999}
                    elif val.isdigit():
                        num = int(val)
                        seats[seat_key] = {"name": seat_name, "count": val, "available": num > 0, "num": num}
                    elif val == "无":
                        seats[seat_key] = {"name": seat_name, "count": "无", "available": False, "num": 0}

        return seats

    @staticmethod
    def _get_train_type_name(code: str) -> str:
        """根据车次首字母返回列车类型名称"""
        type_map = {
            "G": "高铁",
            "D": "动车",
            "C": "城际",
            "Z": "直特",
            "T": "特快",
            "K": "快速",
            "L": "临客",
            "Y": "旅游",
            "S": "市郊",
        }
        return type_map.get(code.upper(), "普速" if code.isdigit() else "其他")

    @staticmethod
    def _format_duration(duration: str) -> str:
        """格式化历时显示"""
        if not duration:
            return ""
        parts = duration.split(":")
        if len(parts) == 2:
            h, m = int(parts[0]), int(parts[1])
            if h > 0:
                return f"{h}小时{m}分"
            return f"{m}分"
        return duration

    def refresh_stations(self) -> bool:
        """强制刷新站点列表"""
        try:
            self._download_stations()
            return True
        except Exception:
            return False


# ============================================================
# 便捷函数
# ============================================================

def create_api(browser: str = "edge", auto_login: bool = True) -> TicketAPI:
    """
    创建并初始化API实例

    Args:
        browser: 浏览器名称
        auto_login: 是否自动加载Cookie（会启动Playwright浏览器）

    Returns:
        TicketAPI实例
    """
    api = TicketAPI(browser=browser)

    if auto_login:
        api.load_cookies()

    return api
