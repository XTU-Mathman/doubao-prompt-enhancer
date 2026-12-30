# Chrome Web Store / Edge Add-ons 上架提交清单与文案

> 用于将 `DoubaoPromptEnhancer-Extension.zip` 提交至 Chrome Web Store 或 Microsoft Edge 加载项商店。

## 1. 商店基础信息
- **名称**：Doubao Prompt Enhancer（豆包提问优化助手）
- **一句话简介（≤ 132 字符）**：
  在豆包等网页 AI 输入框旁一键将口语短句优化为结构清晰的好提问，支持对比预览、多轮衔接、本地离线兜底与 PII 敏感信息脱敏。
- **分类**：生产力工具（Productivity）
- **语言**：简体中文（zh_CN）
- **官方网站 / 支持链接**：https://github.com/XTU-Mathman/doubao-prompt-enhancer
- **隐私政策链接**：`https://github.com/XTU-Mathman/doubao-prompt-enhancer/blob/main/extension/PRIVACY.md`

## 2. 商店详情介绍（可直接复制）
很多大众及中老年用户使用 AI 时，习惯只发一句简短大白话（如“我妈血糖高能吃西瓜吗”“异地就医怎么在手机办”），导致 AI 首轮回答泛化或需要反复追问。

**Doubao Prompt Enhancer** 在豆包、DeepSeek、Kimi、通义千问、文心一言、ChatGPT、Claude、Gemini 等网页版输入框旁挂载轻量「✨ 一键优化」悬浮胶囊按钮：
- **零门槛上手**：内置 3 步新手引导，无需 API Key 即可零配置离线免费使用；
- **可预测预览气泡**：替换前先看前后对比，支持 `Enter` 确认、`Esc` 取消、换个说法与一键撤回；
- **多轮追问衔接**：自动识别“那它多少钱”“换老人能吃吗”等省略追问，只读衔接上一轮对话；
- **隐私安全优先**：内置本地 PII 脱敏/还原（身份证/银行卡/手机号/邮箱不出本机），拒绝非 HTTPS 明文远端发 Key，零剪贴板权限。

## 3. 审核员权限说明（Single Purpose & Justification）
- **单一用途**：优化用户在支持的网页 AI 聊天输入框中输入的提示词文本。
- **`storage`**：仅用于在本机保存扩展设置、个人可选偏好与最近 50 条历史记录。
- **`host_permissions`（内置官方 API 域名白名单）**：供 Service Worker 在用户主动配置 API Key 后直接请求用户指定的 OpenAI 兼容模型接口（含本地 Ollama `localhost`）。未使用 `https://*/*` 通配符。
- **`optional_host_permissions`**：仅当用户填写自定义第三方接口域名并主动点击“保存/测试”时，按需申请该单一域名授权。
- **无远程代码**：全部 JS/CSS 均打包于扩展压缩包内，无 `eval`、无远程脚本加载。

## 4. 商店视觉素材规格清单（上传前准备）
- 图标：`extension/icons/icon128.png`（已就绪，128×128 PNG）
- 截图：准备 2~5 张 **1280×800** PNG（建议：① 豆包网页版悬浮按钮与预览气泡对比；② Popup 快捷风格与新手引导；③ AI 接口与隐私审计栏；④ 历史记录搜索）
- 小宣传图（可选）：440×280 PNG

## 5. 发布前自检
- [x] `manifest.json` 为 Manifest V3 且版本号递增至 `3.7.1`
- [x] 无 `<all_urls>` 或 `https://*/*` 默认 host_permissions
- [x] `node --test tests/test_extension.mjs` 全部通过
- [x] `node --test tests/test_extension_e2e.mjs`（真实浏览器 E2E）全部通过
