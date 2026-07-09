# 12306 火车票余票监测 — 项目设计报告

> 版本 1.1　|　2026-07-06

---

## 1. 项目概述

**12306 火车票余票监测**是一个基于 Python 的桌面应用程序，提供全国火车票查询、余票变化监控、桌面通知提醒等功能。程序通过 Playwright/CDP 协议复用用户本地浏览器的 12306 登录态，无需手动输入账号密码。GUI 基于 tkinter 构建，监控引擎在后台线程中运行，支持系统托盘最小化。

### 技术栈

| 层次 | 技术 |
|------|------|
| 语言 | Python 3.12+ |
| GUI | tkinter + ttk (clam 主题) |
| HTTP | requests + urllib3 重试 |
| Cookie 提取 | Playwright (CDP 协议, Chromium) |
| 桌面通知 | win10toast |
| 系统托盘 | pystray + Pillow |
| 配置持久化 | JSON 文件 |

### 项目结构

```
火车余票监测/
├── main.py              # 入口 — 组装依赖, 启动应用
├── config.py            # 配置数据类 + JSON 读写
├── api_12306.py         # 12306 API 客户端 (Cookie, 站点, 车票)
├── monitor.py           # 监控引擎 (后台线程, 差分比较, 通知)
├── gui.py               # 图形界面 (查询, 结果, 监控, 设置, 托盘)
├── config.json          # 用户配置
├── stations_cache.json  # 站点列表缓存
└── requirements.txt     # 依赖清单
```

---

## 2. 模块间关系

```
main.py  ── 入口, 组装所有模块 ──┐
                                  ├──> config.py      (Config)
                                  ├──> api_12306.py   (TicketAPI)
                                  ├──> monitor.py     (MonitorEngine, MonitorTask, ...)
                                  └──> gui.py         (MainWindow, 各面板)
                                         │
                    ┌────────────────────┼────────────────────┐
                    ▼                    ▼                    ▼
              config.py           api_12306.py          monitor.py
              (独立模块)           (独立模块)            (独立模块)
```

- `config.py`、`api_12306.py`、`monitor.py` 三者互相**无依赖**，各自独立
- `gui.py` 导入上述三个模块，是唯一的聚合层
- `main.py` 导入全部四个模块，组装后启动

---

## 3. 数据模型（Dataclass）

### 3.1 `Config` — 应用配置　[config.py:25]

持久化配置对象，与 `config.json` 双向同步。

| 字段 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `browser` | `str` | `"edge"` | Cookie 提取所用的浏览器 |
| `check_interval` | `int` | `30` | 监控轮询间隔(秒) |
| `notifications_enabled` | `bool` | `True` | 桌面通知开关 |
| `auto_start_monitor` | `bool` | `False` | 查询后自动监控 |
| `minimize_browser` | `bool` | `True` | 启动时最小化浏览器 |
| `favorite_routes` | `list` | `[]` | 常用路线 |
| `window_geometry` | `str` | `"1100x700"` | 窗口位置/尺寸 |
| `theme` | `str` | `"default"` | UI 主题 |

**关键方法：**

| 方法 | 签名 | 说明 |
|------|------|------|
| `load()` | `@classmethod → Config` | 从 JSON 加载，缺失字段回填默认值 |
| `save()` | `→ None` | 序列化写入 `config.json` |
| `add_favorite_route()` | `(from_name, to_name, from_code, to_code)` | 添加路线(去重) |
| `remove_favorite_route()` | `(index: int)` | 按索引删除路线 |

---

### 3.2 `MonitorTask` — 监控任务　[monitor.py:18]

描述一次完整的监控需求：路线 + 目标车次 + 座位 + 调度参数。

| 字段 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `task_id` | `str` | (必需) | UUID 前 8 位 |
| `from_station` / `to_station` | `str` | (必需) | 站名 |
| `from_code` / `to_code` | `str` | (必需) | 电报码 |
| `train_date` | `str` | (必需) | 乘车日期 YYYY-MM-DD |
| `target_trains` | `list[str]` | `[]` | 目标车次(空=全部) |
| `target_seats` | `list[str]` | `[]` | 目标座位(空=全部) |
| `check_interval` | `int` | `30` | 检查间隔(秒) |
| `notify_on_new` | `bool` | `True` | 新票出现时通知 |
| `notify_on_change` | `bool` | `True` | 数量变化时通知 |
| `is_active` | `bool` | `True` | 是否启用 |
| `last_result` | `dict`/`None` | `None` | 上次查询快照 `{train_no: train}` |
| `last_check_time` | `str`/`None` | `None` | 上次检查时间 |
| `error_count` | `int` | `0` | 连续错误计数 |
| `last_error` | `str` | `""` | 最近错误信息 |

---

### 3.3 `MonitorEvent` — 监控事件　[monitor.py:41]

从监控线程传递到 GUI 主线程的消息载体。

**事件类型常量：**

```
EVENT_UPDATE = "update"   # 常规更新, 无告警
EVENT_ALERT  = "alert"    # 检测到余票变化
EVENT_ERROR  = "error"    # 发生错误
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `event_type` | `str` | 事件类型 |
| `task` | `MonitorTask` | 触发事件的任务 |
| `trains` | `list` | 当前查询到的车次数据 |
| `changes` | `list[SeatChange]` | 检测到的变化列表 |
| `error_msg` | `str` | 错误信息(event_type=error) |
| `timestamp` | `str` | 事件时间戳 HH:MM:SS |

---

### 3.4 `SeatChange` — 座位变化　[monitor.py:56]

记录单个座位类型在一次检查中的变化。

| 字段 | 类型 | 说明 |
|------|------|------|
| `train_no` / `train_code` | `str` | 车次号 |
| `seat_key` | `str` | 座位类型键 (如 `"ze"`) |
| `seat_name` | `str` | 座位中文名 (如 `"二等座"`) |
| `old_count` / `new_count` | `str` | 变化前后的票数 |
| `old_available` / `new_available` | `bool` | 变化前后是否有票 |
| `change_type` | `str` | `"new"` / `"gone"` / `"increase"` / `"decrease"` |

---

## 4. 核心类设计

### 4.1 `TicketAPI` — 12306 API 客户端　[api_12306.py:228]

**用途：** 封装与 12306 服务器的所有 HTTP 交互——Cookie 加载、站点搜索、车票查询。

**构造函数：** `TicketAPI(browser: str = "edge")`

**内部状态：**

| 属性 | 类型 | 说明 |
|------|------|------|
| `browser` | `str` | 浏览器名, 可运行时切换 |
| `session` | `requests.Session` | 带 UA/Referer/Cookie 的持久 HTTP 会话 |
| `_stations` | `dict` | `{站名: 电报码}` 映射表 |
| `_stations_reverse` | `dict` | `{电报码: 站名}` 反向映射 |
| `_query_endpoint` | `str` | 缓存的可用查询 API URL |
| `_logged_in` | `Optional[bool]` | 缓存的登录状态 |

**公开接口：**

```
┌─ Cookie & 登录 ──────────────────────────────────────┐
│ load_cookies(minimize=True) → bool                     │
│   Playwright 启动浏览器 → CDP 读取 Cookie → 注入 Session │
│   Raises: ImportError / RuntimeError                  │
│                                                        │
│ check_login() → bool                                   │
│   POST /otn/login/checkUser → 缓存并返回               │
│                                                        │
│ close_browser() [staticmethod]                         │
│   关闭 Playwright 浏览器进程                            │
├─ 站点查询 ───────────────────────────────────────────┤
│ get_stations() → dict                                  │
│ get_station_code(name) → Optional[str]                 │
│ get_station_name(code) → Optional[str]                 │
│ search_stations(keyword, limit=20) → list[dict]        │
│   [{name, code, pinyin}, ...]                         │
│   支持中文子串 + 拼音首字母匹配                         │
│ refresh_stations() → bool                              │
├─ 车票查询 ───────────────────────────────────────────┤
│ query_tickets(date, from_code, to_code,               │
│                purpose="ADULT") → dict                 │
│   Returns: {success, error, trains, station_map,      │
│             query_time}                                │
│   trains[i]: {train_no, start_time, arrive_time,      │
│               seats: {seat_key: {name, count,          │
│               available, num}}, ...}                   │
└──────────────────────────────────────────────────────┘
```

**设计要点：**
- `query_tickets()` 会自动探测可用的 API 端点（12306 端点字母轮换，A-Z 逐个尝试）
- 站点列表缓存 7 天，过期自动重新下载
- Playwright 浏览器全局复用（`launch_persistent_context`），多实例共享同一进程

---

### 4.2 `MonitorEngine(threading.Thread)` — 监控引擎　[monitor.py:74]

**用途：** 后台线程，循环执行所有活跃监控任务，差分比较余票变化，将事件推入队列。

**构造函数：** `MonitorEngine(api: TicketAPI, event_queue: queue.Queue)`

**线程安全设计：**
- `_tasks: dict[str, MonitorTask]` — 所有操作通过 `threading.Lock` 保护
- `_stop_event` — 停止信号
- `_pause_event` — 全局暂停/恢复

**公开接口：**

```
┌─ 任务管理 (线程安全) ────────────────────────────────┐
│ add_task(task)          │ 添加任务                    │
│ remove_task(task_id)→bool│ 删除并返回是否成功          │
│ get_task(task_id)→Task?  │ 单个查询                   │
│ get_all_tasks()→list     │ 全部任务快照               │
│ update_task(task)        │ 原地替换(如更新间隔)       │
│ set_task_active(id, bool)│ 启用/禁用单个任务           │
├─ 全局控制 ──────────────────────────────────────────┤
│ pause_all()              │ 暂停所有任务               │
│ resume_all()             │ 恢复所有任务               │
│ is_paused → bool         │ [属性] 是否已暂停          │
│ stop()                   │ 发出停止信号               │
│ run()                    │ [线程入口] 主循环          │
└──────────────────────────────────────────────────────┘
```

**主循环逻辑 (`run()`)：**

```
while not stop:
  wait(pause)                 # 等待暂停解除
  for task in active_tasks:   # 遍历活跃任务
    _check_task(task)         #   查询 → 差分 → 事件
  sleep(min(intervals))       # 以最短间隔休眠
```

**差分算法 (`_compare_results`)：**

对比 `task.last_result`（上次快照）与当前查询结果：
- **新出现的车次**：所有有票的座位记为 `change_type="new"`
- **消失的车次**：所有有票的座位记为 `change_type="gone"`
- **车次仍在但座位变化**：逐个座位比较 `count` 字段，生成 `"increase"` / `"decrease"` / `"new"` / `"gone"`

---

### 4.3 `Notifier` — 通知工具类　[monitor.py:377]

纯静态方法，无状态。

| 方法 | 说明 |
|------|------|
| `show_toast(title, message, duration=5)` | 通过 win10toast 弹 Windows 通知 |
| `format_alert(task, changes) → (title, body)` | 格式化为带 emoji 图标的通知文本，最多 5 条 |

---

### 4.4 `MainWindow` — 主窗口控制器　[gui.py:986]

**用途：** 整个 GUI 的生命周期管理——组装子面板、事件分发、系统托盘、窗口关闭。

**构造函数:** `MainWindow(config, api, monitor_engine, event_queue)`

**持有组件：**

```
MainWindow
├── _root: tk.Tk                        # 根窗口
├── _notebook: ttk.Notebook             # 标签页容器
│   ├── 车票查询 Tab
│   │   ├── QueryPanel                  # 出发/到达/日期
│   │   └── ResultPanel                 # 结果表格
│   ├── 监控任务 Tab
│   │   └── MonitorPanel                # 任务列表+详情+日志
│   └── 设置 Tab
│       └── SettingsPanel               # 各项配置
├── _status_bar: 状态栏 + 时钟
├── _tray_icon: pystray.Icon            # 系统托盘
└── _event_queue: queue.Queue           # 线程→GUI 通信
```

**事件分发 (`_poll_event_queue`)：**

```
每 500ms 轮询 event_queue:
  收到 ("query_result", result) → _handle_query_result → ResultPanel.display_results
  收到 ("query_error", error)   → _handle_query_error   → 弹窗提示
  收到 MonitorEvent             → _handle_monitor_event → MonitorPanel 更新 + 通知
```

**系统托盘逻辑：**

```
点击 X / 菜单"最小化到托盘" → _on_close()
  ├─ 保存几何信息到 config
  └─ 若托盘可用: root.withdraw() (隐藏窗口, 后台运行)
     否则: _quit_app()

托盘菜单"退出" / 菜单"退出程序" → _quit_app()
  ├─ 停止托盘图标
  ├─ 停止监控引擎
  ├─ 关闭 Playwright 浏览器
  └─ root.destroy()
```

---

### 4.5 GUI 面板类

#### `AutocompleteEntry(ttk.Frame)` — 自动补全输入框

| 属性/方法 | 说明 |
|-----------|------|
| `_search_func(keyword, limit) → list` | 委托给 `TicketAPI.search_stations` |
| `_on_select(name, code)` | 选择回调 |
| `get_code() → str` | 获取选中的电报码 |
| `get_name() → str` | 获取选中的站名 |
| `set_value(name, code)` | 程序化设置值 |
| `clear()` | 清空回占位符 |

下拉框实现为 `tk.Toplevel` + `tk.Listbox`，支持键盘导航（↓↑ Enter Escape）。

#### `QueryPanel(ttk.Frame)` — 查询面板

- 持有两个 `AutocompleteEntry`（出发/到达）
- 日期输入 + "今天/明天/后天" 快捷按钮
- 交换出发/到达按钮
- 验证：站名不能为空、出发≠到达、日期格式 YYYY-MM-DD
- 接口：`get_query_params() → (from_code, to_code, date, from_name, to_name)`

#### `ResultPanel(ttk.Frame)` — 结果面板

- `ttk.Treeview` 表格，列 = 选择框 + 车次 + 类型 + 时间 + 历时 + 出发/到达站 + 7 种座位
- 行颜色高亮：🟢绿(有票/充足) 🟡黄(1-10张) 🔴红(售罄) ⚪灰(不可购)
- 车次号前加彩色圆点 emoji 作为双层视觉保障
- 复选框列支持全选/单选
- 右键菜单："加入监控"
- 接口：`display_results(trains)` / `get_selected_trains() → list`

#### `MonitorPanel(ttk.Frame)` — 监控面板

三层布局：

```
┌─ 工具栏 ──────────────────────────────┐
│ 监控任务        [删除选中][清空][暂停] │
├─ 任务列表 (Treeview) ─────────────────┤
│ 路线 | 日期 | 车次 | 座位 | 间隔 | 状态 │
├─ 当前余票 (详情 Treeview) ────────────┤
│ 车次 | 类型 | 时间 | 商务座 | 一等座... │
├─ 监控日志 (ScrolledText) ────────────┤
│ [12:30] [添加] 监控 北京→上海...      │
```

- `_task_trains: dict[str, list]` — 缓存每个任务的实时车次数据
- 点击任务 → 详情面板自动刷新为当前余票
- 监控引擎每次检查 → `update_trains_data()` → 若该任务被选中, 实时刷新详情
- `add_alert_log(changes)` — 将 SeatChange 列表格式化为带 emoji 的日志行

#### `SettingsPanel(ttk.Frame)` — 设置面板

| 设置项 | 控件 | 绑定变量 |
|--------|------|----------|
| 浏览器 | Combobox | `_browser_var` |
| 监控间隔 | Spinbox (10-600) | `_interval_var` |
| 桌面通知 | Checkbutton | `_notify_var` |
| 自动监控 | Checkbutton | `_auto_monitor_var` |
| 最小化浏览器 | Checkbutton | `_minimize_browser_var` |

保存时写入 `Config` → `config.save()` → 回调 `on_config_change` 通知 MainWindow 更新所有任务的检查间隔。

---

## 5. 数据流

### 5.1 查询流程

```
用户操作                   GUI 主线程              后台线程            12306
───────                   ──────────              ────────            ────
输入站名+日期
点击"查询"
              → QueryPanel._do_query()
              → MainWindow._on_query()
                                ─────────────→  do_query()
                                                   api.query_tickets()
                                                                       → HTTPS GET
                                                                       ← JSON
                                                   queue.put(("query_result", result))
              ← _poll_event_queue()  ─────────
              → _handle_query_result()
              → ResultPanel.display_results()
屏幕显示结果
```

### 5.2 监控流程

```
用户操作                   GUI 主线程             MonitorEngine 线程    12306
───────                   ──────────             ─────────────────    ────
勾选车次, 点击"加入监控"
              → ResultPanel._add_to_monitor()
              → MainWindow._on_add_monitor()
                create_monitor_task() → task
                engine.add_task(task)
                engine.start() ─────────→ run() 主循环开始
                monitor_panel.add_task(task)
                monitor_panel.update_trains_data()
切换监控标签页                                                       
                                         每隔 N 秒 ──────────────────
                                           api.query_tickets() ────→ GET
                                                                    ← JSON
                                           _compare_results()
                                           → list[SeatChange]
                                           queue.put(MonitorEvent)
              ← _poll_event_queue() ─────
              → _handle_monitor_event()
                ├─ update_trains_data()  → 刷新详情面板
                ├─ update_task()         → 刷新任务行状态
                ├─ add_alert_log()       → 日志输出
                └─ Notifier.show_toast() → 桌面弹窗提醒
```

### 5.3 系统托盘流程

```
用户点击 X / "最小化到托盘"
              → _on_close()
                ├─ config.save()
                └─ root.withdraw()        窗口隐藏, 监控继续

用户双击托盘图标 / "显示窗口"
              → _show_window()
                └─ root.deiconify()       窗口恢复

用户点击托盘 "退出程序" / 菜单"退出程序"
              → _quit_app()
                ├─ tray.stop()
                ├─ engine.stop()
                ├─ api.close_browser()
                └─ root.destroy()         彻底退出
```

---

## 6. 类间关系总图

```
                         ┌────────────┐
                         │  main.py   │
                         │  main()    │
                         └──┬──┬──┬──┘
                            │  │  │
              ┌─────────────┘  │  └─────────────┐
              ▼                ▼                ▼
       ┌──────────┐   ┌──────────────┐   ┌──────────┐
       │ Config   │   │  TicketAPI   │   │ Monitor  │
       │          │   │              │   │ Engine   │
       │ load()   │   │ load_cookies │   │ (Thread) │
       │ save()   │   │ search_...() │   │          │
       └──────────┘   │ query_...()  │   │ add_task │
            │         └──────┬───────┘   │ run()    │
            │                │           └────┬─────┘
            │                │                │
            ▼                ▼                ▼
       ┌──────────────────────────────────────────┐
       │               gui.py                      │
       │                                           │
       │  MainWindow ──────────────────────────┐   │
       │  ├── QueryPanel ──uses── TicketAPI     │   │
       │  ├── ResultPanel ──uses── TicketAPI    │   │
       │  ├── MonitorPanel ──uses── Engine      │   │
       │  ├── SettingsPanel ──uses── Config,API │   │
       │  └── SystemTray (pystray)              │   │
       │                                        │   │
       │  Event Loop:                           │   │
       │  queue.Queue ◄── MonitorEngine         │   │
       │  poll → dispatch → panels              │   │
       └──────────────────────────────────────────┘

图例:
  ──→  导入/依赖
  ◄──  数据流动 (队列)
  ──uses── 调用接口
```

---

## 7. 关键设计决策

### 7.1 线程模型

GUI 运行在主线程（tkinter 要求），监控引擎在 daemon 线程。两者通过 `queue.Queue` 通信，GUI 侧用 `root.after(500ms)` 定时轮询。这避免了复杂的锁机制，保证 GUI 永远不会被阻塞。

### 7.2 Cookie 策略

不使用模拟登录（12306 有复杂验证码），而是通过 Playwright 的 CDP 协议直接读取用户本地浏览器的 Cookie。浏览器使用 `launch_persistent_context` + `user_data_dir` 持久化登录态，Session 不会因程序重启而丢失。

### 7.3 API 端点探测

12306 的查询 API 端点字母会定期轮换（`/query` → `/queryA` → ... → `/queryZ`）。`_find_query_endpoint()` 从无字母版本开始依次尝试，找到可用的即缓存。

### 7.4 差分比较

监控引擎不做全量推送——每次检查后与本地快照 (`task.last_result`) 逐座位逐车次比较，只报告变化的部分。这避免了重复通知，也让日志更精炼。

### 7.5 系统托盘降级

系统托盘功能通过 `pystray` + `Pillow` 实现，但设有优雅降级——如果这两个库未安装 (`_TRAY_AVAILABLE = False`)，关闭窗口会直接退出程序，不影响核心功能。

---

## 8. API 数据字典结构

### 查询返回格式

```python
{
    "success": True,
    "error": "",
    "trains": [
        {
            "secret": "...",
            "train_no": "G123",
            "from_code": "BJP",
            "to_code": "SHH",
            "from_station": "北京",
            "to_station": "上海",
            "start_station": "北京南",
            "end_station": "上海虹桥",
            "start_time": "08:00",
            "arrive_time": "12:30",
            "duration": "04:30",
            "duration_str": "4小时30分",
            "can_buy": True,
            "train_type": "G",
            "train_type_name": "高铁",
            "seats": {
                "swz": {"name": "商务座", "count": "有", "available": True, "num": 999},
                "zy":  {"name": "一等座", "count": "15",  "available": True, "num": 15},
                "ze":  {"name": "二等座", "count": "无",  "available": False, "num": 0},
            }
        },
        ...
    ],
    "station_map": {"BJP": "北京", "SHH": "上海", ...},
    "query_time": "14:30:05"
}
```

### 座位类型映射

| 键 | 中文 | 键 | 中文 |
|----|------|----|------|
| `swz` | 商务座 | `rz` | 软座 |
| `tz` | 特等座 | `yz` | 硬座 |
| `zy` | 一等座 | `wz` | 无座 |
| `ze` | 二等座 | `dw` | 动卧 |
| `gr` | 高级软卧 | `qt` | 其他 |
| `rw` | 软卧 | `yb` | 硬包 |
| `yw` | 硬卧 | `gg` | 高包 |
