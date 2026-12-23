import re

from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat


def _fmt(color=None, bold=False, italic=False, bg=None) -> QTextCharFormat:
    f = QTextCharFormat()
    if color:
        f.setForeground(QColor(color))
    if bold:
        f.setFontWeight(QFont.Bold)
    if italic:
        f.setFontItalic(True)
    if bg:
        f.setBackground(QColor(bg))
    return f


CODE_BLOCK = 1

# 亮色 / 暗色两套配色；键与 _build 中的格式一一对应
_LIGHT_COLORS = {
    "heading": "#1a73e8",
    "bold": "#333333",
    "italic": "#666666",
    "strike": "#999999",
    "code": "#d32f2f",
    "code_bg": "#f0f0f0",
    "link": "#1a73e8",
    "image": "#4caf50",
    "quote": "#1a73e8",
    "list": "#1a73e8",
    "hr": "#cccccc",
}

_DARK_COLORS = {
    "heading": "#79c0ff",
    "bold": "#e6edf3",
    "italic": "#c9d1d9",
    "strike": "#8b949e",
    "code": "#ff7b72",
    "code_bg": "#2d333b",
    "link": "#58a6ff",
    "image": "#7ee787",
    "quote": "#79c0ff",
    "list": "#79c0ff",
    "hr": "#484f58",
}


class MarkdownHighlighter(QSyntaxHighlighter):
    def __init__(self, parent, dark: bool = False):
        super().__init__(parent)
        self._dark = bool(dark)
        self._build()

    def set_theme(self, dark: bool):
        dark = bool(dark)
        if dark == self._dark:
            return
        self._dark = dark
        self._build()
        self.rehighlight()

    def _build(self):
        c = _DARK_COLORS if self._dark else _LIGHT_COLORS
        self._hdr_pats = []
        self._hdr_fmts = []
        for i in range(1, 7):
            self._hdr_pats.append(re.compile(r"^" + "#" * i + r"\s+.*", re.MULTILINE))
            self._hdr_fmts.append(_fmt(c["heading"], bold=True))

        self._bold_re = re.compile(r"\*\*(.+?)\*\*")
        self._bold_fmt = _fmt(c["bold"], bold=True)

        self._italic_re = re.compile(r"(?<!\*)\*(?!\*)(.+?)\*(?!\*)")
        self._italic_fmt = _fmt(c["italic"], italic=True)

        self._strike_re = re.compile(r"~~(.+?)~~")
        self._strike_fmt = _fmt(c["strike"], italic=True)

        self._code_re = re.compile(r"`([^`\n]+)`")
        self._code_fmt = _fmt(c["code"], bg=c["code_bg"])

        self._link_re = re.compile(r"\[([^\]]*)\]\(([^)]*)\)")
        self._link_fmt = _fmt(c["link"])

        self._img_re = re.compile(r"!\[([^\]]*)\]\(([^)]*)\)")
        self._img_fmt = _fmt(c["image"])

        self._bq_re = re.compile(r"^>{1,4}\s.*$", re.MULTILINE)
        self._bq_fmt = _fmt(c["quote"])

        self._ul_re = re.compile(r"^\s*[-*+]\s", re.MULTILINE)
        self._ol_re = re.compile(r"^\s*\d+\.\s", re.MULTILINE)
        self._list_fmt = _fmt(c["list"], bold=True)

        self._hr_re = re.compile(r"^[-*_]{3,}\s*$", re.MULTILINE)
        self._hr_fmt = _fmt(c["hr"])

        self._block_fmt = _fmt(c["code"], bg=c["code_bg"])

    def highlightBlock(self, text: str):
        prev = self.previousBlockState()

        if prev == CODE_BLOCK:
            self.setFormat(0, len(text), self._block_fmt)
            self.setCurrentBlockState(0 if text.strip().startswith("```") else CODE_BLOCK)
            return

        stripped = text.strip()
        if stripped.startswith("```"):
            self.setFormat(0, len(text), self._block_fmt)
            self.setCurrentBlockState(CODE_BLOCK if text.count("```") < 2 else 0)
            return

        self.setCurrentBlockState(0)

        for i, pat in enumerate(self._hdr_pats):
            for m in pat.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), self._hdr_fmts[i])

        for m in self._bold_re.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self._bold_fmt)
        for m in self._italic_re.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self._italic_fmt)
        for m in self._strike_re.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self._strike_fmt)
        for m in self._code_re.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self._code_fmt)
        for m in self._img_re.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self._img_fmt)
        for m in self._link_re.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self._link_fmt)
        for m in self._bq_re.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self._bq_fmt)
        for m in self._ul_re.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self._list_fmt)
        for m in self._ol_re.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self._list_fmt)
        for m in self._hr_re.finditer(text):
            self.setFormat(m.start(), m.end() - m.start(), self._hr_fmt)
