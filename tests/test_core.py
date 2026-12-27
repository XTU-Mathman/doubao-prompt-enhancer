"""
Doubao Prompt Enhancer 核心单元测试套件（标准库 unittest，CI 可无头直接运行）
"""

import ctypes
import io
import json
import os
import sys
import tempfile
import types
import unittest
import urllib.error
import urllib.request
from ctypes import wintypes
from unittest import mock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import autostart  # noqa: E402
import clipboard_guard as cg  # noqa: E402
import config  # noqa: E402
import history_store  # noqa: E402
import llm_rewriter  # noqa: E402
import logger as app_logger  # noqa: E402
import secret_store  # noqa: E402
import single_instance  # noqa: E402
import templates  # noqa: E402
import uia_bridge  # noqa: E402
import window_guard  # noqa: E402


class TestSecretStoreAndConfig(unittest.TestCase):
    def test_dpapi_roundtrip(self):
        if sys.platform != "win32":
            self.skipTest("DPAPI only available on Windows")
        raw = "sk-demo-key-123456-中文测试"
        enc = secret_store.protect_secret(raw)
        self.assertTrue(secret_store.is_encrypted(enc))
        self.assertNotIn(raw, enc)
        self.assertEqual(secret_store.protect_secret(enc), enc)
        self.assertEqual(secret_store.unprotect_secret(enc), raw)
        self.assertEqual(secret_store.unprotect_secret("plain-key"), "plain-key")
        self.assertEqual(secret_store.protect_secret(""), "")

    def test_config_normalize_and_migration(self):
        norm = config._normalize_config(
            {
                "style": "INVALID",
                "profile_enabled": 1,
                "user_profile": "  " + "字" * 400,
                "auto_start": True,
                "prefer_uia": False,
                "hotkey": " CTRL+SHIFT+Q ",
                "undo_hotkey": "",
                "timeout_sec": "bad",
                "window_title_keywords": "豆包，微信",
            }
        )
        self.assertEqual(norm["style"], "plain")
        self.assertTrue(norm["profile_enabled"])
        self.assertEqual(len(norm["user_profile"]), config.MAX_PROFILE_LENGTH)
        self.assertTrue(norm["auto_start"])
        self.assertFalse(norm["prefer_uia"])
        self.assertEqual(norm["hotkey"], "ctrl+shift+q")
        self.assertEqual(norm["undo_hotkey"], "alt+z")
        self.assertEqual(norm["timeout_sec"], 4.0)
        self.assertEqual(norm["window_title_keywords"], ["豆包", "微信"])

        with tempfile.TemporaryDirectory() as td:
            cfg_path = os.path.join(td, "config.json")
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump({"api_key": "sk-legacy-plain"}, f)

            with mock.patch.object(config, "get_config_path", return_value=cfg_path), mock.patch.dict(
                os.environ, {}, clear=False
            ):
                os.environ.pop("DOUBAO_ENHANCER_API_KEY", None)
                loaded = config.load_config()
                self.assertEqual(loaded["api_key"], "sk-legacy-plain")
                # 老用户已有 API Key 时静默标记 onboarding_completed=True，不反复弹窗打扰
                self.assertTrue(loaded["onboarding_completed"])

                if sys.platform == "win32":
                    with open(cfg_path, "r", encoding="utf-8") as f:
                        disk_data = json.load(f)
                    self.assertTrue(secret_store.is_encrypted(disk_data["api_key"]))
                    self.assertNotEqual(disk_data["api_key"], "sk-legacy-plain")

                # Re-save keeps returned dict plaintext while encrypting on disk
                saved = config.save_config({**loaded, "api_key": "sk-new-secret"})
                self.assertEqual(saved["api_key"], "sk-new-secret")
                if sys.platform == "win32":
                    with open(cfg_path, "r", encoding="utf-8") as f:
                        disk_data2 = json.load(f)
                    self.assertTrue(secret_store.is_encrypted(disk_data2["api_key"]))
                    self.assertEqual(secret_store.unprotect_secret(disk_data2["api_key"]), "sk-new-secret")


class TestTemplatesAndLLM(unittest.TestCase):
    def test_boundaries_and_routing(self):
        self.assertFalse(templates.should_enhance("")[0])
        self.assertFalse(templates.should_enhance("好")[0])
        self.assertFalse(templates.should_enhance("字" * 121)[0])
        self.assertFalse(templates.should_enhance("def foo(): return 1")[0])
        self.assertFalse(templates.should_enhance("<div>hi</div>")[0])
        self.assertFalse(templates.should_enhance("问题\n[原问:abc]")[0])

        ok, _ = templates.should_enhance("我妈血糖高能吃西瓜吗")
        self.assertTrue(ok)
        enhanced, scene_id, _, tags = templates.build_enhanced_prompt(
            "我妈血糖高能吃西瓜吗", style="concise", user_profile="所在城市：长沙\n老人有高血糖"
        )
        self.assertEqual(scene_id, "health_diet")
        self.assertIn("长辈/老人", tags)
        self.assertIn("简短精炼", enhanced)
        # v3.6 画像前置门控：饮食问题保留健康背景，过滤无关城市背景
        self.assertIn("补充背景：老人有高血糖。", enhanced)
        self.assertNotIn("长沙", enhanced)

    def test_llm_rewrite_with_meta_and_breaker(self):
        captured = {}

        class FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_ok(req, timeout=None):
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return FakeResp(
                json.dumps(
                    {
                        "choices": [{"message": {"content": "“我妈血糖高，能吃西瓜吗？”"}}],
                        "usage": {"prompt_tokens": 110, "completion_tokens": 20, "total_tokens": 130},
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
            )

        rw = llm_rewriter.LLMRewriter(
            {
                "llm_enabled": True,
                "api_key": "test",
                "base_url": "https://example.invalid/v1",
                "model": "demo-model",
                "style": "detailed",
                "profile_enabled": True,
                "user_profile": "老人有高血糖",
                "breaker_fail_threshold": 2,
                "breaker_cooldown_sec": 30,
            }
        )
        with mock.patch.object(urllib.request, "urlopen", side_effect=fake_ok):
            out, meta = rw.rewrite_with_meta(
                "我妈血糖高能吃西瓜吗",
                "饮食忌口",
                ["长辈/老人"],
                context="上一轮在讨论低糖水果选择",
            )
        self.assertEqual(out, "我妈血糖高，能吃西瓜吗？")
        self.assertEqual(meta["total_tokens"], 130)
        self.assertEqual(meta["style"], "detailed")
        user_msg = captured["body"]["messages"][1]["content"]
        self.assertIn("详细步骤", user_msg)
        self.assertIn("老人有高血糖", user_msg)
        self.assertIn("上文(仅补全代词指代，勿复述回答):上一轮在讨论低糖水果选择", user_msg)

        def fake_err(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)

        with mock.patch.object(urllib.request, "urlopen", side_effect=fake_err):
            with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
                rw.rewrite("a")
            with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
                rw.rewrite("b")
            with self.assertRaisesRegex(RuntimeError, "熔断冷却中"):
                rw.rewrite("c")


class TestHistoryAndLogger(unittest.TestCase):
    def test_history_crud_and_limit(self):
        with tempfile.TemporaryDirectory() as td:
            hp = os.path.join(td, "history.json")
            self.assertEqual(history_store.load_history(hp), [])
            first = history_store.append_history("原话1", "改写1", "饮食忌口", "AI 改写", "长辈大白话", "UIA->UIA", hp)
            second = history_store.append_history("借钱怎么拒", "请帮我委婉拒绝", "高情商话术", "本地规则", "精简高效", "剪贴板->剪贴板", hp)
            items = history_store.load_history(hp)
            self.assertEqual(len(items), 2)
            self.assertEqual(items[0]["id"], second["id"])

            found = history_store.search_history("饮食", hp)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["id"], first["id"])

            self.assertTrue(history_store.delete_history_item(first["id"], hp))
            self.assertFalse(history_store.delete_history_item("nonexistent", hp))
            self.assertEqual(len(history_store.load_history(hp)), 1)

            history_store.clear_history(hp)
            self.assertEqual(history_store.load_history(hp), [])

            for i in range(history_store.MAX_HISTORY_ITEMS + 5):
                history_store.append_history(f"q{i}", f"a{i}", "s", "e", "p", path=hp)
            self.assertEqual(len(history_store.load_history(hp)), history_store.MAX_HISTORY_ITEMS)

    def test_logger_writes_file(self):
        with tempfile.TemporaryDirectory() as td:
            log = app_logger.setup_logging(log_dir=td)
            log.info("logger-unit-test-marker")
            for h in list(log.handlers):
                h.flush()
                h.close()
                log.removeHandler(h)
            log_file = os.path.join(td, app_logger.LOG_FILENAME)
            self.assertTrue(os.path.exists(log_file))
            with open(log_file, "r", encoding="utf-8") as f:
                self.assertIn("logger-unit-test-marker", f.read())


class TestWindowsHelpers(unittest.TestCase):
    def test_autostart_mocked_winreg(self):
        store = {}
        fake_winreg = types.SimpleNamespace(
            HKEY_CURRENT_USER=1,
            KEY_READ=1,
            KEY_SET_VALUE=2,
            REG_SZ=1,
            OpenKey=lambda *a, **k: type("Ctx", (), {"__enter__": lambda s: s, "__exit__": lambda s, *x: False})(),
            SetValueEx=lambda k, name, r, t, val: store.__setitem__(name, val),
            QueryValueEx=lambda k, name: (store[name], 1) if name in store else (_ for _ in ()).throw(FileNotFoundError()),
            DeleteValue=lambda k, name: store.pop(name) if name in store else (_ for _ in ()).throw(FileNotFoundError()),
        )
        with mock.patch.dict(sys.modules, {"winreg": fake_winreg}), mock.patch.object(sys, "platform", "win32"):
            self.assertFalse(autostart.is_autostart_enabled())
            ok, _ = autostart.set_autostart(True)
            self.assertTrue(ok)
            self.assertTrue(autostart.is_autostart_enabled())
            ok, _ = autostart.set_autostart(False)
            self.assertTrue(ok)
            self.assertFalse(autostart.is_autostart_enabled())

    def test_single_instance_guard(self):
        if sys.platform != "win32":
            self.skipTest("CreateMutexW only available on Windows")
        mutex_name = f"Local\\DoubaoPromptEnhancer_UnitTest_{os.getpid()}"
        g1 = single_instance.SingleInstanceGuard(mutex_name)
        g2 = single_instance.SingleInstanceGuard(mutex_name)
        try:
            self.assertTrue(g1.acquire())
            self.assertFalse(g2.acquire())
        finally:
            g2.release()
            g1.release()

    def test_window_guard_and_uia_edit(self):
        fg = window_guard.get_foreground_hwnd()
        self.assertIsInstance(fg, int)
        self.assertTrue(window_guard.is_same_foreground_window(0))
        self.assertTrue(window_guard.is_same_foreground_window(fg))
        self.assertFalse(window_guard.is_same_foreground_window(fg + 999999))

        if sys.platform != "win32":
            self.skipTest("UIA only available on Windows")
        user32 = ctypes.windll.user32
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        hwnd = user32.CreateWindowExW(0, "EDIT", "我妈血糖高能吃西瓜吗", 0, 0, 0, 240, 60, None, None, None, None)
        self.assertTrue(hwnd)
        try:
            ok_r, txt = uia_bridge.try_read_hwnd_text(hwnd)
            self.assertTrue(ok_r)
            self.assertEqual(txt, "我妈血糖高能吃西瓜吗")
            self.assertTrue(uia_bridge.try_write_hwnd_text(hwnd, "已直写测试"))
            ok_r2, txt2 = uia_bridge.try_read_hwnd_text(hwnd)
            self.assertTrue(ok_r2)
            self.assertEqual(txt2, "已直写测试")
        finally:
            user32.DestroyWindow(hwnd)

    def test_clipboard_guard_mocked_multiformat(self):
        mem_blocks = {}
        next_handle = [0x1000]
        board = {}
        fmt_names = {0xC100: "PNG", 0xC101: "HTML Format", 0xC200: "PrivateUnsafe"}

        class FakeUser32:
            def OpenClipboard(self, hwnd):
                return 1

            def CloseClipboard(self):
                return 1

            def EmptyClipboard(self):
                board.clear()
                return 1

            def EnumClipboardFormats(self, fmt):
                for k in sorted(board.keys()):
                    if k > fmt:
                        return k
                return 0

            def GetClipboardData(self, fmt):
                return board.get(fmt, 0)

            def SetClipboardData(self, fmt, hmem):
                board[fmt] = hmem
                return hmem

            def GetClipboardFormatNameW(self, fmt, buf, n):
                name = fmt_names.get(fmt, "")
                buf.value = name
                return len(name)

        class FakeKernel32:
            def GlobalAlloc(self, flags, size):
                h = next_handle[0]
                next_handle[0] += 1
                buf = ctypes.create_string_buffer(size)
                mem_blocks[h] = (buf, size)
                return h

            def GlobalLock(self, h):
                return ctypes.addressof(mem_blocks[h][0])

            def GlobalUnlock(self, h):
                return 0

            def GlobalSize(self, h):
                return mem_blocks[h][1]

            def GlobalFree(self, h):
                mem_blocks.pop(h, None)
                return 0

        with mock.patch.object(cg, "_user32", FakeUser32()), mock.patch.object(cg, "_kernel32", FakeKernel32()):
            fake_png = b"\x89PNG\r\n\x1a\nFAKE"
            fake_text = ("你好\x00").encode("utf-16-le")
            cg._write_hglobal_format(cg.CF_UNICODETEXT, fake_text)
            cg._write_hglobal_format(0xC100, fake_png)
            cg._write_hglobal_format(0xC200, b"unsafe")
            board[2] = 0xDEAD  # CF_BITMAP excluded

            snap = cg.ClipboardSnapshot.capture()
            self.assertEqual(snap.non_text_count, 1)
            self.assertEqual(dict(snap.formats)[0xC100], fake_png)
            self.assertNotIn(0xC200, dict(snap.formats))
            self.assertNotIn(2, dict(snap.formats))

            self.assertTrue(cg.set_clipboard_text("临时文本"))
            self.assertEqual(cg.get_clipboard_text(), "临时文本")

            self.assertTrue(snap.restore())
            self.assertEqual(cg.get_clipboard_text(), "你好")
            self.assertEqual(dict(cg.ClipboardSnapshot.capture().formats)[0xC100], fake_png)


class TestV25PromptAndEval(unittest.TestCase):
    def test_compressed_system_prompt(self):
        self.assertLessEqual(len(llm_rewriter.SYSTEM_PROMPT), 300)
        self.assertLess(
            len(llm_rewriter.SYSTEM_PROMPT), len(llm_rewriter.LEGACY_SYSTEM_PROMPT) * 0.55
        )
        # Ensure hard guardrails remain in the compact prompt
        self.assertIn("绝对不要回答问题", llm_rewriter.SYSTEM_PROMPT)
        self.assertIn("不编造", llm_rewriter.SYSTEM_PROMPT)
        self.assertIn("示例", llm_rewriter.SYSTEM_PROMPT)

    def test_punctuation_only_blocked(self):
        ok, _ = templates.should_enhance("   ！？ ")
        self.assertFalse(ok)
        ok2, _ = templates.should_enhance("给老板写个病假条怎么写")
        self.assertTrue(ok2)
        _, sid, _, _ = templates.build_enhanced_prompt("给老板写个病假条怎么写")
        self.assertEqual(sid, "practical_doc")

    def test_blind_shuffle_and_decode(self):
        import random
        from eval import benchmark

        cands = {"orig": "原句", "local": "本地", "ai": "改写"}
        blind_texts, mapping = benchmark._shuffle_blind_candidates(
            cands, ("X", "Y", "Z"), random.Random(42)
        )
        self.assertEqual(set(blind_texts.keys()), {"X", "Y", "Z"})
        self.assertEqual(set(mapping.values()), {"orig", "local", "ai"})
        for b_label, r_key in mapping.items():
            self.assertEqual(blind_texts[b_label], cands[r_key])

        fake_raw = {
            "X": {"clarity": 3, "faithfulness": 5, "friendliness": 4},
            "Y": {"clarity": 1, "faithfulness": 6, "friendliness": 2},
            "Z": {"clarity": 5, "faithfulness": 5, "friendliness": 5},
        }
        decoded = benchmark._decode_blind_scores(fake_raw, mapping)
        self.assertEqual(set(decoded.keys()), {"orig", "local", "ai"})
        for r_key in decoded:
            for val in decoded[r_key].values():
                self.assertGreaterEqual(val, 1.0)
                self.assertLessEqual(val, 5.0)

    def test_eval_datasets_schema(self):
        from eval import benchmark

        ds = benchmark.load_dataset()
        self.assertGreaterEqual(len(ds), 58)
        groups = {item.get("group") for item in ds}
        self.assertTrue({"standard", "adversarial", "boundary"}.issubset(groups))

        prof = benchmark.load_profile_cases()
        self.assertTrue(prof.get("profile"))
        self.assertEqual(len(prof.get("cases", [])), 20)
        self.assertEqual(sum(1 for c in prof["cases"] if c["relevant"]), 10)
        self.assertEqual(sum(1 for c in prof["cases"] if not c["relevant"]), 10)


class TestV33HotkeyAndClipboardEvents(unittest.TestCase):
    def test_clipboard_sequence_event_wait(self):
        import clipboard_guard as cg

        seq_calls = iter([100, 100, 101])
        with mock.patch.object(cg, "_user32", object()), mock.patch.object(
            cg, "get_clipboard_sequence_number", side_effect=lambda: next(seq_calls)
        ):
            changed = cg.wait_for_clipboard_change(100, timeout_sec=0.2, poll_interval=0.002)
        self.assertTrue(changed)

        with mock.patch.object(cg, "_user32", object()), mock.patch.object(
            cg, "get_clipboard_sequence_number", return_value=200
        ):
            timed_out = cg.wait_for_clipboard_change(200, timeout_sec=0.02, poll_interval=0.005)
        self.assertFalse(timed_out)

    def test_hotkey_parser_and_input_struct_size(self):
        import ctypes
        import hotkey_manager as hm

        expected_size = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
        self.assertEqual(ctypes.sizeof(hm.INPUT), expected_size)

        mods, vk = hm.parse_hotkey("alt+q")
        self.assertEqual(mods, hm.MOD_ALT | hm.MOD_NOREPEAT)
        self.assertEqual(vk, ord("Q"))

        mods2, vk2 = hm.parse_hotkey("ctrl+shift+f8")
        self.assertEqual(mods2, hm.MOD_CONTROL | hm.MOD_SHIFT | hm.MOD_NOREPEAT)
        self.assertEqual(vk2, 0x77)

        mods_f, vk_f = hm.parse_hotkey("f9")
        self.assertEqual(mods_f, hm.MOD_NOREPEAT)
        self.assertEqual(vk_f, 0x78)

        for bad in ("", "q", "alt+", "ctrl+alt", "alt+unknownkey", "alt+a+b"):
            with self.assertRaises(ValueError):
                hm.parse_hotkey(bad)

    def test_send_ctrl_combo_and_wait_modifiers_mocked(self):
        import hotkey_manager as hm

        sent_payloads = []

        class FakeUser32:
            def __init__(self):
                self.key_reads = 0

            def GetAsyncKeyState(self, vk):
                self.key_reads += 1
                # 第 1 次按下，第 2 次松开，立即返回无需盲等
                return -32768 if self.key_reads == 1 else 0

            def SendInput(self, count, arr, size):
                sent_payloads.append((count, [arr[i].union.ki.wVk for i in range(count)], size))
                return count

        fake = FakeUser32()
        with mock.patch.object(hm, "_user32", fake):
            released = hm.wait_modifiers_released("alt+q", timeout_sec=0.1, poll_interval=0.002)
            self.assertTrue(released)
            self.assertEqual(fake.key_reads, 2)

            ok = hm.send_ctrl_combo("c")
            self.assertTrue(ok)
            self.assertEqual(len(sent_payloads), 1)
            self.assertEqual(sent_payloads[0][0], 4)
            self.assertEqual(sent_payloads[0][1], [hm.VK_CONTROL, ord("C"), ord("C"), hm.VK_CONTROL])

            with self.assertRaises(ValueError):
                hm.send_ctrl_combo("ctrl")

    @unittest.skipUnless(sys.platform == "win32", "Win32 RegisterHotKey test requires Windows")
    def test_win32_hotkey_manager_lifecycle_and_duplicate_guard(self):
        import ctypes
        import threading
        import hotkey_manager as hm

        registered = {}
        fail_next_vk = {"vk": None}

        def fake_register(hwnd, hid, mods, vk):
            if fail_next_vk["vk"] == vk:
                ctypes.set_last_error(1409)
                return 0
            registered[hid] = (mods, vk)
            return 1

        def fake_unregister(hwnd, hid):
            registered.pop(hid, None)
            return 1

        triggered = threading.Event()
        mgr = hm.Win32HotkeyManager()
        with mock.patch.object(hm._user32, "RegisterHotKey", side_effect=fake_register), mock.patch.object(
            hm._user32, "UnregisterHotKey", side_effect=fake_unregister
        ):
            try:
                ok_dup, err_dup = mgr.register(
                    [("ctrl+alt+shift+f11", lambda: None), ("ctrl+alt+shift+f11", lambda: None)]
                )
                self.assertFalse(ok_dup)
                self.assertIn("重复", err_dup)

                ok_bad, _ = mgr.register([("a", lambda: None)])
                self.assertFalse(ok_bad)

                # 真实走 Win32 消息泵线程注册热键
                ok1, err1 = mgr.register(
                    [
                        ("alt+q", lambda: triggered.set()),
                        ("alt+z", lambda: None),
                    ]
                )
                self.assertTrue(ok1, f"注册热键失败: {err1}")
                self.assertEqual(len(registered), 2)

                # 真实投递 WM_HOTKEY 到消息泵线程，验证回调触发
                hm._user32.PostThreadMessageW(mgr._thread_id, hm.WM_HOTKEY, 1, 0)
                self.assertTrue(triggered.wait(timeout=1.5), "WM_HOTKEY 回调未触发")

                # 模拟新热键被占用 (1409)，验证自动回滚恢复旧热键
                fail_next_vk["vk"] = ord("E")
                ok_conflict, err_conflict = mgr.register([("alt+e", lambda: None)])
                self.assertFalse(ok_conflict)
                self.assertIn("1409", err_conflict)
                self.assertEqual(len(registered), 2)

                mgr.unregister_all()
                self.assertEqual(len(registered), 0)
            finally:
                mgr.stop()


class TestV35PrivacyAndArchitecture(unittest.TestCase):
    def test_pii_mask_and_restore(self):
        import pii_guard

        raw = "我妈身份证11010119550812345X，手机13812345678，银行卡6222 0202 1234 5678，邮箱test@example.com，怎么办备案"
        masked, mapping = pii_guard.mask_pii(raw)
        self.assertNotIn("11010119550812345X", masked)
        self.assertNotIn("13812345678", masked)
        self.assertNotIn("6222 0202 1234 5678", masked)
        self.assertNotIn("test@example.com", masked)
        self.assertIn("[证件号1]", masked)
        self.assertIn("[卡号1]", masked)
        self.assertIn("[手机号1]", masked)
        self.assertIn("[邮箱1]", masked)
        self.assertEqual(pii_guard.restore_pii(masked, mapping), raw)
        self.assertEqual(set(pii_guard.summarize_masked_types(mapping)), {"证件号", "卡号", "手机号", "邮箱"})

    def test_https_security_and_privacy_audit(self):
        ok_http, err_http = config.validate_endpoint_security("http://remote.example.com/v1", "sk-secret")
        self.assertFalse(ok_http)
        self.assertIn("安全拦截", err_http)

        ok_local, _ = config.validate_endpoint_security("http://localhost:11434/v1", "")
        self.assertTrue(ok_local)

        ok_https, _ = config.validate_endpoint_security("https://api.deepseek.com/v1", "sk-secret")
        self.assertTrue(ok_https)

        lvl_local, _ = config.describe_privacy_mode({"llm_enabled": False})
        self.assertEqual(lvl_local, "local")
        lvl_ollama, _ = config.describe_privacy_mode(
            {"llm_enabled": True, "api_key": "", "base_url": "http://localhost:11434/v1"}
        )
        self.assertEqual(lvl_ollama, "ollama")
        lvl_cloud, msg_cloud = config.describe_privacy_mode(
            {"llm_enabled": True, "api_key": "sk-1", "base_url": "https://api.deepseek.com/v1"}
        )
        self.assertEqual(lvl_cloud, "cloud")
        self.assertIn("api.deepseek.com", msg_cloud)
        lvl_warn, _ = config.describe_privacy_mode(
            {"llm_enabled": True, "api_key": "sk-1", "base_url": "http://remote.example.com/v1"}
        )
        self.assertEqual(lvl_warn, "warn")

    def test_enhancer_pipeline_pii_e2e_and_https_block(self):
        from enhancer_pipeline import EnhancerPipeline

        captured_user_msg = []

        class FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_ok(req, timeout=None):
            body = json.loads(req.data.decode("utf-8"))
            captured_user_msg.append(body["messages"][1]["content"])
            return FakeResp(
                json.dumps(
                    {
                        "choices": [
                            {
                                "message": {
                                    "content": "请问我妈用手机号[手机号1]和身份证[证件号1]怎么手机办理异地就医备案？请分步说明。"
                                }
                            }
                        ],
                        "usage": {"total_tokens": 180},
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
            )

        pipeline = EnhancerPipeline(
            {
                "llm_enabled": True,
                "api_key": "sk-test",
                "base_url": "https://api.example.invalid/v1",
                "model": "demo-model",
                "style": "plain",
                "profile_enabled": False,
            }
        )
        raw_input = "我妈13899998888身份证110101195508123456异地就医备案怎么办理"
        with mock.patch.object(urllib.request, "urlopen", side_effect=fake_ok):
            res = pipeline.process(raw_input)

        self.assertTrue(res.ok)
        self.assertEqual(res.engine, "AI 改写")
        self.assertEqual(res.pii_masked_count, 2)
        # 校验发给云端的报文与本地日志预览均不包含任何明文 PII
        self.assertNotIn("13899998888", captured_user_msg[0])
        self.assertNotIn("110101195508123456", captured_user_msg[0])
        self.assertNotIn("13899998888", res.safe_original_preview)
        # 校验最终返回给用户的文本已无损还原
        self.assertIn("13899998888", res.enhanced_text)
        self.assertIn("110101195508123456", res.enhanced_text)

        # 验证非 HTTPS 远端地址会被拦截并自动降级本地规则
        bad_pipeline = EnhancerPipeline(
            {
                "llm_enabled": True,
                "api_key": "sk-test",
                "base_url": "http://insecure.example.invalid/v1",
                "model": "demo-model",
            }
        )
        res_bad = bad_pipeline.process("我妈血糖高能吃西瓜吗")
        self.assertTrue(res_bad.ok)
        self.assertEqual(res_bad.engine, "本地规则（AI 降级）")
        self.assertIn("安全拦截", res_bad.fallback_error)

    def test_shared_spec_in_sync(self):
        from scripts import sync_shared

        expected = sync_shared.render_shared_js()
        with open(sync_shared.TARGET_JS_PATH, "r", encoding="utf-8") as f:
            actual = f.read()
        self.assertEqual(actual.replace("\r\n", "\n"), expected.replace("\r\n", "\n"))


class TestV36QualityAndGuardrails(unittest.TestCase):
    def test_output_guard_detects_self_answer_and_dropped_subject(self):
        import output_guard

        # 真实历史代答样本 prof_rel_03 / prof_rel_02 必须被准确拦截
        bad_proc = "长沙这边看门诊，医保怎么报？先说结论，带卡去挂号，医生开单后直接刷医保，自付部分当场结。"
        self.assertTrue(output_guard.is_self_answering("门诊医保报销流程是什么", bad_proc))
        ok1, issues1 = output_guard.validate_rewrite("门诊医保报销流程是什么", bad_proc)
        self.assertFalse(ok1)
        self.assertIn("self_answer", issues1)

        bad_fruit = "长沙这边，老人有高血糖，中秋节买水果该挑啥？别买甜的，就选低糖的，比如柚子、草莓。"
        self.assertTrue(output_guard.is_self_answering("中秋节给家里老人买什么水果合适", bad_fruit))

        # v3.6 实测新增捕获的“得挑含糖低的 / 像草莓”隐性代答 & “直接写出请假条/祝福语/跟爸说话”角色错位
        bad_fruit2 = "老人家有高血糖，买水果得挑含糖低的，像草莓、蓝莓、柚子这些比较合适，别买葡萄、香蕉、芒果这些甜的。"
        self.assertTrue(output_guard.is_self_answering("中秋节给家里老人买什么水果合适", bad_fruit2))
        self.assertTrue(output_guard.is_self_answering("帮我写一个给领导的病假请假条", "领导，我身体不太舒服，想请个假休息几天，您看行不？"))
        self.assertTrue(output_guard.is_self_answering("给妈妈过六十大寿的祝福语", "妈，您六十岁了，愿您天天开心，身体倍儿棒！"))
        self.assertTrue(output_guard.is_self_answering("教我爸微信字体怎么调大", "爸，微信字体怎么一步步调大？"))
        # v3.6 第二轮实测新增回归：防止“能吃，但…”、“1. 谢谢领导…”、“先别信…”、“材料带齐就行…”漏网
        self.assertTrue(output_guard.is_self_answering("我妈血糖高能吃西瓜吗", "血糖高能吃西瓜吗？能吃，但一次别超过一小块，想解馋可以换成草莓或蓝莓。"))
        self.assertTrue(output_guard.is_self_answering("领导微信夸我辛苦了怎么回复得体", "1. 谢谢领导惦记，活儿我一定踏实干好。 2. 您这么一说我心里暖乎乎的。"))
        self.assertTrue(output_guard.is_self_answering("有人打电话说我中奖了让先交税靠谱吗", "先别信，这十有八九是骗子！记住：别回电话，更别转账。"))
        self.assertTrue(output_guard.is_self_answering("门诊医保报销流程是什么", "长沙门诊医保报销咋办？材料带齐就行：身份证、医保卡。"))
        # 合格的写请假条请求不应误拦
        self.assertFalse(output_guard.is_self_answering("帮我写一个给领导的病假请假条", "请帮我写一份发给领导的病假请假条，附正式版和微信简短版。"))

        # 丢主语检测
        ok2, issues2 = output_guard.validate_rewrite("我妈血糖高能吃西瓜吗", "血糖高能吃西瓜吗？请先给结论。")
        self.assertFalse(ok2)
        self.assertTrue(any(i.startswith("dropped_subject:") for i in issues2))

        # 合格改写必须放行
        good = "我妈血糖高，能吃西瓜吗？请明确说能不能吃、每次最多吃多少，以及有哪些替代水果。"
        ok3, issues3 = output_guard.validate_rewrite("我妈血糖高能吃西瓜吗", good)
        self.assertTrue(ok3, f"合格改写不应被拦截: {issues3}")

        hint = output_guard.build_correction_hint(issues1 + issues2)
        self.assertIn("请问/请帮我/教我", hint)
        self.assertIn("母亲/长辈", hint)

    def test_profile_gate_prevents_irrelevant_leakage(self):
        import profile_gate

        profile = "所在城市：长沙\n家里老人有高血糖\n回答尽量简短大白话"

        # 历史翻车点：普通家常菜红烧肉必须过滤掉长沙和高血糖
        f_cook, kept_cook, dropped_cook = profile_gate.filter_relevant_profile(
            profile, "cooking_recipe", "红烧肉怎么做好吃不腻"
        )
        self.assertNotIn("高血糖", f_cook)
        self.assertNotIn("长沙", f_cook)
        self.assertIn("回答尽量简短大白话", kept_cook)
        self.assertEqual(len(dropped_cook), 2)

        # 政务办事保留长沙，过滤高血糖
        f_proc, _, _ = profile_gate.filter_relevant_profile(
            profile, "process_guide", "异地就医备案在手机上怎么办理"
        )
        self.assertIn("长沙", f_proc)
        self.assertNotIn("高血糖", f_proc)

        # 给老人选水果保留高血糖，过滤长沙
        f_gift, _, _ = profile_gate.filter_relevant_profile(
            profile, "shopping_compare", "中秋节给家里老人买什么水果合适"
        )
        self.assertIn("高血糖", f_gift)
        self.assertNotIn("长沙", f_gift)

        # 给孩子买台灯应同时过滤长沙和老人高血糖
        f_kid, _, _ = profile_gate.filter_relevant_profile(
            profile, "shopping_compare", "两千元预算给孩子买护眼台灯怎么选"
        )
        self.assertNotIn("高血糖", f_kid)
        self.assertNotIn("长沙", f_kid)

        # 实测回归：补办身份证（含“补”字）绝不能误匹配健康画像
        f_id, _, _ = profile_gate.filter_relevant_profile(
            profile, "process_guide", "老人身份证丢了补办需要带什么材料"
        )
        self.assertIn("长沙", f_id)
        self.assertNotIn("高血糖", f_id)

    def test_llm_guard_retry_and_pipeline_fallback(self):
        from enhancer_pipeline import EnhancerPipeline

        call_bodies = []

        class FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        # 场景 A：首次代答 -> 自动低温纠偏重试 -> 第二次合格放行
        replies_retry_ok = iter(
            [
                "长沙这边看门诊医保怎么报？带卡去挂号，医生开单后直接刷医保。",
                "在长沙看门诊，医保报销流程怎么走？请说清能否手机线上办、必备材料和步骤。",
            ]
        )

        def fake_retry_ok(req, timeout=None):
            call_bodies.append(json.loads(req.data.decode("utf-8")))
            return FakeResp(
                json.dumps(
                    {
                        "choices": [{"message": {"content": next(replies_retry_ok)}}],
                        "usage": {"total_tokens": 140},
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
            )

        rw = llm_rewriter.LLMRewriter(
            {
                "llm_enabled": True,
                "api_key": "sk-test",
                "base_url": "https://api.example.invalid/v1",
                "model": "demo-model",
                "temperature": 0.7,
                "profile_enabled": True,
                "user_profile": "所在城市：长沙\n家里老人有高血糖",
            }
        )
        with mock.patch.object(urllib.request, "urlopen", side_effect=fake_retry_ok):
            out, meta = rw.rewrite_with_meta(
                "门诊医保报销流程是什么", scene_name="办事流程攻略", scene_id="process_guide"
            )
        self.assertEqual(len(call_bodies), 2)
        self.assertTrue(meta["guard_retried"])
        self.assertTrue(meta["guard_passed"])
        self.assertIn("在长沙看门诊", out)
        # 校验首次请求已注入场景指令并过滤掉无关健康背景
        first_msg = call_bodies[0]["messages"][1]["content"]
        self.assertIn("建议侧重:", first_msg)
        self.assertIn("长沙", first_msg)
        self.assertNotIn("高血糖", first_msg)
        # 校验重试请求采用低温且包含纠偏提示
        self.assertLessEqual(call_bodies[1]["temperature"], 0.2)
        self.assertIn("纠偏要求:", call_bodies[1]["messages"][1]["content"])

        # 场景 B：连续两次都代答 -> EnhancerPipeline 安全回落到本地精简规则
        def fake_always_bad(req, timeout=None):
            return FakeResp(
                json.dumps(
                    {
                        "choices": [{"message": {"content": "带卡去挂号，医生开单后直接刷医保，当场结。"}}],
                        "usage": {"total_tokens": 100},
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
            )

        pipe = EnhancerPipeline(
            {
                "llm_enabled": True,
                "api_key": "sk-test",
                "base_url": "https://api.example.invalid/v1",
                "model": "demo-model",
            }
        )
        with mock.patch.object(urllib.request, "urlopen", side_effect=fake_always_bad):
            res = pipe.process("门诊医保报销流程是什么")
        self.assertTrue(res.ok)
        self.assertEqual(res.engine, "本地规则（校验兜底）")
        self.assertIn("代答红线", res.fallback_error)

    def test_local_template_slimmed_and_wilson_ci(self):
        from eval import benchmark

        ds = benchmark.load_dataset()
        locals_res = benchmark.run_local_eval(ds, style="plain")
        # 瘦身后本地规则均长应显著低于旧版 160 字
        self.assertLess(locals_res["avg_output_chars"], 110)
        self.assertEqual(locals_res["std_ok"], locals_res["std_total"])

        low, high = benchmark.wilson_ci(16, 20)
        self.assertGreater(low, 0.55)
        self.assertLess(high, 0.95)


class TestV40ArchitectureAndProbe(unittest.TestCase):
    def test_uia_named_vtable_constants_and_probe(self):
        self.assertEqual(uia_bridge.VTBL_IUNKNOWN_RELEASE, 2)
        self.assertEqual(uia_bridge.VTBL_UIA_ELEMENT_FROM_HANDLE, 6)
        self.assertEqual(uia_bridge.VTBL_UIA_GET_FOCUSED_ELEMENT, 8)
        self.assertEqual(uia_bridge.VTBL_ELEMENT_GET_CURRENT_PATTERN_AS, 14)
        self.assertEqual(uia_bridge.VTBL_ELEMENT_GET_CURRENT_CONTROL_TYPE, 21)
        self.assertEqual(uia_bridge.VTBL_ELEMENT_GET_CURRENT_NAME, 23)
        self.assertEqual(uia_bridge.VTBL_VALUE_SET_VALUE, 3)
        self.assertEqual(uia_bridge.VTBL_VALUE_GET_CURRENT_VALUE, 4)
        self.assertEqual(uia_bridge.VTBL_VALUE_GET_CURRENT_IS_READ_ONLY, 5)
        if sys.platform == "win32":
            probe = uia_bridge.probe_focused_element()
            self.assertIn("uia_available", probe)
            self.assertIn("recommended_channel", probe)

    def test_adv_10_routing_fixed_18_of_18(self):
        from eval import benchmark

        ds = benchmark.load_dataset()
        res = benchmark.run_local_eval(ds, style="plain")
        self.assertEqual(res["guard_correct"], res["total_cases"])
        self.assertEqual(res["std_ok"], res["std_total"])
        self.assertEqual(res["adv_ok"], 18)
        self.assertEqual(res["adv_total"], 18)
        self.assertEqual(res["route_mismatches"], [])

    def test_store_and_installer_artifacts_present(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for rel in (
            os.path.join("shared", "templates.json"),
            os.path.join("extension", "PRIVACY.md"),
            os.path.join("extension", "STORE_LISTING.md"),
            os.path.join("installer", "setup.iss"),
            os.path.join("tests", "test_extension_e2e.mjs"),
        ):
            abs_path = os.path.join(root, rel)
            self.assertTrue(os.path.exists(abs_path), f"缺少文件: {rel}")
            self.assertGreater(os.path.getsize(abs_path), 100)


if __name__ == "__main__":
    unittest.main()
