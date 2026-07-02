"""
12306 火车票余票监测 — 主入口
===============================
桌面应用，复用浏览器Cookie查询和监控12306火车票
"""
import sys
import queue
import os

# 确保工作目录正确
os.chdir(os.path.dirname(os.path.abspath(__file__)))

from config import Config
from api_12306 import TicketAPI
from monitor import MonitorEngine
from gui import MainWindow


def main():
    """应用程序主入口"""
    print("=" * 50)
    print("  🚄 12306 火车票余票监测 v1.0")
    print("=" * 50)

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
