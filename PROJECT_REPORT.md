# 12306 火车出行助手 — 项目设计报告

> 版本 2.0　|　2026-07-15

---

## 1. 项目概述

**12306 火车出行助手**是一个 Python 桌面应用，提供火车票查询、余票监控、旅途规划三大功能。通过 Playwright CDP 协议复用浏览器 12306 登录态，GUI 基于 customtkinter 构建，监控引擎在后台线程运行，支持系统托盘最小化。

### 技术栈

| 层次 | 技术 |
|------|------|
| 语言 | Python 3.9+ |
| GUI | customtkinter 6.0 + tkinter Canvas |
| HTTP | requests + urllib3 重试 |
| Cookie 提取 | Playwright CDP 协议（Chromium） |
| 桌面通知 | win10toast |
| 系统托盘 | pystray + Pillow |
| 图片处理 | Pillow（Image/ImageTk） |
| 配置持久化 | JSON 文件 |

### 项目结构

```
12306-火车出行助手/
├── main.py              # 入口 — 依赖检测 + 组装启动
├── config.py            # 配置数据类 + JSON 读写
├── api_12306.py         # 12306 API 客户端（Cookie/站点/车票查询）
├── monitor.py           # 监控引擎（后台线程/差分比较/通知）
├── gui.py               # 图形界面（customtkinter/CtkTabview/Canvas）
├── journey_planner.py   # 旅途规划引擎（活动生成/时间轴/重排）
├── movies_db.json       # 电影数据库（~100 条）
├── courses_db.json      # 课程数据库（~114 条）
├── config.json          # 用户配置（运行时生成）
├── stations_cache.json  # 站点列表缓存
├── setup.bat            # 一键环境安装脚本
├── requirements.txt     # 依赖清单
├── README.md            # 用户文档
├── 用户手册.md          # 新手向使用手册
└── PPT说明文档.md       # 演示文稿素材
```

---

## 2. 模块依赖关系

```
main.py  ── 入口, 组装所有模块 ──┐
                                  ├──> config.py          (Config)
                                  ├──> api_12306.py       (TicketAPI)
                                  ├──> monitor.py         (MonitorEngine)
                                  ├──> journey_planner.py (JourneyPlanner)
                                  └──> gui.py             (MainWindow, 各面板)
                                         │
                    ┌────────────────────┼────────────────────┐
                    ▼                    ▼                    ▼
              config.py           api_12306.py          monitor.py
              (独立模块)           (独立模块)            (独立模块)

journey_planner.py ──uses── gui.py (JourneyPlannerPanel)
```

- `config.py`、`api_12306.py`、`monitor.py`、`journey_planner.py` 互相无依赖
- `gui.py` 是唯一的聚合层，导入所有模块
- `main.py` 负责组装：Config → TicketAPI → MonitorEngine → MainWindow

---

## 3. 核心模块

### 3.1 `config.py` — 配置管理

持久化配置数据类，与 `config.json` 双向同步。

| 字段 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `browser` | `str` | `"edge"` | Cookie 提取浏览器 |
| `check_interval` | `int` | `30` | 监控轮询间隔（秒） |
| `notifications_enabled` | `bool` | `True` | 桌面通知开关 |
| `auto_start_monitor` | `bool` | `False` | 查询后自动监控 |
| `minimize_browser` | `bool` | `True` | 启动时最小化浏览器 |
| `favorite_routes` | `list` | `[]` | 常用线路 |
| `window_geometry` | `str` | `"1400x900+100+80"` | 窗口位置/尺寸 |

### 3.2 `api_12306.py` — 12306 API 客户端

| 方法 | 说明 |
|------|------|
| `load_cookies(minimize)` | Playwright 启动持久化浏览器，提取 Cookie |
| `check_login()` | 调用 12306 用户信息 API 验证登录态 |
| `search_stations(keyword, limit)` | 站点搜索（支持中文和拼音首字母） |
| `query_tickets(from_code, to_code, date, ...)` | 查询指定日期车票 |
| `_find_query_endpoint()` | 自动探测 12306 查询 API 端点字母 |

### 3.3 `monitor.py` — 监控引擎

| 类 | 说明 |
|------|------|
| `MonitorTask` | 监控任务数据类（路线/车次/座位/间隔/状态） |
| `MonitorEngine(Thread)` | 后台线程，定时轮询并差分比较 |
| `SeatChange` | 座位变化记录（车次/座位/旧值/新值） |
| `MonitorEvent` | 监控事件（变化/错误/状态更新） |
| `Notifier` | win10toast 桌面通知封装 |

### 3.4 `journey_planner.py` — 旅途规划引擎

| 类 | 说明 |
|------|------|
| `Activity` | 活动数据类（名称/时长/类别/颜色/描述） |
| `JourneyPlan` | 规划结果（活动列表/提醒/总时长/发到时刻） |
| `JourneyPlanner` | 核心引擎 — 根据时长和身份生成个性化时间表 |

**规划策略**：
- 4h+ 长途：进食 ×2 + 观影 ×2 + 学习 + 休息 + 社交复盘
- 2-4h 中途：进食 ×1 + 观影 ×1 + 学习 + 休息
- <2h 短途：进食 ×1 + 观影 ×1

**辅助功能**：电影/课程搜索、活动排序、已完成标记、缓冲时间

### 3.5 `gui.py` — 图形界面

**主窗口架构**：

```
ctk.CTk (root)
  └── CTkTabview (fg_color="transparent")
       ├── Tab "车票查询" ── QueryPanel + ResultPanel
       ├── Tab "监控任务" ── MonitorPanel
       ├── Tab "旅途规划" ── JourneyPlannerPanel
       └── Tab "设置"     ── SettingsPanel
```

**关键组件**：

| 类 | 基类 | 说明 |
|------|------|------|
| `MainWindow` | — | 主窗口控制器（事件分发/托盘/菜单） |
| `QueryPanel` | CTkFrame | 出发/到达站搜索、日期选择、查询按钮 |
| `ResultPanel` | CTkFrame | Treeview 结果表、右键菜单、全选/监控/规划 |
| `MonitorPanel` | CTkFrame | 任务列表 + 余票详情 + 变化日志 |
| `JourneyPlannerPanel` | CTkFrame | 时长输入、身份选择、Canvas 时间轴、编辑面板 |
| `SettingsPanel` | CTkFrame | 浏览器/间隔/通知/站点选项 |
| `RoundedButton` | tk.Canvas | 自定义圆角按钮（4 种配色/悬停/禁用态） |
| `AutocompleteEntry` | CTkFrame | 带下拉建议的输入框 |

**JourneyPlannerPanel 子组件**：

| 区域 | 说明 |
|------|------|
| 输入区 | 时长 Spinbox、发到站时刻 Entry、身份 Radiobutton、活动偏好 Checkbutton |
| Canvas 时间轴 | 竖向卡片堆叠 / 横向甘特图，卡片可拖动排序 |
| 编辑面板 | 活动详情编辑、电影/课程搜索、时长/缓冲/完成标记 |

---

## 4. 数据流

### 4.1 车票查询

```
用户输入站名 → AutocompleteEntry
  → api_12306.search_stations() [模糊匹配]
  → 用户选择站点
  → api_12306.query_tickets() [Playwright 页面请求]
  → TrainInfo 列表
  → ResultPanel.display_results() [Treeview 渲染]
```

### 4.2 余票监控

```
用户选中车次 → ResultPanel._add_to_monitor()
  → MainWindow._on_add_monitor()
  → MonitorEngine.add_task()
  → [后台线程定时轮询]
  → queue.Queue → GUI _poll_event_queue()
  → MonitorPanel 更新 / Notifier 弹窗
```

### 4.3 旅途规划

```
用户输入时长 + 选择身份
  → JourneyPlanner.generate(duration, identity, excluded_categories)
  → JourneyPlan (sorted activities + reminders)
  → JourneyPlannerPanel._draw_timeline()
  → Canvas 时间轴渲染（卡片/颜色条/时间标签）
```

---

## 5. 关键设计决策

### 5.1 GUI 框架选择 → customtkinter

从 tkinter/ttk 迁移至 customtkinter 6.0，核心收益：
- `CTkTabview` 替代 `ttk.Notebook`，圆角分段按钮
- `CTkFrame(fg_color="transparent")` 实现颜色继承
- `CTkFont` 统一字体管理
- 所有容器支持响应式布局

### 5.2 线程模型

GUI 主线程 + 监控守护线程。`queue.Queue` 通信，`root.after(500ms)` 轮询。无锁设计，GUI 永不阻塞。

### 5.3 Cookie 策略

Playwright `launch_persistent_context` + CDP 协议直接读取浏览器 Cookie。`--headless` 模式下首次可能需要用户交互（浏览器解锁），程序会给出提示。

### 5.4 Pystray 系统托盘

关闭窗口 → 最小化到托盘。托盘菜单支持退出。`pystray` 回调在子线程，通过 `event_generate` 安全调度 GUI 操作。

### 5.5 依赖自动检测

`main.py` 启动时检测 `playwright` 包和 Chromium 浏览器。缺失则弹出对话框询问自动安装（清华源/ npmmirror 镜像）。打包模式下仅检测浏览器，无系统 Python 则给出手动指引。

### 5.6 字体和可访问性

全局字号 18（原 10），CTkTabview 标签 36，Treeview 行高 `FONT_SIZE * 2 + 10`，RoundedButton RADIUS 32。适配高 DPI 和视力辅助需求。

---

## 6. UI 组件规格

| 组件 | 规格 |
|------|------|
| RoundedButton RADIUS / PAD | 32 / 36×14 px |
| Treeview 字体 / 行高 | 18 / 46 px |
| CTkTabview 标签 | 36 bold |
| 全局间距基准 | pady=10（设置）/ 10~128（旅途规划） |

---

## 7. 打包说明

```bash
pyinstaller --onedir --windowed --name "12306火车出行助手" \
  --add-data "CH0230_home_Idle_01_8.647100000000016.png;." \
  --add-data "stations_cache.json;." \
  --hidden-import "pystray" --hidden-import "PIL" \
  --hidden-import "tkinter.font" --hidden-import "customtkinter" \
  --collect-all customtkinter \
  main.py
```

打包后 `_MEIPASS` 路径下包含所有资源文件，程序自动适配。

---

## 8. 类图总览

```
                         ┌────────────┐
                         │  main.py   │
                         └──┬──┬──┬──┘
                            │  │  │
              ┌─────────────┘  │  └─────────────┐
              ▼                ▼                ▼
       ┌──────────┐   ┌──────────────┐   ┌──────────────┐
       │ Config   │   │  TicketAPI   │   │ MonitorEngine│
       │ (datacls)│   │ (Playwright) │   │    (Thread)   │
       └──────────┘   └──────┬───────┘   └──────┬───────┘
            │                │                   │
            ▼                ▼                   ▼
       ┌────────────────────────────────────────────────┐
       │               gui.py  (customtkinter)           │
       │                                                 │
       │  MainWindow ───────────────────────────────┐    │
       │  ├── CTkTabview (4 tabs)                   │    │
       │  │   ├── QueryPanel    ──uses── TicketAPI   │    │
       │  │   ├── ResultPanel   ──uses── TicketAPI   │    │
       │  │   ├── MonitorPanel  ──uses── Engine      │    │
       │  │   ├── JourneyPanel  ──uses── Planner     │    │
       │  │   └── SettingsPanel ──uses── Config,API  │    │
       │  └── SystemTray (pystray)                   │    │
       │                                              │    │
       │  Event: queue.Queue ◄── MonitorEngine        │    │
       │         root.after(500ms) → dispatch         │    │
       └────────────────────────────────────────────────┘

journey_planner.py ──uses── JourneyPlannerPanel (gui.py)

图例:  ──→ 导入/依赖    ◄── 数据流 (Queue)
```
