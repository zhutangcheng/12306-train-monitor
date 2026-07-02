"""
监控引擎模块
负责后台定时轮询指定车次的余票情况，检测变化并触发通知
"""
import uuid
import time
import queue
import threading
from datetime import datetime
from typing import Optional
from dataclasses import dataclass, field


# ============================================================
# 数据模型
# ============================================================

@dataclass
class MonitorTask:
    """监控任务"""
    task_id: str                                    # 唯一标识
    from_station: str                               # 出发站名
    to_station: str                                 # 到达站名
    from_code: str                                  # 出发站电报码
    to_code: str                                    # 到达站电报码
    train_date: str                                 # 乘车日期 YYYY-MM-DD
    target_trains: list[str] = field(default_factory=list)   # 监控的车次号列表（空=全部）
    target_seats: list[str] = field(default_factory=list)    # 监控的座位类型（空=全部）
    check_interval: int = 30                         # 检查间隔（秒）
    notify_on_new: bool = True                       # 有新票时通知
    notify_on_change: bool = True                    # 数量变化时通知
    is_active: bool = True                           # 是否启用

    # 运行时状态（不持久化）
    last_result: Optional[dict] = None               # 上次查询结果 {train_no: train_dict}
    last_check_time: Optional[str] = None            # 上次检查时间
    error_count: int = 0                             # 连续错误次数
    last_error: str = ""                             # 最近一次错误


@dataclass
class MonitorEvent:
    """监控事件（从监控线程传递给GUI）"""
    EVENT_UPDATE = "update"       # 常规状态更新
    EVENT_ALERT = "alert"         # 检测到余票变化（需要通知）
    EVENT_ERROR = "error"         # 发生错误

    event_type: str               # update / alert / error
    task: MonitorTask
    trains: list = field(default_factory=list)        # 当前车次列表
    changes: list = field(default_factory=list)        # 变化列表
    error_msg: str = ""
    timestamp: str = field(default_factory=lambda: datetime.now().strftime("%H:%M:%S"))


@dataclass
class SeatChange:
    """单个座位变化"""
    train_no: str
    train_code: str
    seat_key: str
    seat_name: str
    old_count: str       # "无" / "有" / "15"
    new_count: str
    old_available: bool
    new_available: bool
    change_type: str     # "new" (新出现) / "gone" (售罄) / "increase" / "decrease"


# ============================================================
# 监控引擎
# ============================================================

class MonitorEngine(threading.Thread):
    """
    后台监控引擎
    在独立线程中运行，定期查询指定车次的余票

    线程安全：
    - 所有对 _tasks 的写操作通过 _lock 保护
    - 结果通过 event_queue 传递给 GUI 线程
    - GUI 线程通过 root.after() 轮询 event_queue
    """

    def __init__(self, api, event_queue: queue.Queue):
        """
        Args:
            api: TicketAPI 实例
            event_queue: 用于向GUI线程发送事件的队列
        """
        super().__init__(daemon=True, name="MonitorEngine")
        self._api = api
        self._event_queue = event_queue
        self._tasks: dict[str, MonitorTask] = {}
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._pause_event.set()  # 初始不暂停

    # ---- 任务管理 ----

    def add_task(self, task: MonitorTask):
        """添加监控任务"""
        with self._lock:
            self._tasks[task.task_id] = task

    def remove_task(self, task_id: str) -> bool:
        """移除监控任务"""
        with self._lock:
            if task_id in self._tasks:
                del self._tasks[task_id]
                return True
            return False

    def get_task(self, task_id: str) -> Optional[MonitorTask]:
        """获取任务"""
        with self._lock:
            return self._tasks.get(task_id)

    def get_all_tasks(self) -> list[MonitorTask]:
        """获取所有任务"""
        with self._lock:
            return list(self._tasks.values())

    def update_task(self, task: MonitorTask):
        """更新任务"""
        with self._lock:
            if task.task_id in self._tasks:
                self._tasks[task.task_id] = task

    def set_task_active(self, task_id: str, active: bool):
        """设置任务激活状态"""
        with self._lock:
            if task_id in self._tasks:
                self._tasks[task_id].is_active = active

    def pause_all(self):
        """暂停所有任务"""
        self._pause_event.clear()

    def resume_all(self):
        """恢复所有任务"""
        self._pause_event.set()

    @property
    def is_paused(self) -> bool:
        return not self._pause_event.is_set()

    def stop(self):
        """停止监控引擎"""
        self._stop_event.set()
        self._pause_event.set()  # 确保不会阻塞在暂停状态

    # ---- 监控主循环 ----

    def run(self):
        """监控主循环（在后台线程中运行）"""
        while not self._stop_event.is_set():
            # 等待暂停解除
            self._pause_event.wait()

            # 获取活跃任务列表
            with self._lock:
                active_tasks = [t for t in self._tasks.values() if t.is_active]

            # 执行检查
            for task in active_tasks:
                if self._stop_event.is_set():
                    break
                try:
                    self._check_task(task)
                except Exception as e:
                    task.error_count += 1
                    task.last_error = str(e)
                    event = MonitorEvent(
                        event_type=MonitorEvent.EVENT_ERROR,
                        task=task,
                        error_msg=str(e),
                    )
                    self._event_queue.put(event)

            # 等待下一次检查（取所有活跃任务中最小的间隔）
            min_interval = min(
                (t.check_interval for t in active_tasks),
                default=30,
            )
            self._stop_event.wait(timeout=min_interval)

    def _check_task(self, task: MonitorTask):
        """
        执行单次检查任务

        Args:
            task: 监控任务
        """
        # 查询车票
        result = self._api.query_tickets(
            date=task.train_date,
            from_code=task.from_code,
            to_code=task.to_code,
        )

        if not result["success"]:
            task.error_count += 1
            task.last_error = result.get("error", "查询失败")
            event = MonitorEvent(
                event_type=MonitorEvent.EVENT_ERROR,
                task=task,
                error_msg=task.last_error,
            )
            self._event_queue.put(event)
            return

        # 重置错误计数
        task.error_count = 0
        task.last_error = ""
        task.last_check_time = result["query_time"]

        all_trains = result["trains"]

        # 筛选要监控的车次
        if task.target_trains:
            monitored_trains = [
                t for t in all_trains
                if t["train_no"] in task.target_trains
            ]
        else:
            monitored_trains = all_trains

        # 比较变化
        changes = self._compare_results(task, monitored_trains)

        # 更新缓存
        task.last_result = {t["train_no"]: t for t in monitored_trains}

        # 判断事件类型
        if changes and (task.notify_on_new or task.notify_on_change):
            # 根据用户设置过滤
            significant_changes = []
            for ch in changes:
                if ch.new_available and not ch.old_available and task.notify_on_new:
                    significant_changes.append(ch)
                elif ch.old_available and ch.new_available and task.notify_on_change:
                    significant_changes.append(ch)
                elif ch.change_type in ("increase", "decrease") and task.notify_on_change:
                    significant_changes.append(ch)

            event_type = MonitorEvent.EVENT_ALERT if significant_changes else MonitorEvent.EVENT_UPDATE
            event = MonitorEvent(
                event_type=event_type,
                task=task,
                trains=monitored_trains,
                changes=significant_changes if event_type == MonitorEvent.EVENT_ALERT else changes,
            )
        else:
            event = MonitorEvent(
                event_type=MonitorEvent.EVENT_UPDATE,
                task=task,
                trains=monitored_trains,
                changes=changes,
            )

        self._event_queue.put(event)

    def _compare_results(self, task: MonitorTask, trains: list[dict]) -> list[SeatChange]:
        """
        对比当前查询结果和上次缓存结果，检测变化

        Args:
            task: 监控任务
            trains: 当前查询到的车次列表

        Returns:
            list[SeatChange]: 变化列表
        """
        changes = []
        prev = task.last_result or {}

        for train in trains:
            train_no = train["train_no"]
            train_code = train["train_no"]
            prev_train = prev.get(train_no)
            current_seats = train.get("seats", {})

            if prev_train is None:
                # 新出现的车次
                for seat_key, seat_info in current_seats.items():
                    if task.target_seats and seat_info["name"] not in task.target_seats:
                        continue
                    if seat_info["available"]:
                        changes.append(SeatChange(
                            train_no=train_no,
                            train_code=train_code,
                            seat_key=seat_key,
                            seat_name=seat_info["name"],
                            old_count="无",
                            new_count=seat_info["count"],
                            old_available=False,
                            new_available=True,
                            change_type="new",
                        ))
                continue

            prev_seats = prev_train.get("seats", {})

            # 检查每个座位类型
            all_seat_keys = set(list(current_seats.keys()) + list(prev_seats.keys()))
            for seat_key in all_seat_keys:
                cur = current_seats.get(seat_key)
                pre = prev_seats.get(seat_key)

                # 如果指定了目标座位类型，只关注指定的
                if task.target_seats:
                    seat_name = (cur or pre)["name"] if (cur or pre) else ""
                    if seat_name not in task.target_seats:
                        continue

                cur_count = cur["count"] if cur else "无"
                pre_count = pre["count"] if pre else "无"
                cur_avail = cur["available"] if cur else False
                pre_avail = pre["available"] if pre else False
                seat_name = (cur or pre)["name"] if (cur or pre) else seat_key

                if cur_count != pre_count:
                    # 确定变化类型
                    if not pre_avail and cur_avail:
                        change_type = "new"
                    elif pre_avail and not cur_avail:
                        change_type = "gone"
                    elif cur_avail and pre_avail:
                        try:
                            c_num = int(cur_count) if cur_count.isdigit() else 0
                            p_num = int(pre_count) if pre_count.isdigit() else 0
                            change_type = "increase" if c_num > p_num else "decrease"
                        except (ValueError, AttributeError):
                            change_type = "increase"  # 有→有 视为增加
                    else:
                        change_type = "decrease"

                    changes.append(SeatChange(
                        train_no=train_no,
                        train_code=train_code,
                        seat_key=seat_key,
                        seat_name=seat_name,
                        old_count=pre_count,
                        new_count=cur_count,
                        old_available=pre_avail,
                        new_available=cur_avail,
                        change_type=change_type,
                    ))

        # 检查消失的车次
        current_train_nos = {t["train_no"] for t in trains}
        for train_no, prev_train in prev.items():
            if train_no not in current_train_nos:
                for seat_key, seat_info in prev_train.get("seats", {}).items():
                    if seat_info["available"]:
                        changes.append(SeatChange(
                            train_no=train_no,
                            train_code=train_no,
                            seat_key=seat_key,
                            seat_name=seat_info["name"],
                            old_count=seat_info["count"],
                            new_count="无",
                            old_available=True,
                            new_available=False,
                            change_type="gone",
                        ))

        return changes


# ============================================================
# 通知器
# ============================================================

class Notifier:
    """桌面通知管理"""

    @staticmethod
    def show_toast(title: str, message: str, duration: int = 5):
        """
        显示Windows桌面通知

        Args:
            title: 通知标题
            message: 通知内容
            duration: 显示时长（秒）
        """
        try:
            from win10toast import ToastNotifier
            toaster = ToastNotifier()
            toaster.show_toast(
                title,
                message,
                duration=duration,
                threaded=True,
            )
        except ImportError:
            # win10toast未安装，仅记录日志
            pass

    @staticmethod
    def format_alert(task: MonitorTask, changes: list[SeatChange]) -> tuple[str, str]:
        """
        格式化监控告警为通知文本

        Args:
            task: 监控任务
            changes: 变化列表

        Returns:
            (title, message): 通知标题和内容
        """
        title = f"🚄 余票提醒 - {task.from_station}→{task.to_station}"

        lines = []
        for ch in changes[:5]:  # 最多显示5条
            icon = {"new": "🆕", "increase": "📈", "decrease": "📉", "gone": "❌"}.get(ch.change_type, "📋")
            lines.append(f"{icon} {ch.train_code} {ch.seat_name}: {ch.old_count} → {ch.new_count}")

        if len(changes) > 5:
            lines.append(f"...还有 {len(changes) - 5} 项变化")

        message = "\n".join(lines)
        return title, message


# ============================================================
# 工厂函数
# ============================================================

def create_monitor_task(
    from_station: str,
    to_station: str,
    from_code: str,
    to_code: str,
    train_date: str,
    target_trains: list[str] = None,
    target_seats: list[str] = None,
    check_interval: int = 30,
) -> MonitorTask:
    """
    创建监控任务

    Args:
        from_station: 出发站名
        to_station: 到达站名
        from_code: 出发站电报码
        to_code: 到达站电报码
        train_date: 乘车日期
        target_trains: 目标车次列表
        target_seats: 目标座位类型列表
        check_interval: 检查间隔（秒）

    Returns:
        MonitorTask
    """
    return MonitorTask(
        task_id=str(uuid.uuid4())[:8],
        from_station=from_station,
        to_station=to_station,
        from_code=from_code,
        to_code=to_code,
        train_date=train_date,
        target_trains=target_trains or [],
        target_seats=target_seats or [],
        check_interval=max(10, min(check_interval, 600)),  # 限制在10-600秒
        is_active=True,
    )
