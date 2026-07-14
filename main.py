"""
12306 火车票余票监测 — 主入口
===============================
桌面应用，复用浏览器Cookie查询和监控12306火车票
"""
import sys
import queue
import os
import glob
import shutil
import subprocess
import tkinter as tk
from tkinter import messagebox

# 确保工作目录正确
os.chdir(os.path.dirname(os.path.abspath(__file__)))

from config import Config
from api_12306 import TicketAPI
from monitor import MonitorEngine
from gui import MainWindow

# ---- 清华源 & 镜像配置 ----
PIP_MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"
PLAYWRIGHT_MIRROR = "https://npmmirror.com/mirrors/playwright/"

# 是否以 PyInstaller 打包运行
_IS_FROZEN = getattr(sys, "frozen", False)


def _find_python() -> str:
    """找到可用的 Python 解释器路径（打包模式下从 PATH 查找）"""
    if not _IS_FROZEN:
        return sys.executable
    for name in ("python", "python3", "py"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def _find_playwright_browser() -> bool:
    """检测 Playwright Chromium 浏览器是否已安装"""
    base = os.environ.get(
        "PLAYWRIGHT_BROWSERS_PATH",
        os.path.join(os.path.expanduser("~"), "AppData", "Local", "ms-playwright"),
    )
    if not os.path.isdir(base):
        return False
    return len(glob.glob(os.path.join(base, "chromium-*"))) > 0


def _check_playwright_package() -> bool:
    """检测 playwright Python 包是否可导入（打包模式下始终为 True）"""
    if _IS_FROZEN:
        return True
    try:
        import playwright  # noqa: F401
        return True
    except ImportError:
        return False


def _run_pip_install(package: str) -> bool:
    """用清华源安装 pip 包，返回是否成功"""
    python = _find_python()
    if not python:
        return False
    try:
        subprocess.check_call(
            [python, "-m", "pip", "install", package,
             "-i", PIP_MIRROR, "--trusted-host", "pypi.tuna.tsinghua.edu.cn"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=300,
        )
        return True
    except Exception:
        return False


def _run_playwright_install() -> bool:
    """用清华镜像安装 Playwright Chromium 浏览器，返回是否成功"""
    python = _find_python()
    if not python:
        return False
    try:
        env = os.environ.copy()
        env["PLAYWRIGHT_DOWNLOAD_HOST"] = PLAYWRIGHT_MIRROR
        subprocess.check_call(
            [python, "-m", "playwright", "install", "chromium"],
            env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=600,
        )
        return True
    except Exception:
        return False


def ensure_dependencies(root) -> bool:
    """
    启动前自动检测依赖，缺失则用清华源安装。
    - 源码运行：检查 playwright 包 + Chromium 浏览器
    - exe 运行：仅检查 Chromium 浏览器（包已内置）
    返回 True 表示依赖就绪，False 表示安装失败。
    """
    need_playwright_pkg = not _check_playwright_package()
    need_playwright_browser = not _find_playwright_browser()

    if not need_playwright_pkg and not need_playwright_browser:
        return True  # 一切就绪

    # 打包模式且无系统 Python：无法自动安装，给指引
    if _IS_FROZEN and not _find_python():
        messagebox.showwarning(
            "🚄 12306 火车出行助手 — 提示",
            "检测到 Chromium 浏览器内核未安装。\n\n"
            "车票查询功能需要此组件。请：\n"
            "1. 安装 Python（python.org）\n"
            "2. 运行 setup.bat 自动配置\n\n"
            "其他功能（旅途规划）可正常使用。",
            parent=root,
        )
        return False

    # 构建提示信息
    missing = []
    if need_playwright_pkg:
        missing.append("• playwright（Python 包）")
    if need_playwright_browser:
        missing.append("• Chromium 浏览器内核（约 150 MB）")

    msg = (
        f"检测到以下依赖未安装：\n\n"
        f"{chr(10).join(missing)}\n\n"
        f"是否立即自动安装？\n"
        f"（清华大学镜像源，下载更快）"
    )

    answer = messagebox.askyesno("🚄 12306 火车出行助手 — 首次运行", msg, parent=root)

    if not answer:
        messagebox.showwarning(
            "提示",
            "缺少必要组件，车票查询功能将无法使用。\n"
            "您可以稍后运行 setup.bat 安装依赖。",
            parent=root,
        )
        return False

    # 隐藏 root，避免遮挡进度
    root.withdraw()

    # 安装 playwright Python 包
    if need_playwright_pkg:
        print("[依赖检测] 正在安装 playwright（清华源）...")
        ok = _run_pip_install("playwright")
        if not ok:
            root.deiconify()
            messagebox.showerror("安装失败", "playwright 安装失败，请检查网络后重试。\n\n也可运行 setup.bat 手动安装。", parent=root)
            return False
        print("[依赖检测] playwright 安装完成 ✓")

    # 安装 Chromium 浏览器
    if need_playwright_browser or need_playwright_pkg:
        print("[依赖检测] 正在安装 Chromium 浏览器（npmmirror 镜像）...")
        ok = _run_playwright_install()
        if not ok:
            root.deiconify()
            messagebox.showerror(
                "安装失败",
                "Chromium 浏览器安装失败。\n\n"
                "请手动打开命令行运行：\n"
                "  playwright install chromium\n\n"
                "或运行 setup.bat 自动安装。",
                parent=root,
            )
            return False
        print("[依赖检测] Chromium 浏览器安装完成 ✓")

    root.deiconify()
    messagebox.showinfo("安装完成", "所有依赖已安装完毕，程序将正常启动 ✓", parent=root)
    return True


def main():
    """应用程序主入口"""
    print("=" * 50)
    print("  🚄 12306 火车出行助手 v1.2")
    print("=" * 50)

    # 0. 创建最小化 tk root（用于弹窗）
    init_root = tk.Tk()
    init_root.withdraw()

    # 0.5 依赖检测 & 自动安装（失败不阻止启动）
    ensure_dependencies(init_root)
    init_root.destroy()

    # 1. 加载配置
    print("[1/4] 加载配置...")
    config = Config.load()
    print(f"      浏览器: {config.browser}")
    print(f"      监控间隔: {config.check_interval}秒")

    # 2. 初始化API客户端
    print("[2/4] 初始化API客户端...")
    api = TicketAPI(browser=config.browser)

    # 3. 创建事件队列和监控引擎
    print("[3/4] 初始化监控引擎...")
    event_queue = queue.Queue()
    monitor_engine = MonitorEngine(api, event_queue)

    # 4. 启动GUI
    print("[4/4] 启动图形界面...")
    print("=" * 50)
    print("  提示: 确保已在浏览器登录 12306.cn")
    print("  关闭此窗口不会影响程序运行")
    print("=" * 50)

    app = MainWindow(
        config=config,
        api=api,
        monitor_engine=monitor_engine,
        event_queue=event_queue,
    )
    app.run()


if __name__ == "__main__":
    main()
