# Doubao Prompt Enhancer · MCP Server（v3.0）

基于标准 **MCP（Model Context Protocol，JSON-RPC 2.0 over stdio）** 协议，零新增第三方依赖，将本项目的核心能力开放给 Cursor、Claude Desktop 及任意支持 MCP 的 AI 客户端。

## 暴露的标准能力

### 1. Tools（5 个）
| 工具名 | 说明 |
| :--- | :--- |
| `enhance_prompt` | 将口语短句增强为清晰提问（支持 `engine: auto / local / llm`、风格切换与按需融入背景记忆） |
| `classify_intent` | 纯本地 0ms 意图路由（12 类生活场景）与边界防误触检查 |
| `get_user_profile` | 读取脱敏后的个人背景记忆、默认风格与引擎状态（**绝不暴露 API Key**） |
| `update_user_profile` | 更新并持久化个人背景记忆、启用开关与默认改写风格 |
| `search_rewrite_history` | 按关键词检索本地改写历史记录 |

### 2. Resources（3 个）
* `doubao-enhancer://profile` — 脱敏后的用户画像与偏好
* `doubao-enhancer://scenes` — 12 类细分生活场景与 3 档风格目录
* `doubao-enhancer://history/recent` — 最近 20 条本地改写历史

### 3. Prompts（2 个）
* `enhance_for_elders` — 生成面向长辈与泛大众的大白话增强提问
* `rewrite_with_style` — 按指定风格（`plain` / `concise` / `detailed`）生成增强提问

---

## 快速接入（Cursor / Claude Desktop / 通用 MCP 客户端）

在客户端的 MCP 配置文件中加入以下条目（将 `cwd` 替换为你的本地仓库路径）：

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

### 说明与安全保障
* **云端 API Key**：自动复用同目录经 Windows DPAPI 加密的 `config.json`；也可在上方 `env` 中临时传入 `DOUBAO_ENHANCER_API_KEY`。未配置 Key 时 `engine="auto"` 自动走纯本地 12 场景路由。
* **协议通道纯净**：全部运行日志定向输出至 `stderr`，`stdout` 严格仅输出单行 UTF-8 JSON-RPC 2.0 消息。
* **敏感信息隔离**：所有 Tools 与 Resources 返回均经过脱敏处理，绝不返回 `api_key`。
