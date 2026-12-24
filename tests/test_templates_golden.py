"""15 套模板 golden 快照测试 + 统一渲染管线行为测试。

更新快照：在仓库根目录执行
    set WEMARK_UPDATE_GOLDEN=1 && python -m pytest tests/test_templates_golden.py -q
"""
import os
import re
from pathlib import Path

import pytest

from core.pipeline import RenderPipeline, RenderTarget, resolve_template_name
from core.renderer import get_template_names

GOLDEN_DIR = Path(__file__).parent / "golden"
UPDATE = os.environ.get("WEMARK_UPDATE_GOLDEN") == "1"
TEMPLATE_NAMES = sorted(get_template_names())

SAMPLE_MARKDOWN = """# 公众号排版示例

这是一段**加粗**、*斜体*、~~删除线~~与`行内代码`的正文，包含[链接](https://example.com)。

> 引用：好的排版让内容更有力量。

## 二级标题

- 无序列表一
- 无序列表二

1. 有序列表一
2. 有序列表二

### 三级标题

| 主题 | 场景 | 风格 |
| --- | --- | --- |
| 清简 | 通用 | 蓝灰 |
| 青玉 | 公众号 | 绿色 |

#### 四级标题

```python
def hello(name):
    return f"Hello, {name}!"
```

##### 五级标题

行内公式 $E = mc^2$ 与块级公式：

$$
\\int_0^1 x^2 dx = \\frac{1}{3}
$$

###### 六级标题

```mermaid
graph TD;
A-->B;
```

![示例图片](https://example.com/demo.png)
"""


def _golden_path(kind: str, name: str) -> Path:
    return GOLDEN_DIR / kind / f"{name}.html"


def _normalize_vendor_paths(html: str) -> str:
    """离线 vendor 资源的绝对 file:// 路径与机器相关，快照中统一为占位符。"""
    return re.sub(r"file:///[A-Za-z]:[^\"']*?/assets/vendor/",
                  "wemark-vendor:///", html)


def _assert_golden(kind: str, name: str, actual: str):
    path = _golden_path(kind, name)
    actual = _normalize_vendor_paths(actual)
    if UPDATE:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(actual, encoding="utf-8", newline="\n")
        return
    assert path.exists(), f"缺少 golden 快照 {path}，请运行 WEMARK_UPDATE_GOLDEN=1 pytest 生成"
    expected = path.read_text(encoding="utf-8")
    assert actual == expected, (
        f"{kind}/{name} 渲染结果与 golden 快照不一致；"
        "若为有意修改，请更新快照并在提交中说明。"
    )


@pytest.mark.parametrize("name", TEMPLATE_NAMES)
def test_wechat_golden(name):
    html = RenderPipeline(SAMPLE_MARKDOWN, name).wechat()
    _assert_golden("wechat", name, html)


@pytest.mark.parametrize("name", TEMPLATE_NAMES)
def test_export_page_golden(name):
    html = RenderPipeline(SAMPLE_MARKDOWN, name).export_page(width=650)
    _assert_golden("export", name, html)


class TestRenderPipeline:
    def test_preview_has_scripts_and_styles(self):
        html = RenderPipeline(SAMPLE_MARKDOWN, "jade").preview()
        assert html.startswith("<!DOCTYPE html>")
        assert "<style>" in html
        assert "katex" in html and "mermaid" in html
        assert "__wemarkMathDone" in html and "__wemarkMermaidDone" in html

    def test_wechat_has_no_stylesheet_or_scripts(self):
        html = RenderPipeline(SAMPLE_MARKDOWN, "jade").wechat()
        assert "<style" not in html and "<script" not in html
        assert "class=" not in html and "id=" not in html
        assert "linear-gradient" not in html

    def test_export_document_is_static(self):
        html = RenderPipeline(SAMPLE_MARKDOWN, "jade").export_document(540)
        assert "<script" not in html
        assert "width:540px" in html
        assert "print-color-adjust:exact" in html
        # 修复旧实现把 body{} 嵌套进 body{} 的无效 CSS
        assert "body{width:540px;max-width:540px;box-sizing:border-box;" in html
        assert "body{max-width" not in html

    def test_export_page_has_scripts_and_fixed_width(self):
        html = RenderPipeline(SAMPLE_MARKDOWN, "sunset").export_page(540)
        assert "width:540px" in html
        assert "katex" in html and "mermaid" in html
        assert html.count("<script") >= 3

    def test_custom_css_applies_to_all_targets(self):
        css = "p { color: #123456; }"
        pipeline = RenderPipeline("# T\n\nhello", "default", custom_css=css)
        assert css in pipeline.preview()
        assert "#123456" in pipeline.wechat()
        assert css in pipeline.export_document(650)
        assert css in pipeline.export_page(650)

    def test_base_path_resolves_relative_image_in_all_targets(self, tmp_path):
        img = tmp_path / "pic.png"
        img.write_bytes(b"x")
        pipeline = RenderPipeline("![x](pic.png)", "default", base_path=str(tmp_path))
        assert img.as_uri() in pipeline.preview()
        assert img.as_uri() in pipeline.wechat()
        assert img.as_uri() in pipeline.export_page(650)

    def test_render_target_enum_and_unknown_target(self):
        pipeline = RenderPipeline("# T", "default")
        assert pipeline.render(RenderTarget.WECHAT) == pipeline.wechat()
        assert pipeline.render("export_doc", width=540) == pipeline.export_document(540)
        with pytest.raises(ValueError):
            pipeline.render("unknown-target")

    def test_missing_template_falls_back_to_default(self):
        assert resolve_template_name("wechat_clean") == "default"
        assert resolve_template_name("__missing__") == "default"
        assert resolve_template_name("jade") == "jade"
        pipeline = RenderPipeline("# T", "no_such_template")
        assert pipeline.template_name == "default"
        assert pipeline.wechat() == RenderPipeline("# T", "default").wechat()
