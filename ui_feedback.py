"""
UI 交互与视觉反馈模块（阶段三）

包含：
1. create_tray_icon_image(enabled)：使用 Pillow 动态绘制蓝白配色圆角托盘图标（无需外部 .ico 文件）
2. ToastManager：基于 tkinter + Windows WS_EX_NOACTIVATE 的无边框半透明圆角悬浮提示，
   严格运行在主线程，通过线程安全队列接收通知，展示 1.5 秒后平滑淡出且绝不抢占目标窗口焦点。
"""

import ctypes
import queue
import sys
import tkinter as tk
from typing import Any, Callable, Optional, Tuple

from PIL import Image, ImageDraw


# Windows 窗口样式常量（用于弹窗不抢占焦点、不出现在任务栏）
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
SW_SHOWNOACTIVATE = 4


def create_tray_icon_image(enabled: bool = True) -> Image.Image:
    """
    动态绘制 64x64 蓝白配色圆角图标（暂停状态自动切换为灰白色）。
    """
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 运行中：豆包风清爽科技蓝；已暂停：中性灰
    bg_color = (37, 99, 235, 255) if enabled else (120, 130, 145, 255)
    accent_color = (255, 255, 255, 255)

    # 圆角底板
    draw.rounded_rectangle((4, 4, size - 4, size - 4), radius=16, fill=bg_color)

    # 中心绘制简洁的“星光/对话增强”几何图形（四角星 + 右上角小光点）
    cx, cy = 30, 34
    outer = 16
    inner = 5
    star_points = [
        (cx, cy - outer),
        (cx + inner, cy - inner),
        (cx + outer, cy),
        (cx + inner, cy + inner),
        (cx, cy + outer),
        (cx - inner, cy + inner),
        (cx - outer, cy),
        (cx - inner, cy - inner),
    ]
    draw.polygon(star_points, fill=accent_color)

    # 右上角小光点
    draw.ellipse((42, 13, 50, 21), fill=accent_color)

    return img


def _apply_no_activate_style(window: tk.Toplevel) -> None:
    """在 Windows 下为弹窗设置 WS_EX_NOACTIVATE，避免抢占豆包输入框焦点。"""
    if sys.platform != "win32":
        return
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        if not hwnd:
            hwnd = window.winfo_id()
        style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        style |= WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        ctypes.windll.user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
    except Exception:
        # 非关键增强：若调用失败则退回默认无边框置顶显示
        pass


class ToastManager:
    """
    线程安全的桌面 Toast 悬浮提示管理器。
    必须在主线程实例化并调用 run()，后台线程通过 show() / stop() 安全投递指令。
    """

    def __init__(self, display_ms: int = 1500) -> None:
        self.display_ms = display_ms
        self._queue: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
        self._root = tk.Tk()
        self._root.withdraw()  # 隐藏主窗口
        self._active_toast: Optional[tk.Toplevel] = None
        self._fade_job: Optional[str] = None
        self._running = True

    def show(self, message: str) -> None:
        """从任意线程安全请求弹出一条 Toast 提示。"""
        if self._running:
            self._queue.put(("toast", message))

    def dispatch(self, callback: Callable[[tk.Tk], None]) -> None:
        """从任意线程安全调度一个回调在 tkinter 主线程中执行（如打开设置窗口）。"""
        if self._running:
            self._queue.put(("call", callback))

    def stop(self) -> None:
        """从任意线程安全请求退出 tkinter 主循环。"""
        self._running = False
        self._queue.put(("quit", None))

    def run(self) -> None:
        """启动主线程事件循环（阻塞直到 stop() 被调用）。"""
        self._poll_queue()
        self._root.mainloop()

    def _poll_queue(self) -> None:
        """定时轮询消息队列，确保所有 tkinter UI 操作均在主线程执行。"""
        try:
            while True:
                action, payload = self._queue.get_nowait()
                if action == "quit":
                    self._destroy_active_toast()
                    self._root.quit()
                    self._root.destroy()
                    return
                if action == "toast" and payload:
                    self._render_toast(payload)
                elif action == "call" and callable(payload):
                    try:
                        payload(self._root)
                    except Exception as exc:
                        print(f"[错误] 主线程 UI 回调执行失败: {exc}")
        except queue.Empty:
            pass

        if self._running:
            self._root.after(50, self._poll_queue)

    def _destroy_active_toast(self) -> None:
        if self._fade_job is not None:
            try:
                self._root.after_cancel(self._fade_job)
            except Exception:
                pass
            self._fade_job = None

        if self._active_toast is not None:
            try:
                self._active_toast.destroy()
            except Exception:
                pass
            self._active_toast = None

    def _draw_rounded_rect(
        self, canvas: tk.Canvas, x1: int, y1: int, x2: int, y2: int, r: int, **kwargs
    ) -> int:
        points = [
            x1 + r, y1,
            x2 - r, y1,
            x2, y1,
            x2, y1 + r,
            x2, y2 - r,
            x2, y2,
            x2 - r, y2,
            x1 + r, y2,
            x1, y2,
            x1, y2 - r,
            x1, y1 + r,
            x1, y1,
        ]
        return canvas.create_polygon(points, smooth=True, **kwargs)

    def _render_toast(self, message: str) -> None:
        """在屏幕右上角绘制深灰半透明圆角无焦点悬浮提示。"""
        self._destroy_active_toast()

        toast = tk.Toplevel(self._root)
        toast.withdraw()
        toast.overrideredirect(True)
        toast.attributes("-topmost", True)

        # 使用特定底色作为透明色，实现真正的圆角边缘
        transparent_key = "#010203"
        bg_color = "#1F242D"
        border_color = "#3B82F6"
        text_color = "#FFFFFF"

        toast.configure(bg=transparent_key)
        if sys.platform == "win32":
            toast.attributes("-transparentcolor", transparent_key)

        # 根据文字长度动态计算气泡宽度
        font_spec = ("Microsoft YaHei UI", 10, "bold")
        approx_width = max(280, min(520, len(message) * 15 + 48))
        height = 46

        canvas = tk.Canvas(
            toast,
            width=approx_width,
            height=height,
            bg=transparent_key,
            highlightthickness=0,
            bd=0,
        )
        canvas.pack()

        # 绘制圆角背景框与细微蓝色描边
        self._draw_rounded_rect(
            canvas, 2, 2, approx_width - 2, height - 2, r=14,
            fill=bg_color, outline=border_color, width=1.5
        )
        canvas.create_text(
            approx_width // 2,
            height // 2,
            text=message,
            fill=text_color,
            font=font_spec,
        )

        # 定位在主屏幕右上角（留出合理边距）
        screen_w = toast.winfo_screenwidth()
        x = screen_w - approx_width - 28
        y = 32
        toast.geometry(f"{approx_width}x{height}+{x}+{y}")

        initial_alpha = 0.92
        toast.attributes("-alpha", initial_alpha)

        if sys.platform == "win32":
            _apply_no_activate_style(toast)
        else:
            toast.deiconify()

        self._active_toast = toast
        self._fade_job = self._root.after(
            self.display_ms, lambda: self._fade_out(toast, initial_alpha)
        )

    def _fade_out(self, toast: tk.Toplevel, alpha: float) -> None:
        """平滑淡出销毁。"""
        if toast is not self._active_toast:
            return
        next_alpha = alpha - 0.12
        if next_alpha <= 0.05:
            self._destroy_active_toast()
            return
        try:
            toast.attributes("-alpha", next_alpha)
            self._fade_job = self._root.after(
                28, lambda: self._fade_out(toast, next_alpha)
            )
        except Exception:
            self._destroy_active_toast()
