"""
豆包桌面端“意图增强”伴生插件（Doubao Prompt Enhancer）v3.0
端云协同双引擎 + 可视化设置热重载 + 个人背景记忆 + 改写风格切换 + 开机自启动
+ 切窗 HWND 防误贴 + 全格式剪贴板无损快照保护 + Windows 原生 UIA 直读直写
+ 单实例互斥锁 + 滚动日志落盘 + API Key DPAPI 本地加密 + 改写历史记录面板

线程架构：
- 主线程：隐藏 tkinter 事件循环（ToastManager），安全渲染 Toast 提示、设置中心与历史面板
- 托盘线程：pystray 系统托盘（含改写风格子菜单、历史记录、日志目录与开机自启动开关）
- 工作线程：热键触发后完成 UIA直读/剪贴板快照读取 -> 改写/还原 -> 切窗校验 -> UIA直写/回填 -> 无损恢复剪贴板
"""

import os
import threading
import time
from typing import Any, Dict, Optional, Tuple

import keyboard
import pystray

from autostart import is_autostart_enabled, set_autostart
from clipboard_guard import (
    ClipboardSnapshot,
    clear_clipboard,
    get_clipboard_text,
    set_clipboard_text,
)
from config import STYLE_OPTIONS, get_config_path, get_style_info, load_config, save_config
from history_store import append_history
from history_window import HistoryDialog
from llm_rewriter import LLMRewriter
from logger import get_log_dir, get_logger, setup_logging
from onboarding_window import OnboardingWizard
from settings_window import SettingsDialog
from single_instance import SingleInstanceGuard, notify_already_running
from templates import build_enhanced_prompt, should_enhance
from ui_feedback import ToastManager, create_tray_icon_image
from uia_bridge import try_read_focused_text, try_write_focused_text
from window_guard import (
    get_foreground_hwnd,
    get_window_title,
    is_same_foreground_window,
    is_target_window_active,
)

logger = get_logger()


def _release_hotkey_keys(hotkey: str) -> None:
    """动态释放当前快捷键涉及的所有按键，避免后续模拟 Ctrl+A/C/V 时发生组合键粘滞。"""
    for key in hotkey.split("+"):
        k = key.strip()
        if not k:
            continue
        try:
            keyboard.release(k)
        except Exception:
            pass


class DoubaoEnhancerApp:
    """插件主控应用，统一协调热键监听、托盘菜单、改写引擎、设置窗口、历史记录与 Toast 提示。"""

    def __init__(self) -> None:
        self.enabled: bool = True
        self._enhance_lock = threading.Lock()
        self._toast = ToastManager(display_ms=1500)
        self._tray_icon: Optional[pystray.Icon] = None
        self._hotkey_registered: bool = False
        self._config: Dict[str, Any] = load_config()
        self._llm = LLMRewriter(self._config)
        self._hotkey: str = str(self._config.get("hotkey", "alt+q"))
        self._undo_hotkey: str = str(self._config.get("undo_hotkey", "alt+z"))
        self._last_original: str = ""  # 上一次原始输入，用于 Alt+Z 一键还原
        self._last_output: str = ""    # 上一次回填内容，防止对 AI 改写结果重复增强
        self._settings_dialog: Optional[SettingsDialog] = None
        self._history_dialog: Optional[HistoryDialog] = None
        self._onboarding_wizard: Optional[OnboardingWizard] = None

    # ------------------------------------------------------------------
    # 核心提示词增强链路（v2.4：UIA 优先 + 切窗防误贴 + 全格式无损快照 + 历史入库）
    # ------------------------------------------------------------------
    def _enhance_prompt(self) -> None:
        if not self.enabled:
            return

        if not self._enhance_lock.acquire(blocking=False):
            logger.info("[跳过] 上一次操作尚未完成，忽略重复触发。")
            return

        snapshot: Optional[ClipboardSnapshot] = None
        preserve_result_in_clipboard = False
        read_channel = "剪贴板"
        write_channel = "剪贴板"
        already_selected = False

        try:
            # 1. 记录触发瞬间的前台窗口句柄（用于改写完成后的切窗防误贴校验）
            origin_hwnd = get_foreground_hwnd()
            origin_title = get_window_title(origin_hwnd)
            prefer_uia = bool(self._config.get("prefer_uia", True))

            # 2. 等待并动态释放热键按键，避免 Alt/Shift/Ctrl 粘滞冲突
            time.sleep(0.12)
            _release_hotkey_keys(self._hotkey)
            time.sleep(0.05)

            # 3. 读取阶段：优先 Windows UIA 直读（全程不碰剪贴板），失败自动回落无损快照 + Ctrl+A/C
            raw_text = ""
            uia_read_ok = False
            if prefer_uia:
                uia_read_ok, raw_text = try_read_focused_text()
                if uia_read_ok:
                    read_channel = "UIA"
                    already_selected = False

            if not uia_read_ok:
                snapshot = ClipboardSnapshot.capture()
                clear_clipboard()
                time.sleep(0.04)
                keyboard.send("ctrl+a")
                time.sleep(0.08)
                keyboard.send("ctrl+c")
                time.sleep(0.12)
                raw_text = get_clipboard_text()
                read_channel = "剪贴板"
                already_selected = True

            # 4. 防误触与边界校验
            allowed, reason = should_enhance(raw_text)
            if not allowed:
                logger.info(f"[跳过] {reason}")
                return
            if self._last_output and raw_text.strip() == self._last_output.strip():
                logger.info("[跳过] 内容为上一次增强结果，防止重复增强")
                return

            # 5. 读取当前风格与背景记忆，执行本地意图识别（兼作 AI 提示与降级兜底）
            cleaned_text = raw_text.strip()
            style = str(self._config.get("style", "plain"))
            _, style_label, _, _ = get_style_info(style)
            active_profile = (
                str(self._config.get("user_profile", ""))
                if self._config.get("profile_enabled", False)
                else ""
            )

            local_text, scene_id, scene_name, tags = build_enhanced_prompt(
                cleaned_text, style=style, user_profile=active_profile
            )
            enhanced_text = local_text
            engine = "本地规则"
            cost_info = ""

            # 5.1 优先云端 AI 语义改写，失败/超时/熔断时自动降级到本地规则
            if self._llm.configured:
                self._toast.show("⏳ 正在智能优化提示词...")
                started = time.time()
                try:
                    enhanced_text = self._llm.rewrite(
                        cleaned_text,
                        scene_name,
                        tags,
                        style=style,
                        user_profile=active_profile,
                    )
                    engine = "AI 改写"
                    cost_info = f" ({time.time() - started:.1f}s)"
                except Exception as exc:
                    engine = "本地规则（AI 降级）"
                    logger.warning(f"[降级] 云端改写失败，已切换本地规则: {exc}")

            # 6. 切窗防误贴检查：若等待 AI 改写期间用户切换了窗口，绝不盲目粘贴覆盖新窗口
            if not is_same_foreground_window(origin_hwnd):
                self._last_original = cleaned_text
                self._last_output = enhanced_text
                set_clipboard_text(enhanced_text)
                preserve_result_in_clipboard = True
                try:
                    append_history(
                        cleaned_text,
                        enhanced_text,
                        scene_name,
                        engine,
                        style_label,
                        f"{read_channel}->剪贴板(防误贴)",
                    )
                except Exception as exc:
                    logger.warning(f"[历史] 写入历史记录失败: {exc}")
                self._toast.show("⚠️ 检测到已切换窗口，已取消自动粘贴（结果已复制，可直接 Ctrl+V）")
                logger.info(
                    f"[防误贴] 窗口已切换（原：{origin_title or origin_hwnd}），"
                    f"已中止自动回填并将改写结果暂存剪贴板。"
                )
                return

            # 7. 回填阶段：优先 UIA 直写（含写后读回校验），失败自动回落全格式无损快照 + Ctrl+V
            uia_write_ok = False
            if prefer_uia:
                uia_write_ok = try_write_focused_text(enhanced_text)
                if uia_write_ok:
                    write_channel = "UIA"

            if not uia_write_ok:
                if snapshot is None:
                    snapshot = ClipboardSnapshot.capture()
                set_clipboard_text(enhanced_text)
                time.sleep(0.06)
                if not already_selected:
                    keyboard.send("ctrl+a")
                    time.sleep(0.06)
                keyboard.send("ctrl+v")
                write_channel = "剪贴板"

            # 8. 记录原文、结果与历史记录
            self._last_original = cleaned_text
            self._last_output = enhanced_text
            try:
                append_history(
                    cleaned_text,
                    enhanced_text,
                    scene_name,
                    engine,
                    style_label,
                    f"{read_channel}->{write_channel}",
                )
            except Exception as exc:
                logger.warning(f"[历史] 写入历史记录失败: {exc}")

            self._toast.show(
                f"✨ {engine}{cost_info} ·【{scene_name}】({style_label} · {self._undo_hotkey.upper()} 还原)"
            )

            tag_info = f" | 标签：{','.join(tags)}" if tags else ""
            mem_info = " | 记忆：开" if active_profile.strip() else ""
            preview = cleaned_text.replace("\n", " ")[:28]
            logger.info(
                f"[成功] 引擎：{engine}{cost_info} | 通道：{read_channel}->{write_channel} | "
                f"场景：【{scene_name}】({scene_id}) | 风格：{style_label}{mem_info}{tag_info} | "
                f"原句：{preview}{'...' if len(cleaned_text) > 28 else ''}"
            )

        except Exception:
            logger.exception("[错误] 执行提示词增强时发生异常")

        finally:
            if snapshot is not None and not preserve_result_in_clipboard:
                time.sleep(0.3)
                try:
                    snapshot.restore()
                except Exception as exc:
                    logger.warning(f"[警告] 无损恢复剪贴板失败: {exc}")
            self._enhance_lock.release()

    # ------------------------------------------------------------------
    # 一键还原原话（默认 Alt + Z，支持 UIA 优先与全格式剪贴板无损保护）
    # ------------------------------------------------------------------
    def _undo_last_enhance(self) -> None:
        if not self.enabled:
            return

        if not self._last_original:
            self._toast.show("⚠️ 暂无可还原的上一次输入")
            logger.info("[跳过] 暂无可还原的上一次原始输入。")
            return

        if not self._enhance_lock.acquire(blocking=False):
            logger.info("[跳过] 上一次操作尚未完成，忽略还原触发。")
            return

        snapshot: Optional[ClipboardSnapshot] = None
        preserve_result_in_clipboard = False
        write_channel = "剪贴板"

        try:
            origin_hwnd = get_foreground_hwnd()
            prefer_uia = bool(self._config.get("prefer_uia", True))

            time.sleep(0.12)
            _release_hotkey_keys(self._undo_hotkey)
            time.sleep(0.05)

            if not is_same_foreground_window(origin_hwnd):
                set_clipboard_text(self._last_original)
                preserve_result_in_clipboard = True
                self._toast.show("⚠️ 检测到已切换窗口，已取消自动还原（原话已复制）")
                return

            uia_write_ok = False
            if prefer_uia:
                uia_write_ok = try_write_focused_text(self._last_original)
                if uia_write_ok:
                    write_channel = "UIA"

            if not uia_write_ok:
                snapshot = ClipboardSnapshot.capture()
                set_clipboard_text(self._last_original)
                time.sleep(0.06)
                keyboard.send("ctrl+a")
                time.sleep(0.06)
                keyboard.send("ctrl+v")
                write_channel = "剪贴板"

            self._last_output = ""
            self._toast.show("↩️ 已还原为上一次原始输入")
            preview = self._last_original.replace("\n", " ")[:28]
            logger.info(
                f"[还原] 通道：{write_channel} | 已恢复原句："
                f"{preview}{'...' if len(self._last_original) > 28 else ''}"
            )

        except Exception:
            logger.exception("[错误] 执行撤销还原时发生异常")

        finally:
            if snapshot is not None and not preserve_result_in_clipboard:
                time.sleep(0.3)
                try:
                    snapshot.restore()
                except Exception as exc:
                    logger.warning(f"[警告] 恢复剪贴板失败: {exc}")
            self._enhance_lock.release()

    def _passes_window_guard(self) -> bool:
        if not self._config.get("only_doubao_window"):
            return True
        return is_target_window_active(
            self._config.get("window_title_keywords", ["豆包", "Doubao"])
        )

    def _on_hotkey_triggered(self) -> None:
        if not self.enabled or not self._passes_window_guard():
            return
        threading.Thread(target=self._enhance_prompt, daemon=True, name="EnhanceWorker").start()

    def _on_undo_triggered(self) -> None:
        if not self.enabled or not self._passes_window_guard():
            return
        threading.Thread(target=self._undo_last_enhance, daemon=True, name="UndoWorker").start()

    # ------------------------------------------------------------------
    # 热键注册与免重启热重载
    # ------------------------------------------------------------------
    def _register_hotkeys(self, hotkey: str, undo_hotkey: str) -> Tuple[bool, str]:
        self._unhook_hotkeys()
        try:
            keyboard.add_hotkey(hotkey, self._on_hotkey_triggered)
            keyboard.add_hotkey(undo_hotkey, self._on_undo_triggered)
            self._hotkey = hotkey
            self._undo_hotkey = undo_hotkey
            self._hotkey_registered = True
            return True, ""
        except Exception as exc:
            self._unhook_hotkeys()
            return False, f"快捷键注册失败（请检查格式如 alt+q）：{exc}"

    def _unhook_hotkeys(self) -> None:
        if self._hotkey_registered:
            try:
                keyboard.unhook_all_hotkeys()
            except Exception:
                pass
            self._hotkey_registered = False

    def reload_config(self, new_config: Dict[str, Any]) -> Tuple[bool, str]:
        """免重启热重载：更新 LLM 引擎、熔断器、风格/记忆、UIA 偏好、快捷键和托盘菜单状态。"""
        old_hotkey, old_undo = self._hotkey, self._undo_hotkey
        new_hotkey = str(new_config.get("hotkey", "alt+q"))
        new_undo = str(new_config.get("undo_hotkey", "alt+z"))

        ok, err = self._register_hotkeys(new_hotkey, new_undo)
        if not ok:
            self._register_hotkeys(old_hotkey, old_undo)
            return False, err

        self._config = dict(new_config)
        self._llm = LLMRewriter(self._config)

        if self._tray_icon is not None:
            self._tray_icon.title = f"豆包意图增强器 ({self._hotkey.upper()})"
            self._tray_icon.update_menu()

        logger.info(
            f"[热重载] 配置已生效 | {self._get_engine_label()} | "
            f"UIA优先：{'开' if self._config.get('prefer_uia', True) else '关'} | "
            f"增强：{self._hotkey.upper()} | 还原：{self._undo_hotkey.upper()}"
        )
        self._toast.show(
            f"✅ 配置已热生效 ({self._hotkey.upper()} / 还原 {self._undo_hotkey.upper()})"
        )
        return True, ""

    # ------------------------------------------------------------------
    # 系统托盘菜单与快捷开关
    # ------------------------------------------------------------------
    def _get_status_label(self, _item=None) -> str:
        if self.enabled:
            return f"运行中 · 增强 {self._hotkey.upper()} / 还原 {self._undo_hotkey.upper()}"
        return "豆包意图增强器 - 已暂停"

    def _get_engine_label(self, _item=None) -> str:
        _, style_label, _, _ = get_style_info(str(self._config.get("style", "plain")))
        mem_suffix = (
            " · 记忆开"
            if self._config.get("profile_enabled", False) and str(self._config.get("user_profile", "")).strip()
            else ""
        )
        if self._llm.configured:
            return f"引擎：AI 改写（{self._config.get('model')}）· 风格：{style_label}{mem_suffix}"
        return f"引擎：本地规则 · 风格：{style_label}{mem_suffix}"

    def _get_toggle_label(self, _item=None) -> str:
        return "暂停快捷键" if self.enabled else "恢复快捷键"

    def _make_style_handler(self, style_id: str):
        def _handler(icon: pystray.Icon, _item) -> None:
            self._switch_style(icon, style_id)

        return _handler

    def _make_style_checker(self, style_id: str):
        def _checked(_item) -> bool:
            return str(self._config.get("style", "plain")) == style_id

        return _checked

    def _switch_style(self, icon: pystray.Icon, style_id: str) -> None:
        _, style_label, _, _ = get_style_info(style_id)
        updated = dict(self._config)
        updated["style"] = style_id
        try:
            saved = save_config(updated)
        except OSError as exc:
            logger.warning(f"[警告] 保存风格配置失败: {exc}")
            self._toast.show(f"❌ 风格切换保存失败：{exc}")
            return

        self._config = saved
        self._llm = LLMRewriter(self._config)
        icon.update_menu()
        logger.info(f"[风格] 已切换为：【{style_label}】({style_id})")
        self._toast.show(f"✨ 已切换风格：【{style_label}】")

    def _toggle_autostart(self, icon: pystray.Icon, _item) -> None:
        target = not is_autostart_enabled()
        ok, err = set_autostart(target)
        if not ok:
            logger.warning(f"[警告] {err}")
            self._toast.show(f"❌ {err}")
            return

        updated = dict(self._config)
        updated["auto_start"] = target
        try:
            self._config = save_config(updated)
        except OSError as exc:
            logger.warning(f"[警告] 同步开机自启动配置到 config.json 失败: {exc}")

        icon.update_menu()
        if target:
            logger.info("[系统] 已开启开机自启动。")
            self._toast.show("✅ 已开启开机自启动")
        else:
            logger.info("[系统] 已关闭开机自启动。")
            self._toast.show("已关闭开机自启动")

    def _open_settings(self, _icon=None, _item=None) -> None:
        def _launch(root) -> None:
            if self._settings_dialog is not None:
                self._settings_dialog._config = dict(self._config)
                self._settings_dialog.open()
                return
            self._settings_dialog = SettingsDialog(
                root=root,
                current_config=self._config,
                on_saved=self.reload_config,
            )
            self._settings_dialog.open()

        self._toast.dispatch(_launch)

    def _open_history(self, _icon=None, _item=None) -> None:
        def _launch(root) -> None:
            if self._history_dialog is None:
                self._history_dialog = HistoryDialog(
                    root=root,
                    on_copy_notify=self._toast.show,
                )
            self._history_dialog.open()

        self._toast.dispatch(_launch)

    def _open_onboarding(self, _icon=None, _item=None) -> None:
        def _launch(root) -> None:
            if self._onboarding_wizard is not None and self._onboarding_wizard._win is not None:
                self._onboarding_wizard.open()
                return
            self._onboarding_wizard = OnboardingWizard(
                root=root,
                current_config=self._config,
                on_completed=self.reload_config,
            )
            self._onboarding_wizard.open()

        self._toast.dispatch(_launch)

    def _open_config_file(self, _icon=None, _item=None) -> None:
        try:
            os.startfile(get_config_path())
        except Exception as exc:
            logger.warning(f"[警告] 无法打开配置文件: {exc}")

    def _open_log_dir(self, _icon=None, _item=None) -> None:
        try:
            os.startfile(get_log_dir())
        except Exception as exc:
            logger.warning(f"[警告] 无法打开日志目录: {exc}")

    def _toggle_enabled(self, icon: pystray.Icon, _item) -> None:
        self.enabled = not self.enabled
        icon.icon = create_tray_icon_image(enabled=self.enabled)
        icon.update_menu()
        if self.enabled:
            logger.info("[状态] 快捷键监听已恢复。")
            self._toast.show(f"✅ 豆包意图增强器已恢复 ({self._hotkey.upper()})")
        else:
            logger.info("[状态] 快捷键监听已暂停。")
            self._toast.show("⏸️ 豆包意图增强器已暂停")

    def _exit_app(self, icon: pystray.Icon, _item=None) -> None:
        logger.info("[退出] 正在释放热键与系统托盘...")
        self.enabled = False
        self._unhook_hotkeys()
        try:
            icon.stop()
        except Exception:
            pass
        self._toast.stop()

    def _start_tray(self) -> None:
        style_menu = pystray.Menu(
            *[
                pystray.MenuItem(
                    label,
                    self._make_style_handler(style_id),
                    checked=self._make_style_checker(style_id),
                    radio=True,
                )
                for style_id, label, _, _ in STYLE_OPTIONS
            ]
        )

        menu = pystray.Menu(
            pystray.MenuItem(self._get_status_label, None, enabled=False),
            pystray.MenuItem(self._get_engine_label, None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("设置...（API Key / 背景记忆 / 快捷键）", self._open_settings),
            pystray.MenuItem("新手引导...（3 步快速上手）", self._open_onboarding),
            pystray.MenuItem("历史记录...", self._open_history),
            pystray.MenuItem("改写风格", style_menu),
            pystray.MenuItem(
                "开机自启动",
                self._toggle_autostart,
                checked=lambda _item: is_autostart_enabled(),
            ),
            pystray.MenuItem("打开配置文件 (config.json)", self._open_config_file),
            pystray.MenuItem("打开日志目录", self._open_log_dir),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(self._get_toggle_label, self._toggle_enabled),
            pystray.MenuItem("退出程序", self._exit_app),
        )
        self._tray_icon = pystray.Icon(
            name="DoubaoPromptEnhancer",
            icon=create_tray_icon_image(enabled=True),
            title=f"豆包意图增强器 ({self._hotkey.upper()})",
            menu=menu,
        )
        self._tray_icon.run_detached()

    # ------------------------------------------------------------------
    # 启动入口
    # ------------------------------------------------------------------
    def run(self) -> None:
        logger.info("=" * 56)
        logger.info("豆包意图增强伴生插件 (Doubao Prompt Enhancer) - v3.0 启动")
        logger.info(f"[引擎] {self._get_engine_label()}")
        logger.info(
            f"[交互] UIA 直读直写：{'开' if self._config.get('prefer_uia', True) else '关'} | "
            f"切窗防误贴：开 | 剪贴板全格式无损保护：开 | DPAPI 加密：开"
        )
        logger.info(
            f"[快捷键] 增强：{self._hotkey.upper()} | 还原：{self._undo_hotkey.upper()} | "
            f"配置：{get_config_path()} | 日志：{get_log_dir()}"
        )

        ok, err = self._register_hotkeys(self._hotkey, self._undo_hotkey)
        if not ok:
            logger.warning(f"{err}，已回退默认快捷键 alt+q / alt+z")
            self._register_hotkeys("alt+q", "alt+z")

        self._start_tray()
        self._toast.show(
            f"✨ 豆包意图增强器 v3.2 已启动 ({self._hotkey.upper()} / 还原 {self._undo_hotkey.upper()})"
        )
        if not self._config.get("onboarding_completed", False):
            self._open_onboarding()

        try:
            self._toast.run()
        except KeyboardInterrupt:
            logger.info("[退出] 收到终端中断信号，正在清理...")
        finally:
            self._unhook_hotkeys()
            if self._tray_icon is not None:
                try:
                    self._tray_icon.stop()
                except Exception:
                    pass
            logger.info("[退出] 已安全退出程序。")


def main() -> None:
    setup_logging()
    guard = SingleInstanceGuard()
    if not guard.acquire():
        logger.info("[单实例] 检测到已有实例在运行，本次启动自动退出。")
        notify_already_running()
        return

    try:
        DoubaoEnhancerApp().run()
    finally:
        guard.release()


if __name__ == "__main__":
    main()
