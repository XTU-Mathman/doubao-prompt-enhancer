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
        self.assertIn("补充背景：所在城市：长沙；老人有高血糖", enhanced)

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
                "base_url": "http://example.invalid/v1",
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
        self.assertLessEqual(len(llm_rewriter.SYSTEM_PROMPT), 260)
        self.assertLess(
            len(llm_rewriter.SYSTEM_PROMPT), len(llm_rewriter.LEGACY_SYSTEM_PROMPT) * 0.5
        )
        # Ensure hard guardrails remain in the compact prompt
        self.assertIn("绝不输出答案", llm_rewriter.SYSTEM_PROMPT)
        self.assertIn("编造细节", llm_rewriter.SYSTEM_PROMPT)
        self.assertIn("无关项严禁带入", llm_rewriter.SYSTEM_PROMPT)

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
        self.assertEqual(len(prof.get("cases", [])), 6)
        self.assertEqual(sum(1 for c in prof["cases"] if c["relevant"]), 3)
        self.assertEqual(sum(1 for c in prof["cases"] if not c["relevant"]), 3)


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


if __name__ == "__main__":
    unittest.main()
