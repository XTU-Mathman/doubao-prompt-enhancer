# ✨ Doubao Prompt Enhancer（豆包桌面端“意图增强”伴生插件）

[![CI](https://github.com/XTU-Mathman/doubao-prompt-enhancer/actions/workflows/ci.yml/badge.svg)](https://github.com/XTU-Mathman/doubao-prompt-enhancer/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/XTU-Mathman/doubao-prompt-enhancer)](https://github.com/XTU-Mathman/doubao-prompt-enhancer/releases/latest)

> 面向泛大众及中老年用户的 **Windows 零依赖、无感式提示词增强伴生工具**：在豆包 Desktop 输入框用大白话写下短句，按下 `Alt + Q`，本地毫秒级完成「细分场景识别 + 动态人群/约束提取 + 差异化提问组装」并自动回填覆盖，让大模型首轮即可给出直白、清晰、可落地的优质回答。

---

## 一、 项目背景与痛点洞察

在豆包（Doubao）的真实用户盘中，存在大量**泛大众及中老年用户**。他们往往有非常明确的日常诉求（如“我妈血糖高能吃西瓜吗”“亲戚借钱怎么委婉拒绝”“异地就医怎么在手机上备案”），但普遍缺乏结构化 Prompt Engineering 能力：

* **传统 Prompt 工具的局限**：需要切出当前聊天窗口、翻找模板库、手动填空再复制粘贴，对非技术人群学习成本过高；
* **短句直问的痛点**：输入过于简短且缺少背景约束，导致大模型首轮回答泛化、专业术语堆砌、或者反复追问拉长对话轮次。

**Doubao Prompt Enhancer 的核心设计理念**：
不改变用户任何现有使用习惯，将提示词工程封装为**“输入大白话 $\rightarrow$ 按 `Alt + Q` $\rightarrow$ 直接回车发送”**的无感闭环，做到 **0 外部 API 成本、纯本地离线可用、不抢占输入焦点**。

---

## 二、 核心架构与技术亮点

### 1. 系统运行流程图

```mermaid
flowchart TD
    A["用户在豆包输入框输入口语短句"] --> B["按下全局热键 Alt + Q"]
    B --> C["工作线程：互斥锁防重入 + 备份原剪贴板"]
    C --> D["释放修饰键防粘滞 -> 模拟 Ctrl+A / Ctrl+C 抓取文本"]
    D --> E{"边界与防误触校验 should_enhance"}
    E -- "空文本 / <2字 / >120字 / 代码片段 / 已增强标记" --> F["跳过处理并恢复剪贴板"]
    E -- "校验通过" --> G["12 细分场景本地意图路由 classify_intent"]
    G --> H["动态上下文抽取（人群对象 / 紧迫度 / 性价比 / 对比句式）"]
    H --> I["生成差异化结构提问 -> Ctrl+V 回填覆盖"]
    I --> J["主线程队列：弹出无焦点圆角 Toast 提示 (1.5s 淡出)"]
    I --> K["finally 延迟 0.3s 恢复用户原始剪贴板"]
```

### 2. 关键工程设计

| 技术模块 | 核心实现与解决的问题 |
| :--- | :--- |
| **多形态本地意图路由** | 不依赖外部大模型 API，通过关键词加权匹配区分 **12 类高频生活场景**（饮食忌口、体检指标、症状分诊、高情商话术、实用文书、祝福/朋友圈、政务办事、防骗核查、概念解读、选品导购、设备操作排障、家常菜谱），每类场景采用**完全不同的提问骨架与输出格式**（如红绿灯清单、三级分诊、填空成品、按键导航），告别生硬的单一模板。 |
| **动态上下文槽位融合** | 本地自动抽取句中隐含的**对象（老人/孩子/孕妇/领导/亲戚）**与**隐含诉求（紧急/性价比/委婉/线上办理/多选项对比）**，自然融入提问主语与约束条件。 |
| **工程级边界与防误触** | 长度拦截（`<2` 字或 `>120` 字自动跳过）、编程特征过滤（识别 `def`、`import`、`{}`、`</>`、运算符等避免误伤代码）、防套娃标记检测、互斥锁防连续误按重入。 |
| **剪贴板全格式快照保护与序列号事件等待（v2.3 / v3.3）** | 基于 Win32 原生剪贴板 API 备份白名单安全 `HGLOBAL` 格式（纯文本、截图 `CF_DIB/CF_DIBV5/PNG`、文件列表 `CF_HDROP`、`HTML/RTF` 富文本），并在复制阶段基于 `GetClipboardSequenceNumber()` 事件轮询取代固定长 `sleep`，端到端回退链路更稳更快，在 `finally` 中无损恢复。 |
| **Win32 原生无钩子热键与 SendInput（v3.3）** | 彻底移除 `keyboard` 低级全局键盘钩子（`WH_KEYBOARD_LL`），改用独立消息泵线程调用 Win32 原生 `RegisterHotKey`（含 `MOD_NOREPEAT` 硬件级防抖）+ `GetAsyncKeyState` 等待修饰键自然松开 + `SendInput` 原子发送组合键，大幅降低杀软误报风险且更轻快。 |
| **Windows 原生 UIA 直读直写（v2.3）** | 零第三方依赖，纯 `ctypes` 调用 `IUIAutomation` COM 接口直读/直写焦点编辑框（含写后读回校验），支持时全程不碰剪贴板；遇自绘/不兼容控件自动无缝回落到全格式剪贴板快照链路。 |
| **切窗 HWND 防误贴保护（v2.3）** | 触发热键瞬间记录前台 `HWND`，AI 改写返回后二次校验窗口句柄；若用户等待期间已切窗则中止自动粘贴，改为将结果暂存剪贴板并弹 Toast 提醒。 |
| **无焦点 UI 与多线程安全** | 主线程运行隐藏 `tkinter` 事件循环，通过线程安全 `Queue` 接收后台工作线程与 `pystray` 托盘线程指令；调用 Windows 原生 `WS_EX_NOACTIVATE` 窗口样式，确保右上角 Toast 提示**绝不抢占豆包输入框焦点**，用户可直接敲回车发送。 |

### 3. 端到端响应延迟对比

* **纯本地路由与回填链路（v1.0）**：规则推理 `< 1ms`，加上 Windows 剪贴板读写与按键模拟安全缓冲，端到端完成回填约 **350ms ~ 450ms**，0 API 费用、完全离线可用。
* **传统手动切窗复制模板**：通常耗时 **15s ~ 40s**，且极易打断思考流。

---

## 三、 场景增强效果示例

| 用户输入大白话 | 识别场景 & 动态标签 | 增强后的提问形态特点 |
| :--- | :--- | :--- |
| `我妈血糖高能吃西瓜吗` | **饮食忌口**（长辈/老人） | 自动转为 🟢🟡🔴 红绿灯清单型，追问食用量、时间与替代水果 |
| `亲戚找我借钱怎么委婉拒绝` | **高情商话术**（亲戚、委婉体面） | 零大道理，直接输出温和兜底版、划清边界版与对方追问收尾话术 |
| `有人打电话说我中奖了靠谱吗` | **防骗与真伪核查** | 自动切入防骗核查视角，先判真伪、再拆套路、给验证办法与安全底线 |
| `教我爸微信字体怎么调大` | **手把手操作排障**（长辈/老人） | 按键导航视角，每步只写一个点击动作并标注屏幕位置 |

---

## 四、 快速开始

### 0. 直接下载使用（推荐）
到 [Releases 页面](https://github.com/XTU-Mathman/doubao-prompt-enhancer/releases/latest) 下载 `DoubaoPromptEnhancer.exe`，双击运行；首次运行会在同目录生成 `config.json`，填入 API Key 即可启用 AI 改写（不填则使用本地规则）。

### 1. 环境要求
* 操作系统：Windows 10 / 11
* Python 版本：Python 3.9+

### 2. 源码运行

```powershell
# 1. 克隆仓库并进入目录
git clone https://github.com/XTU-Mathman/doubao-prompt-enhancer.git
cd doubao-prompt-enhancer

# 2. 安装依赖
python -m pip install -r requirements.txt

# 3. 调试运行（带终端日志）
python main.py

# 或无黑框后台静默运行
pythonw main.py
```

启动后，Windows 任务栏右下角系统托盘会出现**蓝白圆角星光图标**，右键菜单支持：
* 查看运行状态
* 一键 **暂停 / 恢复快捷键**（图标同步切换灰/蓝色）
* **退出程序**（安全注销全局热键）

### 3. 打包为独立可执行文件（`.exe`）

直接运行内置脚本：

```powershell
.\build.ps1
```

或手动执行 PyInstaller 打包命令：

```powershell
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --noconsole `
  --icon "assets\app.ico" `
  --name "DoubaoPromptEnhancer" `
  --add-data "shared;shared" `
  --hidden-import "pystray._win32" `
  --hidden-import "PIL._tkinter_finder" `
  main.py
```

打包完成后，可执行文件位于 `dist/DoubaoPromptEnhancer.exe`，双击即可静默运行。

---

## 五、 项目结构

```text
doubao-prompt-enhancer/
├── main.py             # 主控入口：热键/UIA/剪贴板 IO、托盘与多线程协调（业务逻辑已解耦至 enhancer_pipeline.py）
├── enhancer_pipeline.py# v3.5/v3.6 无 GUI 核心增强流水线（校验 -> PII 脱敏 -> L1/L2 -> 后置防代答 -> PII 还原）
├── output_guard.py     # v3.6 输出后置校验器（拦截代答/直接写成品/丢主语，自动触发低温纠偏重试）
├── profile_gate.py     # v3.6 结构化画像前置相关性门控（地域/健康/偏好分栏物理过滤防串味）
├── pii_guard.py        # v3.5 本地 PII 敏感信息自动脱敏与还原（身份证/银行卡/手机号/邮箱不出本机）
├── shared_loader.py    # v3.5 跨端单事实源加载器（兼容源码与 PyInstaller 打包态）
├── shared/             # v3.5/v3.7 跨端唯一事实源（Python 桌面端 / MCP / JS 扩展三端 100% 共享）
│   ├── rules.json      # 12 场景关键词权重表、对象规则、代码过滤与边界配置
│   ├── prompts.json    # 2-shot SYSTEM_PROMPT、12 场景侧重指令、3 种风格与厂商预设
│   └── templates.json  # v3.7 12 场景精简本地模板骨架与动态槽位（零跨端重复）
├── installer/
│   └── setup.iss       # v3.7 Windows Inno Setup 6 安装包脚本（支持桌面图标与自启选项）
├── templates.py        # 本地核心引擎：读取 shared/rules.json，执行边界校验、路由与多形态组装
├── llm_rewriter.py     # 云端改写引擎：OpenAI 兼容接口 + 熔断器 + token 统计
├── config.py           # 配置加载、保存、厂商与风格预设（API Key 自动 DPAPI 加密）
├── secret_store.py     # v2.4 Windows DPAPI 本地密钥加密与自动迁移
├── single_instance.py  # v2.4 Win32 CreateMutexW 全局单实例防多开守卫
├── logger.py           # v2.4 滚动持久化日志（兼容 --noconsole 打包排查）
├── history_store.py    # v2.4 线程安全改写历史记录本地存储（最近 50 条）
├── history_window.py   # v2.4 改写历史可视化面板（搜索 / 双栏对照 / 一键复制）
├── autostart.py        # v2.2 Windows 开机自启动管理（当前用户注册表 Run 项）
├── clipboard_guard.py  # v2.3/v3.3 全格式无损剪贴板快照 + GetClipboardSequenceNumber 事件等待
├── hotkey_manager.py   # v3.3 Win32 原生 RegisterHotKey 无钩子全局热键 + SendInput 组合键发送
├── uia_bridge.py       # v2.3/v3.7 Windows 原生 UIA 直读直写（具名 vtable 常量 + `--probe` 诊断工具）
├── settings_window.py  # 可视化设置中心（双标签页：AI/快捷键/UIA + 背景记忆/风格/自启）
├── onboarding_window.py# v3.2 首次启动 3 步新手引导向导（选风格 -> 选免费本地/AI -> 10 秒试改写）
├── window_guard.py     # 前台窗口检测与切窗 HWND 防误贴保护
├── ui_feedback.py      # 视觉交互层：Pillow 动态托盘图标绘制 + 无焦点圆角 Toast 管理器
├── assets/
│   └── app.ico         # v2.4 多分辨率蓝白星光应用图标
├── scripts/
│   └── generate_icon.py# v2.4 图标生成脚本
├── mcp_server/             # v3.0 标准 MCP Server（JSON-RPC 2.0 over stdio，零新增依赖）
│   ├── __init__.py
│   ├── __main__.py         # `python -m mcp_server` 启动入口
│   ├── handlers.py         # 5 Tools / 3 Resources / 2 Prompts 核心处理器
│   ├── server.py           # JSON-RPC 2.0 分发与纯净 stdio 传输循环
│   └── README.md           # Cursor / Claude Desktop 接入指南
├── extension/              # v3.1 Chrome / Edge 浏览器扩展（Manifest V3，零构建开箱即用）
│   ├── manifest.json       # MV3 清单（豆包及主流网页 AI 自动挂载）
│   ├── background.js       # Service Worker（L1 云端/Ollama + L2 本地规则双引擎）
│   ├── core/               # 引擎核心（配置预设、12 场景本地路由、OpenAI 兼容客户端）
│   ├── content/            # 输入框 DOM 适配器 + Shadow DOM 悬浮按钮与防错覆写守卫
│   ├── popup/              # 三标签可视化弹窗（风格/开关/画像 + AI 接口 + 历史记录）
│   ├── icons/              # 16/32/48/128 PNG 图标
│   └── README.md           # 1 分钟加载安装与隐私权限说明
├── tests/
│   ├── test_core.py          # 核心模块单元测试（标准库 unittest）
│   ├── test_mcp_server.py    # v3.0 MCP 协议单测与真实子进程 stdio 端到端测试
│   ├── test_extension.mjs    # v3.1 浏览器扩展核心引擎、DOM 适配与清单自动化测试（node --test）
│   └── test_extension_e2e.mjs# v3.7 真实 Chrome/Edge (CDP) Shadow DOM 交互与流式零重排 E2E 测试
├── eval/
│   ├── dataset.json        # 58 条评测集（30 标准 + 18 对抗口语 + 10 边界负样本）
│   ├── profile_cases.json  # v2.5 6 条背景记忆防串味专项测试集
│   ├── benchmark.py        # 量化评测脚本（A/B 压缩 / 跨模型随机盲评 / E2E / 防串味）
│   └── report.md           # 最新实测 Benchmark 报告（脱敏）
├── .github/workflows/
│   ├── ci.yml          # v2.4 Push/PR 自动语法检查、单测与本地评测
│   └── release.yml     # v2.4 打 v* Tag 自动构建带图标 .exe 并发布 Release
├── LICENSE             # MIT License
├── requirements.txt    # Python 依赖清单
├── build.ps1           # PyInstaller 单文件打包脚本
├── .gitignore          # Git 忽略配置
└── README.md           # 项目说明文档
```

---

## 六、 v2.x 端云协同双引擎与可视化设置

* **L1 云端 AI 改写**：调用任意 OpenAI 兼容接口（阿里云百炼 / 火山方舟 / DeepSeek / 智谱等）的极速非思考小模型，把短句改写成自然、贴合语境的提问；本地识别出的场景与对象会作为提示一并传给模型。
* **L2 本地规则兜底**：未配置 Key、超时、接口报错或熔断期间，自动降级到 v1.0 本地规则，保证始终可用。
* **熔断器**：连续失败 3 次后冷却 60 秒内直接走本地，避免每次按键都白等超时。
* **可视化设置中心 + 免重启热重载（v2.1）**：右键托盘点击「设置...」即可选择厂商预设、填写 API Key、一键**测试连接**、自定义热键与窗口过滤，点击「保存并生效」立即热重载，无需重启程序。
* **一键还原原话（v2.1）**：改写不满意时按下 `Alt + Z`（可自定义），立即把输入框无损恢复为上一次的原始短句，并允许重新触发改写。
* **个人 / 家庭背景记忆（v2.2）**：在设置中心「背景记忆与偏好」维护长期前提（如所在城市、家人忌口、表达偏好），仅当与当前问题相关时自动融入改写，避免每次重复描述背景。
* **改写风格一键切换（v2.2）**：支持「长辈大白话 / 精简高效 / 详细步骤」3 种风格，托盘二级子菜单与设置中心均可即时切换并热生效。
* **Windows 开机自启动（v2.2）**：托盘菜单一键勾选写入当前用户注册表 `Run` 项（免管理员权限），源码环境优先用 `pythonw.exe` 无黑框静默启动。
* **切窗 HWND 防误贴（v2.3）**：触发瞬间记录前台窗口句柄，改写完成准备回填前再次比对；若期间切窗则取消自动粘贴并将结果留存剪贴板，防止贴错软件。
* **剪贴板全格式无损保护（v2.3）**：使用 Win32 API 备份白名单安全格式（纯文本、截图 `CF_DIB/CF_DIBV5/PNG`、文件列表 `CF_HDROP`、HTML/RTF 富文本），解决 `pyperclip` 覆盖丢失截图/文件的问题。
* **Windows 原生 UIA 直读直写（v2.3）**：零新增依赖调用 `IUIAutomation` COM 直读直写焦点编辑框并做写后读回校验，兼容控件全程零剪贴板操作，不兼容时自动无缝回落（可在设置中心开关 `prefer_uia`）。
* **单实例互斥锁 + 滚动日志 + DPAPI 密钥加密（v2.4）**：`CreateMutexW` 防止双击多开冲突；`RotatingFileHandler` 将运行日志与未捕获异常落盘至 `logs/app.log`（托盘一键打开日志目录）；`config.json` 中的 `api_key` 使用 Windows DPAPI 加密存储（`dpapi:...`）并自动静默迁移旧明文配置。
* **改写历史记录面板（v2.4）**：本地保存最近 50 条原话与改写结果（`history.json`），支持关键词实时搜索、双栏对照、一键复制与删除。
* **开源工程化与 CI/CD（v2.4）**：内置 `MIT LICENSE`、多分辨率蓝白星光 `.ico` 图标、`tests/test_core.py` 单元测试，以及 GitHub Actions CI 自动验证与打 `v*` Tag 自动打包发版。
* **前台窗口检测**：开启「仅在指定窗口激活时响应热键」后，仅豆包窗口激活才响应，杜绝跨软件误触。

### 配置方法
右键点击系统托盘图标 $\rightarrow$ **「设置...（API Key / 快捷键）」** 直接可视化配置；也可手动编辑同目录的 `config.json`（已被 `.gitignore` 忽略，不会泄露 Key）。

```json
{
  "api_key": "你的 Key",
  "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
  "model": "qwen-flash",
  "timeout_sec": 4.0,
  "hotkey": "alt+q",
  "undo_hotkey": "alt+z",
  "only_doubao_window": false
}
```

`api_key` 也可用环境变量 `DOUBAO_ENHANCER_API_KEY` 提供。建议选**非思考模式**的小模型以保证 1~2 秒内返回；火山方舟的 `model` 通常需填写你创建的推理接入点 ID（`ep-...`）。

---

## 七、 量化效果评测（v3.6 Benchmark）

基于 `eval/dataset.json`（58 条：标准正向 30 + 对抗口语 18 + 边界负样本 10）与扩充版 `eval/profile_cases.json`（20 条：10 相关 + 10 强干扰无关）的实测数据（完整报告见 [eval/report.md](eval/report.md)）：

### 1. 核心指标汇总

| 引擎 / 维度 | 成功/准确率 | 平均延迟 | P95 延迟 | 平均输出字数 | 平均 Token | 估算千次成本 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **防误触边界校验**（全量 58 条） | **58/58 (100.0%)** | < 1 ms | < 1 ms | - | 0 | ¥0 |
| **本地路由 · 标准用例**（30 条，v3.6 瘦身版） | **30/30 (100.0%)** | 0.07 ms | 0.05 ms | 95 字 | 0 | ¥0 |
| **本地路由 · 对抗用例**（18 条） | **18/18 (100.0%)** | - | - | - | 0 | ¥0 |
| **云端 AI 改写 v3.6**（`qwen-flash`） | **30/30 (100.0%)** | 609 ms | 738 ms | 55 字 | 284 | ~¥0.10 |

> **质量红线审计（v3.6 2-shot 正向示范 + 后置校验 + 场景化去口癖）**：改写器代答率 **0/30 (0.0%)**（全量 50 条实测输出人工复核同样零代答）｜ 后置校验一次通过 **30/30**（触发低温纠偏重试 0 次）｜ 旧版口癖复读命中 **0/30**。

### 2. Prompt 压缩 A/B 实测（抽样 10 条，同模型 `qwen-flash`）

| Prompt 版本 | 系统提示词字数 | 平均输入 Token | 平均总 Token | 平均延迟 | 估算千次成本 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| v2.2 旧版提示词 | 573 字 | 609 | 661 | 901 ms | ~¥0.170 |
| **v3.6 精简 2-shot 提示词 + 场景指令** | **226 字** | **274** | **319** | **690 ms** | **~¥0.108** |

> 实测降幅：输入 Token **-55.0%**，总 Token **-51.8%**，平均延迟下降 **211 ms**。

### 3. 跨模型随机顺序盲评（独立裁判 `qwen-plus`，20 条，满分 5.0）

> 消除同模型自评偏置与位置偏置：每条样本 3 个候选版本均随机打乱为匿名 `X/Y/Z` 后由独立强模型打分再解码还原。

| 版本 | 意图清晰度 | 无编造忠实度 | 大白话友好度 | 综合均分 |
| :--- | :---: | :---: | :---: | :---: |
| 原始短句 | 2.90 | 5.00 | 3.80 | **3.90** |
| v3.6 瘦身本地规则 | 4.30 | 3.55 | 3.70 | **3.85** |
| **v3.6 AI 改写** | **4.70** | **4.85** | **5.00** | **4.85** |

### 4. 端到端下游首轮回答盲评（目标 `qwen-flash`，裁判 `qwen-plus`，20 条）

| 对比指标 | 原始短句首轮回答 | v3.6 AI 改写后首轮回答 | 胜 / 平 / 负（改写视角） | 非平局胜率（Wilson 95% CI） |
| :--- | :---: | :---: | :---: | :---: |
| 平均得分（满分 5.0） | 4.05 | **4.80** | **16 胜 / 0 平 / 4 负** | **80.0%** (16/20, [58.4%, 91.9%]) |

> 相比 v2.5（8 条，5W/0T/3L，均分 4.00→4.38），v3.6 将 E2E 样本扩大 2.5 倍后，首轮均分提升 **+0.75 分**（4.05→4.80），胜率提升至 **80.0%**（95% 置信区间下界超过 58%，4 条负样本逐条归因见 [eval/report.md](eval/report.md)）。

### 5. 背景记忆防串味与零代答专项评测（`eval/profile_cases.json`，20 条）

* **相关问题自然融入（且不串入无关项、无代答）**：**9/10 (90.0%)**（唯一未命中关键词项 `prof_rel_08` 实际已融入“避开高糖高油的坑”，语义相关但未字面命中 `血糖/低糖/无糖`）；
* **无关问题零串味（且无代答）**：**10/10 (100.0%)**（较 v2.5 的 2/3 [66.7%] 提升至 **100%**，历史翻车项“红烧肉怎么做不腻”与“补办身份证”均彻底零串味）；
* **改写器代答红线违规数**：**0/20 (100.0% 无代答)**。

```powershell
# 复现本地零网络评测（不覆盖 eval/report.md）
python eval/benchmark.py --mode local
# 复现完整 v3.6 云端评测
python eval/benchmark.py --mode full --limit 30 --ab-prompt --ab-limit 10 `
  --judge --judge-model qwen-plus --judge-limit 20 --e2e --e2e-limit 20 --profile-eval
```

---

## 八、 v3.0 标准 MCP Server 能力层

从「Windows 桌面伴生外挂」演进为可复用的 **标准 MCP（Model Context Protocol）能力服务**（详见 [mcp_server/README.md](mcp_server/README.md)）：

* **零新增依赖**：纯 Python 标准库实现 JSON-RPC 2.0 over stdio 协议栈，运行日志严格隔离至 `stderr`，`stdout` 纯净输出协议帧；
* **三大标准原语全覆盖**：
  * **5 个 Tools**：`enhance_prompt`（支持 `auto`/`local`/`llm` 双引擎降级）、`classify_intent`、`get_user_profile`（脱敏）、`update_user_profile`、`search_rewrite_history`；
  * **3 个 Resources**：`doubao-enhancer://profile`、`doubao-enhancer://scenes`、`doubao-enhancer://history/recent`；
  * **2 个 Prompts**：`enhance_for_elders`、`rewrite_with_style`。

### Cursor / Claude Desktop / 通用 MCP 客户端接入示例

```json
{
  "mcpServers": {
    "doubao-prompt-enhancer": {
      "command": "python",
      "args": ["-m", "mcp_server"],
      "cwd": "C:/Users/ASUS/Desktop/ku/实习/doubao-prompt-enhancer",
      "env": {
        "PYTHONUTF8": "1"
      }
    }
  }
}
```

---

## 九、 v3.1 Chrome / Edge 浏览器扩展（Manifest V3）

面向网页版豆包（`doubao.com`）与主流网页 AI（DeepSeek / Kimi / 文心一言 / 通义千问 / ChatGPT / Claude / Gemini）推出 **零构建依赖 Manifest V3 浏览器扩展**（详见 [extension/README.md](extension/README.md)）：

* **零安装 `.exe`、零剪贴板触碰、零快捷键记忆负担**：在网页聊天框右上方自动悬浮 Shadow DOM 隔离的 **「✨ 一键优化」** 与 **「↩ 撤回」** 胶囊按钮，同样支持 `Alt + Q` / `Alt + Z` 页内热键；
* **多框架输入框适配 + 防错覆写守卫**：兼容 React/Vue `<textarea>` 与 ProseMirror/Lexical/Slate `contenteditable` 编辑器；等待 AI 返回期间若用户已发送或修改原内容，自动中止覆写并将结果存入历史记录；
* **双引擎与桌面端能力对齐**：完整复用 v2.5 精简版 `SYSTEM_PROMPT`、连续失败熔断器、12 场景本地规则兜底、3 种改写风格、个人背景记忆、本地 Ollama 免 Key 接入与最近 50 条历史检索。

### 1 分钟体验
打开 `chrome://extensions/` 或 `edge://extensions/` $\rightarrow$ 开启**开发者模式** $\rightarrow$ 点击**「加载已解压的扩展程序」**并选择 `extension/` 目录（或在 [Releases 页面](https://github.com/XTU-Mathman/doubao-prompt-enhancer/releases/latest) 下载 `DoubaoPromptEnhancer-Extension.zip` 解压后加载）。

---

## 十、 演进历程与后续规划（Roadmap）

* **v1.0（已完成）**：纯本地零 API 伴生插件。
* **v2.0（已完成）**：端云协同双引擎、熔断降级、前台窗口检测。
* **v2.1（已完成）**：可视化设置窗口、一键测试连接、配置免重启热重载、`Alt + Z` 一键还原原话与自定义快捷键。
* **v2.2（已完成）**：个人/家庭背景记忆（User Profile）、3 种改写风格一键切换、Windows 开机自启动与自动化量化评测体系（`eval/`）。
* **v2.3（已完成）**：切窗 HWND 防误贴保护、全格式剪贴板无损快照保护（文本/截图/文件/富文本）、Windows 原生 UIA 直读直写（含写后校验与自动回落）。
* **v2.4（已完成）**：单实例互斥锁、滚动日志落盘、API Key 本地 DPAPI 加密与自动迁移、改写历史记录面板、自定义 `.ico` 图标、`MIT LICENSE`、`unittest` 套件与 GitHub Actions CI/CD。
* **v2.5（已完成）**：Prompt 精简压缩（总 Token **-46.5%**、平均延迟 **702 ms**）、58 条对抗与边界测试集、独立强模型 `qwen-plus` 随机顺序盲评、端到端下游首轮回答胜率评测与背景记忆防串味专项评测。
* **v3.0（已完成）**：标准 MCP Server 能力层（JSON-RPC 2.0 over stdio，暴露 5 Tools / 3 Resources / 2 Prompts，支持 Cursor / Claude Desktop 等任意 MCP 客户端直接接入）。
* **v3.1（已完成）**：Chrome / Edge 浏览器扩展（Manifest V3），在豆包等主流网页 AI 输入框旁提供 Shadow DOM「✨ 一键优化」/「↩ 撤回」悬浮按钮、多框架 DOM 适配、双引擎降级与三标签弹窗设置/历史管理。
* **v3.2（已完成）**：产品留存与交互体验升级——桌面端与浏览器扩展双端 **首次启动 3 步新手引导向导**（零配置现场 10 秒对比体验）、扩展端 **多轮追问上下文感知**（自动识别“那它多少钱”等指代追问并只读衔接上文）、**低打扰可预测改写预览气泡**（`Enter` 确认替换 / 换个说法 / `Esc` 保持原话）以及 `ResizeObserver` 流式输出防重排性能优化。
* **v3.3（已完成）**：桌面端底层性能与安全升级——彻底移除 `keyboard` 低级全局键盘钩子（`WH_KEYBOARD_LL`），自研纯 `ctypes` Win32 原生 `RegisterHotKey` + `SendInput` 无钩子热键管理器（降低杀软误报并减少依赖），并以 `GetClipboardSequenceNumber()` 事件轮询与 `GetAsyncKeyState` 修饰键松开检测取代剪贴板链路固定长 `sleep`。
* **v3.4（已完成）**：浏览器扩展真站体验与商店合规升级——8 大主流 AI 站点精准选择器与避让适配表（`site_profiles.js`）、可拖拽悬浮胶囊按站点记忆偏移（双击/一键重置）、`ResizeObserver + IntersectionObserver + 滚动容器过滤` 流式零重排优化，以及 `host_permissions` 收敛为内置厂商白名单 + `optional_host_permissions` 单域名按需动态授权。
* **v3.5（已完成）**：隐私安全与跨端架构收口升级——双端 **本地 PII 敏感信息脱敏与无损还原中间件**（身份证/银行卡/手机号/邮箱永不发往云端与日志）、**非 HTTPS 明文远端地址强拦截与隐私模式透明审计栏**、抽取 `shared/rules.json` + `shared/prompts.json` **跨端单事实源**（`scripts/sync_shared.py --check` 纳入 CI 防漂移），以及拆分无 GUI 依赖的 `enhancer_pipeline.py` 实现主控与核心业务解耦。
* **v3.6（已完成）**：核心改写效果与评测体系闭环升级——新增双端 **输出后置校验器**（`output_guard.py/.js`，拦截代答/直接写成品/丢主语并低温纠偏重试，全量 50 条实测零代答）、**结构化画像前置相关性门控**（`profile_gate.py/.js`，无关项零串味 **10/10**）、**2-shot 正向示范精简 Prompt + 12 场景侧重指令**（消除口癖复读与粉红大象效应，总 Token **-51.8%**、平均延迟 **609 ms**）、本地兜底模板瘦身（**160 → 95 字**），并将评测扩大至 **20 条随机顺序盲评（AI 4.85/5.0）+ 20 条 E2E 胜率（16胜/0平/4负，均分 4.05→4.80，Wilson 95% CI [58.4%, 91.9%]）** 与负样本逐条归因。
* **v3.7（已完成）**：跨端完全单源、真实浏览器 E2E 与商店上架就绪升级——抽取 `shared/templates.json` 实现 12 场景本地模板 **100% 零重复单事实源**；修复 `adv_10` 误判使对抗路由达 **18/18 (100.0%)**；`uia_bridge.py` 全部 COM vtable 槽位具名化并新增 `--probe` 焦点控件诊断工具；新增零依赖 **真实 Chrome/Edge (CDP) E2E 测试**（验证 Shadow DOM、预览气泡、撤回、富文本与流式零重排）；配套 [extension/PRIVACY.md](extension/PRIVACY.md)、[extension/STORE_LISTING.md](extension/STORE_LISTING.md) 与 Inno Setup 安装脚本 [installer/setup.iss](installer/setup.iss)。
* **后续规划**：探索跨厂商异构裁判交叉验证（如 DeepSeek 评 Qwen）、Cloudflare Worker 免 Key 免费体验网关与真用户小样本迭代记录。
