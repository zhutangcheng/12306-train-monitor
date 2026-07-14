"""
旅途规划模块
根据乘车时长和用户身份，生成个性化的乘车时间安排
包括：活动安排、健康提醒、学习建议等
支持：电影数据库搜索、课程推荐、活动编辑、完成标记、超时重排
"""
import json
import os
from dataclasses import dataclass, field
from typing import Optional


# ============================================================
# 数据文件路径
# ============================================================

_MODULE_DIR = os.path.dirname(os.path.abspath(__file__))
MOVIES_DB_FILE = os.path.join(_MODULE_DIR, "movies_db.json")
COURSES_DB_FILE = os.path.join(_MODULE_DIR, "courses_db.json")


# ============================================================
# 数据模型
# ============================================================

@dataclass
class Activity:
    """单个活动（支持编辑、完成标记、缓冲时间）"""
    name: str                       # 活动名称
    duration_minutes: int           # 建议时长（分钟）
    category: str                   # 类别标识
    icon: str                       # emoji 图标
    description: str                # 详细描述
    color: str                      # 时间轴颜色（hex）
    # ---- V2 新增字段 ----
    buffer_minutes: int = 5         # ±缓冲时间（分钟）
    completed: bool = False         # 是否已完成
    actual_duration: int = 0        # 实际用时（0=未记录，由用户填写）
    editable: bool = True           # 是否允许编辑时长
    activity_type: str = "generic"  # generic / movie / course / stretch / settle / disembark
    movie_name: str = ""            # 电影名（activity_type=movie 时有效）
    course_subject: str = ""        # 课程主题（activity_type=course 时有效）
    course_platform: str = ""       # 课程平台
    course_teacher: str = ""        # 课程老师


@dataclass
class JourneyPlan:
    """完整的旅途规划"""
    total_duration_minutes: int
    activities: list[Activity]
    reminders: list[str]            # 全程提醒事项
    profile_name: str               # 用户身份名称
    profile_icon: str               # 用户身份图标
    # ---- V2 新增 ----
    orientation: str = "vertical"    # vertical / horizontal
    # ---- 列车时刻 ----
    departure_time: str = ""         # 发车时刻 "08:30"，空串=手动输入
    arrival_time: str = ""           # 到站时刻 "17:45"

    def total_planned_minutes(self) -> int:
        """所有活动总时长"""
        return sum(a.duration_minutes for a in self.activities)

    def completed_minutes(self) -> int:
        """已完成活动的总用时（优先实际用时，否则计划时长）"""
        total = 0
        for a in self.activities:
            if a.completed:
                total += a.actual_duration if a.actual_duration > 0 else a.duration_minutes
        return total

    def current_progress_minute(self) -> int:
        """当前进行到的时刻（已完成活动的累计时间）"""
        minute = 0
        for a in self.activities:
            if a.completed:
                minute += a.actual_duration if a.actual_duration > 0 else a.duration_minutes
            else:
                break
        return minute


@dataclass
class IdentityProfile:
    """身份预设"""
    id: str
    name: str
    icon: str
    description: str
    activity_pool: list[Activity]   # 该身份的候选活动池


# ============================================================
# 活动类别颜色映射
# ============================================================

CATEGORY_COLORS = {
    "head_tail":      "#ECEFF1",  # 灰色 - 头尾固定
    "entertainment":  "#E3F2FD",  # 蓝色 - 娱乐
    "learning":       "#E8F5E9",  # 绿色 - 学习
    "health":         "#FFF3E0",  # 橙色 - 健康
    "rest":           "#F3E5F5",  # 紫色 - 休息
    "audio":          "#E0F7FA",  # 青色 - 音频
    "creative":       "#FFF9C4",  # 黄色 - 创意
    "social":         "#FCE4EC",  # 粉色 - 社交
    "food":           "#FFECB3",  # 琥珀 - 饮食
}

CATEGORY_NAMES = {
    "head_tail":      "固定",
    "entertainment":  "娱乐",
    "learning":       "学习",
    "health":         "健康",
    "rest":           "休息",
    "audio":          "音频",
    "creative":       "创意",
    "social":         "社交",
    "food":           "饮食",
}


# ============================================================
# 通用活动（所有身份共享）
# ============================================================

def _make_activity(name, duration, category, icon, description,
                   activity_type="generic", **kwargs):
    """工厂函数：创建 Activity 并自动填充颜色"""
    return Activity(
        name=name,
        duration_minutes=duration,
        category=category,
        icon=icon,
        description=description,
        color=CATEGORY_COLORS.get(category, "#ECEFF1"),
        activity_type=activity_type,
        **kwargs,
    )


COMMON_ACTIVITIES = {
    "settle":    _make_activity("安顿就座，整理行李", 5, "head_tail",
                                "🧳", "找到座位、放好行李、调整座椅、拿出旅途用品",
                                activity_type="settle", editable=False),
    "disembark": _make_activity("下车准备，检查物品", 10, "head_tail",
                                "📋", "提前收拾行李、检查随身物品、确认下车站台信息",
                                activity_type="disembark", editable=False),
    "movie":     _make_activity("看一部电影 🎬", 147, "entertainment",
                                "🎬", "推荐提前在手机/平板下载好影片，带上耳机享受沉浸式观影体验",
                                activity_type="movie", movie_name="肖申克的救赎",
                                buffer_minutes=8),
    "music":     _make_activity("听音乐放松", 30, "audio",
                                "🎧", "戴上耳机，听喜欢的歌单或有声书，放空大脑"),
    "stretch":   _make_activity("起身活动 + 拉伸 + 喝水 💧", 5, "health",
                                "🧘", "站起来走动一下，做颈部/肩部拉伸，喝几口水补充水分",
                                activity_type="stretch", buffer_minutes=3),
    "meal":      _make_activity("用餐 / 吃零食", 20, "food",
                                "🍽️", "享用自带的食物或车上售卖餐食，补充能量",
                                buffer_minutes=8),
    "nap":       _make_activity("闭眼小憩", 25, "rest",
                                "😴", "戴上眼罩闭眼休息，让身体和眼睛得到放松",
                                buffer_minutes=5),
    "scenery":   _make_activity("看看窗外风景", 10, "rest",
                                "🪟", "放下手机，欣赏沿途风景，让思绪自由飘荡",
                                buffer_minutes=3),
    "podcast":   _make_activity("听播客/有声书", 30, "audio",
                                "🎧", "选择感兴趣的播客节目或热门有声书"),
}


# ============================================================
# 身份特定活动池
# ============================================================

STUDENT_ACTIVITIES = [
    _make_activity("背英语单词 📝", 30, "learning", "📝",
                   "利用乘车时间背单词，推荐 Anki/墨墨背单词 App，离线可用",
                   activity_type="course", course_subject="英语"),
    _make_activity("看网课学习", 60, "learning", "💻",
                   "提前下载好课程视频，在车上学习一门新技能",
                   activity_type="course", course_subject=""),
    _make_activity("读专业书/课本", 45, "learning", "📖",
                   "阅读专业相关的书籍或课本，做好笔记"),
    _make_activity("听英语播客", 30, "audio", "🎧",
                   "推荐 BBC 6 Minute English / TED Talks，训练听力"),
    _make_activity("复习笔记/整理错题", 30, "learning", "📒",
                   "翻看之前的学习笔记，整理错题本，温故知新"),
    _make_activity("写学习计划", 20, "creative", "📅",
                   "规划下一阶段的学习目标和时间安排"),
]

OFFICE_WORKER_ACTIVITIES = [
    _make_activity("听行业播客", 30, "audio", "🎧",
                   "收听行业相关的播客节目，了解最新动态和趋势"),
    _make_activity("冥想放松", 20, "rest", "🧘",
                   "戴上耳机做冥想练习，缓解工作压力，推荐潮汐/小睡眠 App"),
    _make_activity("读电子书", 45, "learning", "📖",
                   "阅读一本一直想看但没时间的书，Kindle 或微信读书"),
    _make_activity("处理离线邮件/文档", 30, "creative", "📧",
                   "提前下载好邮件和文档，离线处理积压的工作"),
    _make_activity("职业规划思考", 20, "creative", "💭",
                   "静下心思考职业发展方向，写下未来半年的目标和计划"),
    _make_activity("学习办公技能", 40, "learning", "⌨️",
                   "学习 Excel/PPT/Notion 等效率工具的进阶用法",
                   activity_type="course", course_subject="办公技能"),
]

TOURIST_ACTIVITIES = [
    _make_activity("研究目的地攻略", 30, "learning", "🗺️",
                   "查看目的地的旅游攻略、必玩景点和美食推荐"),
    _make_activity("整理旅行照片", 30, "creative", "📸",
                   "整理之前拍的照片，做好分类和标记，删除废片"),
    _make_activity("写游记/日记", 30, "creative", "✍️",
                   "记录旅途中的见闻和感受，保存美好回忆"),
    _make_activity("了解当地历史文化", 30, "learning", "🏛️",
                   "阅读目的地的历史背景和文化风俗介绍"),
    _make_activity("规划行程细节", 20, "creative", "📋",
                   "细化到达后的交通、住宿、景点路线等细节安排"),
    _make_activity("学习当地方言/常用语", 20, "learning", "🗣️",
                   "学几句当地特色用语，让旅行更有趣",
                   activity_type="course", course_subject="方言"),
]

FREELANCER_ACTIVITIES = [
    _make_activity("创意写作/头脑风暴", 45, "creative", "✍️",
                   "利用旅途的独处时光，自由写作或进行创意头脑风暴"),
    _make_activity("项目规划", 30, "creative", "📐",
                   "梳理项目需求、设计架构、制定排期计划"),
    _make_activity("在线技能学习", 45, "learning", "💻",
                   "在 Udemy/Coursera/B站 学习新的专业技能",
                   activity_type="course", course_subject=""),
    _make_activity("轻度远程办公", 30, "creative", "💼",
                   "处理一些不需要网络的轻量工作任务"),
    _make_activity("灵感记录/素材收集", 20, "creative", "💡",
                   "随手记录灵感、收集创意素材、整理收藏夹"),
    _make_activity("个人品牌维护", 30, "creative", "📱",
                   "撰写社交平台内容、更新作品集、维护个人主页"),
]

SENIOR_ACTIVITIES = [
    _make_activity("听戏曲/评书", 30, "audio", "🎭",
                   "听听喜欢的戏曲或评书，回味经典"),
    _make_activity("养生手指操/按摩穴位", 15, "health", "🤲",
                   "做简单的手指操，按摩合谷穴、太阳穴等保健穴位"),
    _make_activity("看窗外风景发呆", 20, "rest", "🪟",
                   "放空思绪，享受旅途中的宁静时光"),
    _make_activity("与邻座聊天社交", 30, "social", "💬",
                   "和邻座乘客聊聊家常，结交旅途中的新朋友"),
    _make_activity("轻度阅读（大字版）", 30, "learning", "📖",
                   "阅读报纸、杂志或大字版书籍，放松身心"),
    _make_activity("做简单舒展运动", 10, "health", "🧘",
                   "在座位上做脚踝转动、手臂伸展等温和运动"),
]


# ============================================================
# 身份预设定义
# ============================================================

IDENTITY_PROFILES = [
    IdentityProfile(id="student", name="学生", icon="🎓",
                    description="适合在校学生，充分利用旅途时间学习和充电",
                    activity_pool=STUDENT_ACTIVITIES),
    IdentityProfile(id="office_worker", name="上班族", icon="💼",
                    description="适合职场人士，兼顾放松与轻度学习充电",
                    activity_pool=OFFICE_WORKER_ACTIVITIES),
    IdentityProfile(id="tourist", name="游客", icon="✈️",
                    description="适合出行游客，规划攻略、记录旅途美好",
                    activity_pool=TOURIST_ACTIVITIES),
    IdentityProfile(id="freelancer", name="自由职业", icon="💻",
                    description="适合自由职业者和数字游民，创作与工作并存",
                    activity_pool=FREELANCER_ACTIVITIES),
    IdentityProfile(id="senior", name="退休/银发族", icon="🌿",
                    description="适合退休人士，休闲放松、养生保健、轻松社交",
                    activity_pool=SENIOR_ACTIVITIES),
]


# ============================================================
# 电影数据库
# ============================================================

_movies_cache: Optional[list[dict]] = None


def load_movies_db() -> list[dict]:
    """加载电影数据库"""
    global _movies_cache
    if _movies_cache is not None:
        return _movies_cache
    try:
        with open(MOVIES_DB_FILE, "r", encoding="utf-8") as f:
            _movies_cache = json.load(f)
        return _movies_cache
    except (FileNotFoundError, json.JSONDecodeError):
        _movies_cache = []
        return []


def search_movies(keyword: str, limit: int = 15) -> list[dict]:
    """
    搜索电影（支持中文名、英文名模糊匹配）

    Args:
        keyword: 搜索关键词
        limit: 返回数量上限

    Returns:
        list[dict]: 匹配的电影列表
    """
    db = load_movies_db()
    if not keyword or not db:
        return db[:limit]

    kw = keyword.lower()
    results = []
    for movie in db:
        name = movie.get("name", "")
        name_en = movie.get("name_en", "").lower()
        if kw in name or kw in name_en:
            # 计算匹配评分：精确匹配 > 开头匹配 > 包含匹配
            score = 3 if name == keyword else 2 if name.startswith(keyword) else 1
            results.append((score, movie))

    results.sort(key=lambda x: (-x[0], x[1].get("rating", 0) or 0))
    return [m for _, m in results[:limit]]


def get_movie_duration(name: str) -> Optional[int]:
    """
    获取电影时长（分钟）

    Args:
        name: 电影名（精确匹配）

    Returns:
        int or None: 电影时长，未找到返回 None
    """
    db = load_movies_db()
    for movie in db:
        if movie.get("name") == name:
            return movie.get("duration")
    return None


def get_default_movie() -> dict:
    """获取默认电影信息"""
    db = load_movies_db()
    if db:
        return db[0]  # 肖申克的救赎
    return {"name": "肖申克的救赎", "duration": 142, "genre": "剧情", "year": 1994}


# ============================================================
# 课程推荐数据库
# ============================================================

_courses_cache: Optional[list[dict]] = None


def load_courses_db() -> list[dict]:
    """加载课程数据库"""
    global _courses_cache
    if _courses_cache is not None:
        return _courses_cache
    try:
        with open(COURSES_DB_FILE, "r", encoding="utf-8") as f:
            _courses_cache = json.load(f)
        return _courses_cache
    except (FileNotFoundError, json.JSONDecodeError):
        _courses_cache = []
        return []


def search_courses(keyword: str, limit: int = 10) -> list[dict]:
    """
    搜索课程推荐（按学科或关键词匹配）

    Args:
        keyword: 学科名或关键词
        limit: 返回数量上限

    Returns:
        list[dict]: 匹配的课程列表，每个课程带有 subject 信息
    """
    db = load_courses_db()
    if not keyword or not db:
        return []

    kw = keyword.lower()
    results = []
    for subject_group in db:
        subject = subject_group.get("subject", "")
        keywords_list = subject_group.get("keywords", [])
        courses = subject_group.get("courses", [])

        # 匹配学科名或关键词
        kw_in_subject = kw in subject.lower()
        kw_in_keywords = any(kw in k.lower() for k in keywords_list)

        if kw_in_subject or kw_in_keywords:
            for course in courses:
                results.append({
                    **course,
                    "subject": subject,
                })

    # 如果按学科没找到，在所有课程名和老师名中搜索
    if not results:
        for subject_group in db:
            for course in subject_group.get("courses", []):
                name = course.get("name", "")
                teacher = course.get("teacher", "")
                if kw in name.lower() or kw in teacher.lower():
                    results.append({
                        **course,
                        "subject": subject_group.get("subject", ""),
                    })

    return results[:limit]


def get_course_subjects() -> list[str]:
    """获取所有课程学科列表"""
    return [g["subject"] for g in load_courses_db()]


# ============================================================
# 规划引擎
# ============================================================

class JourneyPlanner:
    """旅途规划引擎"""

    HEALTH_BREAK_INTERVAL = 100       # 强制健康活动的间隔（分钟）
    LONG_TRIP_THRESHOLD = 180         # >3h 视为长途
    MEDIUM_TRIP_THRESHOLD = 60        # >1h 视为中短途

    @classmethod
    def get_profiles(cls) -> list[IdentityProfile]:
        return IDENTITY_PROFILES

    @classmethod
    def get_profile_by_id(cls, profile_id: str) -> Optional[IdentityProfile]:
        for p in IDENTITY_PROFILES:
            if p.id == profile_id:
                return p
        return None

    @classmethod
    def generate(cls, total_minutes: int, profile: IdentityProfile,
                 departure_time: str = "", arrival_time: str = "",
                 excluded_categories: set = None) -> JourneyPlan:
        """根据乘车总时长和用户身份生成旅途规划

        Args:
            excluded_categories: 要排除的活动类别集合（如 {"entertainment", "audio"}）
        """
        excluded = excluded_categories or set()
        activities = []

        # 固定头部
        activities.append(cls._clone(COMMON_ACTIVITIES["settle"]))

        # 剩余可用时间
        remaining = (total_minutes
                     - COMMON_ACTIVITIES["settle"].duration_minutes
                     - COMMON_ACTIVITIES["disembark"].duration_minutes)

        # 安排活动（传入排除类别）
        if total_minutes >= cls.LONG_TRIP_THRESHOLD:
            activities.extend(cls._plan_long_trip(remaining, profile, excluded))
        elif total_minutes >= cls.MEDIUM_TRIP_THRESHOLD:
            activities.extend(cls._plan_medium_trip(remaining, profile, excluded))
        else:
            activities.extend(cls._plan_short_trip(remaining, profile, excluded))

        # 固定尾部
        activities.append(cls._clone(COMMON_ACTIVITIES["disembark"]))

        # 全程提醒
        reminders = cls._generate_reminders(total_minutes, profile)

        return JourneyPlan(
            total_duration_minutes=total_minutes,
            activities=activities,
            reminders=reminders,
            profile_name=profile.name,
            profile_icon=profile.icon,
            departure_time=departure_time,
            arrival_time=arrival_time,
        )

    @classmethod
    def reschedule_from(cls, plan: JourneyPlan,
                        start_index: int,
                        elapsed_minutes: int) -> Optional[JourneyPlan]:
        """
        从指定活动索引开始重新规划后续

        Args:
            plan: 原规划
            start_index: 从哪个活动开始重排（0-based）
            elapsed_minutes: 当前已过去的总时间

        Returns:
            新的 JourneyPlan，或 None（如果没必要重排）
        """
        if start_index < 0 or start_index >= len(plan.activities):
            return None

        # 保留 start_index 之前的活动（标记为已完成）
        kept = []
        for i in range(start_index):
            act = cls._clone(plan.activities[i])
            act.completed = True
            kept.append(act)

        # 剩余的可用时间
        remaining = plan.total_duration_minutes - elapsed_minutes
        if remaining <= 0:
            return None

        # 原身份（重新构造 profile）
        profile = cls.get_profile_by_id(
            {"学生": "student", "上班族": "office_worker",
             "游客": "tourist", "自由职业": "freelancer",
             "退休/银发族": "senior"}.get(plan.profile_name, "student")
        )
        if profile is None:
            profile = IDENTITY_PROFILES[0]

        # 重新安排后续
        if plan.total_duration_minutes >= cls.LONG_TRIP_THRESHOLD:
            new_tail = cls._plan_long_trip(remaining, profile)
        elif plan.total_duration_minutes >= cls.MEDIUM_TRIP_THRESHOLD:
            new_tail = cls._plan_medium_trip(remaining, profile)
        else:
            new_tail = cls._plan_short_trip(remaining, profile)

        # 加上下车准备
        if remaining >= COMMON_ACTIVITIES["disembark"].duration_minutes:
            new_tail.append(cls._clone(COMMON_ACTIVITIES["disembark"]))

        new_activities = kept + new_tail

        return JourneyPlan(
            total_duration_minutes=plan.total_duration_minutes,
            activities=new_activities,
            reminders=plan.reminders,
            profile_name=plan.profile_name,
            profile_icon=plan.profile_icon,
            departure_time=plan.departure_time,
            arrival_time=plan.arrival_time,
        )

    # ================================================================
    # 内部调度方法
    # ================================================================

    @classmethod
    def _plan_long_trip(cls, remaining: int, profile: IdentityProfile,
                         excluded: set = None) -> list[Activity]:
        """长途旅行 (>3h)"""
        excluded = excluded or set()
        activities = []
        elapsed = 0
        last_health_break = 0

        # 电影（如果剩余时间足够且未被排除）
        if remaining >= 130 and "entertainment" not in excluded:
            movie = cls._clone(COMMON_ACTIVITIES["movie"])
            activities.append(movie)
            elapsed += movie.duration_minutes
            activities.append(cls._clone(COMMON_ACTIVITIES["stretch"]))
            elapsed += COMMON_ACTIVITIES["stretch"].duration_minutes
            last_health_break = elapsed

        pool = [a for a in profile.activity_pool if a.category not in excluded]
        # 如果所有身份活动都被排除了，至少留一些通用活动
        if not pool:
            pool = [COMMON_ACTIVITIES[k] for k in ["music", "podcast", "scenery", "nap"]
                    if COMMON_ACTIVITIES[k].category not in excluded]
        pool_index = 0

        while elapsed < remaining:
            available = remaining - elapsed
            if available <= 0:
                break

            if elapsed - last_health_break >= cls.HEALTH_BREAK_INTERVAL:
                if available >= COMMON_ACTIVITIES["stretch"].duration_minutes:
                    activities.append(cls._clone(COMMON_ACTIVITIES["stretch"]))
                    elapsed += COMMON_ACTIVITIES["stretch"].duration_minutes
                    last_health_break = elapsed
                    continue

            if available >= 60 and pool:
                act = cls._clone(pool[pool_index % len(pool)])
                if act.duration_minutes > available:
                    act.duration_minutes = available - 5
                if act.duration_minutes <= 0:
                    break
                activities.append(act)
                elapsed += act.duration_minutes
                pool_index += 1
            elif available >= 30 and "audio" not in excluded:
                activities.append(cls._clone(COMMON_ACTIVITIES["music"]))
                elapsed += COMMON_ACTIVITIES["music"].duration_minutes
            elif available >= 25 and "rest" not in excluded:
                activities.append(cls._clone(COMMON_ACTIVITIES["nap"]))
                elapsed += COMMON_ACTIVITIES["nap"].duration_minutes
            elif available >= 15 and "food" not in excluded:
                meal = cls._clone(COMMON_ACTIVITIES["meal"])
                meal.duration_minutes = available
                activities.append(meal)
                elapsed += available
            elif available >= 10 and "rest" not in excluded:
                activities.append(cls._clone(COMMON_ACTIVITIES["scenery"]))
                elapsed += COMMON_ACTIVITIES["scenery"].duration_minutes
            else:
                break

        return activities

    @classmethod
    def _plan_medium_trip(cls, remaining: int, profile: IdentityProfile,
                           excluded: set = None) -> list[Activity]:
        """中短途旅行 (1-3h)"""
        excluded = excluded or set()
        activities = []
        elapsed = 0
        midpoint = remaining // 2
        pool = [a for a in profile.activity_pool if a.category not in excluded]
        if not pool:
            pool = [COMMON_ACTIVITIES[k] for k in ["music", "podcast", "scenery", "nap"]
                    if COMMON_ACTIVITIES[k].category not in excluded]
        pool_index = 0
        has_stretched = False

        while elapsed < remaining:
            available = remaining - elapsed
            if available <= 0:
                break

            if not has_stretched and elapsed >= midpoint - 10:
                stretch = COMMON_ACTIVITIES["stretch"]
                if available >= stretch.duration_minutes:
                    activities.append(cls._clone(stretch))
                    elapsed += stretch.duration_minutes
                    has_stretched = True
                    continue

            if available >= 45 and pool:
                act = cls._clone(pool[pool_index % len(pool)])
                if act.duration_minutes > available:
                    act.duration_minutes = available
                activities.append(act)
                elapsed += act.duration_minutes
                pool_index += 1
            elif available >= 30 and "audio" not in excluded:
                activities.append(cls._clone(COMMON_ACTIVITIES["music"]))
                elapsed += COMMON_ACTIVITIES["music"].duration_minutes
            elif available >= 20 and "rest" not in excluded:
                activities.append(cls._clone(COMMON_ACTIVITIES["nap"]))
                elapsed += COMMON_ACTIVITIES["nap"].duration_minutes
            elif available >= 10 and "rest" not in excluded:
                activities.append(cls._clone(COMMON_ACTIVITIES["scenery"]))
                elapsed += COMMON_ACTIVITIES["scenery"].duration_minutes
            else:
                break

        return activities

    @classmethod
    def _plan_short_trip(cls, remaining: int, profile: IdentityProfile,
                          excluded: set = None) -> list[Activity]:
        """短途旅行 (<1h)"""
        excluded = excluded or set()
        activities = []
        available = remaining

        if available >= 30 and "audio" not in excluded:
            activities.append(cls._clone(COMMON_ACTIVITIES["music"]))
            available -= 30

        if available >= 10 and "rest" not in excluded:
            activities.append(cls._clone(COMMON_ACTIVITIES["scenery"]))
            available -= 10

        if available >= 15:
            for act in profile.activity_pool:
                if act.category not in excluded and act.duration_minutes <= available:
                    cloned = cls._clone(act)
                    cloned.duration_minutes = available
                    activities.append(cloned)
                    break

        return activities

    @classmethod
    def _generate_reminders(cls, total_minutes: int, profile: IdentityProfile) -> list[str]:
        """生成全程提醒列表"""
        reminders = [
            "💧 每隔 1-2 小时起身活动，避免久坐对腰椎和颈椎的伤害",
            "🥤 随身携带水杯，少量多次饮水，保持身体水分",
            "👜 注意保管随身物品，特别是下车前检查手机/钱包/证件",
            "🔋 合理使用电子设备，带好充电宝以防电量不足",
            "🕶️ 长途建议带上眼罩和 U 型枕，提升休息质量",
        ]

        if profile.id == "student":
            reminders.append("📚 提前下载好学习资料（视频/文档），车上网络可能不稳定")
        elif profile.id == "office_worker":
            reminders.append("📧 需要离线处理工作时，提前下载邮件和文档到本地")
        elif profile.id == "tourist":
            reminders.append("📸 确认目的地天气和交通信息，提前截图保存")
        elif profile.id == "freelancer":
            reminders.append("💡 随身带个小笔记本或手机备忘录，灵感来了随时记录")
        elif profile.id == "senior":
            reminders.append("💊 记得按时服药，带上常用药品和保温杯")

        if total_minutes >= 180:
            reminders.append("🍱 长途旅行建议自备一些零食和餐食，车上选择可能有限")
            reminders.append("🧣 车上空调可能较冷，建议带一件薄外套或披肩")

        if total_minutes >= 360:
            reminders.append("🦶 长时间坐着易导致下肢水肿，多活动脚踝和腿部")

        return reminders

    @staticmethod
    def _clone(activity: Activity) -> Activity:
        """深拷贝一个 Activity"""
        return Activity(
            name=activity.name,
            duration_minutes=activity.duration_minutes,
            category=activity.category,
            icon=activity.icon,
            description=activity.description,
            color=activity.color,
            buffer_minutes=activity.buffer_minutes,
            completed=activity.completed,
            actual_duration=activity.actual_duration,
            editable=activity.editable,
            activity_type=activity.activity_type,
            movie_name=activity.movie_name,
            course_subject=activity.course_subject,
            course_platform=activity.course_platform,
            course_teacher=activity.course_teacher,
        )

    @staticmethod
    def check_buffer_exceeded(activity: Activity) -> tuple[bool, int]:
        """
        检查活动是否超出缓冲时间

        Returns:
            (is_exceeded, exceeded_minutes): 是否超时，超时多少分钟
        """
        if not activity.completed or activity.actual_duration <= 0:
            return False, 0
        diff = activity.actual_duration - activity.duration_minutes
        if diff > activity.buffer_minutes:
            return True, diff
        return False, max(0, diff)


# ============================================================
# 导出功能
# ============================================================

def format_minutes(minutes: int) -> str:
    """格式化分钟为可读时间"""
    h = minutes // 60
    m = minutes % 60
    if h > 0 and m > 0:
        return f"{h}小时{m}分钟"
    elif h > 0:
        return f"{h}小时"
    else:
        return f"{m}分钟"


def minutes_to_clock(minutes: int, base_time: str = "") -> str:
    """将相对分钟数转为真实时钟时间字符串

    Args:
        minutes: 从发车起算的相对分钟数（0 = 发车时刻）
        base_time: 发车时刻 "HH:MM"，空串则退化为相对格式 "00:00"

    Returns:
        时钟时间如 "08:35"，或无 base_time 时返回相对格式 "00:35"
    """
    if not base_time:
        return f"{minutes // 60:02d}:{minutes % 60:02d}"
    try:
        parts = base_time.strip().split(":")
        base_h = int(parts[0])
        base_m = int(parts[1])
        total_m = base_h * 60 + base_m + minutes
        clock_h = (total_m // 60) % 24
        clock_m = total_m % 60
        return f"{clock_h:02d}:{clock_m:02d}"
    except (ValueError, IndexError):
        return f"{minutes // 60:02d}:{minutes % 60:02d}"


def plan_to_text(plan: JourneyPlan) -> str:
    """将旅途规划格式化为可读文本（Markdown 风格）"""
    lines = []
    lines.append("=" * 50)
    lines.append(f"🚄 旅途规划 — {plan.profile_icon} {plan.profile_name}")
    lines.append(f"🕐 乘车总时长: {format_minutes(plan.total_duration_minutes)}")
    if plan.departure_time and plan.arrival_time:
        lines.append(f"🚂 列车时间: {plan.departure_time} → {plan.arrival_time}")
    lines.append("=" * 50)
    lines.append("")

    current_time = 0
    for act in plan.activities:
        start = current_time
        end = current_time + act.duration_minutes
        start_str = minutes_to_clock(start, plan.departure_time)
        end_str = minutes_to_clock(end, plan.departure_time)

        status = " ✅" if act.completed else ""
        lines.append(f"│ {start_str} - {end_str} │ {act.icon} {act.name} ({act.duration_minutes}分钟){status}")
        lines.append(f"│ {' ' * 14} │    {act.description}")
        lines.append(f"│ {' ' * 14} │")
        current_time = end

    lines.append("")
    lines.append("-" * 50)
    lines.append("💡 全程提醒:")
    for i, reminder in enumerate(plan.reminders, 1):
        lines.append(f"  {i}. {reminder}")
    lines.append("-" * 50)
    lines.append("")
    lines.append("✨ 祝旅途愉快！一路顺风 ~")

    return "\n".join(lines)


def plan_to_json(plan: JourneyPlan) -> str:
    """将旅途规划导出为 JSON 字符串"""
    current_time = 0
    activities_json = []
    for act in plan.activities:
        start = current_time
        end = current_time + act.duration_minutes
        act_data = {
            "name": act.name,
            "start_minute": start,
            "end_minute": end,
            "start_time": minutes_to_clock(start, plan.departure_time),
            "end_time": minutes_to_clock(end, plan.departure_time),
            "duration_minutes": act.duration_minutes,
            "buffer_minutes": act.buffer_minutes,
            "category": act.category,
            "category_name": CATEGORY_NAMES.get(act.category, act.category),
            "icon": act.icon,
            "description": act.description,
            "completed": act.completed,
            "actual_duration": act.actual_duration,
            "activity_type": act.activity_type,
        }
        if act.movie_name:
            act_data["movie_name"] = act.movie_name
        if act.course_subject:
            act_data["course_subject"] = act.course_subject
        activities_json.append(act_data)
        current_time = end

    data = {
        "title": f"🚄 旅途规划 — {plan.profile_icon} {plan.profile_name}",
        "total_duration_minutes": plan.total_duration_minutes,
        "total_duration_str": format_minutes(plan.total_duration_minutes),
        "profile": {"name": plan.profile_name, "icon": plan.profile_icon},
        "activities": activities_json,
        "reminders": plan.reminders,
        "departure_time": plan.departure_time,
        "arrival_time": plan.arrival_time,
    }

    return json.dumps(data, ensure_ascii=False, indent=2)
