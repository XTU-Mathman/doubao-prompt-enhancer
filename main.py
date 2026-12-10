"""
豆包桌面端“意图增强”伴生插件（Doubao Prompt Enhancer）v2.0
端云协同双引擎：
- L1 主引擎：云端极速小模型（OpenAI 兼容接口）做语义级改写
- L2 兜底引擎：本地规则（templates.py），未配置 Key / 超时 / 失败 / 熔断时自动降级
- 前台窗口检测：可选仅在豆包窗口激活时响应热键

线程架构：
- 主线程：隐藏 tkinter 事件循环（ToastManager），安全渲染不抢焦点的悬浮提示
- 托盘线程：pystray 系统托盘
- 工作线程：热键触发后完成 剪贴板抓取 -> 改写 -> 回填 -> 恢复
"""

import os
import threading
import time
from typing import Optional

import keyboard
import pystray
import pyperclip

from config import get_config_path, load_config
from llm_rewriter import LLMRewriter
from templates import build_enhanced_prompt, should_enhance
from ui_feedback import ToastManager, create_tray_icon_image
from window_guard import is_target_window_active

# 快捷键配置
HOTKEY = "alt+q"


class DoubaoEnhancerApp:
    """插件主控应用，统一协调热键监听、托盘菜单、改写引擎与 Toast 提示。"""

    def __init__(self) -> None:
        self.enabled: bool = True
        self._enhance_lock = threading.Lock()
        self._toast = ToastManager(display_ms=1500)
        self._tray_icon: Optional[pystray.Icon] = None
        self._hotkey_registered: bool = False
        self._config = load_config()
        self._llm = LLMRewriter(self._config)
        self._last_output: str = ""  # 上一次回填内容，防止对 AI 改写结果重复增强

    # ------------------------------------------------------------------
    # 核心提示词增强链路
    # ------------------------------------------------------------------
    def _enhance_prompt(self) -> None:
        if not self.enabled:
            return

        if not self._enhance_lock.acquire(blocking=False):
            print("[跳过] 上一次增强尚未完成，忽略重复触发。")
            return

        original_clipboard = None
        clipboard_backed_up = False

        try:
            # 1. 备份用户当前剪贴板内容（仅纯文本）
            try:
                original_clipboard = pyperclip.paste()
                clipboard_backed_up = True
            except Exception as exc:
                print(f"[警告] 读取原剪贴板失败（可能包含图片或文件），将跳过恢复: {exc}")

            # 2. 等待并释放修饰键，避免 Alt+Ctrl 组合键冲突
            time.sleep(0.12)
            keyboard.release("alt")
            keyboard.release("q")
            time.sleep(0.05)

            # 3. 清空剪贴板，模拟全选 + 复制抓取输入框文本
            pyperclip.copy("")
            time.sleep(0.05)
            keyboard.send("ctrl+a")
            time.sleep(0.08)
            keyboard.send("ctrl+c")
            time.sleep(0.12)

            raw_text = pyperclip.paste()

            # 4. 防误触与边界校验
            allowed, reason = should_enhance(raw_text)
            if not allowed:
                print(f"[跳过] {reason}")
                return
            if self._last_output and raw_text.strip() == self._last_output.strip():
                print("[跳过] 内容为上一次增强结果，防止重复增强")
                return

            # 5. 本地意图识别（同时作为 AI 的辅助提示与降级兜底）
            cleaned_text = raw_text.strip()
            local_text, scene_id, scene_name, tags = build_enhanced_prompt(cleaned_text)
            enhanced_text = local_text
            engine = "本地规则"
            cost_info = ""

            # 5.1 优先云端 AI 语义改写，失败/超时/熔断时自动降级到本地规则
            if self._llm.configured:
                self._toast.show("⏳ 正在智能优化提示词...")
                started = time.time()
                try:
                    enhanced_text = self._llm.rewrite(cleaned_text, scene_name, tags)
                    engine = "AI 改写"
                    cost_info = f" ({time.time() - started:.1f}s)"
                except Exception as exc:
                    engine = "本地规则（AI 降级）"
                    print(f"[降级] 云端改写失败，已切换本地规则: {exc}")

            # 6. 写入剪贴板并模拟粘贴覆盖（输入框文本仍处于全选状态）
            pyperclip.copy(enhanced_text)
            time.sleep(0.08)
            keyboard.send("ctrl+v")

            # 7. 无感 Toast 提示（不抢占豆包焦点）
            self._last_output = enhanced_text
            self._toast.show(f"✨ {engine}{cost_info} 完成 · 场景【{scene_name}】")

            tag_info = f" | 标签：{','.join(tags)}" if tags else ""
            preview = cleaned_text.replace("\n", " ")[:28]
            print(
                f"[成功] 引擎：{engine}{cost_info} | 场景：【{scene_name}】({scene_id}){tag_info} | "
                f"原句：{preview}{'...' if len(cleaned_text) > 28 else ''}"
            )

        except Exception as exc:
            print(f"[错误] 执行提示词增强时发生异常: {exc}")

        finally:
            # 8. 延迟 0.3 秒恢复用户最初备份的剪贴板内容
            if clipboard_backed_up and original_clipboard is not None:
                time.sleep(0.3)
                try:
                    pyperclip.copy(original_clipboard)
                except Exception as exc:
                    print(f"[警告] 恢复剪贴板失败: {exc}")
            self._enhance_lock.release()

    def _on_hotkey_triggered(self) -> None:
        if not self.enabled:
            return
        # 仅目标窗口激活时响应（需在 config.json 中开启 only_doubao_window）
        if self._config.get("only_doubao_window") and not is_target_window_active(
            self._config.get("window_title_keywords", ["豆包", "Doubao"])
        ):
            return
        threading.Thread(target=self._enhance_prompt, daemon=True).start()

    # ------------------------------------------------------------------
    # 系统托盘菜单与状态管理
    # ------------------------------------------------------------------
    def _get_status_label(self, _item=None) -> str:
        if self.enabled:
            return f"豆包意图增强器 - 运行中 ({HOTKEY.upper()})"
        return "豆包意图增强器 - 已暂停"

    def _get_engine_label(self, _item=None) -> str:
        if self._llm.configured:
            return f"引擎：AI 改写（{self._config.get('model')}）+ 本地兜底"
        return "引擎：本地规则（未配置 api_key）"

    def _get_toggle_label(self, _item=None) -> str:
        return "暂停快捷键" if self.enabled else "恢复快捷键"

    def _open_config(self, _icon=None, _item=None) -> None:
        try:
            os.startfile(get_config_path())
        except Exception as exc:
            print(f"[警告] 无法打开配置文件: {exc}")

    def _toggle_enabled(self, icon: pystray.Icon, _item) -> None:
        self.enabled = not self.enabled
        icon.icon = create_tray_icon_image(enabled=self.enabled)
        icon.update_menu()
        if self.enabled:
            print("[状态] 快捷键监听已恢复。")
            self._toast.show(f"✅ 豆包意图增强器已恢复 ({HOTKEY.upper()})")
        else:
            print("[状态] 快捷键监听已暂停。")
            self._toast.show("⏸️ 豆包意图增强器已暂停")

    def _exit_app(self, icon: pystray.Icon, _item=None) -> None:
        print("[退出] 正在释放热键与系统托盘...")
        self.enabled = False
        self._unhook_hotkey()
        try:
            icon.stop()
        except Exception:
            pass
        self._toast.stop()

    def _register_hotkey(self) -> None:
        if not self._hotkey_registered:
            keyboard.add_hotkey(HOTKEY, self._on_hotkey_triggered)
            self._hotkey_registered = True

    def _unhook_hotkey(self) -> None:
        if self._hotkey_registered:
            try:
                keyboard.unhook_all_hotkeys()
            except Exception:
                pass
            self._hotkey_registered = False

    def _start_tray(self) -> None:
        menu = pystray.Menu(
            pystray.MenuItem(self._get_status_label, None, enabled=False),
            pystray.MenuItem(self._get_engine_label, None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("打开配置文件（填写 API Key）", self._open_config),
            pystray.MenuItem(self._get_toggle_label, self._toggle_enabled),
            pystray.MenuItem("退出程序", self._exit_app),
        )
        self._tray_icon = pystray.Icon(
            name="DoubaoPromptEnhancer",
            icon=create_tray_icon_image(enabled=True),
            title="豆包意图增强器 (Alt+Q)",
            menu=menu,
        )
        self._tray_icon.run_detached()

    # ------------------------------------------------------------------
    # 启动入口
    # ------------------------------------------------------------------
    def run(self) -> None:
        print("=" * 64)
        print("  豆包意图增强伴生插件 (Doubao Prompt Enhancer) - v2.0")
        print("=" * 64)
        print(f"[引擎] {self._get_engine_label()}")
        print(f"[启动] 全局快捷键：{HOTKEY.upper()} | 系统托盘图标已就绪")
        print(f"[配置] {get_config_path()}\n")

        self._register_hotkey()
        self._start_tray()
        self._toast.show(f"✨ 豆包意图增强器 v2.0 已启动 ({HOTKEY.upper()})")

        try:
            self._toast.run()
        except KeyboardInterrupt:
            print("\n[退出] 收到终端中断信号，正在清理...")
        finally:
            self._unhook_hotkey()
            if self._tray_icon is not None:
                try:
                    self._tray_icon.stop()
                except Exception:
                    pass
            print("[退出] 已安全退出程序。")


def main() -> None:
    DoubaoEnhancerApp().run()


if __name__ == "__main__":
    main()
