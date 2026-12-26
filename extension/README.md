# ✨ Doubao Prompt Enhancer — Chrome / Edge 浏览器扩展（Manifest V3）

> 面向豆包网页版及主流网页 AI 的**零安装依赖伴生扩展**：无需下载 `.exe`、无需记快捷键、不触碰系统剪贴板，在聊天输入框旁直接点击 **「✨ 一键优化」** 即可将口语短句优化为结构清晰的好提问。

---

## 核心特性

1. **零门槛悬浮交互（Shadow DOM 样式隔离）**
   - 自动识别页面主聊天输入框，在输入框右上方外侧挂载精致的 **`✨ 一键优化`** 悬浮胶囊按钮，绝不遮挡文字与发送按钮，且不受宿主网页 CSS 污染。
   - 优化完成后自动展开 **`↩ 撤回`** 按钮，随时一键恢复原始短句；同样支持页内快捷键 `Alt + Q`（优化）与 `Alt + Z`（撤回）。
2. **多框架输入框兼容与防错覆写**
   - 适配 `<textarea>`（绕过 React/Vue 受控值拦截，自动同步发送按钮状态）与 `contenteditable="true"` 富文本编辑器（ProseMirror / Lexical / Slate / Draft.js）。
   - **防错覆写守卫**：若等待 AI 改写期间用户已经发送、清空或修改了输入框，扩展绝不强行覆盖，而是自动把改写结果保存在右上角历史记录中供随时复制。
3. **端云协同双引擎（对齐桌面端 v2.5/v3.0）**
   - **L1 AI 改写**：支持阿里云百炼、火山方舟、DeepSeek、智谱 AI、**本地 Ollama（离线免费）**及任意 OpenAI 兼容接口；内置精简版 `SYSTEM_PROMPT` 与连续失败熔断器。
   - **L2 本地离线兜底**：未配置 API Key 或网络故障时自动切换本地 12 细分场景意图路由 + 动态人群/诉求槽位融合，0 费用离线可用。
4. **3 种风格 + 个人背景记忆 + 改写历史**
   - 右上角弹出面板可一键切换 **长辈大白话 / 精简高效 / 详细步骤**、维护个人/家庭背景记忆、搜索和一键复制最近 50 条改写历史。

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

## 权限与隐私说明

- **`storage`**：仅用于将你的偏好设置、API Key 和最近 50 条历史记录保存在本机浏览器 `chrome.storage.local` 中，不会上传至任何第三方服务器。
- **`host_permissions` (`https://*/*`, `http://localhost/*`, `http://127.0.0.1/*`)**：仅用于后台 Service Worker 直接请求你在「AI 接口」标签页中自行配置的 OpenAI 兼容模型接口（含本地 Ollama），绕过网页 CORS 限制；未配置 API Key 时不会发起任何外部网络请求。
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
│   ├── dom_adapter.js      # textarea / contenteditable 智能探测与框架状态同步
│   └── content.js          # Shadow DOM 悬浮按钮、撤回、Toast 与防错覆写守卫
├── popup/
│   ├── popup.html          # 三标签设置与历史管理界面
│   ├── popup.css
│   └── popup.js
├── icons/                  # 16 / 32 / 48 / 128 多分辨率蓝白星光图标
└── README.md
```
