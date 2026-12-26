"""
Doubao Prompt Enhancer - 标准 MCP (Model Context Protocol) Server（v3.0）

基于 JSON-RPC 2.0 over stdio，零新增第三方依赖，暴露：
- 5 个 Tools: enhance_prompt / classify_intent / get_user_profile / update_user_profile / search_rewrite_history
- 3 个 Resources: doubao-enhancer://profile / scenes / history/recent
- 2 个 Prompts: enhance_for_elders / rewrite_with_style
"""

SERVER_NAME = "doubao-prompt-enhancer"
SERVER_VERSION = "3.0.0"
PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26")
