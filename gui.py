"""
GUI界面模块（tkinter）
提供车票查询、结果显示、监控管理的图形界面
"""
import os
import re
import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
from datetime import datetime, timedelta
from typing import Optional

from config import Config
from api_12306 import TicketAPI, SEAT_TYPE_MAP
from monitor import (
    MonitorEngine, MonitorTask, MonitorEvent, SeatChange, Notifier,
    create_monitor_task,
)
from journey_planner import (
    Activity, JourneyPlanner, JourneyPlan,
    plan_to_text, plan_to_json, format_minutes,
    CATEGORY_COLORS, CATEGORY_NAMES,
    load_movies_db, search_movies, get_movie_duration,
    load_courses_db, search_courses, get_course_subjects,
)

# 系统托盘相关
try:
    import pystray
    from PIL import Image, ImageDraw, ImageFont
    _TRAY_AVAILABLE = True
except ImportError:
    _TRAY_AVAILABLE = False


def _create_tray_icon_image():
    """创建系统托盘图标（蓝色圆底 + '票' 字）"""
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    # 蓝色圆形背景
    draw.ellipse([4, 4, 60, 60], fill="#1976D2")
    # 白色文字
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 30)
    except Exception:
        try:
            font = ImageFont.truetype("C:/Windows/Fonts/simsun.ttc", 30)
        except Exception:
            font = ImageFont.load_default()
    bbox = draw.textbbox((0, 0), "票", font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    x = (64 - tw) // 2
    y = (64 - th) // 2 - 2
    draw.text((x, y), "票", fill="white", font=font)
    return image


# ============================================================
# 样式常量
# ============================================================

FONT_FAMILY = "Microsoft YaHei"
FONT_SIZE = 10
FONT_SIZE_SMALL = 9
FONT_SIZE_TITLE = 12

# 座位颜色
COLOR_AVAILABLE = "#d4edda"     # 有票 - 绿色背景
COLOR_LIMITED = "#fff3cd"       # 余票少 - 橙色背景
COLOR_SOLD_OUT = "#f8d7da"      # 无票 - 红色文字
COLOR_NOT_APPLICABLE = "#e2e3e5"  # 不适用 - 灰色


# ============================================================
# 自定义控件
# ============================================================

class AutocompleteEntry(ttk.Frame):
    """带自动补全的输入框"""

    def __init__(self, parent, search_func, on_select=None, placeholder="", **kwargs):
        """
        Args:
            parent: 父控件
            search_func: 搜索函数 (keyword, limit) -> list[dict]
                         每个dict需有 'name' 和 'code'
            on_select: 选择回调 (name, code) -> None
            placeholder: 占位文本
        """
        super().__init__(parent)
        self._search_func = search_func
        self._on_select = on_select
        self._placeholder = placeholder
        self._selected_code = ""
        self._selected_name = ""

        # 输入框
        self._var = tk.StringVar()
        self._entry = ttk.Entry(self, textvariable=self._var, font=(FONT_FAMILY, FONT_SIZE))
        self._entry.pack(fill=tk.X)
        self._entry.bind("<KeyRelease>", self._on_key)
        self._entry.bind("<FocusIn>", self._on_focus_in)
        self._entry.bind("<FocusOut>", self._on_focus_out)
        self._entry.bind("<Down>", self._focus_dropdown)
        self._entry.bind("<Escape>", self._hide_dropdown)
        self._entry.bind("<Return>", self._select_first)

        # 设置占位符
        if placeholder:
            self._show_placeholder()

        # 下拉列表
        self._dropdown = None
        self._listbox = None
        self._results = []

    def _show_placeholder(self):
        if not self._var.get():
            self._var.set(self._placeholder)
            self._entry.configure(foreground="gray")

    def _on_focus_in(self, event):
        if self._var.get() == self._placeholder:
            self._var.set("")
            self._entry.configure(foreground="black")
        # 如果已有内容，显示下拉
        if self._var.get() and self._var.get() != self._placeholder:
            self._do_search()

    def _on_focus_out(self, event):
        if not self._var.get():
            self._show_placeholder()
            self._selected_code = ""
            self._selected_name = ""
        # 延迟隐藏，让点击下拉项生效
        self.after(200, self._hide_dropdown)

    def _on_key(self, event):
        """键盘事件处理"""
        key = event.keysym
        if key in ("Up", "Down", "Return", "Escape", "Tab"):
            return

        text = self._var.get()
        if text == self._placeholder:
            return

        if len(text) >= 1:
            self.after(100, self._do_search)  # 防抖

    def _do_search(self):
        """执行搜索"""
        text = self._var.get()
        if not text or text == self._placeholder:
            self._hide_dropdown()
            return

        try:
            self._results = self._search_func(text, limit=15)
        except Exception:
            self._results = []

        if self._results:
            self._show_dropdown()
        else:
            self._hide_dropdown()

    def _show_dropdown(self):
        """显示下拉列表"""
        if self._dropdown is None:
            self._dropdown = tk.Toplevel(self)
            self._dropdown.wm_overrideredirect(True)
            self._dropdown.wm_attributes("-topmost", True)

            # Listbox + Scrollbar
            frame = ttk.Frame(self._dropdown)
            frame.pack(fill=tk.BOTH, expand=True)

            scrollbar = ttk.Scrollbar(frame, orient=tk.VERTICAL)
            self._listbox = tk.Listbox(
                frame,
                font=(FONT_FAMILY, FONT_SIZE),
                yscrollcommand=scrollbar.set,
                selectmode=tk.SINGLE,
                activestyle="none",
            )
            scrollbar.config(command=self._listbox.yview)
            self._listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

            self._listbox.bind("<ButtonRelease-1>", self._on_select_item)
            self._listbox.bind("<Return>", self._on_select_item)
            self._listbox.bind("<Escape>", lambda e: self._hide_dropdown())

        # 更新列表内容
        self._listbox.delete(0, tk.END)
        for r in self._results:
            display = f"{r['name']} ({r['code']})"
            if 'pinyin' in r and r['pinyin']:
                display += f"  [{r['pinyin']}]"
            self._listbox.insert(tk.END, display)

        # 限制高度
        max_height = min(len(self._results), 10)
        self._listbox.configure(height=max_height)

        # 定位下拉框（在输入框下方）
        x = self._entry.winfo_rootx()
        y = self._entry.winfo_rooty() + self._entry.winfo_height()
        w = self._entry.winfo_width()
        self._dropdown.geometry(f"{w}x{max_height * 22}+{x}+{y}")
        self._dropdown.lift()

    def _hide_dropdown(self, event=None):
        """隐藏下拉列表"""
        if self._dropdown:
            self._dropdown.withdraw()

    def _focus_dropdown(self, event):
        """焦点移到下拉列表"""
        if self._dropdown and self._listbox:
            try:
                self._dropdown.deiconify()
                self._listbox.focus_set()
                self._listbox.select_set(0)
            except tk.TclError:
                pass

    def _select_first(self, event=None):
        """选择第一个结果"""
        if self._listbox and self._results:
            self._select_result(0)
        return "break"

    def _on_select_item(self, event=None):
        """点击下拉项"""
        if self._listbox:
            sel = self._listbox.curselection()
            if sel:
                self._select_result(sel[0])

    def _select_result(self, idx: int):
        """选择指定索引的结果"""
        if 0 <= idx < len(self._results):
            r = self._results[idx]
            self._selected_name = r["name"]
            self._selected_code = r["code"]
            self._var.set(f"{r['name']} ({r['code']})")
            self._entry.configure(foreground="black")
            self._hide_dropdown()
            if self._on_select:
                self._on_select(r["name"], r["code"])

    def get_code(self) -> str:
        """获取选中的电报码"""
        return self._selected_code

    def get_name(self) -> str:
        """获取选中的站名"""
        return self._selected_name

    def set_value(self, name: str, code: str):
        """设置值"""
        self._selected_name = name
        self._selected_code = code
        self._var.set(f"{name} ({code})")
        self._entry.configure(foreground="black")

    def clear(self):
        """清除输入"""
        self._selected_code = ""
        self._selected_name = ""
        self._show_placeholder()


# ============================================================
# 查询面板
# ============================================================

class QueryPanel(ttk.Frame):
    """车票查询面板"""

    def __init__(self, parent, api: TicketAPI, on_query, **kwargs):
        super().__init__(parent, **kwargs)
        self._api = api
        self._on_query = on_query  # callback(from_code, to_code, date)

        self._create_widgets()

    def _create_widgets(self):
        # 主容器
        main = ttk.Frame(self)
        main.pack(fill=tk.X, padx=10, pady=10)

        # 第一行：出发站、交换按钮、到达站
        row1 = ttk.Frame(main)
        row1.pack(fill=tk.X, pady=(0, 5))

        ttk.Label(row1, text="出发站:", font=(FONT_FAMILY, FONT_SIZE)).pack(side=tk.LEFT, padx=(0, 5))
        self._from_entry = AutocompleteEntry(
            row1,
            search_func=self._api.search_stations,
            placeholder="输入站名或拼音首字母",
        )
        self._from_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

        # 交换按钮
        swap_btn = ttk.Button(row1, text="⇄", width=3, command=self._swap_stations)
        swap_btn.pack(side=tk.LEFT, padx=(0, 5))

        ttk.Label(row1, text="到达站:", font=(FONT_FAMILY, FONT_SIZE)).pack(side=tk.LEFT, padx=(0, 5))
        self._to_entry = AutocompleteEntry(
            row1,
            search_func=self._api.search_stations,
            placeholder="输入站名或拼音首字母",
        )
        self._to_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # 第二行：日期、查询按钮
        row2 = ttk.Frame(main)
        row2.pack(fill=tk.X, pady=(5, 0))

        ttk.Label(row2, text="乘车日期:", font=(FONT_FAMILY, FONT_SIZE)).pack(side=tk.LEFT, padx=(0, 5))

        self._date_var = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        self._date_entry = ttk.Entry(row2, textvariable=self._date_var, width=12, font=(FONT_FAMILY, FONT_SIZE))
        self._date_entry.pack(side=tk.LEFT, padx=(0, 5))

        # 日期快捷按钮
        ttk.Button(row2, text="今天", width=4, command=lambda: self._set_date(0)).pack(side=tk.LEFT, padx=2)
        ttk.Button(row2, text="明天", width=4, command=lambda: self._set_date(1)).pack(side=tk.LEFT, padx=2)
        ttk.Button(row2, text="后天", width=4, command=lambda: self._set_date(2)).pack(side=tk.LEFT, padx=2)

        # 查询按钮
        self._query_btn = ttk.Button(row2, text="🔍 查询车次", command=self._do_query)
        self._query_btn.pack(side=tk.RIGHT, padx=(10, 0))

        # 常用线路
        row3 = ttk.Frame(main)
        row3.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(row3, text="常用线路:", font=(FONT_FAMILY, FONT_SIZE_SMALL), foreground="gray").pack(side=tk.LEFT)

    def _set_date(self, offset: int):
        """设置日期"""
        d = datetime.now() + timedelta(days=offset)
        self._date_var.set(d.strftime("%Y-%m-%d"))

    def _swap_stations(self):
        """交换出发站和到达站"""
        from_name = self._from_entry.get_name()
        from_code = self._from_entry.get_code()
        to_name = self._to_entry.get_name()
        to_code = self._to_entry.get_code()

        if to_name and to_code:
            self._from_entry.set_value(to_name, to_code)
        if from_name and from_code:
            self._to_entry.set_value(from_name, from_code)

    def _do_query(self):
        """触发查询"""
        from_code = self._from_entry.get_code()
        to_code = self._to_entry.get_code()
        date = self._date_var.get()

        # 验证输入
        if not from_code:
            messagebox.showwarning("提示", "请选择出发站")
            return
        if not to_code:
            messagebox.showwarning("提示", "请选择到达站")
            return
        if from_code == to_code:
            messagebox.showwarning("提示", "出发站和到达站不能相同")
            return
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
            messagebox.showwarning("提示", "日期格式不正确，请使用 YYYY-MM-DD 格式")
            return

        self._on_query(from_code, to_code, date)

    def get_query_params(self) -> tuple:
        """获取当前查询参数"""
        return (
            self._from_entry.get_code(),
            self._to_entry.get_code(),
            self._date_var.get(),
            self._from_entry.get_name(),
            self._to_entry.get_name(),
        )

    def update_favorites(self, favs: list):
        """更新常用线路"""
        # TODO: 显示常用线路按钮
        pass


# ============================================================
# 结果显示面板
# ============================================================

class ResultPanel(ttk.Frame):
    """车次查询结果面板"""

    # 默认显示的座位列
    DEFAULT_SEAT_COLUMNS = ["swz", "zy", "ze", "rw", "yw", "yz", "wz"]

    def __init__(self, parent, on_add_monitor=None, on_plan_journey=None, **kwargs):
        super().__init__(parent, **kwargs)
        self._on_add_monitor = on_add_monitor  # callback(selected_trains)
        self._on_plan_journey = on_plan_journey  # callback(duration_str, train_no)
        self._trains = []
        self._check_vars = {}  # train_no -> tk.BooleanVar

        self._create_widgets()

    def _create_widgets(self):
        # 工具栏
        toolbar = ttk.Frame(self)
        toolbar.pack(fill=tk.X, padx=10, pady=(5, 0))

        ttk.Label(toolbar, text="查询结果", font=(FONT_FAMILY, FONT_SIZE_TITLE, "bold")).pack(side=tk.LEFT)

        self._result_count_label = ttk.Label(toolbar, text="", font=(FONT_FAMILY, FONT_SIZE_SMALL))
        self._result_count_label.pack(side=tk.LEFT, padx=(10, 0))

        self._add_monitor_btn = ttk.Button(
            toolbar, text="➕ 加入监控", command=self._add_to_monitor, state=tk.DISABLED
        )
        self._add_monitor_btn.pack(side=tk.RIGHT)

        self._select_all_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            toolbar, text="全选", variable=self._select_all_var, command=self._toggle_select_all
        ).pack(side=tk.RIGHT, padx=(0, 10))

        # Treeview容器
        tree_frame = ttk.Frame(self)
        tree_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        # 创建Treeview
        columns = ["check", "train_no", "type", "station_route", "time_display", "duration"]
        # 添加座位列
        for sk in self.DEFAULT_SEAT_COLUMNS:
            columns.append(f"seat_{sk}")

        self._tree = ttk.Treeview(
            tree_frame,
            columns=columns,
            show="headings",
            selectmode="extended",
        )

        # 配置列标题和宽度
        col_config = {
            "check": ("选择", 40),
            "train_no": ("车次", 80),
            "type": ("类型", 50),
            "station_route": ("出发站 → 到达站", 160),
            "time_display": ("发时 → 到时", 110),
            "duration": ("历时", 70),
        }
        seat_names = {sk: SEAT_TYPE_MAP.get(sk, sk) for sk in self.DEFAULT_SEAT_COLUMNS}
        for sk in self.DEFAULT_SEAT_COLUMNS:
            col_config[f"seat_{sk}"] = (seat_names[sk], 65)

        for col_id, (title, width) in col_config.items():
            self._tree.heading(col_id, text=title)
            self._tree.column(col_id, width=width, anchor=tk.CENTER, minwidth=width)

        # 特殊对齐
        self._tree.column("time_display", anchor=tk.CENTER)
        self._tree.column("train_no", anchor=tk.CENTER)

        # 滚动条
        v_scrollbar = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self._tree.yview)
        h_scrollbar = ttk.Scrollbar(tree_frame, orient=tk.HORIZONTAL, command=self._tree.xview)
        self._tree.configure(yscrollcommand=v_scrollbar.set, xscrollcommand=h_scrollbar.set)

        self._tree.grid(row=0, column=0, sticky="nsew")
        v_scrollbar.grid(row=0, column=1, sticky="ns")
        h_scrollbar.grid(row=1, column=0, sticky="ew")

        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)

        # 绑定事件
        self._tree.bind("<Button-1>", self._on_tree_click)

        # 右键菜单
        self._context_menu = tk.Menu(self, tearoff=0)
        self._context_menu.add_command(label="➕ 加入监控", command=self._add_to_monitor)
        self._context_menu.add_command(label="📋 规划此趟旅途", command=self._plan_journey)
        self._context_menu.add_separator()
        self._context_menu.add_command(label="全选", command=lambda: self._select_all_var.set(True) or self._toggle_select_all())
        self._context_menu.add_command(label="取消全选", command=lambda: self._select_all_var.set(False) or self._toggle_select_all())
        self._tree.bind("<Button-3>", self._show_context_menu)

        # 标签
        self._tags_configured = False

    def _configure_tags(self):
        """
        配置 Treeview 行标签颜色。
        每次都重新配置以确保颜色生效（clam 主题下需要 widget 完全就绪后配置）。
        """
        # 每次查询都可能需要重新配置（首次 widget 可能未完全就绪）
        self._tree.tag_configure("available",
            background="#c8e6c9",    # 浅绿背景
            foreground="#1b5e20",    # 深绿文字
        )
        self._tree.tag_configure("limited",
            background="#fff9c4",    # 浅黄背景
            foreground="#e65100",    # 深橙文字
        )
        self._tree.tag_configure("soldout",
            background="#ffcdd2",    # 浅红背景
            foreground="#b71c1c",    # 深红文字
        )
        self._tree.tag_configure("not_buyable",
            background="#f5f5f5",    # 浅灰背景
            foreground="#9e9e9e",    # 灰色文字
        )

    def display_results(self, trains: list):
        """
        显示查询结果，用行背景色和文字标记高亮余票数量

        Args:
            trains: TrainInfo列表（来自API）
        """
        self._configure_tags()
        self._trains = trains
        self._check_vars.clear()

        # 清空
        for item in self._tree.get_children():
            self._tree.delete(item)

        if not trains:
            self._result_count_label.config(text="未找到车次")
            self._add_monitor_btn.config(state=tk.DISABLED)
            return

        self._result_count_label.config(text=f"共 {len(trains)} 趟车次")

        for train in trains:
            train_no = train["train_no"]
            self._check_vars[train_no] = tk.BooleanVar(value=False)

            # 站点路线和时间
            station_route = f"{train.get('from_station', '')} → {train.get('to_station', '')}"
            time_display = f"{train['start_time']} → {train['arrive_time']}"

            # 基本值
            values = [
                "☐",
                train_no,
                train.get("train_type_name", ""),
                station_route,
                time_display,
                train.get("duration_str", train.get("duration", "")),
            ]

            # 座位值 + 计算行级别颜色标签
            seats = train.get("seats", {})
            row_has_plenty = False   # 有 "有" 或 >10 张
            row_has_limited = False  # 有 1-10 张
            row_has_any = False      # 有任何可用票

            for sk in self.DEFAULT_SEAT_COLUMNS:
                seat = seats.get(sk)
                if seat is None:
                    values.append("—")
                    continue

                count = seat.get("count", "—")
                available = seat.get("available", False)

                if available:
                    row_has_any = True
                    if count == "有":
                        values.append("有")
                        row_has_plenty = True
                    elif count.isdigit():
                        num = int(count)
                        values.append(f"{num}张")
                        if num > 10:
                            row_has_plenty = True
                        else:
                            row_has_limited = True
                    else:
                        values.append(str(count))
                else:
                    values.append("无")

            # 确定行背景色标签 + 车次号前的彩色圆点指示器
            tags = []
            indicator = ""
            if not train.get("can_buy", True):
                tags.append("not_buyable")
                indicator = "⚪ "    # 灰色圆点：不可购买
            elif row_has_plenty:
                tags.append("available")
                indicator = "🟢 "    # 绿色圆点：有票/充足
            elif row_has_limited:
                tags.append("limited")
                indicator = "🟡 "    # 黄色圆点：余票紧张(1-10张)
            elif row_has_any:
                tags.append("available")
                indicator = "🟢 "
            else:
                tags.append("soldout")
                indicator = "🔴 "    # 红色圆点：全部售罄

            # 把彩色指示器加到车次号前面（第2列 = index 1）
            values[1] = indicator + values[1]

            self._tree.insert("", tk.END, values=values, tags=tags)

    def _on_tree_click(self, event):
        """处理点击事件（checkbox切换）"""
        region = self._tree.identify_region(event.x, event.y)
        if region == "cell":
            column = self._tree.identify_column(event.x)
            if column == "#1":  # checkbox column
                item = self._tree.identify_row(event.y)
                if item:
                    values = list(self._tree.item(item, "values"))
                    # 车次号前面有彩色指示器 (🟢/🟡/🔴/⚪ + 空格)，去掉它
                    raw_train_no = values[1][2:] if len(values[1]) > 2 else values[1]
                    if raw_train_no in self._check_vars:
                        current = self._check_vars[raw_train_no].get()
                        self._check_vars[raw_train_no].set(not current)
                        values[0] = "☑" if not current else "☐"
                        self._tree.item(item, values=values)

                        # 更新按钮状态
                        any_checked = any(v.get() for v in self._check_vars.values())
                        self._add_monitor_btn.config(state=tk.NORMAL if any_checked else tk.DISABLED)

    def _toggle_select_all(self):
        """全选/取消全选"""
        select = self._select_all_var.get()
        for item in self._tree.get_children():
            values = list(self._tree.item(item, "values"))
            # 车次号前面有彩色指示器，去掉它(前2字符)
            raw_train_no = values[1][2:] if len(values[1]) > 2 else values[1]
            if raw_train_no in self._check_vars:
                self._check_vars[raw_train_no].set(select)
                values[0] = "☑" if select else "☐"
                self._tree.item(item, values=values)

        self._add_monitor_btn.config(state=tk.NORMAL if select else tk.DISABLED)

    def _show_context_menu(self, event):
        """显示右键菜单"""
        item = self._tree.identify_row(event.y)
        if item:
            self._tree.selection_set(item)
            self._context_menu.post(event.x_root, event.y_root)

    def _add_to_monitor(self):
        """将选中的车次加入监控"""
        selected_trains = []
        for train in self._trains:
            train_no = train["train_no"]
            if self._check_vars.get(train_no, tk.BooleanVar(value=False)).get():
                selected_trains.append(train)

        if not selected_trains:
            messagebox.showwarning("提示", "请先勾选要监控的车次")
            return

        if self._on_add_monitor:
            self._on_add_monitor(selected_trains)

    def _plan_journey(self):
        """对右键选中的车次进行旅途规划"""
        item = self._tree.selection()
        if not item:
            return
        values = self._tree.item(item[0], "values")
        if len(values) <= 5:
            return
        train_no = values[1]
        duration_str = values[5]  # 历时字段

        if self._on_plan_journey:
            self._on_plan_journey(duration_str, train_no)

    def get_selected_trains(self) -> list:
        """获取选中的车次"""
        return [
            t for t in self._trains
            if self._check_vars.get(t["train_no"], tk.BooleanVar(value=False)).get()
        ]


# ============================================================
# 监控面板
# ============================================================

class MonitorPanel(ttk.Frame):
    """监控任务管理面板"""

    # 详情面板显示的座位列 (简化版，展示核心座位)
    DETAIL_SEAT_COLUMNS = ["swz", "zy", "ze", "rw", "yw", "yz", "wz"]

    def __init__(self, parent, monitor_engine: MonitorEngine, config: Config, **kwargs):
        super().__init__(parent, **kwargs)
        self._engine = monitor_engine
        self._config = config
        self._task_trains: dict[str, list] = {}  # task_id → 最近查到的车次数据

        self._create_widgets()

    def _create_widgets(self):
        # 工具栏
        toolbar = ttk.Frame(self)
        toolbar.pack(fill=tk.X, padx=10, pady=(10, 0))

        ttk.Label(toolbar, text="监控任务", font=(FONT_FAMILY, FONT_SIZE_TITLE, "bold")).pack(side=tk.LEFT)

        self._pause_btn = ttk.Button(toolbar, text="⏸ 全部暂停", command=self._toggle_pause)
        self._pause_btn.pack(side=tk.RIGHT, padx=2)

        self._remove_all_btn = ttk.Button(
            toolbar, text="清空全部", command=self._remove_all_tasks
        )
        self._remove_all_btn.pack(side=tk.RIGHT, padx=2)

        self._remove_btn = ttk.Button(
            toolbar, text="删除选中", command=self._remove_selected, state=tk.DISABLED
        )
        self._remove_btn.pack(side=tk.RIGHT, padx=2)

        # 任务列表
        list_frame = ttk.Frame(self)
        list_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        columns = ("task_id", "route", "date", "trains", "seats", "interval", "last_check", "status")
        self._task_tree = ttk.Treeview(
            list_frame,
            columns=columns,
            show="headings",
            selectmode="extended",
        )

        col_config = {
            "task_id": ("ID", 0),  # 隐藏
            "route": ("路线", 130),
            "date": ("日期", 90),
            "trains": ("监控车次", 120),
            "seats": ("目标座位", 120),
            "interval": ("间隔", 55),
            "last_check": ("上次检查", 90),
            "status": ("状态", 80),
        }
        for col_id, (title, width) in col_config.items():
            self._task_tree.heading(col_id, text=title)
            self._task_tree.column(col_id, width=width, anchor=tk.CENTER, minwidth=40 if width else width)

        self._task_tree.column("task_id", width=0, stretch=False)
        self._task_tree.column("route", anchor=tk.W)

        v_scrollbar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self._task_tree.yview)
        self._task_tree.configure(yscrollcommand=v_scrollbar.set)

        self._task_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        v_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self._task_tree.bind("<<TreeviewSelect>>", self._on_task_select)

        # 右键菜单
        self._task_menu = tk.Menu(self, tearoff=0)
        self._task_menu.add_command(label="暂停/恢复", command=self._toggle_task)
        self._task_menu.add_command(label="立即检查", command=self._check_now)
        self._task_menu.add_separator()
        self._task_menu.add_command(label="删除", command=self._remove_selected)
        self._task_tree.bind("<Button-3>", self._show_task_menu)

        # 当前余票详情面板
        detail_frame = ttk.LabelFrame(self, text="当前余票（选中任务后显示）", padding=5)
        detail_frame.pack(fill=tk.BOTH, expand=False, padx=10, pady=(5, 0))

        # 详情面板中的 Treeview
        detail_columns = ["d_train_no", "d_type", "d_route", "d_time", "d_duration"]
        for sk in self.DETAIL_SEAT_COLUMNS:
            detail_columns.append(f"d_seat_{sk}")

        self._detail_tree = ttk.Treeview(
            detail_frame,
            columns=detail_columns,
            show="headings",
            height=4,
        )

        d_col_config = {
            "d_train_no": ("车次", 70),
            "d_type": ("类型", 40),
            "d_route": ("出发站 → 到达站", 140),
            "d_time": ("发时 → 到时", 100),
            "d_duration": ("历时", 60),
        }
        seat_names = {sk: SEAT_TYPE_MAP.get(sk, sk) for sk in self.DETAIL_SEAT_COLUMNS}
        for sk in self.DETAIL_SEAT_COLUMNS:
            d_col_config[f"d_seat_{sk}"] = (seat_names[sk], 55)

        for col_id, (title, width) in d_col_config.items():
            self._detail_tree.heading(col_id, text=title)
            self._detail_tree.column(col_id, width=width, anchor=tk.CENTER, minwidth=width)

        self._detail_tree.column("d_train_no", anchor=tk.CENTER)
        self._detail_tree.column("d_time", anchor=tk.CENTER)
        self._detail_tree.column("d_route", anchor=tk.CENTER)

        dv_scrollbar = ttk.Scrollbar(detail_frame, orient=tk.VERTICAL, command=self._detail_tree.yview)
        self._detail_tree.configure(yscrollcommand=dv_scrollbar.set)
        self._detail_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        dv_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # 详情面板的行颜色标签
        self._detail_tree.tag_configure("d_available", background="#c8e6c9", foreground="#1b5e20")
        self._detail_tree.tag_configure("d_limited", background="#fff9c4", foreground="#e65100")
        self._detail_tree.tag_configure("d_soldout", background="#ffcdd2", foreground="#b71c1c")
        self._detail_tree.tag_configure("d_na", background="#f5f5f5", foreground="#9e9e9e")

        # 详情面板空状态提示
        self._detail_empty_label = ttk.Label(
            detail_frame,
            text="点击上方任务查看该路线的实时余票",
            font=(FONT_FAMILY, FONT_SIZE_SMALL),
            foreground="gray",
        )
        self._detail_empty_label.pack(fill=tk.X, pady=10)
        self._detail_empty_label.lift()  # 暂时覆盖 Treeview

        # 监控日志
        log_frame = ttk.LabelFrame(self, text="监控日志", padding=5)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=(5, 10))

        self._log_text = scrolledtext.ScrolledText(
            log_frame,
            height=6,
            font=(FONT_FAMILY, FONT_SIZE_SMALL),
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self._log_text.pack(fill=tk.BOTH, expand=True)

        # 标签配置
        self._task_tree.tag_configure("running", foreground="green")
        self._task_tree.tag_configure("paused", foreground="gray")
        self._task_tree.tag_configure("error", foreground="red")

    def add_task(self, task: MonitorTask):
        """添加监控任务到视图"""
        route = f"{task.from_station} → {task.to_station}"
        trains_str = ", ".join(task.target_trains) if task.target_trains else "全部车次"
        seats_str = ", ".join(task.target_seats) if task.target_seats else "全部座位"
        interval_str = f"{task.check_interval}秒"
        status_str = "● 运行中" if task.is_active else "● 已暂停"
        tag = "running" if task.is_active else "paused"

        values = (
            task.task_id,
            route,
            task.train_date,
            trains_str,
            seats_str,
            interval_str,
            task.last_check_time or "—",
            status_str,
        )
        self._task_tree.insert("", tk.END, values=values, tags=(tag,))
        self._add_log(f"[添加] 监控 {route} ({task.train_date})")

    def update_task(self, task: MonitorTask):
        """更新任务显示"""
        for item in self._task_tree.get_children():
            if self._task_tree.item(item, "values")[0] == task.task_id:
                status_str = "● 运行中" if task.is_active else "● 已暂停"
                if task.error_count > 0:
                    status_str = f"⚠ 错误({task.error_count})"
                    tag = "error"
                elif task.is_active:
                    tag = "running"
                else:
                    tag = "paused"

                values = (
                    task.task_id,
                    f"{task.from_station} → {task.to_station}",
                    task.train_date,
                    ", ".join(task.target_trains) if task.target_trains else "全部车次",
                    ", ".join(task.target_seats) if task.target_seats else "全部座位",
                    f"{task.check_interval}秒",
                    task.last_check_time or "—",
                    status_str,
                )
                self._task_tree.item(item, values=values, tags=(tag,))
                return

    def remove_task(self, task_id: str):
        """移除任务"""
        self._task_trains.pop(task_id, None)  # 清理缓存的车次数据
        for item in self._task_tree.get_children():
            if self._task_tree.item(item, "values")[0] == task_id:
                self._task_tree.delete(item)
                # 如果正在展示该任务，清空详情面板
                self._clear_detail()
                return

    def _toggle_pause(self):
        """切换全部暂停/恢复"""
        if self._engine.is_paused:
            self._engine.resume_all()
            self._pause_btn.config(text="⏸ 全部暂停")
            self._add_log("[系统] 全部任务已恢复")
        else:
            self._engine.pause_all()
            self._pause_btn.config(text="▶ 全部恢复")
            self._add_log("[系统] 全部任务已暂停")

        self._refresh_task_list()

    def _toggle_task(self):
        """切换选中任务的暂停/恢复"""
        for item in self._task_tree.selection():
            task_id = self._task_tree.item(item, "values")[0]
            task = self._engine.get_task(task_id)
            if task:
                task.is_active = not task.is_active
                self._engine.update_task(task)
                status = "恢复" if task.is_active else "暂停"
                self._add_log(f"[{status}] {task.from_station}→{task.to_station}")
        self._refresh_task_list()

    def _check_now(self):
        """立即检查选中的任务"""
        for item in self._task_tree.selection():
            task_id = self._task_tree.item(item, "values")[0]
            task = self._engine.get_task(task_id)
            if task:
                self._engine._check_task(task)
                self._add_log(f"[手动检查] {task.from_station}→{task.to_station}")
                self._refresh_task_list()

    def _remove_selected(self):
        """删除选中的任务"""
        for item in self._task_tree.selection():
            task_id = self._task_tree.item(item, "values")[0]
            task = self._engine.get_task(task_id)
            if task and messagebox.askyesno("确认", f"确定要删除监控任务 {task.from_station}→{task.to_station}？"):
                self._engine.remove_task(task_id)
                self._task_tree.delete(item)
                self._task_trains.pop(task_id, None)
                self._add_log(f"[删除] {task.from_station}→{task.to_station}")
        self._clear_detail()

    def _remove_all_tasks(self):
        """删除所有任务"""
        if messagebox.askyesno("确认", "确定要清空所有监控任务？"):
            for item in self._task_tree.get_children():
                task_id = self._task_tree.item(item, "values")[0]
                self._engine.remove_task(task_id)
                self._task_tree.delete(item)
            self._task_trains.clear()
            self._clear_detail()
            self._add_log("[系统] 已清空所有任务")

    def _on_task_select(self, event):
        """任务选择变化 → 更新详情面板"""
        sel = self._task_tree.selection()
        self._remove_btn.config(state=tk.NORMAL if sel else tk.DISABLED)
        if sel:
            task_id = self._task_tree.item(sel[0], "values")[0]
            self._show_task_detail(task_id)
        else:
            self._clear_detail()

    def _show_task_detail(self, task_id: str):
        """在详情面板中展示指定任务的当前余票"""
        trains = self._task_trains.get(task_id)
        if not trains:
            self._clear_detail("该任务暂未查询到车次数据")
            return

        # 隐藏空状态提示
        self._detail_empty_label.pack_forget()

        # 清空详情 Treeview
        for item in self._detail_tree.get_children():
            self._detail_tree.delete(item)

        for train in trains:
            seats = train.get("seats", {})
            station_route = f"{train.get('from_station', '')} → {train.get('to_station', '')}"
            time_display = f"{train.get('start_time', '')} → {train.get('arrive_time', '')}"

            values = [
                train.get("train_no", ""),
                train.get("train_type_name", ""),
                station_route,
                time_display,
                train.get("duration_str", train.get("duration", "")),
            ]

            # 计算行标签
            has_plenty = False
            has_limited = False
            has_any = False
            for sk in self.DETAIL_SEAT_COLUMNS:
                seat = seats.get(sk)
                if seat is None:
                    values.append("—")
                elif seat.get("available"):
                    has_any = True
                    count = seat.get("count", "")
                    if count == "有":
                        values.append("有")
                        has_plenty = True
                    elif count.isdigit():
                        num = int(count)
                        values.append(f"{num}张")
                        if num > 10:
                            has_plenty = True
                        else:
                            has_limited = True
                    else:
                        values.append(str(count))
                else:
                    values.append("无")

            if not train.get("can_buy", True):
                tag = ("d_na",)
            elif has_plenty:
                tag = ("d_available",)
            elif has_limited:
                tag = ("d_limited",)
            elif has_any:
                tag = ("d_available",)
            else:
                tag = ("d_soldout",)

            self._detail_tree.insert("", tk.END, values=values, tags=tag)

    def _clear_detail(self, msg: str = "点击上方任务查看该路线的实时余票"):
        """清空详情面板"""
        for item in self._detail_tree.get_children():
            self._detail_tree.delete(item)
        self._detail_empty_label.config(text=msg)
        self._detail_empty_label.pack(fill=tk.X, pady=10)

    def update_trains_data(self, task_id: str, trains: list):
        """
        由外部调用：更新某任务的实时车次数据。
        如果该任务当前在详情面板中展示，则同步刷新。
        """
        self._task_trains[task_id] = trains

        # 如果该任务正在详情面板中展示，刷新显示
        sel = self._task_tree.selection()
        if sel:
            selected_id = self._task_tree.item(sel[0], "values")[0]
            if selected_id == task_id:
                self._show_task_detail(task_id)

    def _show_task_menu(self, event):
        """显示任务右键菜单"""
        item = self._task_tree.identify_row(event.y)
        if item:
            self._task_tree.selection_set(item)
            self._task_menu.post(event.x_root, event.y_root)

    def _refresh_task_list(self):
        """刷新任务列表"""
        for item in self._task_tree.get_children():
            task_id = self._task_tree.item(item, "values")[0]
            task = self._engine.get_task(task_id)
            if task:
                self.update_task(task)

    def _add_log(self, message: str):
        """添加日志"""
        self._log_text.configure(state=tk.NORMAL)
        timestamp = datetime.now().strftime("%H:%M:%S")
        self._log_text.insert(tk.END, f"[{timestamp}] {message}\n")
        self._log_text.see(tk.END)
        self._log_text.configure(state=tk.DISABLED)

    def add_alert_log(self, changes: list[SeatChange]):
        """添加告警日志"""
        for ch in changes:
            icon = {"new": "🆕", "increase": "📈", "decrease": "📉", "gone": "❌"}.get(ch.change_type, "")
            msg = f"[余票变化] {icon} {ch.train_code} {ch.seat_name}: {ch.old_count} → {ch.new_count}"
            self._add_log(msg)


# ============================================================
# 设置面板
# ============================================================

class SettingsPanel(ttk.Frame):
    """设置面板"""

    def __init__(self, parent, config: Config, api: TicketAPI, on_config_change=None, **kwargs):
        super().__init__(parent, **kwargs)
        self._config = config
        self._api = api
        self._on_config_change = on_config_change

        self._create_widgets()
        self._load_config()

    def _create_widgets(self):
        main = ttk.Frame(self)
        main.pack(fill=tk.X, padx=20, pady=20)

        # 浏览器选择
        row1 = ttk.Frame(main)
        row1.pack(fill=tk.X, pady=5)
        ttk.Label(row1, text="浏览器:", font=(FONT_FAMILY, FONT_SIZE), width=12).pack(side=tk.LEFT)
        self._browser_var = tk.StringVar(value="edge")
        browser_combo = ttk.Combobox(
            row1, textvariable=self._browser_var,
            values=["chrome", "edge", "firefox", "opera", "brave"],
            state="readonly", width=15,
        )
        browser_combo.pack(side=tk.LEFT)

        ttk.Button(row1, text="重新加载Cookie", command=self._reload_cookies).pack(side=tk.LEFT, padx=(10, 0))

        # 检查间隔
        row2 = ttk.Frame(main)
        row2.pack(fill=tk.X, pady=5)
        ttk.Label(row2, text="监控间隔:", font=(FONT_FAMILY, FONT_SIZE), width=12).pack(side=tk.LEFT)
        self._interval_var = tk.IntVar(value=30)
        interval_spin = ttk.Spinbox(
            row2, from_=10, to=600, increment=5,
            textvariable=self._interval_var, width=8,
        )
        interval_spin.pack(side=tk.LEFT)
        ttk.Label(row2, text="秒 (10-600)", font=(FONT_FAMILY, FONT_SIZE_SMALL)).pack(side=tk.LEFT, padx=5)

        # 通知开关
        row3 = ttk.Frame(main)
        row3.pack(fill=tk.X, pady=5)
        ttk.Label(row3, text="桌面通知:", font=(FONT_FAMILY, FONT_SIZE), width=12).pack(side=tk.LEFT)
        self._notify_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(row3, variable=self._notify_var, text="启用Windows桌面通知").pack(side=tk.LEFT)

        # 自动启动监控
        row4 = ttk.Frame(main)
        row4.pack(fill=tk.X, pady=5)
        ttk.Label(row4, text="自动监控:", font=(FONT_FAMILY, FONT_SIZE), width=12).pack(side=tk.LEFT)
        self._auto_monitor_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            row4, variable=self._auto_monitor_var,
            text="查询后自动开始监控"
        ).pack(side=tk.LEFT)

        # 最小化浏览器
        row5 = ttk.Frame(main)
        row5.pack(fill=tk.X, pady=5)
        ttk.Label(row5, text="浏览器窗口:", font=(FONT_FAMILY, FONT_SIZE), width=12).pack(side=tk.LEFT)
        self._minimize_browser_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            row5, variable=self._minimize_browser_var,
            text="启动时自动最小化浏览器到任务栏"
        ).pack(side=tk.LEFT)

        # 站点列表刷新
        row6 = ttk.Frame(main)
        row6.pack(fill=tk.X, pady=5)
        ttk.Label(row6, text="站点列表:", font=(FONT_FAMILY, FONT_SIZE), width=12).pack(side=tk.LEFT)
        ttk.Button(row6, text="刷新站点列表", command=self._refresh_stations).pack(side=tk.LEFT)

        # 保存按钮
        row7 = ttk.Frame(main)
        row7.pack(fill=tk.X, pady=(20, 5))
        ttk.Button(row7, text="💾 保存设置", command=self._save_config).pack(side=tk.LEFT)

        # 登录状态
        row8 = ttk.Frame(main)
        row8.pack(fill=tk.X, pady=10)
        self._login_status = ttk.Label(row7, text="登录状态: 检测中...", font=(FONT_FAMILY, FONT_SIZE))
        self._login_status.pack(side=tk.LEFT)

    def _load_config(self):
        """加载配置到UI"""
        self._browser_var.set(self._config.browser)
        self._interval_var.set(self._config.check_interval)
        self._notify_var.set(self._config.notifications_enabled)
        self._auto_monitor_var.set(self._config.auto_start_monitor)
        self._minimize_browser_var.set(self._config.minimize_browser)

    def _save_config(self):
        """保存设置"""
        self._config.browser = self._browser_var.get()
        self._config.check_interval = self._interval_var.get()
        self._config.notifications_enabled = self._notify_var.get()
        self._config.auto_start_monitor = self._auto_monitor_var.get()
        self._config.minimize_browser = self._minimize_browser_var.get()
        self._config.save()

        if self._on_config_change:
            self._on_config_change(self._config)

        messagebox.showinfo("提示", "设置已保存")

    def _reload_cookies(self):
        """重新加载Cookie"""
        try:
            browser = self._browser_var.get()
            self._api.browser = browser
            self._api.load_cookies(minimize=self._config.minimize_browser)
            if self._api.check_login():
                self._login_status.config(text="登录状态: ✅ 已登录", foreground="green")
                messagebox.showinfo("成功", "Cookie加载成功，已登录")
            else:
                self._login_status.config(text="登录状态: ⚠ Cookie已加载但未登录", foreground="orange")
                messagebox.showwarning("警告", "Cookie已加载，但未检测到登录状态，请确保浏览器中已登录12306")
        except Exception as e:
            self._login_status.config(text="登录状态: ❌ 加载失败", foreground="red")
            messagebox.showerror("错误", f"加载Cookie失败:\n{e}")

    def _refresh_stations(self):
        """刷新站点列表"""
        if self._api.refresh_stations():
            messagebox.showinfo("成功", "站点列表已刷新")
        else:
            messagebox.showerror("错误", "站点列表刷新失败")

    def update_login_status(self, logged_in: bool):
        """更新登录状态显示"""
        if logged_in:
            self._login_status.config(text="登录状态: ✅ 已登录", foreground="green")
        else:
            self._login_status.config(text="登录状态: ❌ 未登录", foreground="red")


# ============================================================
# 旅途规划面板
# ============================================================

class JourneyPlannerPanel(ttk.Frame):
    """旅途规划面板 V2 — 交互式时间轴 + 卡片编辑 + 电影/课程搜索 + 完成重排"""

    def __init__(self, parent, config: Config = None, on_switch_to_query=None, **kwargs):
        super().__init__(parent, **kwargs)
        self._config = config
        self._on_switch_to_query = on_switch_to_query
        self._current_plan: Optional[JourneyPlan] = None
        self._profiles = JourneyPlanner.get_profiles()
        self._profile_var = tk.StringVar(value=self._profiles[0].id)
        self._orientation = tk.StringVar(value="vertical")   # vertical / horizontal
        self._selected_activity_index: int = -1               # 当前选中的卡片索引
        self._reminder_shown = False                          # 本次会话提醒是否已弹出

        self._create_widgets()

    # ================================================================
    # 界面构建
    # ================================================================

    def _create_widgets(self):
        # ---- 顶部输入区 ----
        top_frame = ttk.Frame(self)
        top_frame.pack(fill=tk.X, padx=15, pady=(15, 5))

        # 标题行
        title_row = ttk.Frame(top_frame)
        title_row.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(title_row, text="🚄 旅途规划",
                  font=(FONT_FAMILY, FONT_SIZE_TITLE + 2, "bold")).pack(side=tk.LEFT)
        ttk.Label(title_row, text="根据乘车时长和你的身份，生成个性化的旅途时间安排",
                  font=(FONT_FAMILY, FONT_SIZE_SMALL), foreground="gray").pack(
                  side=tk.LEFT, padx=(15, 0))

        # 时长输入行
        duration_row = ttk.Frame(top_frame)
        duration_row.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(duration_row, text="乘车时长:", font=(FONT_FAMILY, FONT_SIZE)).pack(
            side=tk.LEFT, padx=(0, 8))

        self._hours_var = tk.IntVar(value=0)
        self._minutes_var = tk.IntVar(value=0)

        ttk.Spinbox(duration_row, from_=0, to=48, increment=1,
                    textvariable=self._hours_var, width=5,
                    font=(FONT_FAMILY, FONT_SIZE)).pack(side=tk.LEFT)
        ttk.Label(duration_row, text=" 小时  ", font=(FONT_FAMILY, FONT_SIZE)).pack(side=tk.LEFT)

        ttk.Spinbox(duration_row, from_=0, to=59, increment=5,
                    textvariable=self._minutes_var, width=5,
                    font=(FONT_FAMILY, FONT_SIZE)).pack(side=tk.LEFT)
        ttk.Label(duration_row, text=" 分钟", font=(FONT_FAMILY, FONT_SIZE)).pack(side=tk.LEFT)

        ttk.Button(duration_row, text="从查询结果获取",
                   command=self._switch_to_query).pack(side=tk.LEFT, padx=(15, 0))

        # 身份选择行
        identity_row = ttk.Frame(top_frame)
        identity_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(identity_row, text="选择身份:", font=(FONT_FAMILY, FONT_SIZE)).pack(
            side=tk.LEFT, padx=(0, 8))

        self._identity_frame = ttk.Frame(identity_row)
        self._identity_frame.pack(side=tk.LEFT, fill=tk.X, expand=True)
        for profile in self._profiles:
            ttk.Radiobutton(self._identity_frame,
                            text=f"{profile.icon} {profile.name}",
                            variable=self._profile_var,
                            value=profile.id).pack(side=tk.LEFT, padx=(0, 10))

        # 按钮行
        button_row = ttk.Frame(top_frame)
        button_row.pack(fill=tk.X, pady=(0, 3))

        self._generate_btn = ttk.Button(button_row, text="🎯 生成规划",
                                        command=self._generate_plan)
        self._generate_btn.pack(side=tk.LEFT, padx=(0, 6))

        self._copy_btn = ttk.Button(button_row, text="📋 复制文本",
                                    command=self._copy_to_clipboard, state=tk.DISABLED)
        self._copy_btn.pack(side=tk.LEFT, padx=(0, 6))

        self._export_btn = ttk.Button(button_row, text="📦 导出 JSON",
                                      command=self._export_json, state=tk.DISABLED)
        self._export_btn.pack(side=tk.LEFT, padx=(0, 6))

        self._orientation_btn = ttk.Button(button_row, text="📌 横向",
                                           command=self._toggle_orientation,
                                           state=tk.DISABLED)
        self._orientation_btn.pack(side=tk.LEFT, padx=(0, 6))

        self._reminder_btn = ttk.Button(button_row, text="💡 全程提醒",
                                        command=self._show_reminder_dialog,
                                        state=tk.DISABLED)
        self._reminder_btn.pack(side=tk.LEFT)

        # 分隔线
        ttk.Separator(self, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=15, pady=(3, 0))

        # ---- 时间轴 + 编辑面板区域 ----
        main_display = ttk.Frame(self)
        main_display.pack(fill=tk.BOTH, expand=True, padx=15, pady=(5, 0))

        # Canvas 时间轴（全宽）
        self._canvas_frame = ttk.LabelFrame(main_display, text="⏱ 时间轴", padding=3)
        self._canvas_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self._canvas = tk.Canvas(self._canvas_frame, bg="white", highlightthickness=0)
        self._canvas_v_scrollbar = ttk.Scrollbar(self._canvas_frame, orient=tk.VERTICAL,
                                                  command=self._canvas.yview)
        self._canvas_h_scrollbar = ttk.Scrollbar(self._canvas_frame, orient=tk.HORIZONTAL,
                                                  command=self._canvas.xview)
        self._canvas.configure(yscrollcommand=self._canvas_v_scrollbar.set,
                               xscrollcommand=self._canvas_h_scrollbar.set)

        self._canvas.grid(row=0, column=0, sticky="nsew")
        self._canvas_v_scrollbar.grid(row=0, column=1, sticky="ns")
        self._canvas_h_scrollbar.grid(row=1, column=0, sticky="ew")
        self._canvas_frame.rowconfigure(0, weight=1)
        self._canvas_frame.columnconfigure(0, weight=1)

        # 编辑面板（初始隐藏，点击卡片后出现）
        self._edit_panel = ttk.LabelFrame(main_display, text="✏️ 编辑活动", padding=8)
        self._edit_panel_visible = False
        self._build_edit_panel()

        # Canvas 点击事件
        self._canvas.bind("<Button-1>", self._on_canvas_click)
        self._canvas.bind("<MouseWheel>", self._on_canvas_scroll)

        # ---- 底部状态栏 ----
        status_frame = ttk.Frame(self)
        status_frame.pack(fill=tk.X, padx=15, pady=(3, 8))
        self._status_text = ttk.Label(status_frame, text="",
                                       font=(FONT_FAMILY, FONT_SIZE_SMALL),
                                       foreground="#666666")
        self._status_text.pack(side=tk.LEFT)

        # 空状态
        self._show_empty_state()

    def _build_edit_panel(self):
        """构建右侧编辑面板的内容（初始隐藏）"""
        # 面板内部用 scrollable frame 容纳所有控件
        self._edit_inner = ttk.Frame(self._edit_panel)
        self._edit_inner.pack(fill=tk.BOTH, expand=True)

        # 活动标题
        self._edit_title = ttk.Label(self._edit_inner, text="",
                                      font=(FONT_FAMILY, FONT_SIZE, "bold"))
        self._edit_title.pack(anchor=tk.W, pady=(0, 8))

        # ---- 电影搜索区 ----
        self._movie_frame = ttk.Frame(self._edit_inner)
        ttk.Label(self._movie_frame, text="🎬 电影名:",
                  font=(FONT_FAMILY, FONT_SIZE_SMALL)).pack(anchor=tk.W)
        movie_search_row = ttk.Frame(self._movie_frame)
        movie_search_row.pack(fill=tk.X, pady=(2, 0))
        self._movie_search_var = tk.StringVar()
        self._movie_search_entry = ttk.Entry(movie_search_row,
                                              textvariable=self._movie_search_var,
                                              font=(FONT_FAMILY, FONT_SIZE_SMALL))
        self._movie_search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._movie_search_entry.bind("<KeyRelease>", self._on_movie_search_key)
        ttk.Button(movie_search_row, text="搜索", width=5,
                   command=self._search_movie).pack(side=tk.LEFT, padx=(4, 0))

        self._movie_results = tk.Listbox(self._movie_frame, height=5,
                                          font=(FONT_FAMILY, 8),
                                          selectmode=tk.SINGLE, activestyle="none")
        self._movie_results.pack(fill=tk.X, pady=(2, 0))
        self._movie_results.bind("<ButtonRelease-1>", self._on_movie_select)

        # ---- 课程搜索区 ----
        self._course_frame = ttk.Frame(self._edit_inner)
        ttk.Label(self._course_frame, text="📚 搜索课程/学科:",
                  font=(FONT_FAMILY, FONT_SIZE_SMALL)).pack(anchor=tk.W)
        course_search_row = ttk.Frame(self._course_frame)
        course_search_row.pack(fill=tk.X, pady=(2, 0))
        self._course_search_var = tk.StringVar()
        self._course_search_entry = ttk.Entry(course_search_row,
                                               textvariable=self._course_search_var,
                                               font=(FONT_FAMILY, FONT_SIZE_SMALL))
        self._course_search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._course_search_entry.bind("<KeyRelease>", self._on_course_search_key)
        ttk.Button(course_search_row, text="搜索", width=5,
                   command=self._search_course).pack(side=tk.LEFT, padx=(4, 0))

        self._course_results = tk.Listbox(self._course_frame, height=5,
                                           font=(FONT_FAMILY, 8),
                                           selectmode=tk.SINGLE, activestyle="none")
        self._course_results.pack(fill=tk.X, pady=(2, 0))
        self._course_results.bind("<ButtonRelease-1>", self._on_course_select)

        # ---- 时长编辑（通用） ----
        self._duration_frame = ttk.Frame(self._edit_inner)
        ttk.Label(self._duration_frame, text="⏱ 时长 (分钟):",
                  font=(FONT_FAMILY, FONT_SIZE_SMALL)).pack(side=tk.LEFT)
        self._edit_duration_var = tk.IntVar(value=0)
        ttk.Spinbox(self._duration_frame, from_=1, to=600, increment=5,
                    textvariable=self._edit_duration_var, width=6,
                    font=(FONT_FAMILY, FONT_SIZE_SMALL)).pack(side=tk.LEFT, padx=(5, 0))
        ttk.Button(self._duration_frame, text="更新",
                   command=self._update_activity_duration).pack(side=tk.LEFT, padx=(5, 0))

        # ---- 缓冲时间 ----
        self._buffer_frame = ttk.Frame(self._edit_inner)
        self._buffer_label = ttk.Label(self._buffer_frame, text="🕐 缓冲: ±5分钟",
                                        font=(FONT_FAMILY, FONT_SIZE_SMALL),
                                        foreground="#999999")

        # ---- 完成标记 ----
        self._completed_frame = ttk.Frame(self._edit_inner)
        self._completed_var = tk.BooleanVar(value=False)
        self._completed_cb = ttk.Checkbutton(self._completed_frame, text="☑ 已完成",
                                              variable=self._completed_var,
                                              command=self._on_completed_toggle)
        self._completed_cb.pack(anchor=tk.W)

        # 实际用时（勾选完成后显示）
        self._actual_frame = ttk.Frame(self._edit_inner)
        ttk.Label(self._actual_frame, text="实际用时 (分钟):",
                  font=(FONT_FAMILY, FONT_SIZE_SMALL)).pack(side=tk.LEFT)
        self._actual_duration_var = tk.IntVar(value=0)
        ttk.Spinbox(self._actual_frame, from_=1, to=600, increment=5,
                    textvariable=self._actual_duration_var, width=6,
                    font=(FONT_FAMILY, FONT_SIZE_SMALL)).pack(side=tk.LEFT, padx=(5, 0))

        # ---- 重排按钮 ----
        self._reschedule_frame = ttk.Frame(self._edit_inner)
        self._reschedule_btn = ttk.Button(self._reschedule_frame, text="🔄 从当前位置重排后续",
                                           command=self._do_reschedule)
        self._reschedule_btn.pack(fill=tk.X)
        self._reschedule_warning = ttk.Label(self._reschedule_frame, text="",
                                              font=(FONT_FAMILY, FONT_SIZE_SMALL),
                                              foreground="#e65100")

        # ---- 关闭按钮 ----
        self._close_edit_btn = ttk.Button(self._edit_inner, text="✕ 关闭编辑面板",
                                           command=self._hide_edit_panel)
        self._close_edit_btn.pack(pady=(10, 0))

    # ================================================================
    # 编辑面板切换
    # ================================================================

    def _show_empty_state(self):
        """显示空状态提示"""
        self._canvas.delete("all")
        cw = self._canvas.winfo_width() or 600
        ch = self._canvas.winfo_height() or 300
        self._canvas.configure(scrollregion=(0, 0, cw, ch))
        self._canvas.create_text(cw // 2, ch // 2 - 20,
                                 text="👆 输入乘车时长，选择你的身份",
                                 font=(FONT_FAMILY, FONT_SIZE), fill="#999999",
                                 anchor=tk.CENTER, tags=("empty",))
        self._canvas.create_text(cw // 2, ch // 2 + 20,
                                 text="点击「生成规划」查看个性化旅途安排",
                                 font=(FONT_FAMILY, FONT_SIZE_SMALL), fill="#bbbbbb",
                                 anchor=tk.CENTER, tags=("empty",))
        self._status_text.config(text="")

    # ================================================================
    # 生成规划
    # ================================================================

    def _generate_plan(self):
        """生成规划"""
        hours = self._hours_var.get()
        minutes = self._minutes_var.get()
        total = hours * 60 + minutes

        if total <= 0:
            messagebox.showwarning("提示", "请输入乘车时长")
            return
        if total > 2880:
            messagebox.showwarning("提示", "乘车时长不能超过 48 小时")
            return

        profile_id = self._profile_var.get()
        profile = JourneyPlanner.get_profile_by_id(profile_id)
        if profile is None:
            messagebox.showwarning("提示", "请选择身份")
            return

        self._current_plan = JourneyPlanner.generate(total, profile)
        self._selected_activity_index = -1
        self._hide_edit_panel()
        self._draw_timeline()

        # 启用按钮
        self._copy_btn.config(state=tk.NORMAL)
        self._export_btn.config(state=tk.NORMAL)
        self._orientation_btn.config(state=tk.NORMAL)
        self._reminder_btn.config(state=tk.NORMAL)

        # 首次弹出提醒
        self._maybe_show_reminder()

    # ================================================================
    # 提醒弹窗
    # ================================================================

    def _maybe_show_reminder(self):
        """根据配置决定是否自动弹出提醒"""
        if self._config and self._config.journey_reminder_dont_show:
            return
        if self._reminder_shown:
            return
        self._reminder_shown = True
        self._show_reminder_dialog()

    def _show_reminder_dialog(self):
        """弹出全程提醒对话框"""
        plan = self._current_plan
        if plan is None:
            messagebox.showinfo("💡 全程提醒", "请先生成规划")
            return

        dialog = tk.Toplevel(self)
        dialog.title("💡 全程提醒")
        dialog.geometry("520x420")
        dialog.transient(self.winfo_toplevel())
        dialog.resizable(False, False)

        # 标题
        ttk.Label(dialog, text=f"💡 {plan.profile_icon} {plan.profile_name} · 全程提醒",
                  font=(FONT_FAMILY, FONT_SIZE_TITLE, "bold")).pack(pady=(15, 10))

        # 提醒列表
        text_frame = ttk.Frame(dialog)
        text_frame.pack(fill=tk.BOTH, expand=True, padx=20, pady=(0, 10))

        reminder_text = scrolledtext.ScrolledText(text_frame, font=(FONT_FAMILY, FONT_SIZE),
                                                   wrap=tk.WORD, height=10)
        reminder_text.pack(fill=tk.BOTH, expand=True)
        for i, r in enumerate(plan.reminders, 1):
            reminder_text.insert(tk.END, f"{i}. {r}\n")
        reminder_text.configure(state=tk.DISABLED)

        # 不再弹出复选框
        bottom_frame = ttk.Frame(dialog)
        bottom_frame.pack(fill=tk.X, padx=20, pady=(0, 10))

        self._dont_show_var = tk.BooleanVar(
            value=self._config.journey_reminder_dont_show if self._config else False)
        ttk.Checkbutton(bottom_frame, text="不再自动弹出（可随时点击「💡 全程提醒」按钮查看）",
                        variable=self._dont_show_var).pack(side=tk.LEFT)

        ttk.Button(bottom_frame, text="关闭",
                   command=lambda: self._close_reminder_dialog(dialog)).pack(side=tk.RIGHT)

    def _close_reminder_dialog(self, dialog):
        """关闭提醒对话框并保存设置"""
        if self._config and self._dont_show_var.get() != self._config.journey_reminder_dont_show:
            self._config.journey_reminder_dont_show = self._dont_show_var.get()
            self._config.save()
        dialog.destroy()

    # ================================================================
    # 时间轴绘制
    # ================================================================

    def _toggle_orientation(self):
        """切换横/竖向时间轴"""
        if self._orientation.get() == "vertical":
            self._orientation.set("horizontal")
            self._orientation_btn.config(text="📌 竖向")
        else:
            self._orientation.set("vertical")
            self._orientation_btn.config(text="📌 横向")
        self._hide_edit_panel()
        self._draw_timeline()

    def _draw_timeline(self):
        """绘制时间轴（支持竖向和横向甘特图）"""
        plan = self._current_plan
        if plan is None:
            self._show_empty_state()
            return

        self._canvas.delete("all")
        is_horizontal = self._orientation.get() == "horizontal"

        if is_horizontal:
            self._draw_horizontal_timeline(plan)
        else:
            self._draw_vertical_timeline(plan)

        # 更新状态栏
        total = plan.total_duration_minutes
        completed = plan.completed_minutes()
        remaining = total - plan.current_progress_minute()
        self._status_text.config(
            text=f"总时长: {format_minutes(total)}  |  已完成: {format_minutes(completed)}  |  剩余: {format_minutes(max(0, remaining))}"
        )

    def _draw_vertical_timeline(self, plan: JourneyPlan):
        """竖向时间轴：卡片从上到下堆叠"""
        cw = max(self._canvas.winfo_width(), 500)
        left_margin = 60
        card_left = left_margin + 5
        bar_left = left_margin - 3
        card_width = cw - left_margin - 50
        row_height = 52
        row_gap = 3
        y_start = 10
        font_title = (FONT_FAMILY, FONT_SIZE_SMALL, "bold")
        font_time = (FONT_FAMILY, 8)
        font_sub = (FONT_FAMILY, 8)

        current_time = 0
        for i, act in enumerate(plan.activities):
            start_min = current_time
            end_min = current_time + act.duration_minutes
            start_str = f"{start_min // 60:02d}:{start_min % 60:02d}"
            end_str = f"{end_min // 60:02d}:{end_min % 60:02d}"

            y_top = y_start + i * (row_height + row_gap)
            card_height = row_height

            # 已完成：降低透明度（颜色不变，用虚线边框标记）
            outline_color = "#4caf50" if act.completed else "#e0e0e0"
            outline_width = 2 if act.completed else 1

            # 左侧颜色条
            self._canvas.create_rectangle(
                bar_left, y_top + 2, bar_left + 4, y_top + card_height - 2,
                fill=act.color, outline="", tags=(f"card_{i}", "timeline")
            )

            # 卡片背景
            self._canvas.create_rectangle(
                card_left, y_top, card_left + card_width, y_top + card_height,
                fill=act.color, outline=outline_color, width=outline_width,
                tags=(f"card_{i}", "timeline")
            )

            # 时间标签
            self._canvas.create_text(
                left_margin - 8, y_top + card_height // 2,
                text=start_str, font=font_time, fill="#666666",
                anchor=tk.E, tags=(f"card_{i}", "timeline")
            )

            # 活动名称
            title_text = f"{act.icon} {act.name}"
            if len(title_text) > 35:
                title_text = title_text[:33] + "…"
            self._canvas.create_text(
                card_left + 12, y_top + 10,
                text=title_text, font=font_title, fill="#333333",
                anchor=tk.W, tags=(f"card_{i}", "timeline")
            )

            # 时间范围 + 缓冲 + 完成标记
            parts = [f"{start_str} → {end_str}", f"{act.duration_minutes}分钟"]
            if act.buffer_minutes:
                parts.append(f"±{act.buffer_minutes}min")
            status = ""
            if act.completed:
                status = " ✅"
                if act.actual_duration > 0:
                    status += f" (实际{act.actual_duration}分钟)"
            subtitle = "  |  ".join(parts) + status
            self._canvas.create_text(
                card_left + 12, y_top + 28,
                text=subtitle, font=font_sub, fill="#777777",
                anchor=tk.W, tags=(f"card_{i}", "timeline")
            )

            # 描述
            desc = act.description
            if len(desc) > 45:
                desc = desc[:43] + "…"
            self._canvas.create_text(
                card_left + 12, y_top + 42,
                text=desc, font=font_time, fill="#999999",
                anchor=tk.W, tags=(f"card_{i}", "timeline")
            )

            current_time = end_min

        total_height = y_start + len(plan.activities) * (row_height + row_gap) + 20
        self._canvas.configure(scrollregion=(0, 0, cw, total_height))
        self._canvas_v_scrollbar.grid()
        self._canvas_h_scrollbar.grid_remove()

    def _draw_horizontal_timeline(self, plan: JourneyPlan):
        """横向甘特图：时间从左到右流动，卡片宽度按比例缩放"""
        total_dur = plan.total_duration_minutes
        if total_dur <= 0:
            return

        ch = max(self._canvas.winfo_height(), 300)
        top_margin = 20
        bar_top = top_margin
        bar_height = 24
        card_top = bar_top + bar_height + 12
        card_height = 100
        label_height = 20
        right_pad = 40
        min_card_width = 60

        # 可用总宽度
        available_width = max(total_dur * 4, self._canvas.winfo_width() or 800)
        total_w = available_width + 60 + right_pad

        # 时间刻度
        self._canvas.create_rectangle(60, bar_top, 60 + available_width, bar_top + bar_height,
                                       fill="#ECEFF1", outline="#cfd8dc", tags=("timeline",))
        # 每小时刻度线
        for h in range(0, total_dur + 1, 60):
            x = 60 + (h / total_dur) * available_width
            self._canvas.create_line(x, bar_top, x, bar_top + bar_height,
                                     fill="#90a4ae", tags=("timeline",))
            self._canvas.create_text(x, bar_top - 8,
                                     text=f"{h // 60:02d}:{h % 60:02d}",
                                     font=(FONT_FAMILY, 7), fill="#546e7a",
                                     anchor=tk.S, tags=("timeline",))

        current_time = 0
        for i, act in enumerate(plan.activities):
            w = max((act.duration_minutes / total_dur) * available_width, min_card_width)
            x = 60 + (current_time / total_dur) * available_width
            y = card_top

            outline_color = "#4caf50" if act.completed else "#bdbdbd"
            outline_width = 2 if act.completed else 1

            # 卡片
            self._canvas.create_rectangle(
                x, y, x + w, y + card_height,
                fill=act.color, outline=outline_color, width=outline_width,
                tags=(f"card_{i}", "timeline")
            )

            # 活动名
            title = f"{act.icon} {act.name}"
            if len(title) > 20:
                title = title[:18] + "…"
            self._canvas.create_text(
                x + 6, y + 8,
                text=title, font=(FONT_FAMILY, 8, "bold"), fill="#333333",
                anchor=tk.W, tags=(f"card_{i}", "timeline")
            )

            # 时长
            dur_text = f"{act.duration_minutes}分钟"
            if act.buffer_minutes:
                dur_text += f" ±{act.buffer_minutes}"
            if act.completed:
                dur_text += " ✅"
            self._canvas.create_text(
                x + 6, y + 26,
                text=dur_text, font=(FONT_FAMILY, 7), fill="#777777",
                anchor=tk.W, tags=(f"card_{i}", "timeline")
            )

            # 描述截断
            desc = act.description
            if len(desc) > 25:
                desc = desc[:23] + "…"
            self._canvas.create_text(
                x + 6, y + 42,
                text=desc, font=(FONT_FAMILY, 7), fill="#999999",
                anchor=tk.W, tags=(f"card_{i}", "timeline")
            )

            # 开始时间标签
            start_str = f"{current_time // 60:02d}:{current_time % 60:02d}"
            self._canvas.create_text(
                x + w // 2, y + card_height + 10,
                text=start_str, font=(FONT_FAMILY, 7), fill="#888888",
                anchor=tk.N, tags=(f"card_{i}", "timeline")
            )

            current_time += act.duration_minutes

        total_height = card_top + card_height + label_height + 20
        self._canvas.configure(scrollregion=(0, 0, total_w, max(ch, total_height)))
        self._canvas_v_scrollbar.grid_remove()
        self._canvas_h_scrollbar.grid()

    # ================================================================
    # Canvas 交互
    # ================================================================

    def _on_canvas_click(self, event):
        """点击 Canvas 上的卡片"""
        plan = self._current_plan
        if plan is None:
            return

        # 找到被点击的卡片 tag
        cx = self._canvas.canvasx(event.x)
        cy = self._canvas.canvasy(event.y)
        overlapping = self._canvas.find_overlapping(cx - 1, cy - 1, cx + 1, cy + 1)

        for item_id in overlapping:
            tags = self._canvas.gettags(item_id)
            for tag in tags:
                if tag.startswith("card_") and tag != "timeline":
                    idx = int(tag.split("_")[1])
                    self._select_activity(idx)
                    return

    def _select_activity(self, index: int):
        """选中活动卡片，显示编辑面板"""
        plan = self._current_plan
        if plan is None or index < 0 or index >= len(plan.activities):
            return

        self._selected_activity_index = index
        act = plan.activities[index]
        self._populate_edit_panel(act)
        self._show_edit_panel()

    def _on_canvas_scroll(self, event):
        """Canvas 鼠标滚轮"""
        if self._orientation.get() == "horizontal":
            self._canvas.xview_scroll(int(-1 * (event.delta / 120)), "units")
        else:
            self._canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    # ================================================================
    # 编辑面板
    # ================================================================

    def _show_edit_panel(self):
        """显示编辑面板"""
        if not self._edit_panel_visible:
            self._edit_panel.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0), ipadx=5)
            self._edit_panel_visible = True

    def _hide_edit_panel(self):
        """隐藏编辑面板"""
        if self._edit_panel_visible:
            self._edit_panel.pack_forget()
            self._edit_panel_visible = False
        self._selected_activity_index = -1

    def _populate_edit_panel(self, act: Activity):
        """根据活动类型填充编辑面板"""
        self._edit_title.config(text=f"{act.icon} {act.name}")
        self._edit_duration_var.set(act.duration_minutes)
        self._completed_var.set(act.completed)
        self._actual_duration_var.set(act.actual_duration if act.actual_duration > 0 else act.duration_minutes)

        # 缓冲标签
        self._buffer_label.config(text=f"🕐 缓冲: ±{act.buffer_minutes}分钟")
        self._buffer_frame.pack_forget()
        self._buffer_frame.pack(fill=tk.X, pady=(0, 8))

        # 时长编辑（不可编辑的活动隐藏）
        if act.editable:
            self._duration_frame.pack_forget()
            self._duration_frame.pack(fill=tk.X, pady=(0, 8))
        else:
            self._duration_frame.pack_forget()

        # 电影搜索（仅 movie 类型显示）
        if act.activity_type == "movie":
            self._movie_frame.pack_forget()
            self._movie_frame.pack(fill=tk.X, pady=(0, 8))
            if act.movie_name:
                self._movie_search_var.set(act.movie_name)
            else:
                self._movie_search_var.set("")
            self._movie_results.delete(0, tk.END)
        else:
            self._movie_frame.pack_forget()

        # 课程搜索（仅 course 类型显示）
        if act.activity_type == "course":
            self._course_frame.pack_forget()
            self._course_frame.pack(fill=tk.X, pady=(0, 8))
            self._course_search_var.set(act.course_subject or "")
            self._course_results.delete(0, tk.END)
        else:
            self._course_frame.pack_forget()

        # 完成标记
        self._completed_frame.pack_forget()
        self._completed_frame.pack(fill=tk.X, pady=(0, 8))

        # 实际用时（仅完成时显示）
        self._actual_frame.pack_forget()
        if self._completed_var.get():
            self._actual_frame.pack(fill=tk.X, pady=(0, 8))

        # 重排按钮
        self._reschedule_frame.pack_forget()
        self._reschedule_frame.pack(fill=tk.X, pady=(0, 6))
        self._reschedule_warning.config(text="")
        self._update_reschedule_warning()

        # 关闭按钮
        self._close_edit_btn.pack_forget()
        self._close_edit_btn.pack(pady=(6, 0))

    def _on_completed_toggle(self):
        """完成复选框切换"""
        plan = self._current_plan
        idx = self._selected_activity_index
        if plan is None or idx < 0:
            return

        act = plan.activities[idx]
        act.completed = self._completed_var.get()

        # 显示/隐藏实际用时
        if act.completed:
            self._actual_frame.pack(fill=tk.X, pady=(0, 8))
            if act.actual_duration <= 0:
                self._actual_duration_var.set(act.duration_minutes)
        else:
            self._actual_frame.pack_forget()
            act.actual_duration = 0

        # 自动更新 actual_duration
        if act.completed:
            actual = self._actual_duration_var.get()
            act.actual_duration = actual
            self._update_reschedule_warning()

        self._draw_timeline()

    def _update_activity_duration(self):
        """更新活动时长"""
        plan = self._current_plan
        idx = self._selected_activity_index
        if plan is None or idx < 0:
            return

        new_dur = self._edit_duration_var.get()
        if new_dur <= 0:
            return

        act = plan.activities[idx]
        act.duration_minutes = new_dur
        self._buffer_label.config(text=f"🕐 缓冲: ±{act.buffer_minutes}分钟")
        self._draw_timeline()

    def _update_reschedule_warning(self):
        """检查并显示超时警告"""
        plan = self._current_plan
        idx = self._selected_activity_index
        if plan is None or idx < 0:
            return

        act = plan.activities[idx]
        if act.completed and act.actual_duration > 0:
            is_exceeded, diff = JourneyPlanner.check_buffer_exceeded(act)
            if is_exceeded:
                self._reschedule_warning.config(
                    text=f"⚠ 超出缓冲时间 {diff} 分钟，建议重排后续活动"
                )
            else:
                self._reschedule_warning.config(text="")
        else:
            self._reschedule_warning.config(text="")

    # ================================================================
    # 电影搜索
    # ================================================================

    def _on_movie_search_key(self, event):
        """电影搜索框按键（防抖）"""
        self.after(200, self._search_movie)

    def _search_movie(self):
        """搜索电影"""
        keyword = self._movie_search_var.get().strip()
        results = search_movies(keyword, limit=10) if keyword else load_movies_db()[:10]
        self._movie_results.delete(0, tk.END)
        for m in results:
            self._movie_results.insert(tk.END,
                f"{m['name']} ({m.get('year','')}) — {m.get('duration','')}分钟 | {m.get('genre','')}")

    def _on_movie_select(self, event):
        """选择电影"""
        sel = self._movie_results.curselection()
        if not sel:
            return
        text = self._movie_results.get(sel[0])
        # 解析: "电影名 (年份) — 时长分钟 | 类型"
        import re
        match = re.match(r"(.+?)\s*\((\d{4})\)\s*—\s*(\d+)\s*分钟", text)
        if match:
            name = match.group(1).strip()
            duration = int(match.group(3))

            plan = self._current_plan
            idx = self._selected_activity_index
            if plan and idx >= 0:
                act = plan.activities[idx]
                act.movie_name = name
                act.name = f"看《{name}》🎬"
                act.duration_minutes = duration + 5  # 电影时长 + 5分钟准备
                act.description = f"观看{name}，片长约{duration}分钟，建议提前下载"
                self._edit_duration_var.set(act.duration_minutes)
                self._buffer_label.config(text=f"🕐 缓冲: ±{act.buffer_minutes}分钟")
                self._edit_title.config(text=f"{act.icon} {act.name}")
                self._draw_timeline()

    # ================================================================
    # 课程搜索
    # ================================================================

    def _on_course_search_key(self, event):
        """课程搜索框按键（防抖）"""
        self.after(200, self._search_course)

    def _search_course(self):
        """搜索课程"""
        keyword = self._course_search_var.get().strip()
        results = search_courses(keyword, limit=10) if keyword else []
        self._course_results.delete(0, tk.END)
        for c in results:
            self._course_results.insert(tk.END,
                f"[{c.get('platform','')}] {c['name']} — {c['teacher']} ({c.get('duration_per_lesson','')}分钟/节)")

    def _on_course_select(self, event):
        """选择课程"""
        sel = self._course_results.curselection()
        if not sel:
            return
        text = self._course_results.get(sel[0])
        # 解析: "[平台] 课程名 — 老师 (时长分钟/节)"
        import re
        match = re.match(r"\[(.+?)\]\s+(.+?)\s+—\s+(.+?)\s+\((\d+)\s*分钟/节\)", text)
        if match:
            platform = match.group(1).strip()
            name = match.group(2).strip()
            teacher = match.group(3).strip()
            lesson_dur = int(match.group(4))

            plan = self._current_plan
            idx = self._selected_activity_index
            if plan and idx >= 0:
                act = plan.activities[idx]
                act.name = f"看网课：{name}"
                act.course_subject = self._course_search_var.get()
                act.course_platform = platform
                act.course_teacher = teacher
                # 用当前已有的时长，或者单节课时长的2倍
                if act.duration_minutes < lesson_dur:
                    act.duration_minutes = lesson_dur * 2
                act.description = f"[{platform}] {teacher} — {name}，每节约{lesson_dur}分钟"
                self._edit_duration_var.set(act.duration_minutes)
                self._edit_title.config(text=f"{act.icon} {act.name}")
                self._draw_timeline()

    # ================================================================
    # 重排
    # ================================================================

    def _do_reschedule(self):
        """从当前位置重排后续活动"""
        plan = self._current_plan
        idx = self._selected_activity_index
        if plan is None or idx < 0:
            return

        # 保存当前活动的实际用时
        act = plan.activities[idx]
        if act.completed and act.actual_duration <= 0:
            act.actual_duration = self._actual_duration_var.get()

        # 计算已用时间
        elapsed = 0
        for i in range(idx + 1):
            a = plan.activities[i]
            if a.completed:
                elapsed += a.actual_duration if a.actual_duration > 0 else a.duration_minutes
            else:
                elapsed += a.duration_minutes

        new_plan = JourneyPlanner.reschedule_from(plan, idx + 1, elapsed)
        if new_plan:
            self._current_plan = new_plan
            self._selected_activity_index = -1
            self._hide_edit_panel()
            self._draw_timeline()
            messagebox.showinfo("重排完成", "后续活动已根据当前时间重新安排 ✓")
        else:
            messagebox.showinfo("提示", "剩余时间不足以重排，或已是最后一个活动")

    # ================================================================
    # 导出
    # ================================================================

    def _copy_to_clipboard(self):
        """复制规划文本到剪贴板"""
        if self._current_plan is None:
            return
        text = plan_to_text(self._current_plan)
        self.clipboard_clear()
        self.clipboard_append(text)
        messagebox.showinfo("提示", "旅途规划已复制到剪贴板 ✓\n可以粘贴到备忘录或聊天中")

    def _export_json(self):
        """导出规划为 JSON 文件"""
        if self._current_plan is None:
            return
        from tkinter import filedialog
        default_name = f"旅途规划_{format_minutes(self._current_plan.total_duration_minutes)}.json"
        filepath = filedialog.asksaveasfilename(
            defaultextension=".json",
            filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")],
            initialfile=default_name,
            title="导出旅途规划 JSON",
        )
        if not filepath:
            return
        try:
            json_str = plan_to_json(self._current_plan)
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(json_str)
            messagebox.showinfo("成功", f"旅途规划已导出到:\n{filepath}")
        except Exception as e:
            messagebox.showerror("导出失败", f"导出JSON失败:\n{e}")

    # ================================================================
    # 外部接口
    # ================================================================

    def set_duration(self, hours: int, minutes: int):
        """外部调用：设置时长"""
        self._hours_var.set(hours)
        self._minutes_var.set(minutes)

    def get_total_minutes(self) -> int:
        """获取当前输入的时长（分钟）"""
        return self._hours_var.get() * 60 + self._minutes_var.get()

    def _switch_to_query(self):
        """切换到查询页（让用户选车次）"""
        if self._on_switch_to_query:
            self._on_switch_to_query()


# ============================================================
# 主窗口
# ============================================================

class MainWindow:
    """主应用程序窗口"""

    def __init__(self, config: Config, api: TicketAPI, monitor_engine: MonitorEngine,
                 event_queue: queue.Queue):
        self._config = config
        self._api = api
        self._engine = monitor_engine
        self._event_queue = event_queue

        self._root = tk.Tk()
        self._root.title("🚄 12306 火车出行助手")
        self._root.geometry(config.window_geometry)

        # 设置图标（如果有的话）
        try:
            self._root.iconbitmap(default="train.ico")
        except Exception:
            pass

        # 样式
        self._setup_style()

        # 创建界面
        self._create_widgets()

        # 系统托盘图标
        self._tray_icon = None
        self._quitting = False  # 真正退出标志

        # 绑定虚拟事件（线程安全，供 pystray 子线程回调使用）
        self._root.bind("<<ShowWindow>>", lambda e: self._do_show_window())
        self._root.bind("<<DestroyWindow>>", lambda e: self._root.destroy())

        if _TRAY_AVAILABLE:
            self._setup_tray()

        # 启动队列轮询
        self._poll_event_queue()

        # 窗口关闭事件 → 最小化到托盘
        self._root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _setup_style(self):
        """配置ttk样式"""
        style = ttk.Style()
        style.theme_use("clam")

        # 设置全局字体
        style.configure(".", font=(FONT_FAMILY, FONT_SIZE))
        style.configure("TButton", font=(FONT_FAMILY, FONT_SIZE))
        style.configure("TLabel", font=(FONT_FAMILY, FONT_SIZE))
        style.configure("TCheckbutton", font=(FONT_FAMILY, FONT_SIZE))
        style.configure("TNotebook.Tab", font=(FONT_FAMILY, FONT_SIZE))

        # Treeview 样式 — 确保 tag 背景色能正常渲染整行
        style.configure("Treeview",
            background="white",
            fieldbackground="white",
            rowheight=26,
            borderwidth=0,
        )
        # 选中行用标准蓝色，不影响非选中行的 tag 背景色
        style.map("Treeview",
            background=[("selected", "#0078d7")],
            foreground=[("selected", "white")],
        )

    def _create_widgets(self):
        """创建所有界面组件"""
        # 标签页
        self._notebook = ttk.Notebook(self._root)
        self._notebook.pack(fill=tk.BOTH, expand=True)

        # 查询标签页
        self._query_tab = ttk.Frame(self._notebook)
        self._notebook.add(self._query_tab, text="  车票查询  ")

        self._query_panel = QueryPanel(
            self._query_tab,
            api=self._api,
            on_query=self._on_query,
        )
        self._query_panel.pack(fill=tk.X)

        self._result_panel = ResultPanel(
            self._query_tab,
            on_add_monitor=self._on_add_monitor,
            on_plan_journey=self._on_plan_journey_from_result,
        )
        self._result_panel.pack(fill=tk.BOTH, expand=True)

        # 监控标签页
        self._monitor_tab = ttk.Frame(self._notebook)
        self._notebook.add(self._monitor_tab, text="  监控任务  ")

        self._monitor_panel = MonitorPanel(
            self._monitor_tab,
            monitor_engine=self._engine,
            config=self._config,
        )
        self._monitor_panel.pack(fill=tk.BOTH, expand=True)

        # 旅途规划标签页
        self._journey_tab = ttk.Frame(self._notebook)
        self._notebook.add(self._journey_tab, text="  旅途规划  ")

        self._journey_panel = JourneyPlannerPanel(
            self._journey_tab,
            config=self._config,
            on_switch_to_query=lambda: self._notebook.select(self._query_tab),
        )
        self._journey_panel.pack(fill=tk.BOTH, expand=True)

        # 设置标签页
        self._settings_tab = ttk.Frame(self._notebook)
        self._notebook.add(self._settings_tab, text="  设置  ")

        self._settings_panel = SettingsPanel(
            self._settings_tab,
            config=self._config,
            api=self._api,
            on_config_change=self._on_config_change,
        )
        self._settings_panel.pack(fill=tk.BOTH, expand=True)

        # 状态栏
        self._status_bar = ttk.Frame(self._root, relief=tk.SUNKEN)
        self._status_bar.pack(fill=tk.X, side=tk.BOTTOM)

        self._status_label = ttk.Label(
            self._status_bar, text="就绪",
            font=(FONT_FAMILY, FONT_SIZE_SMALL),
            padding=(10, 3),
        )
        self._status_label.pack(side=tk.LEFT)

        self._time_label = ttk.Label(
            self._status_bar, text="",
            font=(FONT_FAMILY, FONT_SIZE_SMALL),
            padding=(0, 3, 10, 3),
        )
        self._time_label.pack(side=tk.RIGHT)

        # 启动状态栏时钟
        self._update_clock()

        # 菜单栏（必须在所有面板创建之后，因为菜单项引用了面板对象）
        self._create_menu()

    def _create_menu(self):
        """创建菜单栏"""
        menubar = tk.Menu(self._root)

        # 文件菜单
        file_menu = tk.Menu(menubar, tearoff=0)
        file_menu.add_command(label="加载Cookie", command=self._reload_cookies)
        file_menu.add_separator()
        file_menu.add_command(label="最小化到托盘", command=self._on_close)
        file_menu.add_command(label="退出程序", command=self._quit_app)
        menubar.add_cascade(label="文件", menu=file_menu)

        # 监控菜单
        monitor_menu = tk.Menu(menubar, tearoff=0)
        monitor_menu.add_command(label="全部暂停", command=self._engine.pause_all)
        monitor_menu.add_command(label="全部恢复", command=self._engine.resume_all)
        monitor_menu.add_separator()
        monitor_menu.add_command(label="清空所有任务", command=self._monitor_panel._remove_all_tasks)
        menubar.add_cascade(label="监控", menu=monitor_menu)

        # 帮助菜单
        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label="使用说明", command=self._show_help)
        help_menu.add_command(label="关于", command=self._show_about)
        menubar.add_cascade(label="帮助", menu=help_menu)

        self._root.config(menu=menubar)

    # ================================================================
    # 事件处理
    # ================================================================

    def _on_query(self, from_code: str, to_code: str, date: str):
        """处理查询请求"""
        self._set_status("查询中...")

        # 在后台线程中执行查询，避免阻塞GUI
        def do_query():
            try:
                result = self._api.query_tickets(date, from_code, to_code)
                self._event_queue.put(("query_result", result))
            except Exception as e:
                self._event_queue.put(("query_error", str(e)))

        threading.Thread(target=do_query, daemon=True).start()

    def _on_add_monitor(self, selected_trains: list):
        """将选中的车次加入监控"""
        from_code, to_code, date, from_name, to_name = self._query_panel.get_query_params()

        if not selected_trains:
            return

        # 创建监控任务
        train_nos = [t["train_no"] for t in selected_trains]
        task = create_monitor_task(
            from_station=from_name,
            to_station=to_name,
            from_code=from_code,
            to_code=to_code,
            train_date=date,
            target_trains=train_nos,
            check_interval=self._config.check_interval,
        )

        # 添加到引擎
        self._engine.add_task(task)

        # 更新监控面板
        self._monitor_panel.add_task(task)
        # 把当前查询结果的车次数据同步到监控面板
        self._monitor_panel.update_trains_data(task.task_id, selected_trains)

        # 如果引擎未启动，启动它
        if not self._engine.is_alive():
            self._engine.start()

        # 切换到监控标签页
        self._notebook.select(self._monitor_tab)

        self._set_status(f"已添加监控: {', '.join(train_nos)}")

    def _on_plan_journey_from_result(self, duration_str: str, train_no: str):
        """
        从查询结果右键菜单触发的旅途规划
        解析 duration_str (如 "8小时30分") 并跳转到旅途规划标签页

        Args:
            duration_str: 历时字符串
            train_no: 车次号
        """
        hours, minutes = self._parse_duration_str(duration_str)
        self._journey_panel.set_duration(hours, minutes)
        self._notebook.select(self._journey_tab)
        self._set_status(f"已从车次 {train_no} 获取时长: {hours}小时{minutes}分钟 → 旅途规划")

    @staticmethod
    def _parse_duration_str(duration_str: str) -> tuple[int, int]:
        """
        解析历时字符串为 (hours, minutes)
        支持格式: "8小时30分", "30分", "1小时", "04:30"

        Args:
            duration_str: 历时字符串

        Returns:
            (hours, minutes): 小时和分钟
        """
        hours = 0
        minutes = 0

        # 尝试 "X小时Y分" 格式
        import re
        hour_match = re.search(r"(\d+)\s*小时", duration_str)
        minute_match = re.search(r"(\d+)\s*分", duration_str)

        if hour_match:
            hours = int(hour_match.group(1))
        if minute_match:
            minutes = int(minute_match.group(1))

        # 如果没有匹配到中文格式，尝试 "HH:MM" 格式
        if hours == 0 and minutes == 0:
            time_match = re.match(r"(\d{1,2}):(\d{2})", duration_str)
            if time_match:
                hours = int(time_match.group(1))
                minutes = int(time_match.group(2))

        return hours, minutes

    def _on_config_change(self, config: Config):
        """配置变更"""
        # 更新所有监控任务的间隔
        for task in self._engine.get_all_tasks():
            task.check_interval = config.check_interval
            self._engine.update_task(task)

    def _poll_event_queue(self):
        """轮询事件队列（在主线程中调用）"""
        try:
            while True:
                msg = self._event_queue.get_nowait()

                if isinstance(msg, tuple):
                    msg_type = msg[0]

                    if msg_type == "query_result":
                        self._handle_query_result(msg[1])
                    elif msg_type == "query_error":
                        self._handle_query_error(msg[1])
                elif isinstance(msg, MonitorEvent):
                    self._handle_monitor_event(msg)

        except queue.Empty:
            pass

        # 重新调度
        self._root.after(500, self._poll_event_queue)

    def _handle_query_result(self, result: dict):
        """处理查询结果"""
        if result["success"]:
            trains = result["trains"]
            self._result_panel.display_results(trains)
            self._set_status(f"查询完成，共 {len(trains)} 趟车次")

            # 自动加入监控
            if self._config.auto_start_monitor and trains:
                # 暂不实现自动所有车次加入监控，太激进
                pass
        else:
            error = result.get("error", "查询失败")
            self._set_status(f"查询失败: {error}")
            messagebox.showerror("查询失败", error)

    def _handle_query_error(self, error: str):
        """处理查询错误"""
        self._set_status(f"查询错误: {error}")
        messagebox.showerror("查询错误", error)

    def _handle_monitor_event(self, event: MonitorEvent):
        """处理监控事件"""
        task = event.task

        # 总是把实时车次数据同步到监控面板的详情视图
        if event.trains:
            self._monitor_panel.update_trains_data(task.task_id, event.trains)

        if event.event_type == MonitorEvent.EVENT_UPDATE:
            self._monitor_panel.update_task(task)

        elif event.event_type == MonitorEvent.EVENT_ALERT:
            self._monitor_panel.update_task(task)
            if event.changes:
                self._monitor_panel.add_alert_log(event.changes)

            # 桌面通知
            if self._config.notifications_enabled and event.changes:
                title, message = Notifier.format_alert(task, event.changes)
                Notifier.show_toast(title, message)

        elif event.event_type == MonitorEvent.EVENT_ERROR:
            self._monitor_panel.update_task(task)
            self._monitor_panel._add_log(f"[错误] {task.from_station}→{task.to_station}: {event.error_msg}")

    # ================================================================
    # 辅助方法
    # ================================================================

    def _reload_cookies(self):
        """重新加载Cookie"""
        try:
            self._api.load_cookies(minimize=self._config.minimize_browser)
            logged_in = self._api.check_login()
            self._settings_panel.update_login_status(logged_in)
            if logged_in:
                self._set_status("Cookie加载成功，已登录")
                messagebox.showinfo("成功", "Cookie加载成功，已登录12306")
            else:
                self._set_status("Cookie已加载但未检测到登录状态")
                messagebox.showwarning("警告", "Cookie已加载，但未检测到登录状态")
        except Exception as e:
            self._set_status(f"Cookie加载失败: {e}")
            messagebox.showerror("错误", f"加载Cookie失败:\n{e}")

    def _set_status(self, text: str):
        """设置状态栏文本"""
        self._status_label.config(text=text)

    def _update_clock(self):
        """更新状态栏时钟"""
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._time_label.config(text=now)
        self._root.after(1000, self._update_clock)

    def _show_help(self):
        """显示使用说明"""
        help_text = """12306 火车票余票监测 — 使用说明

📌 基本流程:
1. 启动本程序，会自动打开一个浏览器窗口(自动最小化)
2. 在浏览器窗口中登录 https://kyfw.12306.cn/
3. 登录后在程序中点击"加载Cookie"（或等待自动加载）
4. 在"车票查询"页面输入出发站和到达站
5. 选择乘车日期，点击"查询车次"
6. 在结果列表中勾选要监控的车次
7. 点击"加入监控"开始监控

🔍 站点搜索:
- 支持中文站名搜索（如 "北京"）
- 支持拼音首字母搜索（如 "bj"）

📊 监控功能:
- 在"监控任务"页面查看所有监控任务
- 点击任务可查看该路线的当前余票详情(实时刷新)
- 绿色=有票充足 黄色=余票紧张 红色=售罄
- 可暂停/恢复/删除单个任务
- 支持设置检查间隔（10-600秒）
- 检测到余票变化时自动弹出桌面通知

🖥️ 系统托盘:
- 关闭窗口 = 最小化到系统托盘，后台持续监控
- 右键托盘图标选择"显示窗口"恢复
- 选择"退出程序"彻底关闭

⚙️ 设置:
- 浏览器: 选择程序打开的浏览器（Edge/Chrome）
- 监控间隔: 设置轮询检查的时间间隔
- 桌面通知: 开关Windows桌面通知

🗺️ 旅途规划 (新功能):
- 在"旅途规划"标签页，输入乘车时长，选择你的身份
- 支持: 🎓学生 💼上班族 ✈️游客 💻自由职业 🌿退休/银发族
- 自动生成个性化时间安排（电影、学习、休息、健康提醒）
- 可在查询结果中右键车次 →"规划此趟旅途"快速跳转
- 支持复制规划文本到剪贴板，或导出为 JSON 文件

💡 关于Cookie:
- 程序通过Playwright控制浏览器，通过CDP协议直接读取Cookie
- 浏览器窗口保持打开，无需关闭，Session不会丢失
- 登录状态持久化保存，重启程序无需重新登录
- 如果提示未登录，请在打开的浏览器窗口中登录12306后重试

⚠️ 注意事项:
- 请勿关闭程序打开的浏览器窗口（可以最小化）
- 请勿设置过短的检查间隔，避免被12306限制
- 12306的API可能随时变更，如遇查询失败请反馈
"""
        dialog = tk.Toplevel(self._root)
        dialog.title("使用说明")
        dialog.geometry("550x500")
        dialog.transient(self._root)

        text = scrolledtext.ScrolledText(dialog, font=(FONT_FAMILY, FONT_SIZE), wrap=tk.WORD)
        text.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        text.insert(tk.END, help_text)
        text.configure(state=tk.DISABLED)

        ttk.Button(dialog, text="关闭", command=dialog.destroy).pack(pady=(0, 10))

    def _show_about(self):
        """显示关于对话框"""
        about_text = (
            "🚄 12306 火车出行助手 v1.2\n\n"
            "基于Python + tkinter + Playwright构建的桌面应用\n"
            "通过CDP协议从浏览器实时提取Cookie，无需关闭浏览器\n\n"
            "功能:\n"
            "• 查询全国火车票\n"
            "• 监控余票变化（实时查看当前余票）\n"
            "• 桌面通知提醒\n"
            "• 关闭窗口最小化到系统托盘，后台持续监控\n"
            "• 自定义检查间隔\n"
            "• 🆕 旅途规划：根据乘车时长和身份生成个性化时间安排\n\n"
            "⚠ 仅供个人使用，请勿用于商业目的"
        )
        messagebox.showinfo("关于", about_text)

    def _setup_tray(self):
        """创建系统托盘图标和菜单"""
        if not _TRAY_AVAILABLE:
            return
        image = _create_tray_icon_image()
        menu = pystray.Menu(
            pystray.MenuItem("显示窗口", self._show_window, default=True),
            pystray.MenuItem("退出程序", self._quit_app),
        )
        self._tray_icon = pystray.Icon(
            "12306_monitor", image, "12306 火车出行助手", menu
        )
        threading.Thread(target=self._tray_icon.run, daemon=True).start()

    def _show_window(self, icon=None, item=None):
        """从托盘恢复显示窗口"""
        # pystray 回调在子线程中，用 event_generate 线程安全地调度到主线程
        self._root.event_generate("<<ShowWindow>>")

    def _do_show_window(self):
        """主线程中执行窗口显示"""
        self._root.deiconify()
        self._root.lift()
        self._root.focus_force()

    def _on_close(self):
        """窗口关闭处理 → 最小化到托盘（而非退出）"""
        # 保存窗口几何信息
        self._config.window_geometry = self._root.geometry()
        self._config.save()

        if _TRAY_AVAILABLE and self._tray_icon and not self._quitting:
            # 最小化到托盘
            self._root.withdraw()
            self._set_status("程序已最小化到系统托盘")
        else:
            # 没有托盘或正在退出，执行完整清理
            self._quit_app()

    def _quit_app(self, icon=None, item=None):
        """真正退出程序"""
        self._quitting = True

        # 停止托盘图标
        if self._tray_icon:
            self._tray_icon.stop()
            self._tray_icon = None

        # 停止监控引擎
        self._engine.stop()
        if self._engine.is_alive():
            self._engine.join(timeout=2.0)

        # 关闭 Playwright 浏览器
        try:
            self._api.close_browser()
        except Exception:
            pass

        # 销毁窗口（event_generate 线程安全）
        self._root.event_generate("<<DestroyWindow>>")

    def run(self):
        """运行主循环"""
        # 尝试加载Cookie
        try:
            self._api.load_cookies(minimize=self._config.minimize_browser)
            logged_in = self._api.check_login()
            self._settings_panel.update_login_status(logged_in)
            if logged_in:
                self._set_status("就绪 - 已登录12306")
            else:
                self._set_status("就绪 - 未检测到登录状态，请在设置中重新加载Cookie")
        except Exception as e:
            self._settings_panel.update_login_status(False)
            self._set_status(f"Cookie加载失败: {e}")
            # 不阻塞启动，用户可以在设置中手动重试
            error_msg = (
                f"无法自动加载12306 Cookie:\n{e}\n\n"
                "请确保:\n"
                "1. 已安装 playwright: pip install playwright && playwright install chromium\n"
                "2. 在弹出的浏览器窗口中登录 12306.cn\n\n"
                "您可以在[设置]页面重新加载Cookie或更换浏览器。"
            )
            self._root.after(500, lambda m=error_msg: messagebox.showwarning(
                "Cookie加载失败", m
            ))

        # 启动主循环
        self._root.mainloop()
