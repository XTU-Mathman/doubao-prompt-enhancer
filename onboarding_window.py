"""
首次启动 3 步新手引导向导模块（v3.2）

目标：彻底消除普通用户/长辈的第 0 步上手门槛：
- Step 1：选择改写风格与（可选）家庭背景记忆
- Step 2：选择「零配置纯本地免费模式」或「AI 语义增强模式」（支持一键预设与测试连接）
- Step 3：现场 10 秒体验前后对比（内置 3 个生活化示例短句，也可自输验证）
"""

import threading
import time
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Dict, List, Optional, Tuple

from config import MAX_PROFILE_LENGTH, PROVIDER_PRESETS, STYLE_OPTIONS, save_config
from llm_rewriter import LLMRewriter
from templates import build_enhanced_prompt, should_enhance

DEMO_SAMPLES: List[Tuple[str, str]] = [
    ("饮食忌口", "我妈血糖高能吃西瓜吗"),
    ("高情商婉拒", "亲戚找我借钱怎么委婉拒绝"),
    ("政务办事", "异地就医备案在手机上怎么办理"),
]


class OnboardingWizard:
    """单例管理的 3 步新手引导窗口（运行于主线程 tkinter 循环）。"""

    def __init__(
        self,
        root: tk.Tk,
        current_config: Dict[str, Any],
        on_completed: Callable[[Dict[str, Any]], Tuple[bool, str]],
    ) -> None:
        self._root = root
        self._config = dict(current_config)
        self._on_completed = on_completed
        self._win: Optional[tk.Toplevel] = None
        self._step: int = 0
        self._testing: bool = False
        self._trying: bool = False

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
        win.title("欢迎使用豆包提问优化助手 · 3 步快速上手 (v3.2)")
        win.minsize(560, 480)
        win.resizable(False, False)
        win.attributes("-topmost", True)
        win.protocol("WM_DELETE_WINDOW", self._skip_and_close)

        width, height = 580, 500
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

        # 顶部步骤条
        header = tk.Frame(win, bg="#2563eb", padx=18, pady=14)
        header.pack(fill="x")
        self._lbl_title = tk.Label(
            header,
            text="欢迎使用 Doubao Prompt Enhancer",
            bg="#2563eb",
            fg="#ffffff",
            font=("Microsoft YaHei UI", 13, "bold"),
            anchor="w",
        )
        self._lbl_title.pack(fill="x")
        self._lbl_subtitle = tk.Label(
            header,
            text="只需 30 秒，让大白话一键变成大模型最爱答的清晰好提问",
            bg="#2563eb",
            fg="#dbeafe",
            font=("Microsoft YaHei UI", 9),
            anchor="w",
        )
        self._lbl_subtitle.pack(fill="x", pady=(3, 0))

        # 主内容容器
        body = ttk.Frame(win, padding=16)
        body.pack(fill="both", expand=True)

        self._step_frames: List[ttk.Frame] = [
            ttk.Frame(body),
            ttk.Frame(body),
            ttk.Frame(body),
        ]

        self._build_step1(self._step_frames[0])
        self._build_step2(self._step_frames[1])
        self._build_step3(self._step_frames[2])

        # 底部导航栏
        footer = ttk.Frame(win, padding=(16, 8, 16, 14))
        footer.pack(fill="x")

        self._lbl_progress = ttk.Label(footer, text="步骤 1 / 3", foreground="#64748b")
        self._lbl_progress.pack(side="left")

        btn_group = ttk.Frame(footer)
        btn_group.pack(side="right")

        self._btn_skip = ttk.Button(btn_group, text="跳过引导", command=self._skip_and_close)
        self._btn_skip.pack(side="left", padx=(0, 8))

        self._btn_prev = ttk.Button(btn_group, text="上一步", command=self._prev_step)
        self._btn_prev.pack(side="left", padx=(0, 8))

        self._btn_next = ttk.Button(btn_group, text="下一步 →", command=self._next_step)
        self._btn_next.pack(side="left")

        self._show_step(0)

    # ------------------------------------------------------------------
    # Step 1：改写风格 + 背景记忆
    # ------------------------------------------------------------------
    def _build_step1(self, parent: ttk.Frame) -> None:
        ttk.Label(
            parent,
            text="第 1 步：选择默认改写风格（可随时在托盘切换）",
            font=("Microsoft YaHei UI", 10, "bold"),
        ).pack(anchor="w", pady=(0, 10))

        self._var_style = tk.StringVar(value=str(self._config.get("style", "plain")))
        style_box = ttk.LabelFrame(parent, text=" 常用回答偏好 ", padding=10)
        style_box.pack(fill="x", pady=(0, 14))

        for style_id, label, desc, _ in STYLE_OPTIONS:
            ttk.Radiobutton(
                style_box,
                text=f"{label}  —  {desc}",
                value=style_id,
                variable=self._var_style,
            ).pack(anchor="w", pady=4)

        prof_box = ttk.LabelFrame(parent, text=" 个人 / 家庭背景记忆（可选，仅相关问题才会自动融入） ", padding=10)
        prof_box.pack(fill="both", expand=True)

        self._var_profile_enabled = tk.BooleanVar(value=bool(self._config.get("profile_enabled", False)))
        ttk.Checkbutton(
            prof_box,
            text="启用背景记忆（避免每次重复解释城市或家人健康情况）",
            variable=self._var_profile_enabled,
        ).pack(anchor="w", pady=(0, 6))

        self._txt_profile = tk.Text(prof_box, height=4, font=("Microsoft YaHei UI", 9), wrap="word")
        self._txt_profile.pack(fill="both", expand=True)
        existing_profile = str(self._config.get("user_profile", "")).strip()
        if existing_profile:
            self._txt_profile.insert("1.0", existing_profile)
        else:
            self._txt_profile.insert("1.0", "例：居住在长沙；家里老人有高血糖；回答请简短直白")

    # ------------------------------------------------------------------
    # Step 2：改写引擎模式
    # ------------------------------------------------------------------
    def _build_step2(self, parent: ttk.Frame) -> None:
        ttk.Label(
            parent,
            text="第 2 步：选择改写引擎（无需 Key 也能立刻免费使用）",
            font=("Microsoft YaHei UI", 10, "bold"),
        ).pack(anchor="w", pady=(0, 10))

        initial_mode = "llm" if (self._config.get("llm_enabled", True) and self._config.get("api_key")) else "local"
        self._var_mode = tk.StringVar(value=initial_mode)

        mode_frame = ttk.Frame(parent)
        mode_frame.pack(fill="x", pady=(0, 10))

        ttk.Radiobutton(
            mode_frame,
            text="零配置纯本地免费模式（离线可用，0 费用，支持 12 类高频生活场景）",
            value="local",
            variable=self._var_mode,
            command=self._sync_mode_state,
        ).pack(anchor="w", pady=3)
        ttk.Radiobutton(
            mode_frame,
            text="AI 语义增强模式（填入 API Key，改写更自然灵活；失败自动回落本地）",
            value="llm",
            variable=self._var_mode,
            command=self._sync_mode_state,
        ).pack(anchor="w", pady=3)

        self._ai_box = ttk.LabelFrame(parent, text=" AI 接口配置（API Key 保存后自动使用 Windows DPAPI 本地加密） ", padding=10)
        self._ai_box.pack(fill="both", expand=True)
        self._ai_box.columnconfigure(1, weight=1)

        preset_names = [p[0] for p in PROVIDER_PRESETS]
        self._var_preset = tk.StringVar(value=preset_names[0])
        ttk.Label(self._ai_box, text="快捷预设：").grid(row=0, column=0, sticky="w", pady=4)
        self._cmb_preset = ttk.Combobox(
            self._ai_box, textvariable=self._var_preset, values=preset_names, state="readonly"
        )
        self._cmb_preset.grid(row=0, column=1, sticky="ew", pady=4)
        self._cmb_preset.bind("<<ComboboxSelected>>", self._on_preset_selected)

        self._var_base_url = tk.StringVar(value=str(self._config.get("base_url", PROVIDER_PRESETS[0][1])))
        ttk.Label(self._ai_box, text="Base URL：").grid(row=1, column=0, sticky="w", pady=4)
        self._ent_base_url = ttk.Entry(self._ai_box, textvariable=self._var_base_url)
        self._ent_base_url.grid(row=1, column=1, sticky="ew", pady=4)

        self._var_model = tk.StringVar(value=str(self._config.get("model", PROVIDER_PRESETS[0][2])))
        ttk.Label(self._ai_box, text="模型名称：").grid(row=2, column=0, sticky="w", pady=4)
        self._ent_model = ttk.Entry(self._ai_box, textvariable=self._var_model)
        self._ent_model.grid(row=2, column=1, sticky="ew", pady=4)

        self._var_api_key = tk.StringVar(value=str(self._config.get("api_key", "")))
        ttk.Label(self._ai_box, text="API Key：").grid(row=3, column=0, sticky="w", pady=4)
        self._ent_api_key = ttk.Entry(self._ai_box, textvariable=self._var_api_key, show="*")
        self._ent_api_key.grid(row=3, column=1, sticky="ew", pady=4)

        test_row = ttk.Frame(self._ai_box)
        test_row.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self._btn_test = ttk.Button(test_row, text="测试连接", command=self._test_ai_connection)
        self._btn_test.pack(side="left")
        self._lbl_test_status = ttk.Label(test_row, text="", foreground="#475569")
        self._lbl_test_status.pack(side="left", padx=(10, 0))

        self._sync_mode_state()

    def _on_preset_selected(self, _event=None) -> None:
        name = self._var_preset.get()
        for p_name, p_url, p_model in PROVIDER_PRESETS:
            if p_name == name and p_url:
                self._var_base_url.set(p_url)
                self._var_model.set(p_model)
                break

    def _sync_mode_state(self) -> None:
        state = "normal" if self._var_mode.get() == "llm" else "disabled"
        for widget in (self._ent_base_url, self._ent_model, self._ent_api_key, self._btn_test):
            widget.configure(state=state)
        self._cmb_preset.configure(state="readonly" if state == "normal" else "disabled")

    def _test_ai_connection(self) -> None:
        if self._testing:
            return
        draft = self._collect_config(mark_completed=False)
        if not draft.get("api_key"):
            self._lbl_test_status.configure(text="请先填入 API Key", foreground="#dc2626")
            return
        self._testing = True
        self._btn_test.configure(state="disabled")
        self._lbl_test_status.configure(text="正在连接测试...", foreground="#2563eb")

        def _worker() -> None:
            started = time.time()
            try:
                rewriter = LLMRewriter(draft)
                sample = rewriter.rewrite("血糖高能吃西瓜吗", "饮食忌口", style=draft["style"])
                elapsed = int((time.time() - started) * 1000)
                msg = f"连接成功 ({elapsed}ms)：{sample[:24]}..."
                color = "#15803d"
            except Exception as exc:
                msg = f"连接失败：{str(exc)[:46]}"
                color = "#dc2626"

            def _done() -> None:
                self._testing = False
                if self._win and self._win.winfo_exists():
                    self._sync_mode_state()
                    self._lbl_test_status.configure(text=msg, foreground=color)

            self._root.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Step 3：现场 10 秒试改写对比
    # ------------------------------------------------------------------
    def _build_step3(self, parent: ttk.Frame) -> None:
        ttk.Label(
            parent,
            text="第 3 步：现场体验 10 秒前后对比（以后在豆包里按 Alt+Q 即可一键触发）",
            font=("Microsoft YaHei UI", 10, "bold"),
        ).pack(anchor="w", pady=(0, 8))

        chip_row = ttk.Frame(parent)
        chip_row.pack(fill="x", pady=(0, 8))
        ttk.Label(chip_row, text="一键试句：").pack(side="left")
        for label, sample_text in DEMO_SAMPLES:
            ttk.Button(
                chip_row,
                text=label,
                command=lambda s=sample_text: self._fill_and_try(s),
            ).pack(side="left", padx=(4, 0))

        input_row = ttk.Frame(parent)
        input_row.pack(fill="x", pady=(0, 8))
        self._var_demo_input = tk.StringVar(value=DEMO_SAMPLES[0][1])
        ttk.Entry(input_row, textvariable=self._var_demo_input).pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._btn_try = ttk.Button(input_row, text="✨ 立即试改写", command=self._run_demo_try)
        self._btn_try.pack(side="left")

        result_box = ttk.LabelFrame(parent, text=" 优化后效果预览 ", padding=8)
        result_box.pack(fill="both", expand=True)

        self._lbl_demo_meta = ttk.Label(
            result_box,
            text="点击上方「✨ 立即试改写」查看实时效果",
            foreground="#64748b",
        )
        self._lbl_demo_meta.pack(anchor="w", pady=(0, 4))

        self._txt_demo_output = tk.Text(result_box, height=8, font=("Microsoft YaHei UI", 9), wrap="word")
        self._txt_demo_output.pack(fill="both", expand=True)
        self._txt_demo_output.configure(state="disabled")

    def _fill_and_try(self, sample_text: str) -> None:
        self._var_demo_input.set(sample_text)
        self._run_demo_try()

    def _run_demo_try(self) -> None:
        if self._trying:
            return
        text = self._var_demo_input.get().strip()
        allowed, reason = should_enhance(text)
        if not allowed:
            self._set_demo_output(f"已跳过：{reason}", "边界守卫提示")
            return

        draft = self._collect_config(mark_completed=False)
        self._trying = True
        self._btn_try.configure(state="disabled")
        self._lbl_demo_meta.configure(text="⏳ 正在生成优化示例...", foreground="#2563eb")

        def _worker() -> None:
            started = time.time()
            active_profile = draft["user_profile"] if draft["profile_enabled"] else ""
            local_text, _, scene_name, tags = build_enhanced_prompt(
                text, style=draft["style"], user_profile=active_profile
            )
            final_text = local_text
            engine_label = "本地规则引擎"
            if draft["llm_enabled"] and draft["api_key"]:
                try:
                    rewriter = LLMRewriter(draft)
                    final_text = rewriter.rewrite(
                        text, scene_name, tags, style=draft["style"], user_profile=active_profile
                    )
                    engine_label = f"AI 语义改写 ({draft['model']})"
                except Exception as exc:
                    engine_label = f"本地规则兜底（AI 暂不可用：{str(exc)[:24]}）"
            elapsed = int((time.time() - started) * 1000)

            def _done() -> None:
                self._trying = False
                if self._win and self._win.winfo_exists():
                    self._btn_try.configure(state="normal")
                    self._set_demo_output(
                        final_text,
                        f"引擎：{engine_label} · 场景：{scene_name} · 耗时：{elapsed}ms",
                    )

            self._root.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _set_demo_output(self, content: str, meta: str) -> None:
        self._lbl_demo_meta.configure(text=meta, foreground="#15803d")
        self._txt_demo_output.configure(state="normal")
        self._txt_demo_output.delete("1.0", "end")
        self._txt_demo_output.insert("1.0", content)
        self._txt_demo_output.configure(state="disabled")

    # ------------------------------------------------------------------
    # 步骤切换与配置落盘
    # ------------------------------------------------------------------
    def _show_step(self, idx: int) -> None:
        self._step = max(0, min(2, idx))
        for i, frame in enumerate(self._step_frames):
            if i == self._step:
                frame.pack(fill="both", expand=True)
            else:
                frame.pack_forget()

        self._lbl_progress.configure(text=f"步骤 {self._step + 1} / 3")
        self._btn_prev.configure(state="normal" if self._step > 0 else "disabled")
        self._btn_next.configure(text="完成并开始使用 ✓" if self._step == 2 else "下一步 →")

        if self._step == 2 and not self._txt_demo_output.get("1.0", "end").strip():
            self._run_demo_try()

    def _prev_step(self) -> None:
        self._show_step(self._step - 1)

    def _next_step(self) -> None:
        if self._step < 2:
            self._show_step(self._step + 1)
            return
        self._finish()

    def _collect_config(self, mark_completed: bool = True) -> Dict[str, Any]:
        cfg = dict(self._config)
        cfg["style"] = self._var_style.get()
        cfg["profile_enabled"] = bool(self._var_profile_enabled.get())
        raw_profile = self._txt_profile.get("1.0", "end").strip()
        if raw_profile.startswith("例："):
            raw_profile = ""
        cfg["user_profile"] = raw_profile[:MAX_PROFILE_LENGTH]

        use_llm = self._var_mode.get() == "llm"
        cfg["llm_enabled"] = use_llm
        if use_llm:
            cfg["base_url"] = self._var_base_url.get().strip() or cfg.get("base_url", "")
            cfg["model"] = self._var_model.get().strip() or cfg.get("model", "")
            cfg["api_key"] = self._var_api_key.get().strip()

        if mark_completed:
            cfg["onboarding_completed"] = True
        return cfg

    def _finish(self) -> None:
        new_cfg = self._collect_config(mark_completed=True)
        saved = save_config(new_cfg)
        self._on_completed(saved)
        self._close()

    def _skip_and_close(self) -> None:
        cfg = dict(self._config)
        cfg["onboarding_completed"] = True
        try:
            saved = save_config(cfg)
            self._on_completed(saved)
        except Exception:
            pass
        self._close()

    def _close(self) -> None:
        if self._win is not None:
            try:
                self._win.destroy()
            except Exception:
                pass
            self._win = None
