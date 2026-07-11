"""
配置管理模块
负责读写持久化配置（JSON文件）
"""
import json
import os
from dataclasses import dataclass, field
from typing import Optional


CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")

DEFAULT_CONFIG = {
    "browser": "edge",
    "check_interval": 30,
    "notifications_enabled": True,
    "auto_start_monitor": False,
    "minimize_browser": True,
    "favorite_routes": [],
    "window_geometry": "1100x700",
    "theme": "default",
    "journey_reminder_dont_show": False,
}


@dataclass
class Config:
    """应用配置"""
    browser: str = "edge"
    check_interval: int = 30
    notifications_enabled: bool = True
    auto_start_monitor: bool = False
    minimize_browser: bool = True
    favorite_routes: list = field(default_factory=list)
    window_geometry: str = "1100x700"
    theme: str = "default"
    journey_reminder_dont_show: bool = False

    @classmethod
    def load(cls) -> "Config":
        """从文件加载配置，文件不存在则使用默认值"""
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                # 合并默认值，确保所有字段都有值
                merged = {**DEFAULT_CONFIG, **data}
                return cls(**{k: v for k, v in merged.items() if k in cls.__dataclass_fields__})
            except (json.JSONDecodeError, IOError):
                pass
        return cls()

    def save(self):
        """保存配置到文件"""
        data = {
            "browser": self.browser,
            "check_interval": self.check_interval,
            "notifications_enabled": self.notifications_enabled,
            "auto_start_monitor": self.auto_start_monitor,
            "minimize_browser": self.minimize_browser,
            "favorite_routes": self.favorite_routes,
            "window_geometry": self.window_geometry,
            "theme": self.theme,
            "journey_reminder_dont_show": self.journey_reminder_dont_show,
        }
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def add_favorite_route(self, from_name: str, to_name: str, from_code: str, to_code: str):
        """添加常用路线"""
        route = {
            "from": from_name,
            "to": to_name,
            "from_code": from_code,
            "to_code": to_code,
        }
        # 去重
        if route not in self.favorite_routes:
            self.favorite_routes.append(route)
            self.save()

    def remove_favorite_route(self, index: int):
        """移除常用路线"""
        if 0 <= index < len(self.favorite_routes):
            self.favorite_routes.pop(index)
            self.save()
