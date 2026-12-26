# ✨ Doubao Prompt Enhancer — Chrome / Edge 浏览器扩展（Manifest V3）

> 面向豆包网页版及主流网页 AI 的**零安装依赖伴生扩展**：无需下载 `.exe`、无需记快捷键、不触碰系统剪贴板，在聊天输入框旁直接点击 **「✨ 一键优化」** 即可将口语短句优化为结构清晰的好提问。

---

## 核心特性

1. **零门槛开箱体验 + 3 步快速引导（v3.2）**
   - 首次打开弹窗自动进入 **3 步新手引导**（选风格 → 选零配置纯本地免费模式或 AI 模式 → 10 秒现场试改写看前后对比），彻底消除首次上手门槛。
2. **低打扰“可预测”改写预览气泡（v3.2）**
   - 自动识别页面主聊天输入框，挂载 Shadow DOM 隔离的 **`✨ 一键优化`** 悬浮胶囊按钮，支持在替换输入框前弹出 **微型对比预览卡片**（`✓ 确认替换 (Enter)` / `↻ 换个说法` / `✕ 保持原话 (Esc)`），也可以一键切换回极速直写 + `↩ 撤回` 模式。
3. **多轮追问上下文感知（v3.2）**
   - 当输入为省略或指代追问（如“那它多少钱”“换老人能吃吗”“第二步看不懂”）时，自动只读抓取页面最近 1~2 条对话摘要（≤140 字）协助改写器补全指代，完整独立提问不误带历史。
4. **主流站点精准适配、可拖拽浮标与流式性能优化（v3.4）**
   - 内置 8 大主流 AI 站点精准选择器与工具栏避让偏移（豆包 / DeepSeek / ChatGPT / Claude / Kimi / 通义千问 / 文心一言 / Gemini）；
   - 悬浮胶囊自带 **`⋮⋮` 拖拽把手**，支持任意拖动并按站点记住偏移（双击 `⋮⋮` 或在 Popup 一键重置）；
   - 采用 `ResizeObserver` + `IntersectionObserver` + 坐标缓存 + 滚动容器过滤 + 后台标签页暂停，彻底避免 AI 流式回答吐字时触发高频重排卡顿。
5. **端云协同双引擎（对齐桌面端 v2.5/v3.0）**
   - **L1 AI 改写**：支持阿里云百炼、火山方舟、DeepSeek、智谱 AI、**本地 Ollama（离线免费）**及任意 OpenAI 兼容接口；内置精简版 `SYSTEM_PROMPT` 与连续失败熔断器。
   - **L2 本地离线兜底**：未配置 API Key 或网络故障时自动切换本地 12 细分场景意图路由 + 动态人群/诉求槽位融合，0 费用离线可用。

---

## 支持的网页 AI 平台

默认在以下站点生效（可在插件弹窗中勾选 **「仅在豆包网站生效」**）：

- **豆包网页版**：`doubao.com` / `www.doubao.com`
- **主流中文 AI**：`chat.deepseek.com`、`kimi.moonshot.cn`、`kimi.com`、`yiyan.baidu.com`、`tongyi.aliyun.com`、`qianwen.aliyun.com`
- **主流国际 AI**：`chatgpt.com`、`claude.ai`、`gemini.google.com`

---

## 1 分钟安装方法（Chrome / Edge）

无需构建或安装 Node/Python 依赖，开箱即用：

### 方式一：直接加载源码目录（推荐）
1. 克隆本仓库（或从 GitHub Releases 下载并解压 `DoubaoPromptEnhancer-Extension.zip`）。
2. 打开浏览器扩展管理页：
   - **Chrome**：地址栏输入 `chrome://extensions/`
   - **Edge**：地址栏输入 `edge://extensions/`
3. 打开右上角（或左侧）的 **「开发者模式」** 开关。
4. 点击 **「加载已解压的扩展程序」**，选择本项目的 `extension/` 文件夹（包含 `manifest.json` 的目录）。
5. 打开 [豆包网页版](https://www.doubao.com/)，在聊天框输入一句大白话（如 `我妈血糖高能吃西瓜吗`），点击输入框右上方的 **`✨ 一键优化`** 即可体验！

---

## 权限与隐私说明（符合 Chrome Web Store 最小权限规范）

- **`storage`**：仅用于将你的偏好设置、API Key、站点浮标偏移与最近 50 条历史记录保存在本机浏览器 `chrome.storage.local` 中，不会上传至任何第三方服务器。
- **`host_permissions`（内置厂商精准白名单）**：仅预声明阿里云百炼（含专属 `*.maas.aliyuncs.com`）、火山方舟、DeepSeek、智谱 AI 与本地 `localhost`/`127.0.0.1`（Ollama），**不再申请全网 `https://*/*` 默认权限**。
- **`optional_host_permissions`（按需动态授权）**：仅当你填写自定义第三方 API 域名并点击「保存配置」或「测试连接」时，才会向浏览器精准申请**该单一域名**的访问权限。
- **零剪贴板权限**：扩展直接通过 DOM API 读写聊天输入框，不申请也不触碰系统剪贴板。

---

## 目录结构

```text
extension/
├── manifest.json           # Manifest V3 清单
├── background.js           # Service Worker（双引擎调度、熔断降级、历史落盘）
├── core/
│   ├── config_schema.js    # 配置模型、厂商预设与 3 种风格定义
│   ├── local_engine.js     # 边界守卫、12 场景意图路由与动态上下文改写
│   └── llm_client.js       # OpenAI 兼容请求、熔断器、超时控制与连通测试
├── content/
│   ├── site_profiles.js    # v3.4 8 大主流 AI 站点精准选择器与工具栏避让偏移表
│   ├── dom_adapter.js      # textarea / contenteditable 智能探测、上文提取与状态同步
│   └── content.js          # Shadow DOM 可拖拽浮标、预览气泡、防重排优化与防错覆写守卫
├── popup/
│   ├── popup.html          # 三标签设置与历史管理界面
│   ├── popup.css
│   └── popup.js
├── icons/                  # 16 / 32 / 48 / 128 多分辨率蓝白星光图标
└── README.md
```
