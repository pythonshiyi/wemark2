import json
import re
import threading
import urllib.parse
from functools import lru_cache
from pathlib import Path

from bs4 import BeautifulSoup
from markdown_it import MarkdownIt
from mdit_py_plugins.dollarmath import dollarmath_plugin

_MD_OPTIONS = {"html": True, "linkify": False, "typographer": True, "breaks": True}

_local = threading.local()


def _get_md() -> MarkdownIt:
    md = getattr(_local, "md", None)
    if md is None:
        md = MarkdownIt("default", _MD_OPTIONS)
        md.use(dollarmath_plugin)
        _local.md = md
    return md

# 需要移除的标签：文档元数据 + 活跃内容（脚本/插件/表单/CSS 注入，防 XSS）
REMOVE_TAGS = {
    "meta", "title", "head", "link", "style",
    "script", "iframe", "object", "embed", "base", "form",
}
UNWRAP_TAGS = {"html", "body"}

_EVENT_ATTR_RE = re.compile(r"^on[a-z]+$", re.I)
_UNSAFE_URL_RE = re.compile(r"^\s*(javascript|vbscript|data:text/html)\s*:", re.I)


def _templates_dir() -> Path:
    return Path(__file__).parent.parent / "assets" / "templates"


@lru_cache(maxsize=32)
def _load_template(name: str) -> dict:
    tf = _templates_dir() / f"{name}.json"
    if tf.exists():
        with open(tf, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def _parse_styles(style_str: str) -> dict:
    result = {}
    for prop in style_str.split(";"):
        prop = prop.strip()
        if ":" in prop:
            k, v = prop.split(":", 1)
            result[k.strip()] = v.strip()
    return result


def _style_to_str(props: dict) -> str:
    return "; ".join(f"{k}: {v}" for k, v in props.items()) + ";"


def _is_simple_tag(key: str) -> bool:
    return re.match(r'^[a-zA-Z0-9]+$', key) is not None

def _apply_styles(dom: BeautifulSoup, template: dict) -> BeautifulSoup:
    for key, style_str in template.items():
        if key.startswith("_") or not _is_simple_tag(key):
            continue
        template_props = _parse_styles(style_str)
        for tag in dom.find_all(key):
            existing = tag.get("style", "")
            existing_props = _parse_styles(existing) if existing else {}
            merged = {**existing_props, **template_props}
            tag["style"] = _style_to_str(merged)
    return dom

def _get_extra_css(template: dict) -> str:
    rules = []
    for key, style_str in template.items():
        if key.startswith("_") or _is_simple_tag(key):
            continue
        rules.append(f"{key} {{ {style_str} }}")
    return "\n".join(rules)


def _sanitize(dom: BeautifulSoup) -> BeautifulSoup:
    for tag_name in REMOVE_TAGS:
        for tag in dom.find_all(tag_name):
            tag.decompose()
    for tag_name in UNWRAP_TAGS:
        for tag in dom.find_all(tag_name):
            tag.unwrap()
    # 移除事件属性（onclick / onerror / onload 等），防事件型 XSS
    for tag in dom.find_all(True):
        for attr in list(tag.attrs):
            if _EVENT_ATTR_RE.match(attr):
                del tag.attrs[attr]
    # 拦截 javascript: / vbscript: / data:text/html 危险 URL（href / src / xlink:href）
    for tag in dom.find_all(True):
        for attr in ("href", "src", "xlink:href"):
            val = tag.attrs.get(attr)
            if isinstance(val, str) and _UNSAFE_URL_RE.match(val):
                del tag.attrs[attr]
    return dom


def _convert_mermaid_blocks(dom: BeautifulSoup) -> BeautifulSoup:
    for pre in dom.find_all("pre"):
        code = pre.find("code")
        if code and code.get("class") and "language-mermaid" in code.get("class"):
            mermaid_text = code.get_text()
            div = dom.new_tag("div", **{"class": "mermaid"})
            div.string = mermaid_text
            pre.replace_with(div)
    return dom


def _cleanup_list_paragraphs(dom: BeautifulSoup) -> BeautifulSoup:
    for li in dom.find_all("li"):
        ps = li.find_all("p", recursive=False)
        if len(ps) == 1 and not li.find(["ul", "ol"], recursive=False):
            p = ps[0]
            p.unwrap()
    return dom


def _has_mermaid(content: str) -> bool:
    return '<div class="mermaid">' in content


def _has_math(content: str) -> bool:
    return 'class="math inline"' in content or 'class="math block"' in content


KATEX_CDN = "https://cdn.jsdelivr.net/npm/katex@0.16/dist"
MERMAID_CDN = "https://cdn.jsdelivr.net/npm/mermaid@11/dist"

KATEX_CSS = (
    f'<link rel="stylesheet" href="{KATEX_CDN}/katex.min.css">'
)
# dollarmath 插件把公式转成 .math.inline / .math.block 元素（不含 $ 定界符），
# 因此不能靠 auto-render 扫描文本，而是逐个元素调用 katex.render。
KATEX_SCRIPT = (
    '<script>window.__wemarkMathDone=false;</script>'
    f'<script defer src="{KATEX_CDN}/katex.min.js"'
    ' onerror="window.__wemarkMathDone=true;"'
    ' onload="(function(){try{'
    "var els=document.querySelectorAll('.math.inline,.math.block');"
    'for(var i=0;i<els.length;i++){var el=els[i];'
    "var tex=(el.textContent||'').trim();"
    "var display=el.classList.contains('block')||el.tagName==='DIV';"
    'katex.render(tex,el,{displayMode:display,throwOnError:false});}'
    '}catch(e){}window.__wemarkMathDone=true;})();"></script>'
)

MERMAID_CSS = (
    "<style>"
    ".mermaid{background:#fafafa;border-radius:6px;padding:12px;margin:8px 0;overflow-x:auto;text-align:center;}"
    ".mermaid svg{max-width:100%;height:auto;}"
    "</style>"
)

# 脚本在 head 中执行时 body 尚未解析，必须在 DOM 就绪后再 mermaid.run，
# 否则 querySelector('.mermaid') 匹配不到任何节点而静默跳过渲染。
MERMAID_SCRIPT = (
    '<script>window.__wemarkMermaidDone=false;</script>'
    f'<script defer src="{MERMAID_CDN}/mermaid.min.js"'
    ' onerror="window.__wemarkMermaidDone=true;"'
    ' onload="(function(){function _run(){try{'
    "mermaid.initialize({startOnLoad:false,theme:'default',securityLevel:'strict'});"
    "Promise.resolve(mermaid.run({querySelector:'.mermaid'})).then(function(){window.__wemarkMermaidDone=true;})"
    '.catch(function(){window.__wemarkMermaidDone=true;});}'
    'catch(e){window.__wemarkMermaidDone=true;}}'
    "if(document.readyState==='loading'){document.addEventListener('DOMContentLoaded',_run);}else{_run();}})();\"></script>"
)

_VENDOR_DIR = Path(__file__).parent.parent / "assets" / "vendor"


def _asset_url(relative: str, cdn_url: str) -> str:
    """优先使用随程序分发的离线资源，缺失时回退 CDN。"""
    path = _VENDOR_DIR / relative
    try:
        if path.exists():
            return path.resolve().as_uri()
    except OSError:
        pass
    return cdn_url


def strip_max_width(css_text: str) -> str:
    return re.sub(r'max-width\s*:\s*\d+px\s*;?\s*', '', css_text)


def _fix_local_image_paths(html: str, base_path: str = None) -> str:
    """把本地图片的 src 转为 file:// URI：绝对路径直接转，相对路径基于 base_path 解析。"""
    def _fix(m):
        src = m.group(1)
        if not src or src.startswith(("http://", "https://", "data:", "file://", "blob:", "about:")):
            return m.group(0)
        decoded = urllib.parse.unquote(src)
        p = Path(decoded)
        if not p.is_absolute() and base_path:
            p = Path(base_path) / p
        if p.is_absolute() and p.exists():
            return m.group(0).replace(f'src="{src}"', f'src="{p.as_uri()}"', 1)
        return m.group(0)
    return re.sub(r'src="([^"]*)"', _fix, html)


def _make_anchor(title: str) -> str:
    return re.sub(r'[^\w\u4e00-\u9fff-]', '', title.lower().replace(" ", "-"))


def _expand_toc(markdown_text: str) -> str:
    if "[TOC]" not in markdown_text:
        return markdown_text
    headings = []
    seen_anchors = {}
    in_fence = False
    for line in markdown_text.split("\n"):
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r'^(#{1,6})\s+(.+?)(?:\s+#+)?$', line)
        if m:
            level = len(m.group(1))
            title = m.group(2).strip()
            anchor = _make_anchor(title)
            if anchor in seen_anchors:
                seen_anchors[anchor] += 1
                anchor = f"{anchor}-{seen_anchors[anchor]}"
            else:
                seen_anchors[anchor] = 0
            indent = "  " * (level - 1)
            headings.append((level, title, anchor, indent))
    if not headings:
        return markdown_text
    toc_lines = ['<div class="toc">']
    for level, title, anchor, indent in headings:
        toc_lines.append(
            f'{indent}<a href="#{anchor}" '
            f'style="text-decoration:none;color:#1a73e8;display:block;'
            f'padding:2px 0;font-size:{max(12, 16 - level)}px;">'
            f'{"&nbsp;" * (level - 1)}{title}</a>'
        )
    toc_lines.append('</div>')
    toc_html = "\n".join(toc_lines)
    return markdown_text.replace("[TOC]", toc_html, 1)


def _add_heading_ids(dom: BeautifulSoup) -> BeautifulSoup:
    seen_anchors = {}
    for tag in dom.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
        title = tag.get_text().strip()
        anchor = _make_anchor(title)
        if anchor in seen_anchors:
            seen_anchors[anchor] += 1
            anchor = f"{anchor}-{seen_anchors[anchor]}"
        else:
            seen_anchors[anchor] = 0
        tag["id"] = anchor
    return dom


def render_html(markdown_text: str, template_name: str = "default", base_path: str = None) -> str:
    markdown_text = _expand_toc(markdown_text)
    html = _get_md().render(markdown_text)
    dom = BeautifulSoup(html, "html.parser")
    dom = _sanitize(dom)
    dom = _add_heading_ids(dom)
    dom = _convert_mermaid_blocks(dom)
    dom = _cleanup_list_paragraphs(dom)
    template = _load_template(template_name)
    if template:
        dom = _apply_styles(dom, template)

    body = dom.body if dom.body else dom
    content = "".join(
        str(c)
        for c in body.children
        if c.name or (hasattr(c, "strip") and c.strip())
    )
    content = _preserve_spaces(content)
    content = _fix_local_image_paths(content, base_path)
    return content


def _preserve_spaces(html: str) -> str:
    def _replace(m):
        return "\u00a0" * len(m.group(0))
    skip_re = re.compile(
        r'(<pre[^>]*>.*?</pre>|<code[^>]*>.*?</code>|'
        r'<span[^>]*class="math[^"]*"[^>]*>.*?</span>|<div[^>]*class="math[^"]*"[^>]*>.*?</div>)',
        re.I | re.S
    )
    parts = []
    last = 0
    for m in skip_re.finditer(html):
        parts.append(re.sub(r'  +', _replace, html[last:m.start()]))
        parts.append(m.group())
        last = m.end()
    parts.append(re.sub(r'  +', _replace, html[last:]))
    return "".join(parts)


def _custom_css() -> str:
    try:
        from core.config import config_manager
        return config_manager.get("template.custom_css", "")
    except Exception:
        return ""


def _render_extra_head(content: str) -> str:
    """按正文内容注入公式 / 图表脚本（优先本地离线资源）。"""
    extra_head = ""
    if _has_mermaid(content):
        script = MERMAID_SCRIPT.replace(
            f"{MERMAID_CDN}/mermaid.min.js",
            _asset_url("mermaid/mermaid.min.js", f"{MERMAID_CDN}/mermaid.min.js"))
        extra_head += MERMAID_CSS + script
    if _has_math(content):
        css = KATEX_CSS.replace(
            f"{KATEX_CDN}/katex.min.css",
            _asset_url("katex/katex.min.css", f"{KATEX_CDN}/katex.min.css"))
        script = KATEX_SCRIPT.replace(
            f"{KATEX_CDN}/katex.min.js",
            _asset_url("katex/katex.min.js", f"{KATEX_CDN}/katex.min.js"))
        extra_head += css + script
    return extra_head


def render_full_page(markdown_text: str, template_name: str = "default",
                     base_path: str = None, custom_css: str = None) -> str:
    content = render_html(markdown_text, template_name, base_path)
    template = _load_template(template_name)
    base_style = template.get("_page_style", "")
    extra_css = _get_extra_css(template) if template else ""
    extra_head = _render_extra_head(content)
    custom = _custom_css() if custom_css is None else custom_css
    base_css = (
        "html{color-scheme:only light;}html,body{margin:0;padding:0;}"
        "img{display:block;margin-left:auto;margin-right:auto;}"
    )
    all_styles = base_css + base_style
    if extra_css:
        all_styles += "\n" + extra_css
    return (
        f"<!DOCTYPE html><html><head>"
        f'<meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width, initial-scale=1.0">'
        f"<style>{all_styles}</style>"
        f"{'<style>'+custom+'</style>' if custom else ''}"
        f"{extra_head}"
        f"</head><body>{content}</body></html>"
    )


def _split_page_style(page_style: str) -> tuple:
    """从模板 _page_style 中提取 html / body 的声明体（供固定宽度导出重构样式）。"""
    page_style = page_style or ""
    html_decl = ""
    body_decl = ""
    m = re.search(r"html\s*\{([^}]*)\}", page_style)
    if m:
        html_decl = m.group(1).strip()
    m = re.search(r"body\s*\{([^}]*)\}", page_style)
    if m:
        body_decl = m.group(1).strip()
    return html_decl, body_decl


def _drop_decls(decl: str, props=()) -> str:
    parsed = _parse_styles(decl)
    for prop in props:
        parsed.pop(prop, None)
    return _style_to_str(parsed) if parsed else ""


def build_export_html(markdown_text: str, template_name: str = "default",
                      width: int = 650, base_path: str = None,
                      custom_css: str = None, include_scripts: bool = False) -> str:
    """生成固定宽度的完整导出页（PDF / 长图 / 复制长图共用）。

    修正了旧实现把整段 `_page_style` 嵌套进 `body{}` 的无效 CSS 问题；
    `include_scripts=True` 时注入 KaTeX / Mermaid 脚本，供 WebEngine 导出保真使用。
    """
    content = render_html(markdown_text, template_name, base_path)
    template = _load_template(template_name) or {}
    html_decl, body_decl = _split_page_style(template.get("_page_style", ""))
    html_decl = _drop_decls(html_decl, ("margin", "padding"))
    body_decl = _drop_decls(body_decl, ("max-width", "width", "margin", "box-sizing"))
    extra_css = _get_extra_css(template) if template else ""
    custom = _custom_css() if custom_css is None else custom_css
    styles = (
        f"html{{margin:0;padding:0;{html_decl}}}"
        "html,body{margin:0;padding:0;}"
        f"body{{width:{width}px;max-width:{width}px;box-sizing:border-box;{body_decl}}}"
        "img{display:block;margin-left:auto;margin-right:auto;max-width:100%;}"
        "*{-webkit-print-color-adjust:exact !important;print-color-adjust:exact !important;}"
    )
    if extra_css:
        styles += "\n" + extra_css
    if custom:
        styles += "\n" + custom
    extra_head = _render_extra_head(content) if include_scripts else ""
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\">"
        f"<style>{styles}</style>{extra_head}</head><body>{content}</body></html>"
    )


def build_export_page(markdown_text: str, template_name: str = "default",
                      width: int = 650, base_path: str = None,
                      custom_css: str = None) -> str:
    """WebEngine 导出用完整页面（含公式 / Mermaid 渲染脚本）。"""
    return build_export_html(markdown_text, template_name, width, base_path,
                             custom_css=custom_css, include_scripts=True)


def get_template_names() -> list:
    return sorted(
        [tf.stem for tf in _templates_dir().glob("*.json") if not tf.stem.startswith("_")]
    )


# ---------------------------------------------------------------------------
# 微信公众号粘贴兼容管线
# ---------------------------------------------------------------------------
# 为什么必须有这条管线?预览页(render_full_page)由 QtWebEngine 渲染,浏览器会完整执行
# <style> 与 class/伪元素;但粘贴到公众号编辑器时,内容要过微信的 HTML 清洗器,它:
#   1. 丢弃 <style>/<link>/<script>,只认标签上的内联 style —— body{} 里的字体栈、行高、
#      颜色若不下沉到每个块级,正文会全线回落公众号默认,看起来"排版全丢";
#   2. 清掉 class / id / data-* 等属性 —— language-xxx、锚点 id、toc/math/mermaid 标记全失效;
#   3. 不执行伪元素 —— 主题用 "ul li::before" 画的列表符号会消失;
#   4. 不跑任何脚本 —— KaTeX / mermaid / 页内锚点跳转在公众号内无意义。
# 因此"复制到公众号"必须走这里:全量内联 + 符号文本化 + 脚本占位退化为可读文本。

_WECHAT_BLOCK_TAGS = [
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote",
    "td", "th", "pre", "div", "figcaption", "caption", "section",
]
# 可从 body{} 这类容器样式中下发的可继承属性(排除 margin/padding/max-width 等盒子属性)
_WECHAT_INHERIT_PROPS = (
    "font-family", "line-height", "color", "font-size",
    "letter-spacing", "text-align",
)
# 公众号粘贴时大概率保留的属性白名单,其余(class/id/data-*/事件/样式无关)一律剔除
_WECHAT_ATTR_ALLOW = {
    "style", "href", "src", "alt", "title",
    "width", "height", "align", "valign", "bgcolor",
    "border", "cellpadding", "cellspacing", "colspan", "rowspan",
}
_BULLET_BY_LIST_STYLE = {"disc": "•", "circle": "○", "square": "▪"}


def _parse_css_rules(css_text: str) -> list:
    """把任意 '选择器 { 声明 }' 文本拆成 [(selector, props)] 列表(按出现顺序)。"""
    css_text = re.sub(r"/\*.*?\*/", "", css_text or "", flags=re.S)
    rules = []
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css_text):
        props = _parse_styles(m.group(2))
        if not props:
            continue
        for sel in m.group(1).split(","):
            sel = sel.strip()
            if not sel or sel.startswith(("@", ":")):
                continue
            rules.append((sel, props))
    return rules


def _merge_props(el, props: dict, overwrite: bool = True) -> None:
    if not props:
        return
    cur = _parse_styles(el.get("style", ""))
    if overwrite:
        merged = {**cur, **props}
    else:
        merged = {**cur, **{k: v for k, v in props.items() if k not in cur}}
    el["style"] = _style_to_str(merged)


def _inheritable_from(template: dict, custom_css: str) -> dict:
    """汇总 body{} / html{} 中值得下发的可继承属性(自定义 CSS 后者覆盖前者)。"""
    merged: dict = {}
    raw = template.get("_page_style", "")
    m = re.search(r"body\s*\{(.*?)\}", raw, re.S)
    if m:
        props = _parse_styles(m.group(1))
        for k in _WECHAT_INHERIT_PROPS:
            if k in props:
                merged[k] = props[k]
    for sel, props in _parse_css_rules(custom_css):
        if sel in ("body", "html"):
            for k in _WECHAT_INHERIT_PROPS:
                if k in props:
                    merged[k] = props[k]
    return merged


def _fill_inherit(soup: BeautifulSoup, props: dict) -> None:
    """把可继承样式补到每个文本块上——只填空,不覆盖主题给具体标签的样式。"""
    for el in soup.find_all(_WECHAT_BLOCK_TAGS):
        _merge_props(el, props, overwrite=False)


def _apply_wechat_rules(soup: BeautifulSoup, rules: list):
    """应用非简单选择器规则;ul/ol li::before 伪元素被识别为列表符号,返回 (content, props)。"""
    bullet = None
    for sel, props in rules:
        if re.match(r"^(ul|ol)\s+li:?:?before$", sel):  # 'ul li::before' / 'ul li:before'
            if bullet is None:
                content = props.get("content", "•").strip().strip("'\"")
                extra = {k: v for k, v in props.items() if k != "content"}
                bullet = (content or "•", extra)
            continue
        if "::" in sel:  # 其它伪元素在公众号内无法表达,丢弃
            continue
        if sel in ("body", "html"):
            continue  # 已由 _inheritable_from 统一处理
        try:
            targets = soup.select(sel)
        except Exception:
            continue
        for el in targets:
            _merge_props(el, {k: v for k, v in props.items() if k != "content"})
    return bullet


def _marker_span(char: str, extra: dict) -> str:
    props = {"display": "inline-block", "margin-right": "8px"}
    if extra:
        allowed = ("color", "font-size", "margin-right", "font-weight")
        props.update({k: v for k, v in extra.items() if k in allowed})
    return f'<span style="{_style_to_str(props)}">{char}</span>'


def _prefix_first_child(el, span_html: str) -> None:
    """把符号插到元素内容的开头(首个可容纳节点内),避免与文字断开换行。"""
    for child in el.children:
        if getattr(child, "name", None):
            if child.name in ("p", "div", "h1", "h2", "h3", "h4", "blockquote"):
                _prefix_first_child(child, span_html)
                return
            break
        if isinstance(child, str) and child.strip():
            break
    el.insert(0, BeautifulSoup(span_html, "html.parser"))


def _apply_list_markers(soup: BeautifulSoup, bullet) -> None:
    """列表符号文本化:公众号保留 <ul>/<ol> 时不双符号,剥成段落时不丢符号。"""

    def _style_is_none(st: dict) -> bool:
        # 兼容 list-style-type:none 与简写 list-style:none
        v = (st.get("list-style-type") or st.get("list-style") or "").strip().lower()
        return v == "none"

    done = set()
    # 无序:优先用模板伪元素定义的符号,否则按 list-style-type 映射常见圆点
    for ul in soup.find_all("ul"):
        st = _parse_styles(ul.get("style", ""))
        if _style_is_none(st) and not bullet:
            continue  # 模板有意不要符号
        if bullet:
            char, extra = bullet
        else:
            lst = (st.get("list-style-type") or "").strip().lower()
            char, extra = _BULLET_BY_LIST_STYLE.get(lst or "disc", "•"), {}
        st["list-style-type"] = "none"
        ul["style"] = _style_to_str(st)
        for li in ul.find_all("li", recursive=False):
            if id(li) in done:
                continue
            done.add(id(li))
            _prefix_first_child(li, _marker_span(char, extra))
    # 有序:文本序号兜底
    for ol in soup.find_all("ol"):
        st = _parse_styles(ol.get("style", ""))
        if _style_is_none(st):
            continue
        st["list-style-type"] = "none"
        ol["style"] = _style_to_str(st)
        for i, li in enumerate(ol.find_all("li", recursive=False), start=1):
            if id(li) in done:
                continue
            done.add(id(li))
            _prefix_first_child(li, _marker_span(f"{i}.", {}))


def _block_code_fallback(soup: BeautifulSoup) -> None:
    """块级代码兜底:公众号若剥掉 <pre> 容器,内层 <code> 仍要自成带底色的块并保留换行。"""
    for pre in soup.find_all("pre"):
        code = pre.find("code", recursive=False)
        if not code:
            continue
        pst = _parse_styles(pre.get("style", ""))
        cst = _parse_styles(code.get("style", ""))
        for k in ("background-color", "background", "padding", "border-radius"):
            v = pst.get(k)
            cur = cst.get(k, "").strip().lower()
            if v and (not cur or cur == "transparent"):
                cst[k] = v
        code["style"] = _style_to_str({**cst, "display": "block", "white-space": "pre-wrap"})


def _demote_unsupported_blocks(soup: BeautifulSoup, p_style: str) -> None:
    """KaTeX / mermaid / 目录这类依赖脚本的结构,在公众号里退化为可读源码文本。"""
    for span in soup.find_all("span", class_="math inline"):
        text = span.get_text()
        span.replace_with(soup.new_string(f"${text}$"))
    for div in soup.find_all("div", class_="math block"):
        text = div.get_text().strip("\n").strip()
        newp = soup.new_tag("p", style=p_style)
        newp.string = f"$$\n{text}\n$$"
        div.replace_with(newp)
    for div in soup.find_all("div", class_="mermaid"):
        text = div.get_text().strip()
        newp = soup.new_tag("p", style=p_style)
        newp.string = text
        div.replace_with(newp)


def _demote_gradient_text(soup: BeautifulSoup) -> None:
    """渐变色文字(-webkit-background-clip:text)公众号不支持,透明文字会直接消失。

    降级为纯色:取渐变末尾色作为文字颜色,移除 background-clip / text-fill 相关声明。
    """
    for el in soup.find_all(style=True):
        st = el.get("style", "")
        if "-webkit-text-fill-color" not in st:
            continue
        props = _parse_styles(st)
        fallback = "#333333"
        m = re.search(r"linear-gradient\([^)]*?,\s*(#[0-9a-fA-F]{3,8})\s*\)", st)
        if m:
            fallback = m.group(1)
        for drop in ("background", "background-image", "-webkit-background-clip",
                     "background-clip", "-webkit-text-fill-color", "text-shadow"):
            props.pop(drop, None)
        props["color"] = fallback
        el["style"] = _style_to_str(props)


def _strip_wechat_attrs(soup: BeautifulSoup) -> None:
    for el in soup.find_all(True):
        for attr in list(el.attrs):
            if attr not in _WECHAT_ATTR_ALLOW:
                del el.attrs[attr]


def build_wechat_html(markdown_text: str, template_name: str = "default",
                      custom_css: str = None, base_path: str = None) -> str:
    """生成可直接粘贴进微信公众号编辑器的 HTML 片段(仅正文)。

    与 render_full_page 的差别:预览用完整 CSS 追求美观;这里放弃 <style>/class/伪元素/
    脚本,把一切观感压进内联 style,并对公众号必然丢失的结构做文本兜底。
    """
    template = _load_template(template_name) or {}
    css = _custom_css() if custom_css is None else custom_css
    soup = BeautifulSoup(render_html(markdown_text, template_name), "html.parser")

    # 1) 字体栈/行高/颜色下沉到每个文本块(只填空,不覆盖主题色/字号)
    inherit = _inheritable_from(template, css)
    if inherit:
        _fill_inherit(soup, inherit)

    # 2) 伪元素 bullet + 后代选择器(pre code / ul li 等) + 用户标签规则
    rules = [(k, _parse_styles(v)) for k, v in template.items()
             if not k.startswith("_") and not _is_simple_tag(k)]
    rules.extend(_parse_css_rules(css))
    bullet = _apply_wechat_rules(soup, rules)

    # 3) 列表符号文本化
    _apply_list_markers(soup, bullet)
    # 4) 块级代码兜底(剥 pre 仍有底色/换行)
    _block_code_fallback(soup)
    # 5) 公式 / mermaid 退化为源码文本
    _demote_unsupported_blocks(soup, template.get("p", ""))
    # 5.1) 渐变色文字降级(impact 等主题的 background-clip:text 在公众号不可表达)
    _demote_gradient_text(soup)
    # 6) 只保留公众号可识别的属性
    _strip_wechat_attrs(soup)

    fragment = "".join(
        str(c) for c in soup.children
        if c.name or (hasattr(c, "strip") and c.strip())
    )
    fragment = _preserve_spaces(fragment)
    fragment = _fix_local_image_paths(fragment, base_path)
    return fragment
