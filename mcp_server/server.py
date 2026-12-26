"""
Doubao Prompt Enhancer 标准 MCP Server（JSON-RPC 2.0 over stdio）。

严格遵循 MCP stdio 传输规范：
- stdin/stdout 仅传输单行 UTF-8 JSON-RPC 2.0 消息（换行分隔）
- 所有运行日志统一输出到 stderr，绝不污染 stdout 协议通道
"""

import json
import logging
import os
import sys
from typing import Any, Dict, Optional, TextIO

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from mcp_server import (  # noqa: E402
    PROTOCOL_VERSION,
    SERVER_NAME,
    SERVER_VERSION,
    SUPPORTED_PROTOCOL_VERSIONS,
)
from mcp_server.handlers import (  # noqa: E402
    PROMPTS_LIST,
    RESOURCES_LIST,
    TOOLS_SCHEMA,
    InvalidParamsError,
    MCPHandlers,
)

# 标准 JSON-RPC 2.0 错误码
ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_INTERNAL = -32603

_logger = logging.getLogger("doubao_enhancer.mcp")


def _configure_stderr_logging() -> None:
    """将全部 doubao_enhancer 日志定向到 stderr，确保 stdout 100% 纯净。"""
    root_app_logger = logging.getLogger("doubao_enhancer")
    root_app_logger.setLevel(logging.INFO)
    root_app_logger.propagate = False
    for handler in list(root_app_logger.handlers):
        root_app_logger.removeHandler(handler)
    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] [MCP] %(message)s", datefmt="%H:%M:%S")
    )
    root_app_logger.addHandler(stderr_handler)


def _ok_response(req_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _err_response(req_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


class MCPServer:
    """标准 MCP JSON-RPC 2.0 协议分发器与 stdio 服务循环。"""

    def __init__(self, handlers: Optional[MCPHandlers] = None) -> None:
        self.handlers = handlers if handlers is not None else MCPHandlers()

    def handle_message(self, msg: Any) -> Optional[Dict[str, Any]]:
        """处理单条已解析的 JSON-RPC 消息。通知消息返回 None。"""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            req_id = msg.get("id") if isinstance(msg, dict) else None
            return _err_response(req_id, ERR_INVALID_REQUEST, "Invalid JSON-RPC 2.0 request")

        method = msg.get("method")
        if not isinstance(method, str) or not method:
            return _err_response(msg.get("id"), ERR_INVALID_REQUEST, "Missing method")

        is_notification = "id" not in msg
        req_id = msg.get("id")
        params = msg.get("params")
        if params is None:
            params = {}
        elif not isinstance(params, dict):
            if is_notification:
                return None
            return _err_response(req_id, ERR_INVALID_PARAMS, "Params must be a JSON object")

        # 通知类消息无需响应
        if is_notification or method.startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                client_ver = str(params.get("protocolVersion") or PROTOCOL_VERSION)
                chosen_ver = (
                    client_ver if client_ver in SUPPORTED_PROTOCOL_VERSIONS else PROTOCOL_VERSION
                )
                return _ok_response(
                    req_id,
                    {
                        "protocolVersion": chosen_ver,
                        "capabilities": {
                            "tools": {"listChanged": False},
                            "resources": {"subscribe": False, "listChanged": False},
                            "prompts": {"listChanged": False},
                        },
                        "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    },
                )

            if method == "ping":
                return _ok_response(req_id, {})

            if method == "tools/list":
                return _ok_response(req_id, {"tools": TOOLS_SCHEMA})

            if method == "tools/call":
                tool_name = params.get("name")
                if not isinstance(tool_name, str) or not tool_name:
                    raise InvalidParamsError("缺少工具名称 `name`")
                result = self.handlers.call_tool(tool_name, params.get("arguments"))
                return _ok_response(req_id, result)

            if method == "resources/list":
                return _ok_response(req_id, {"resources": RESOURCES_LIST})

            if method == "resources/read":
                uri = params.get("uri")
                if not isinstance(uri, str) or not uri:
                    raise InvalidParamsError("缺少资源地址 `uri`")
                result = self.handlers.read_resource(uri)
                return _ok_response(req_id, result)

            if method == "prompts/list":
                return _ok_response(req_id, {"prompts": PROMPTS_LIST})

            if method == "prompts/get":
                prompt_name = params.get("name")
                if not isinstance(prompt_name, str) or not prompt_name:
                    raise InvalidParamsError("缺少 Prompt 名称 `name`")
                result = self.handlers.get_prompt(prompt_name, params.get("arguments"))
                return _ok_response(req_id, result)

            return _err_response(req_id, ERR_METHOD_NOT_FOUND, f"Method not found: {method}")

        except InvalidParamsError as exc:
            return _err_response(req_id, ERR_INVALID_PARAMS, str(exc))
        except Exception as exc:
            _logger.exception(f"处理方法 {method} 发生内部异常")
            return _err_response(req_id, ERR_INTERNAL, f"Internal error: {exc}")

    def handle_line(self, line: str) -> Optional[str]:
        """解析单行 JSON-RPC 输入，返回单行 JSON-RPC 响应或 None。"""
        stripped = line.strip()
        if not stripped:
            return None
        try:
            msg = json.loads(stripped)
        except json.JSONDecodeError as exc:
            resp = _err_response(None, ERR_PARSE, f"Parse error: {exc}")
            return json.dumps(resp, ensure_ascii=False)

        resp = self.handle_message(msg)
        if resp is None:
            return None
        return json.dumps(resp, ensure_ascii=False)

    def serve_stdio(
        self, stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None
    ) -> None:
        """启动标准 stdio 循环，直到 stdin 关闭。"""
        in_stream = stdin if stdin is not None else sys.stdin
        out_stream = stdout if stdout is not None else sys.stdout

        for stream in (in_stream, out_stream, sys.stderr):
            if hasattr(stream, "reconfigure"):
                try:
                    stream.reconfigure(encoding="utf-8", errors="replace")
                except Exception:
                    pass

        _logger.info(f"{SERVER_NAME} v{SERVER_VERSION} MCP stdio 服务已就绪")
        for line in in_stream:
            reply = self.handle_line(line)
            if reply is not None:
                out_stream.write(reply + "\n")
                out_stream.flush()


def main() -> None:
    _configure_stderr_logging()
    MCPServer().serve_stdio()


if __name__ == "__main__":
    main()
