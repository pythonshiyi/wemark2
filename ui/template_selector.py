from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import QComboBox


# 15 套全新主题模板：名称 -> 中文显示名（顺序即下拉框展示顺序）
TEMPLATE_LABELS = {
    "default": "清简 · 默认",
    "jade": "青玉 · 公众号绿",
    "paper": "素笺 · 书卷",
    "magazine": "杂志 · 编辑风",
    "news": "时报 · 新闻",
    "tech": "极客 · 技术",
    "academic": "学术 · 论文",
    "minimal": "留白 · 极简",
    "card": "暖卡 · 生活",
    "sunset": "日落 · 旅行",
    "ocean": "海风 · 科普",
    "lavender": "紫雾 · 治愈",
    "ink": "墨韵 · 人文",
    "business": "商务 · 职场",
    "course": "课堂 · 教程",
}

TEMPLATE_DESCRIPTIONS = {
    "default": "通用默认：干净克制的蓝灰排版，适合绝大多数文章",
    "jade": "公众号通用：经典微信绿，适合观点、职场与干货长文",
    "paper": "素笺书卷：暖米色衬线，适合随笔、散文与读书笔记",
    "magazine": "杂志编辑：大标题与红黑撞色，适合深度长文与品牌故事",
    "news": "时报纸媒：黑白衬线配红色强调，适合新闻、时事与快讯",
    "tech": "极客技术：靛蓝紫配色与深色代码块，适合技术博客与教程",
    "academic": "学术论文：藏青与衬线正文，适合论文、研究报告与严肃分析",
    "minimal": "留白极简：黑白灰与细线表格，适合设计、语录与极简表达",
    "card": "暖卡生活：奶油底色与圆角卡片，适合种草、清单与生活方式",
    "sunset": "日落旅行：珊瑚橙渐变标题与暖色引用，适合情感、旅行与摄影",
    "ocean": "海风科普：清爽海蓝与波浪感标题，适合科普、自然与健康",
    "lavender": "紫雾治愈：柔和紫调与圆角卡片，适合心理、成长与美学",
    "ink": "墨韵人文：墨黑朱红与宋体正文，适合历史、人文与国学",
    "business": "商务职场：藏蓝配金色线条，适合商业分析、行业报告与职场",
    "course": "课堂教程：明快蓝橙配色与对勾列表，适合课程、教程与知识分享",
}

TEMPLATE_ORDER = list(TEMPLATE_LABELS.keys())


class TemplateSelector(QComboBox):
    template_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(170)
        self.setMaxVisibleItems(16)
        self._loading = False
        self._refresh()
        self.currentIndexChanged.connect(self._on_changed)

    def _refresh(self):
        self._loading = True
        current = self.currentData()
        self.clear()
        names = list(TEMPLATE_ORDER)
        try:
            from core.renderer import get_template_names
            for extra in get_template_names():
                if extra not in names:
                    names.append(extra)
        except Exception:
            pass
        for name in names:
            label = TEMPLATE_LABELS.get(name, name)
            self.addItem(label, name)
            self.setItemData(self.count() - 1,
                             TEMPLATE_DESCRIPTIONS.get(name, ""), Qt.ToolTipRole)
        if current and current in names:
            self.set_current_template(current)
        self._loading = False

    def current_template(self) -> str:
        return self.currentData()

    def set_current_template(self, name: str):
        for i in range(self.count()):
            if self.itemData(i) == name:
                self.setCurrentIndex(i)
                return

    def _on_changed(self, index: int):
        if not self._loading and index >= 0:
            self.template_changed.emit(self.currentData())

    def refresh(self):
        self._refresh()
