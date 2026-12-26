"""
可视化设置窗口模块（v2.2）

特性：
- 严格运行在主线程 tkinter 事件循环中（由 ToastManager.dispatch 安全拉起）
- 采用双标签页布局：
  1. 「AI 引擎与快捷键」：厂商预设、API Key、一键测试连接、自定义热键与窗口过滤
  2. 「背景记忆与偏好」：改写风格预设、个人/家庭背景记忆、Windows 开机自启动
- 点击“保存并生效”后立即写入 config.json、同步开机自启动注册表并触发免重启热重载
"""

import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable, Dict, Optional, Tuple

from autostart import is_autostart_enabled, set_autostart
from config import (
    MAX_PROFILE_LENGTH,
    PROVIDER_PRESETS,
    STYLE_OPTIONS,
    describe_privacy_mode,
    get_style_info,
    save_config,
    validate_endpoint_security,
)
from llm_rewriter import LLMRewriter

PROFILE_EXAMPLE = "所在城市：长沙\n家里老人有高血糖\n回答尽量简短大白话"


class SettingsDialog:
    """单例管理的可视化设置窗口。"""

    def __init__(
        self,
        root: tk.Tk,
        current_config: Dict[str, Any],
        on_saved: Callable[[Dict[str, Any]], Tuple[bool, str]],
    ) -> None:
        self._root = root
        self._config = dict(current_config)
        self._on_saved = on_saved
        self._win: Optional[tk.Toplevel] = None
        self._testing = False

    def open(self) -> None:
        if self._win is not None:
            try:
                if self._win.winfo_exists():
                    self._win.deiconify()
                    self._win.lift()
                    self._win.focus_force()
                    return
            except Exception:
                self._win = None

        win = tk.Toplevel(self._root)
        self._win = win
        win.title("豆包意图增强器 · 设置中心 (v3.5)")
        win.minsize(520, 540)
        win.resizable(False, False)
        win.attributes("-topmost", True)
        win.protocol("WM_DELETE_WINDOW", self._close)

        width, height = 540, 565
        screen_w = win.winfo_screenwidth()
        screen_h = win.winfo_screenheight()
        x = max(40, (screen_w - width) // 2)
        y = max(40, (screen_h - height) // 2)
        win.geometry(f"{width}x{height}+{x}+{y}")

        style = ttk.Style(win)
        try:
            style.theme_use("vista")
        except Exception:
            pass

        container = ttk.Frame(win, padding=14)
        container.pack(fill="both", expand=True)

        notebook = ttk.Notebook(container)
        notebook.pack(fill="both", expand=True, pady=(0, 10))

        tab_engine = ttk.Frame(notebook, padding=12)
        tab_profile = ttk.Frame(notebook, padding=12)
        notebook.add(tab_engine, text="  AI 引擎与快捷键  ")
        notebook.add(tab_profile, text="  背景记忆与偏好  ")

        # ==============================================================
        # Tab 1: AI 引擎与快捷键
        # ==============================================================
        llm_frame = ttk.LabelFrame(tab_engine, text=" 云端 AI 改写引擎（OpenAI 兼容接口） ", padding=12)
        llm_frame.pack(fill="x", pady=(0, 12))
        llm_frame.columnconfigure(1, weight=1)

        self._var_llm_enabled = tk.BooleanVar(value=bool(self._config.get("llm_enabled", True)))
        ttk.Checkbutton(
            llm_frame,
            text="启用 AI 语义改写（未填 Key / 超时 / 断网时自动降级本地规则）",
            variable=self._var_llm_enabled,
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))

        ttk.Label(llm_frame, text="厂商预设：").grid(row=1, column=0, sticky="w", pady=4)
        preset_names = [p[0] for p in PROVIDER_PRESETS]
        self._var_preset = tk.StringVar(value=self._detect_current_preset())
        preset_combo = ttk.Combobox(
            llm_frame, textvariable=self._var_preset, values=preset_names, state="readonly"
        )
        preset_combo.grid(row=1, column=1, columnspan=2, sticky="ew", pady=4)
        preset_combo.bind("<<ComboboxSelected>>", self._on_preset_selected)

        ttk.Label(llm_frame, text="API Key：").grid(row=2, column=0, sticky="w", pady=4)
        self._var_api_key = tk.StringVar(value=str(self._config.get("api_key", "")))
        self._entry_key = ttk.Entry(llm_frame, textvariable=self._var_api_key, show="*")
        self._entry_key.grid(row=2, column=1, sticky="ew", pady=4, padx=(0, 6))
        self._key_visible = False
        self._btn_toggle_key = ttk.Button(llm_frame, text="显示", width=6, command=self._toggle_key_visibility)
        self._btn_toggle_key.grid(row=2, column=2, pady=4)

        ttk.Label(llm_frame, text="Base URL：").grid(row=3, column=0, sticky="w", pady=4)
        self._var_base_url = tk.StringVar(value=str(self._config.get("base_url", "")))
        ttk.Entry(llm_frame, textvariable=self._var_base_url).grid(
            row=3, column=1, columnspan=2, sticky="ew", pady=4
        )

        ttk.Label(llm_frame, text="Model 名称：").grid(row=4, column=0, sticky="w", pady=4)
        self._var_model = tk.StringVar(value=str(self._config.get("model", "")))
        ttk.Entry(llm_frame, textvariable=self._var_model).grid(
            row=4, column=1, sticky="ew", pady=4, padx=(0, 6)
        )

        timeout_box = ttk.Frame(llm_frame)
        timeout_box.grid(row=4, column=2, sticky="e", pady=4)
        ttk.Label(timeout_box, text="超时(秒):").pack(side="left")
        self._var_timeout = tk.StringVar(value=str(self._config.get("timeout_sec", 4.0)))
        ttk.Entry(timeout_box, textvariable=self._var_timeout, width=5).pack(side="left", padx=(4, 0))

        ttk.Label(
            llm_frame,
            text="安全提示：保存后 API Key 将使用 Windows DPAPI 本地加密存储在 config.json 中。",
            foreground="#666666",
            wraplength=460,
        ).grid(row=5, column=0, columnspan=3, sticky="w", pady=(6, 0))

        hk_frame = ttk.LabelFrame(tab_engine, text=" 快捷键与防误触范围 ", padding=12)
        hk_frame.pack(fill="x")
        hk_frame.columnconfigure(1, weight=1)
        hk_frame.columnconfigure(3, weight=1)

        ttk.Label(hk_frame, text="增强快捷键：").grid(row=0, column=0, sticky="w", pady=4)
        self._var_hotkey = tk.StringVar(value=str(self._config.get("hotkey", "alt+q")))
        ttk.Entry(hk_frame, textvariable=self._var_hotkey, width=14).grid(
            row=0, column=1, sticky="ew", pady=4, padx=(0, 14)
        )

        ttk.Label(hk_frame, text="还原原话：").grid(row=0, column=2, sticky="w", pady=4)
        self._var_undo_hotkey = tk.StringVar(value=str(self._config.get("undo_hotkey", "alt+z")))
        ttk.Entry(hk_frame, textvariable=self._var_undo_hotkey, width=14).grid(
            row=0, column=3, sticky="ew", pady=4
        )

        ttk.Label(
            hk_frame,
            text="示例格式：alt+q、alt+z、ctrl+shift+q（小写加号连接，保存后立即生效）",
            foreground="#666666",
        ).grid(row=1, column=0, columnspan=4, sticky="w", pady=(0, 8))

        self._var_only_doubao = tk.BooleanVar(value=bool(self._config.get("only_doubao_window", False)))
        ttk.Checkbutton(
            hk_frame,
            text="仅在指定窗口激活时响应热键（防止在其他软件误触发）",
            variable=self._var_only_doubao,
        ).grid(row=2, column=0, columnspan=4, sticky="w", pady=(0, 4))

        ttk.Label(hk_frame, text="窗口关键词：").grid(row=3, column=0, sticky="w", pady=4)
        kw_list = self._config.get("window_title_keywords", ["豆包", "Doubao"])
        kw_str = ", ".join(kw_list) if isinstance(kw_list, list) else str(kw_list)
        self._var_keywords = tk.StringVar(value=kw_str)
        ttk.Entry(hk_frame, textvariable=self._var_keywords).grid(
            row=3, column=1, columnspan=3, sticky="ew", pady=4
        )

        self._var_prefer_uia = tk.BooleanVar(value=bool(self._config.get("prefer_uia", True)))
        ttk.Checkbutton(
            hk_frame,
            text="优先使用 Windows UIA 直读直写（不碰剪贴板，不兼容自动回落）",
            variable=self._var_prefer_uia,
        ).grid(row=4, column=0, columnspan=4, sticky="w", pady=(6, 0))

        # ==============================================================
        # Tab 2: 背景记忆与偏好
        # ==============================================================
        style_frame = ttk.LabelFrame(tab_profile, text=" 改写风格 ", padding=12)
        style_frame.pack(fill="x", pady=(0, 12))
        style_frame.columnconfigure(1, weight=1)

        cur_style_id, cur_style_label, cur_style_desc, _ = get_style_info(
            str(self._config.get("style", "plain"))
        )
        ttk.Label(style_frame, text="默认风格：").grid(row=0, column=0, sticky="w", pady=4)
        style_labels = [opt[1] for opt in STYLE_OPTIONS]
        self._var_style_label = tk.StringVar(value=cur_style_label)
        style_combo = ttk.Combobox(
            style_frame, textvariable=self._var_style_label, values=style_labels, state="readonly"
        )
        style_combo.grid(row=0, column=1, sticky="ew", pady=4)
        style_combo.bind("<<ComboboxSelected>>", self._on_style_selected)

        self._var_style_desc = tk.StringVar(value=f"说明：{cur_style_desc}")
        ttk.Label(
            style_frame, textvariable=self._var_style_desc, foreground="#555555", wraplength=440
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))

        # 个人/家庭背景记忆
        profile_frame = ttk.LabelFrame(tab_profile, text=" 个人 / 家庭背景记忆（User Profile） ", padding=12)
        profile_frame.pack(fill="x", pady=(0, 12))

        self._var_profile_enabled = tk.BooleanVar(
            value=bool(self._config.get("profile_enabled", False))
        )
        ttk.Checkbutton(
            profile_frame,
            text="启用背景记忆（仅与问题相关时自动融入）",
            variable=self._var_profile_enabled,
        ).pack(anchor="w", pady=(0, 6))

        self._txt_profile = tk.Text(
            profile_frame,
            height=6,
            wrap="word",
            font=("Microsoft YaHei UI", 9),
            relief="solid",
            borderwidth=1,
        )
        self._txt_profile.pack(fill="x")
        existing_profile = str(self._config.get("user_profile", "")).strip()
        if existing_profile:
            self._txt_profile.insert("1.0", existing_profile)
        self._txt_profile.bind("<KeyRelease>", lambda _e: self._update_profile_count())

        profile_footer = ttk.Frame(profile_frame)
        profile_footer.pack(fill="x", pady=(6, 0))

        self._var_profile_count = tk.StringVar(value="")
        ttk.Label(profile_footer, textvariable=self._var_profile_count, foreground="#666666").pack(
            side="left"
        )
        ttk.Button(profile_footer, text="填入示例", command=self._fill_profile_example).pack(side="right")
        self._update_profile_count()

        # 系统集成（开机自启动）
        sys_frame = ttk.LabelFrame(tab_profile, text=" 系统集成 ", padding=12)
        sys_frame.pack(fill="x")

        self._var_autostart = tk.BooleanVar(value=is_autostart_enabled())
        ttk.Checkbutton(
            sys_frame,
            text="开机自动启动（静默运行到右下角托盘）",
            variable=self._var_autostart,
        ).pack(anchor="w")
        ttk.Label(
            sys_frame,
            text="提示：写入当前用户注册表 Run 项，无需管理员权限；可随时在托盘菜单勾选切换。",
            foreground="#666666",
            wraplength=440,
        ).pack(anchor="w", pady=(4, 0))

        # ==============================================================
        # 底部隐私模式审计状态栏与操作按钮
        # ==============================================================
        priv_level, priv_msg = describe_privacy_mode(self._config)
        priv_color = "#DC2626" if priv_level == "warn" else ("#16A34A" if priv_level in ("local", "ollama") else "#2563EB")
        self._var_status = tk.StringVar(value=priv_msg)
        self._lbl_status = ttk.Label(
            container, textvariable=self._var_status, foreground=priv_color, wraplength=500
        )
        self._lbl_status.pack(fill="x", pady=(0, 8))

        btn_bar = ttk.Frame(container)
        btn_bar.pack(fill="x")

        self._btn_test = ttk.Button(btn_bar, text="测试 AI 连接", command=self._on_test_connection)
        self._btn_test.pack(side="left")

        ttk.Button(btn_bar, text="取消", command=self._close).pack(side="right", padx=(8, 0))
        ttk.Button(btn_bar, text="保存并生效", command=self._on_save).pack(side="right")

        win.lift()
        win.focus_force()

    def _detect_current_preset(self) -> str:
        cur_url = str(self._config.get("base_url", "")).strip().rstrip("/")
        for name, url, _ in PROVIDER_PRESETS:
            if url and url.rstrip("/") == cur_url:
                return name
        return PROVIDER_PRESETS[-1][0]

    def _get_selected_style_id(self) -> str:
        label = self._var_style_label.get()
        for sid, s_label, _, _ in STYLE_OPTIONS:
            if s_label == label:
                return sid
        return "plain"

    def _on_style_selected(self, _event=None) -> None:
        _, _, desc, _ = get_style_info(self._get_selected_style_id())
        self._var_style_desc.set(f"说明：{desc}")

    def _fill_profile_example(self) -> None:
        self._txt_profile.delete("1.0", "end")
        self._txt_profile.insert("1.0", PROFILE_EXAMPLE)
        self._var_profile_enabled.set(True)
        self._update_profile_count()

    def _update_profile_count(self) -> None:
        content = self._txt_profile.get("1.0", "end-1c").strip()
        length = len(content)
        if length > MAX_PROFILE_LENGTH:
            self._var_profile_count.set(f"{length} / {MAX_PROFILE_LENGTH} 字（保存时将自动截断）")
        else:
            self._var_profile_count.set(f"{length} / {MAX_PROFILE_LENGTH} 字")

    def _on_preset_selected(self, _event=None) -> None:
        selected = self._var_preset.get()
        for name, url, model in PROVIDER_PRESETS:
            if name == selected:
                if url:
                    self._var_base_url.set(url)
                if model:
                    self._var_model.set(model)
                break

    def _toggle_key_visibility(self) -> None:
        self._key_visible = not self._key_visible
        self._entry_key.configure(show="" if self._key_visible else "*")
        self._btn_toggle_key.configure(text="隐藏" if self._key_visible else "显示")

    def _collect_form(self) -> Dict[str, Any]:
        cfg = dict(self._config)
        cfg["llm_enabled"] = self._var_llm_enabled.get()
        cfg["api_key"] = self._var_api_key.get().strip()
        cfg["base_url"] = self._var_base_url.get().strip()
        cfg["model"] = self._var_model.get().strip()
        cfg["timeout_sec"] = float(self._var_timeout.get().strip())
        cfg["hotkey"] = self._var_hotkey.get().strip().lower()
        cfg["undo_hotkey"] = self._var_undo_hotkey.get().strip().lower()
        cfg["style"] = self._get_selected_style_id()
        cfg["profile_enabled"] = self._var_profile_enabled.get()
        cfg["user_profile"] = self._txt_profile.get("1.0", "end-1c").strip()[:MAX_PROFILE_LENGTH]
        cfg["auto_start"] = self._var_autostart.get()
        cfg["prefer_uia"] = self._var_prefer_uia.get()
        cfg["only_doubao_window"] = self._var_only_doubao.get()
        kw_raw = self._var_keywords.get().replace("，", ",")
        cfg["window_title_keywords"] = [x.strip() for x in kw_raw.split(",") if x.strip()] or ["豆包", "Doubao"]
        return cfg

    def _on_test_connection(self) -> None:
        if self._testing:
            return
        try:
            test_cfg = self._collect_form()
        except ValueError:
            self._set_status("❌ 超时时间请填写有效数字（例如 4.0）。", "#DC2626")
            return

        if not test_cfg["api_key"]:
            self._set_status("⚠️ 请先填写 API Key 再测试连接。", "#D97706")
            return
        if not test_cfg["base_url"] or not test_cfg["model"]:
            self._set_status("⚠️ 请先填写 Base URL 和 Model 名称。", "#D97706")
            return

        self._testing = True
        self._btn_test.configure(state="disabled")
        self._set_status("⏳ 正在测试模型连通性，请稍候...", "#2563EB")

        def worker() -> None:
            started = time.time()
            try:
                rewriter = LLMRewriter(test_cfg)
                active_profile = test_cfg["user_profile"] if test_cfg["profile_enabled"] else ""
                sample = rewriter.rewrite(
                    "血糖高能吃西瓜吗",
                    "饮食忌口",
                    [],
                    style=test_cfg["style"],
                    user_profile=active_profile,
                )
                elapsed = time.time() - started
                preview = sample.replace("\n", " ")[:36]
                self._root.after(
                    0,
                    lambda: self._finish_test(
                        f"✅ 连接成功 ({elapsed:.1f}s) · 示例：{preview}...", "#16A34A"
                    ),
                )
            except Exception as exc:
                self._root.after(
                    0, lambda e=exc: self._finish_test(f"❌ 连接失败：{e}", "#DC2626")
                )

        threading.Thread(target=worker, daemon=True).start()

    def _finish_test(self, text: str, color: str) -> None:
        self._testing = False
        if self._win is not None and self._win.winfo_exists():
            self._btn_test.configure(state="normal")
            self._set_status(text, color)

    def _set_status(self, text: str, color: str) -> None:
        self._var_status.set(text)
        self._lbl_status.configure(foreground=color)

    def _on_save(self) -> None:
        try:
            new_cfg = self._collect_form()
        except ValueError:
            messagebox.showerror("参数错误", "超时时间必须是有效数字（例如 4.0）。", parent=self._win)
            return

        if not new_cfg["hotkey"] or not new_cfg["undo_hotkey"]:
            messagebox.showerror("快捷键错误", "增强快捷键和还原快捷键均不能为空。", parent=self._win)
            return

        if new_cfg["hotkey"] == new_cfg["undo_hotkey"]:
            messagebox.showerror("快捷键冲突", "增强快捷键和还原快捷键不能相同。", parent=self._win)
            return

        if new_cfg["llm_enabled"] and (new_cfg["api_key"] or new_cfg["base_url"]):
            sec_ok, sec_err = validate_endpoint_security(new_cfg["base_url"], new_cfg["api_key"])
            if not sec_ok:
                messagebox.showerror("传输安全拦截", sec_err, parent=self._win)
                return

        # 同步 Windows 开机自启动注册表项
        auto_ok, auto_err = set_autostart(new_cfg["auto_start"])
        if not auto_ok:
            messagebox.showerror("开机自启动设置失败", auto_err, parent=self._win)
            return

        try:
            saved = save_config(new_cfg)
        except OSError as exc:
            messagebox.showerror("保存失败", f"无法写入 config.json：{exc}", parent=self._win)
            return

        ok, msg = self._on_saved(saved)
        if not ok:
            messagebox.showerror("热重载失败", msg, parent=self._win)
            return

        self._close()

    def _close(self) -> None:
        if self._win is not None:
            try:
                self._win.destroy()
            except Exception:
                pass
            self._win = None
