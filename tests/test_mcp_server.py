"""
v3.0 MCP Server 单元测试与真实子进程 stdio 端到端集成测试。
全部使用临时配置与临时历史文件隔离，绝不触碰真实 config.json / history.json。
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config  # noqa: E402
import secret_store  # noqa: E402
from mcp_server import SERVER_NAME, SERVER_VERSION  # noqa: E402
from mcp_server.handlers import MCPHandlers  # noqa: E402
from mcp_server.server import (  # noqa: E402
    ERR_INVALID_PARAMS,
    ERR_METHOD_NOT_FOUND,
    ERR_PARSE,
    MCPServer,
)


class _FakeRewriterOK:
    def __init__(self, cfg):
        self.configured = bool(cfg.get("api_key"))
        self.model = cfg.get("model", "demo")

    def rewrite_with_meta(self, text, scene_name="", tags=None, style=None, user_profile=None):
        return (
            f"改写后({style}): {text}，请先给结论。",
            {"latency_ms": 123.4, "total_tokens": 180, "model": self.model},
        )


class _FakeRewriterFail:
    def __init__(self, cfg):
        self.configured = True

    def rewrite_with_meta(self, *args, **kwargs):
        raise RuntimeError("simulated timeout")


class TestMCPProtocolAndHandlers(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.cfg_path = os.path.join(self._td.name, "config.json")
        self.hist_path = os.path.join(self._td.name, "history.json")
        self._secret_key = "sk-super-secret-must-never-leak"

        with mock.patch.object(config, "get_config_path", return_value=self.cfg_path):
            config.save_config(
                {
                    "api_key": self._secret_key,
                    "model": "qwen-flash",
                    "style": "plain",
                    "profile_enabled": True,
                    "user_profile": "所在城市：长沙\n家里老人有高血糖",
                }
            )

    def tearDown(self):
        self._td.cleanup()

    def _make_server(self, rewriter_factory=_FakeRewriterOK) -> MCPServer:
        def _load():
            with mock.patch.object(config, "get_config_path", return_value=self.cfg_path), mock.patch.dict(
                os.environ, {}, clear=False
            ):
                os.environ.pop("DOUBAO_ENHANCER_API_KEY", None)
                return config.load_config()

        def _save(new_cfg):
            with mock.patch.object(config, "get_config_path", return_value=self.cfg_path):
                return config.save_config(new_cfg)

        handlers = MCPHandlers(
            config_loader=_load,
            config_saver=_save,
            history_path=self.hist_path,
            rewriter_factory=rewriter_factory,
        )
        return MCPServer(handlers=handlers)

    def test_handshake_ping_and_errors(self):
        srv = self._make_server()
        init_resp = srv.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}
        )
        self.assertEqual(init_resp["id"], 1)
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], SERVER_NAME)
        self.assertEqual(init_resp["result"]["serverInfo"]["version"], SERVER_VERSION)
        self.assertIn("tools", init_resp["result"]["capabilities"])
        self.assertIn("resources", init_resp["result"]["capabilities"])
        self.assertIn("prompts", init_resp["result"]["capabilities"])

        # Notification yields no response
        self.assertIsNone(
            srv.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"})
        )

        # Ping
        ping_resp = srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        self.assertEqual(ping_resp["result"], {})

        # Unknown method -> -32601
        err_method = srv.handle_message({"jsonrpc": "2.0", "id": 3, "method": "foo/bar"})
        self.assertEqual(err_method["error"]["code"], ERR_METHOD_NOT_FOUND)

        # Parse error -> -32700
        err_parse = json.loads(srv.handle_line("{bad json"))
        self.assertEqual(err_parse["error"]["code"], ERR_PARSE)

        # Invalid params -> -32602
        err_params = srv.handle_message(
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "enhance_prompt", "arguments": {}}}
        )
        self.assertEqual(err_params["error"]["code"], ERR_INVALID_PARAMS)

    def test_all_five_tools_and_sanitization(self):
        srv = self._make_server(_FakeRewriterOK)

        # tools/list exposes 5 tools
        tl = srv.handle_message({"jsonrpc": "2.0", "id": 10, "method": "tools/list"})
        tool_names = [t["name"] for t in tl["result"]["tools"]]
        self.assertEqual(
            tool_names,
            [
                "enhance_prompt",
                "classify_intent",
                "get_user_profile",
                "update_user_profile",
                "search_rewrite_history",
            ],
        )

        # 1. enhance_prompt (local)
        r_local = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {
                    "name": "enhance_prompt",
                    "arguments": {"text": "我妈血糖高能吃西瓜吗", "engine": "local", "style": "concise"},
                },
            }
        )
        self.assertFalse(r_local["result"]["isError"])
        d_local = json.loads(r_local["result"]["content"][0]["text"])
        self.assertFalse(d_local["skipped"])
        self.assertEqual(d_local["scene_id"], "health_diet")
        self.assertEqual(d_local["engine_used"], "local")
        self.assertIn("简短精炼", d_local["enhanced_text"])

        # 1b. enhance_prompt (boundary skip)
        r_skip = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 12,
                "method": "tools/call",
                "params": {"name": "enhance_prompt", "arguments": {"text": "def f(): pass"}},
            }
        )
        d_skip = json.loads(r_skip["result"]["content"][0]["text"])
        self.assertTrue(d_skip["skipped"])

        # 1c. enhance_prompt (auto -> fake LLM ok)
        r_llm = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 13,
                "method": "tools/call",
                "params": {"name": "enhance_prompt", "arguments": {"text": "异地就医怎么办理", "engine": "auto"}},
            }
        )
        d_llm = json.loads(r_llm["result"]["content"][0]["text"])
        self.assertTrue(d_llm["engine_used"].startswith("llm:"))
        self.assertEqual(d_llm["tokens"], 180)

        # 1d. enhance_prompt (auto fallback when LLM fails)
        srv_fail = self._make_server(_FakeRewriterFail)
        r_fb = srv_fail.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 14,
                "method": "tools/call",
                "params": {"name": "enhance_prompt", "arguments": {"text": "红烧肉怎么做好吃", "engine": "auto"}},
            }
        )
        d_fb = json.loads(r_fb["result"]["content"][0]["text"])
        self.assertEqual(d_fb["engine_used"], "local_fallback")
        self.assertIn("simulated timeout", d_fb["fallback_reason"])

        # 2. classify_intent
        r_cls = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 15,
                "method": "tools/call",
                "params": {"name": "classify_intent", "arguments": {"text": "教我爸微信字体怎么调大"}},
            }
        )
        d_cls = json.loads(r_cls["result"]["content"][0]["text"])
        self.assertTrue(d_cls["should_enhance"])
        self.assertEqual(d_cls["scene_id"], "howto_device")

        # 3. get_user_profile MUST NOT leak api_key
        r_prof = srv.handle_message(
            {"jsonrpc": "2.0", "id": 16, "method": "tools/call", "params": {"name": "get_user_profile"}}
        )
        raw_prof_text = r_prof["result"]["content"][0]["text"]
        self.assertNotIn(self._secret_key, raw_prof_text)
        self.assertNotIn("api_key", raw_prof_text)
        d_prof = json.loads(raw_prof_text)
        self.assertTrue(d_prof["llm_configured"])
        self.assertEqual(d_prof["style"], "plain")

        # 4. update_user_profile persists and preserves encrypted api_key
        r_upd = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 17,
                "method": "tools/call",
                "params": {
                    "name": "update_user_profile",
                    "arguments": {"style": "detailed", "user_profile": "所在城市：武汉"},
                },
            }
        )
        self.assertNotIn(self._secret_key, r_upd["result"]["content"][0]["text"])
        d_upd = json.loads(r_upd["result"]["content"][0]["text"])
        self.assertTrue(d_upd["updated"])
        self.assertEqual(d_upd["style"], "detailed")
        if sys.platform == "win32":
            with open(self.cfg_path, "r", encoding="utf-8") as f:
                disk = json.load(f)
            self.assertTrue(secret_store.is_encrypted(disk["api_key"]))
            self.assertEqual(secret_store.unprotect_secret(disk["api_key"]), self._secret_key)

        # 5. search_rewrite_history
        r_hist = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 18,
                "method": "tools/call",
                "params": {"name": "search_rewrite_history", "arguments": {"keyword": "西瓜", "limit": 5}},
            }
        )
        d_hist = json.loads(r_hist["result"]["content"][0]["text"])
        self.assertGreaterEqual(d_hist["total"], 1)
        self.assertIn("西瓜", d_hist["items"][0]["original"])

    def test_resources_and_prompts(self):
        srv = self._make_server()
        rl = srv.handle_message({"jsonrpc": "2.0", "id": 20, "method": "resources/list"})
        uris = [r["uri"] for r in rl["result"]["resources"]]
        self.assertEqual(
            uris,
            [
                "doubao-enhancer://profile",
                "doubao-enhancer://scenes",
                "doubao-enhancer://history/recent",
            ],
        )

        for idx, uri in enumerate(uris, start=21):
            rr = srv.handle_message(
                {"jsonrpc": "2.0", "id": idx, "method": "resources/read", "params": {"uri": uri}}
            )
            txt = rr["result"]["contents"][0]["text"]
            self.assertNotIn(self._secret_key, txt)
            json.loads(txt)  # Must be valid JSON

        pl = srv.handle_message({"jsonrpc": "2.0", "id": 30, "method": "prompts/list"})
        pnames = [p["name"] for p in pl["result"]["prompts"]]
        self.assertEqual(pnames, ["enhance_for_elders", "rewrite_with_style"])

        pg = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 31,
                "method": "prompts/get",
                "params": {"name": "rewrite_with_style", "arguments": {"query": "红烧肉怎么做", "style": "detailed"}},
            }
        )
        msg_text = pg["result"]["messages"][0]["content"]["text"]
        self.assertIn("红烧肉", msg_text)
        self.assertIn("详细分步", msg_text)


class TestMCPSubprocessStdioE2E(unittest.TestCase):
    def test_real_subprocess_stdio_roundtrip(self):
        """端到端启动 `python -m mcp_server`，验证纯净单行 JSON-RPC stdio 通信。"""
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "enhance_prompt",
                    "arguments": {
                        "text": "我妈血糖高能吃西瓜吗",
                        "engine": "local",
                        "save_history": False,
                    },
                },
            },
        ]
        stdin_payload = "\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n"

        proc = subprocess.Popen(
            [sys.executable, "-m", "mcp_server"],
            cwd=PROJECT_ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        stdout_data, stderr_data = proc.communicate(stdin_payload, timeout=15)
        self.assertEqual(proc.returncode, 0, f"stderr={stderr_data}")

        # stdout 每一行都必须是严格合法的 JSON-RPC 2.0 响应（零日志污染）
        lines = [line for line in stdout_data.splitlines() if line.strip()]
        self.assertEqual(len(lines), 3, f"unexpected stdout lines: {lines!r}")
        responses = [json.loads(line) for line in lines]

        self.assertEqual(responses[0]["id"], 1)
        self.assertEqual(responses[0]["result"]["serverInfo"]["name"], SERVER_NAME)
        self.assertEqual(responses[1]["id"], 2)
        self.assertEqual(len(responses[1]["result"]["tools"]), 5)
        self.assertEqual(responses[2]["id"], 3)
        payload = json.loads(responses[2]["result"]["content"][0]["text"])
        self.assertEqual(payload["scene_id"], "health_diet")
        self.assertEqual(payload["engine_used"], "local")


if __name__ == "__main__":
    unittest.main()
