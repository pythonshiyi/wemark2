# 📝 微墨 WeMark · 微信公众号 Markdown 编辑器 / WeChat Markdown Editor

> **中文为主 · English follows**（完整中文介绍 + 完整英文简介）

**微墨 WeMark** 是一款专为微信公众号排版打造的桌面 Markdown 编辑器 —— **简约 · 高效 · 专注**。写作、预览、一键复制公众号富文本，全程无需切换工具。

*WeMark is a desktop Markdown editor crafted for WeChat Official Account (WeChat MP) publishing — minimal, efficient, focused. Write, preview, and copy rich text for WeChat with one click, without ever leaving the app.*

## 目录 / Table of Contents

- [中文介绍（完整）](#中文介绍完整)
- [English Introduction (Full)](#english-introduction-full)
- [品牌与关注 / Follow Us](#品牌与关注--follow-us)

## 中文介绍（完整）

### 功能特性

#### ✍️ 写作体验

- **所见即所得**：左侧编辑、右侧实时预览（200ms 防抖自动刷新），支持 Markdown 语法高亮与当前行高亮
- **一键格式化**：自动整理空行、标题层级、列表与表格对齐，脏乱草稿秒变规范排版
- **完整格式工具栏**：加粗 / 斜体 / 删除线 / 行内代码 / H1-H3 标题 / 引用 / 有序·无序列表 / 链接 / 代码块 / 图片 / 表格 / 分隔线
- **编辑增强**：括号自动配对、`/` 命令唤起代码片段、智能缩进（Tab/Shift+Tab）、复制行 / 上移 / 下移、行号开关、字体 / 行距 / 段距可调、拖拽图片直接插入
- **专注模式与打字机模式**：聚焦当前段落（Ctrl+J）、打字机滚动（Ctrl+L）、全屏沉浸写作（F11）
- **自动保存**：默认每 60 秒自动保存，意外关闭不丢稿；崩溃后自动提示恢复未保存标签页；已保存文档保留最近 20 个本地历史版本并支持查看/恢复
- **配置安全**：API Key 落盘自动使用 Windows DPAPI 加密（旧明文配置自动迁移），日志自动脱敏 API Key / Bearer Token
- **查找替换**：支持正则、区分大小写、全词匹配（Ctrl+F，F3 / Shift+F3 上一个 / 下一个）

#### 🤖 AI 辅助（默认对接 DeepSeek V4，支持任意 OpenAI 兼容端点）

- **一键动作**：✍ 续写（Ctrl+Shift+W）/ ✨ 润色（Ctrl+Shift+P）/ 🌐 翻译（Ctrl+Shift+T）/ 📋 摘要（Ctrl+Shift+M）——选中文本即刻处理，结果可直接替换原文
- **AI 对话面板**（Ctrl+Shift+A）：气泡式对话、思考过程展示（可折叠）、重新生成、停止生成；请求状态实时显示（思考中 / 生成中 / 联网搜索 / 读取网页 / 已停止 / 失败），支持真正取消底层请求与错误分类提示
- **文档上下文感知**：支持智能 / 仅选区 / 全文 / 关闭四种上下文范围，自动关联当前 Markdown 文档并限制上下文长度
- **AI 技能库**：从内置 40+ 提示词与自定义提示词中按分类一键执行（公众号标题、开头钩子、排版优化、去 AI 味、精简压缩、事实核查、双语对照等）
- **提示词管理**：内置提示词库，支持自定义预设与 🎭 角色设定（自定义人格 + 开场白）
- **对话历史**：自动保存、搜索、重命名、删除，一键新建对话；支持渲染联网回答的参考来源引用
- **可调参数**：temperature / top_p / 思考模式 / reasoning effort（low/high/max）/ max_tokens / 上下文轮数上限 / 上下文大小 / 请求超时
- **多协议兼容**：自动优先 Responses API，失败时回退 Chat Completions，并可手动指定接口模式
- **OpenAI 兼容自适应**：自动补全 `/v1` 路径、剥离误粘贴的完整端点、按服务报错自动降级不支持的参数（temperature / top_p / max_tokens / stream_options / reasoning）、兼容 reasoning_details 与多段 content、OpenCode / OpenRouter 专用请求头、Retry-After 退避重试
- **DeepSeek 原生深度适配**：默认 `deepseek-flash` / `deepseek-v4-pro`；Chat Completions 原生 `thinking` 开关与 `reasoning_effort` 映射；联网搜索 / 链接阅读工具（`deepseek_web_search` / `deepseek_read_url`）及多轮工具元数据回传；`title` 自动生成会话标题；`safety_check` 内容安全审核；JSON 输出、stop、user_id；上下文硬盘缓存与推理 Token 用量统计；FIM 与对话前缀续写（Beta）接口
- **DeepSeek 多模态适配**：AI 面板支持图片选择与剪贴板粘贴、缩略图附件栏；自动转换为 Chat Completions `image_url` 或 Responses `input_image` 内容块；支持 `detail`（auto / low / high / original）调节；Files API 文件上传/列表/查询/删除与文档解析 purpose；OCR 逐页识别、TTS 语音合成、ASR 语音识别、网页搜索与抓取工具 API

#### 📤 公众号发布

- **一键复制公众号富文本**（Ctrl+Shift+C）：样式全量内联、无样式表依赖，粘贴即用
- **15 套全新精选主题模板**（按文章场景设计，均通过公众号粘贴兼容性校验）：
  - 通用/公众号：清简 default（默认百搭）、青玉 jade（经典微信绿·观点/职场）、暖卡 card（奶油圆角·种草/清单）
  - 人文/阅读：素笺 paper（暖米衬线·随笔/读书）、墨韵 ink（墨黑朱红·历史/国学）、时报 news（黑白红·新闻/时事）、杂志 magazine（红黑撞色·深度长文/品牌故事）
  - 知识/专业：极客 tech（靛蓝紫·技术博客/教程）、学术 academic（藏青衬线·论文/研究报告）、商务 business（藏蓝金·商业分析/职场）、课堂 course（明快蓝橙·课程/知识分享）
  - 生活/视觉：留白 minimal（黑白灰·设计/语录）、日落 sunset（珊瑚橙渐变·情感/旅行/摄影）、海风 ocean（清爽海蓝·科普/自然/健康）、紫雾 lavender（柔和紫调·心理/成长/美学）
  - 全部支持自定义 CSS
- **离线资源**：内置 KaTeX 与 Mermaid 本地资源，断网时公式与图表仍可预览/导出
- **导出中心**（Ctrl+Shift+E）：📄 导出 PDF / 🖼 导出 PNG 长图 / 📋 复制长图到剪贴板 / 📝 复制 HTML 源码；公众号富文本由工具栏主按钮或 Ctrl+Shift+C 一键复制。预览、公众号与导出统一走 `RenderPipeline`，PDF/长图由 QtWebEngine 渲染，保留模板样式、公式与 Mermaid 图表（QTextDocument 作为降级兜底）；支持取消导出与超大画布内存保护
- **数学公式**：支持 `$...$` LaTeX 行内与块级公式渲染

#### 🧭 界面与个性化

- **大纲面板**（Ctrl+Shift+O）：标题层级导航，点击跳转
- **多标签页**：同时编辑多篇文章，Ctrl+W 关闭
- **布局灵活**：AI 面板 / 预览面板可停靠可调宽，一键左右布局切换（Ctrl+Shift+L）与重置
- **主题**：亮色 / 暗色
- **中英双语界面**：zh-CN / en-US 一键切换
- **最近文件**：菜单直达，续写无缝

### 安装与启动

```bash
# Python 3.9+ / 3.10+
pip install -r requirements.txt
python main.py
```

### AI 配置

1. 打开「设置」（Ctrl+,），填入 API Key（默认端点 https://api.deepseek.com，模型 deepseek-flash）
2. 支持任意 OpenAI 兼容 API：修改 base_url 与 model 即可

配置保存在 `~/.wemark2/config.json`。

### 快捷键速查

| 快捷键 | 功能 |
|--------|------|
| Ctrl+Shift+W / P / T / M | AI 续写 / 润色 / 翻译 / 摘要 |
| Ctrl+Shift+A | AI 对话面板 |
| Ctrl+Shift+E / C / I | 导出 / 复制微信格式 / 复制预览图 |
| Ctrl+P | 预览面板 |
| Ctrl+Shift+O | 大纲面板 |
| Ctrl+J / Ctrl+L | 专注模式 / 打字机滚动 |
| Ctrl+Shift+L | 左右布局切换 |
| Ctrl+F | 查找替换 |
| F11 | 全屏 |
| Ctrl+, | 设置 |

### 技术栈

Python · PySide6 + QtWebEngine · markdown-it-py（+ dollarmath 公式插件）· openai · httpx · beautifulsoup4 · PyInstaller（可打包）

### 测试

```bash
pip install -r tests/requirements-test.txt
pytest
```

16 个测试模块覆盖：AI 客户端、渲染器、剪贴板、配置、会话管理、编辑器、大纲、模板选择、i18n、Markdown 高亮、崩溃恢复与版本历史、主窗口设置联动与回归测试等（599 个用例，含 15 套模板的公众号/导出 golden 快照测试）。

---

## English Introduction (Full)

### 📝 WeMark — WeChat Official Account Markdown Editor

**WeMark** (Chinese: 微墨) is a **desktop Markdown editor purpose-built for WeChat Official Account publishing** — minimal, efficient, focused. It is an independent product by **ShiYi AIGC (十一AIGC)**.

### Features

**Writing**
- Live split view: Markdown editor + real-time preview (200ms debounced refresh, QtWebEngine-based)
- One-click Markdown formatting: auto-fixes blank lines, heading levels, list and table alignment
- Full formatting toolbar: bold / italic / strikethrough / inline code / H1–H3 / quotes / lists / links / code blocks / images / tables / horizontal rules
- Editor enhancements: bracket auto-pairing, `/` snippet commands, smart indent, duplicate / move lines, line numbers, adjustable font / line spacing / paragraph spacing, drag-and-drop image insertion
- Focus mode (Ctrl+J), typewriter scrolling (Ctrl+L), fullscreen (F11), auto-save every 60s
- Find & replace with regex / case-sensitive / whole-word options

**AI Assistant (defaults to DeepSeek V4, any OpenAI-compatible endpoint works)**
- One-click actions on selected text: ✍ continue writing (Ctrl+Shift+W) / ✨ polish (Ctrl+Shift+P) / 🌐 translate (Ctrl+Shift+T) / 📋 summarize (Ctrl+Shift+M)
- Chat panel (Ctrl+Shift+A) with bubble UI, collapsible reasoning display, regenerate & stop, live request state (thinking / generating / web search / reading page / stopped / error), true request cancellation and classified error messages
- Crash recovery for unsaved tabs plus local version history (latest 20 versions per saved file)
- Built-in offline KaTeX / Mermaid assets, cancellable exports and oversized-canvas memory protection
- Windows DPAPI encryption for the API key at rest (with automatic plaintext migration) and automatic secret redaction in logs
- Document-aware context with Smart / Selection / Document / Off scopes and a configurable context limit
- AI skills library: one-click execution of 40+ built-in and custom prompts by category (WeChat headlines, opening hooks, layout polish, de-AI rewrite, shortening, fact check, bilingual output, etc.)
- Prompt presets, custom prompts, and 🎭 character roles (persona + greeting)
- Conversation history with search / rename / delete; configurable temperature, top_p, reasoning (low/high/max), context-turn limits, context size and request timeout
- Multi-protocol compatibility: Responses API first with automatic Chat Completions fallback, plus a manual API mode override
- Adaptive OpenAI compatibility: `/v1` path fallback, stripping pasted endpoint suffixes, automatic downgrade of unsupported parameters (temperature / top_p / max_tokens / stream_options / reasoning), reasoning_details and multi-part content parsing, OpenCode / OpenRouter headers, and Retry-After aware retries
- DeepSeek native integration: defaults to `deepseek-flash` / `deepseek-v4-pro`; native `thinking` switch and `reasoning_effort` mapping; web search / link reading tools (`deepseek_web_search` / `deepseek_read_url`) with multi-turn metadata; auto-generated conversation titles via `title`; `safety_check`; JSON output, stop, user_id; context-cache and reasoning token usage stats; FIM and prefix completion (Beta) APIs
- DeepSeek multimodal integration: attach images from file picker or clipboard with thumbnail chips; automatic conversion to Chat Completions `image_url` or Responses `input_image` blocks; configurable `detail` (auto / low / high / original); Files API upload/list/retrieve/delete and document parsing purposes; OCR page recognition, TTS, ASR, web search and fetch tool APIs

**WeChat Publishing**
- One-click copy of WeChat rich text (Ctrl+Shift+C) — inline styles, paste-ready
- 15 newly designed scene-based themes (all validated for WeChat paste compatibility): **default** (clean all-rounder), **jade** (WeChat green · opinion/career), **card** (warm cream cards · lifestyle/lists), **paper** (warm serif · essays/reading notes), **ink** (ink & vermilion · history/humanities), **news** (black-white-red · news/current affairs), **magazine** (editorial red/black · long-form/brand stories), **tech** (indigo · tech blogs/tutorials), **academic** (navy serif · papers/reports), **business** (navy & gold · business/career), **course** (bright blue/orange · courses/knowledge sharing), **minimal** (monochrome · design/quotes), **sunset** (coral gradient · emotion/travel/photography), **ocean** (fresh blue · science/nature/health), **lavender** (soft purple · psychology/growth/aesthetics) — plus custom CSS
- Export Center (Ctrl+Shift+E): export PDF / PNG long image / copy long image to clipboard / copy HTML source; one-click WeChat rich text stays on the main toolbar (Ctrl+Shift+C). Preview, WeChat and export share one `RenderPipeline`; PDF/long images are rendered by QtWebEngine to preserve theme CSS, KaTeX formulas and Mermaid diagrams (QTextDocument fallback included)
- LaTeX math rendering (`$...$` via markdown-it dollarmath)

**UI & Personalization**
- Outline panel (Ctrl+Shift+O), multi-tab editing (Ctrl+W), dockable AI & preview panels, layout swap (Ctrl+Shift+L) and reset
- Light / dark themes, zh-CN / en-US UI, recent-files menu

### Getting Started

```bash
pip install -r requirements.txt
python main.py
```

Open Settings (Ctrl+,) and enter your API Key (defaults to https://api.deepseek.com, model deepseek-flash; any OpenAI-compatible base URL and model works). Config is stored at `~/.wemark2/config.json`.

### Tech Stack

Python · PySide6 + QtWebEngine · markdown-it-py (dollarmath plugin) · openai · httpx · beautifulsoup4 · PyInstaller

### Tests

```bash
pip install -r tests/requirements-test.txt
pytest
```

16 test modules cover the AI client, renderer, clipboard, config, conversation manager, editor, outline, template selector, i18n, Markdown highlighting, crash recovery & version history, main-window settings wiring, and regression cases (599 test cases, including golden snapshot tests for WeChat/export output of all 15 templates).

---

## 品牌与关注 / Follow Us

**微墨 WeMark** 与 **鲸语 WhaleTalk** 由 **十一AIGC** 出品——专注 AI 工具与效率应用的独立创作者。

更多 AI 玩法、工具教程与新品动态，欢迎关注公众号：

> **📱 微信公众号：十一AIGC**

*WeMark and WhaleTalk are crafted by **ShiYi AIGC (十一AIGC)**, an independent creator focused on AI tools and productivity apps. Follow our official WeChat account for more AI tips, tutorials, and product news.*

如果你喜欢这个项目，欢迎 ⭐ Star、分享给朋友，或在评论区留下你的建议 —— 你的支持是我们持续更新的最大动力！

*If you like this project, please ⭐ Star it, share it, and leave your feedback — your support keeps us shipping!*
