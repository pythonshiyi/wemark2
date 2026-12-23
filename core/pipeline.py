"""统一渲染管线：把 Markdown 渲染收口到 preview / wechat / export 三种目标。

- PREVIEW:     完整预览页面（QtWebEngine，带 KaTeX / Mermaid 脚本与主题页面样式）
- WECHAT:      公众号粘贴兼容片段（全内联样式，纯正文）
- EXPORT_PAGE: WebEngine 导出页面（固定宽度 + 渲染脚本，用于 PDF / 长图 / 复制长图）
- EXPORT_DOC:  纯静态导出文档（无脚本，作为 QTextDocument 降级渲染使用）
"""
from enum import Enum
from typing import Optional

from core import renderer


class RenderTarget(str, Enum):
    PREVIEW = "preview"
    WECHAT = "wechat"
    EXPORT_PAGE = "export_page"
    EXPORT_DOC = "export_doc"


def resolve_template_name(template_name: Optional[str]) -> str:
    """旧配置或拼写错误的模板名统一回退到 default。"""
    names = renderer.get_template_names()
    if template_name and template_name in names:
        return template_name
    return "default" if "default" in names else (names[0] if names else "default")


class RenderPipeline:
    """一次请求对应多个输出目标；各目标共用同一份模板与正文渲染结果。"""

    def __init__(self, markdown: str, template_name: str = "default",
                 base_path: str = None, custom_css: str = None):
        self.markdown = markdown or ""
        self.template_name = resolve_template_name(template_name)
        self.base_path = base_path
        self.custom_css = custom_css

    def preview(self) -> str:
        return renderer.render_full_page(
            self.markdown, self.template_name, self.base_path, self.custom_css)

    def wechat(self) -> str:
        return renderer.build_wechat_html(
            self.markdown, self.template_name,
            custom_css=self.custom_css, base_path=self.base_path)

    def export_page(self, width: int = 650) -> str:
        return renderer.build_export_page(
            self.markdown, self.template_name, width, self.base_path,
            custom_css=self.custom_css)

    def export_document(self, width: int = 650) -> str:
        return renderer.build_export_html(
            self.markdown, self.template_name, width, self.base_path,
            custom_css=self.custom_css, include_scripts=False)

    def render(self, target, width: int = 650) -> str:
        target = RenderTarget(target) if not isinstance(target, RenderTarget) else target
        if target is RenderTarget.PREVIEW:
            return self.preview()
        if target is RenderTarget.WECHAT:
            return self.wechat()
        if target is RenderTarget.EXPORT_PAGE:
            return self.export_page(width)
        if target is RenderTarget.EXPORT_DOC:
            return self.export_document(width)
        raise ValueError(f"Unknown render target: {target!r}")

    @classmethod
    def render_to(cls, target, markdown: str, template_name: str = "default",
                  base_path: str = None, custom_css: str = None, width: int = 650) -> str:
        return cls(markdown, template_name, base_path, custom_css).render(target, width)
