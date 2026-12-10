"""
豆包桌面端“意图增强”伴生插件（Doubao Prompt Enhancer）
阶段三：系统托盘驻留 + 无感 Toast 悬浮提示 + 多线程安全协调

架构说明：
- 主线程：运行 ToastManager（隐藏 tkinter 主循环），负责安全渲染不抢焦点的悬浮提示
- 托盘线程：运行 pystray 系统托盘图标与右键菜单（状态显示 / 暂停恢复 / 退出）
- 热键回调线程：监听全局 Alt+Q，在独立工作线程中完成剪贴板抓取、意图路由、回填覆盖与恢复
"""

import threading
import time
from typing import Optional

import keyboard
import pystray
import pyperclip

from templates import build_enhanced_prompt, should_enhance
from ui_feedback import ToastManager, create_tray_icon_image

# 快捷键配置
HOTKEY = "alt+q"


class DoubaoEnhancerApp:
    """插件主控应用，统一协调热键监听、托盘菜单与 Toast 提示。"""

    def __init__(self) -> None:
        self.enabled: bool = True
        self._enhance_lock = threading.Lock()
        self._toast = ToastManager(display_ms=1500)
        self._tray_icon: Optional[pystray.Icon] = None
        self._hotkey_registered: bool = False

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

            # 2. 等待并释放修饰键，避免后续模拟 Ctrl+A/C 时出现 Alt+Ctrl 组合键冲突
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

            # 5. 多形态意图路由 + 动态上下文融入
            cleaned_text = raw_text.strip()
            enhanced_text, scene_id, scene_name, tags = build_enhanced_prompt(cleaned_text)

            # 6. 写入剪贴板并模拟粘贴覆盖
            pyperclip.copy(enhanced_text)
            time.sleep(0.08)
            keyboard.send("ctrl+v")

            # 7. 触发右上角无感 Toast 悬浮提示（绝不抢占豆包焦点）
            self._toast.show(f"✨ 已识别为【{scene_name}】，提示词增强完成！")

            tag_info = f" | 标签：{','.join(tags)}" if tags else ""
            preview = cleaned_text.replace("\n", " ")[:28]
            print(
                f"[成功] 场景：【{scene_name}】({scene_id}){tag_info} | "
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
        threading.Thread(target=self._enhance_prompt, daemon=True).start()

    # ------------------------------------------------------------------
    # 系统托盘菜单与状态管理
    # ------------------------------------------------------------------
    def _get_status_label(self, _item=None) -> str:
        if self.enabled:
            return f"豆包意图增强器 - 运行中 ({HOTKEY.upper()})"
        return "豆包意图增强器 - 已暂停"

    def _get_toggle_label(self, _item=None) -> str:
        return "暂停快捷键" if self.enabled else "恢复快捷键"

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
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(self._get_toggle_label, self._toggle_enabled),
            pystray.MenuItem("退出程序", self._exit_app),
        )
        self._tray_icon = pystray.Icon(
            name="DoubaoPromptEnhancer",
            icon=create_tray_icon_image(enabled=True),
            title="豆包意图增强器 (Alt+Q)",
            menu=menu,
        )
        # 在独立线程中运行托盘图标，不阻塞主线程的 tkinter 事件循环
        self._tray_icon.run_detached()

    # ------------------------------------------------------------------
    # 启动入口
    # ------------------------------------------------------------------
    def run(self) -> None:
        print("=" * 64)
        print("  豆包意图增强伴生插件 (Doubao Prompt Enhancer) - 阶段三")
        print("=" * 64)
        print(f"[启动] 全局快捷键：{HOTKEY.upper()} | 系统托盘图标已就绪（任务栏右下角）")
        print("[提示] 右键点击托盘图标可暂停/恢复或安全退出程序。\n")

        self._register_hotkey()
        self._start_tray()

        # 启动后展示一条轻量就绪提示
        self._toast.show(f"✨ 豆包意图增强器已启动 ({HOTKEY.upper()})")

        try:
            # 主线程运行 tkinter 事件循环，安全处理所有 Toast 弹窗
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
    app = DoubaoEnhancerApp()
    app.run()


if __name__ == "__main__":
    main()
