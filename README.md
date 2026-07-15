# 🚄 12306 火车出行助手

> 集车票查询、余票监控、旅途规划于一体的 Windows 桌面应用

## ✨ 功能

| 模块 | 说明 |
|------|------|
| 🔍 **车票查询** | 查询全国任意两站之间指定日期的所有车次，实时展示各座位余票 |
| 👁️ **余票监控** | 后台轮询，发现余票变化即时弹窗通知，支持管理多个监控任务 |
| 🗺️ **旅途规划** | 根据乘车时长智能生成时间轴——电影、课程、餐饮、休息等活动按时间排列 |
| 🔐 **免密登录** | Playwright 自动读取浏览器 12306 Cookie，无需手动输入密码 |
| ⚙️ **灵活配置** | 浏览器选择、监控间隔、桌面通知、常用线路等自由定制 |
| 📋 **右键菜单** | 查询结果直接加入监控或跳转旅途规划 |

## 📦 快速开始

### 1. 环境

- Python 3.9+
- Windows 10/11
- 已用 Chrome/Edge/Firefox 登录 [12306.cn](https://kyfw.12306.cn/)

### 2. 一键安装

```bash
setup.bat
```

或手动：

```bash
pip install -r requirements.txt
playwright install chromium
```

### 3. 启动

```bash
python main.py
```

> 首次运行会自动检测缺失依赖，支持清华源一键安装。

## 🖥️ 界面

程序基于 **customtkinter** 构建，四个标签页：

- **车票查询** — 站点搜索、日期选择、结果表格、批量加入监控
- **监控任务** — 任务列表、余票详情、变化日志
- **旅途规划** — 时长输入、身份选择、交互式时间轴、卡片拖拽排序
- **设置** — 浏览器/间隔/通知/站点管理等

以大字号（1.8~3 倍）、圆角按钮、宽列间距适配高分辨率屏幕。

## ⚙️ 配置

编辑 `config.json` 或在设置页面修改：

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| `browser` | `edge` | chrome / edge / firefox |
| `check_interval` | 30 | 监控轮询间隔（秒） |
| `notifications_enabled` | true | 桌面通知开关 |
| `minimize_browser` | true | 启动时最小化浏览器 |

## 🏗️ 项目结构

```
12306-火车出行助手/
├── main.py              # 入口 — 依赖检测 + 组装启动
├── config.py            # 配置数据类 + JSON 读写
├── api_12306.py         # 12306 API（Cookie/站点/车票查询）
├── monitor.py           # 监控引擎（后台线程/差分比较/通知）
├── gui.py               # 图形界面（customtkinter/CtkTabview/Canvas）
├── journey_planner.py   # 旅途规划引擎（活动生成/时间轴/重排）
├── movies_db.json       # 电影数据库
├── courses_db.json      # 课程数据库
├── config.json          # 用户配置
├── stations_cache.json  # 站点缓存
├── setup.bat            # 一键环境安装脚本
└── requirements.txt     # 依赖清单
```

## 🔧 常见问题

**Q: 提示无法读取浏览器 Cookie？**
A: 关闭浏览器后重试，或在设置中切换浏览器。

**Q: 查询/监控失败？**
A: 检查网络连接；Cookie 过期需重新登录浏览器后加载。

**Q: 桌面通知不显示？**
A: 确保 `win10toast` 已安装，且系统通知未禁用。

## 📄 许可证

仅供个人学习使用。
