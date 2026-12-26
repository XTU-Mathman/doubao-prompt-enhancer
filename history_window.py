"""
改写历史记录可视化面板（v2.4）

- 严格运行在主线程 tkinter 事件循环中（由 ToastManager.dispatch 安全拉起）
- 支持关键词实时搜索、双栏对照查看原始输入与改写结果、一键复制、单条删除与清空历史
"""

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable, Dict, List, Optional

from clipboard_guard import set_clipboard_text
from history_store import clear_history, delete_history_item, search_history


class HistoryDialog:
    """单例管理的改写历史记录窗口。"""

    def __init__(
        self,
        root: tk.Tk,
        on_copy_notify: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._root = root
        self._on_copy_notify = on_copy_notify
        self._win: Optional[tk.Toplevel] = None
        self._items: List[Dict[str, Any]] = []
        self._item_map: Dict[str, Dict[str, Any]] = {}

    def open(self) -> None:
        if self._win is not None:
            try:
                if self._win.winfo_exists():
                    self._win.deiconify()
                    self._win.lift()
                    self._win.focus_force()
                    self._reload_list()
                    return
            except Exception:
                self._win = None

        win = tk.Toplevel(self._root)
        self._win = win
        win.title("豆包意图增强器 · 改写历史 (v3.0)")
        win.minsize(680, 480)
        win.attributes("-topmost", True)
        win.protocol("WM_DELETE_WINDOW", self._close)

        width, height = 740, 540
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

        container = ttk.Frame(win, padding=12)
        container.pack(fill="both", expand=True)

        # ---- 顶部搜索与操作栏 ----
        top_bar = ttk.Frame(container)
        top_bar.pack(fill="x", pady=(0, 8))

        ttk.Label(top_bar, text="搜索：").pack(side="left")
        self._var_search = tk.StringVar()
        entry_search = ttk.Entry(top_bar, textvariable=self._var_search, width=28)
        entry_search.pack(side="left", padx=(4, 8))
        entry_search.bind("<KeyRelease>", lambda _e: self._reload_list())

        self._var_count = tk.StringVar(value="共 0 条")
        ttk.Label(top_bar, textvariable=self._var_count, foreground="#666666").pack(side="left")

        ttk.Button(top_bar, text="清空历史", command=self._on_clear_all).pack(side="right", padx=(6, 0))
        ttk.Button(top_bar, text="刷新", command=self._reload_list).pack(side="right")

        # ---- 中部可拖动分割：上列表 / 下双栏详情 ----
        paned = ttk.PanedWindow(container, orient="vertical")
        paned.pack(fill="both", expand=True, pady=(0, 8))

        list_frame = ttk.Frame(paned)
        columns = ("time", "scene", "engine", "original")
        self._tree = ttk.Treeview(list_frame, columns=columns, show="headings", height=9)
        self._tree.heading("time", text="时间")
        self._tree.heading("scene", text="场景")
        self._tree.heading("engine", text="引擎")
        self._tree.heading("original", text="原始输入")
        self._tree.column("time", width=138, stretch=False)
        self._tree.column("scene", width=110, stretch=False)
        self._tree.column("engine", width=115, stretch=False)
        self._tree.column("original", width=330, stretch=True)

        scroll_y = ttk.Scrollbar(list_frame, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=scroll_y.set)
        self._tree.pack(side="left", fill="both", expand=True)
        scroll_y.pack(side="right", fill="y")
        self._tree.bind("<<TreeviewSelect>>", self._on_select_row)
        paned.add(list_frame, weight=3)

        detail_frame = ttk.Frame(paned)
        detail_frame.columnconfigure(0, weight=1)
        detail_frame.columnconfigure(1, weight=1)
        detail_frame.rowconfigure(0, weight=1)

        orig_box = ttk.LabelFrame(detail_frame, text=" 原始输入 ", padding=6)
        orig_box.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        self._txt_orig = tk.Text(
            orig_box, wrap="word", height=7, font=("Microsoft YaHei UI", 9), state="disabled"
        )
        self._txt_orig.pack(fill="both", expand=True)

        enh_box = ttk.LabelFrame(detail_frame, text=" 改写结果 ", padding=6)
        enh_box.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        self._txt_enh = tk.Text(
            enh_box, wrap="word", height=7, font=("Microsoft YaHei UI", 9), state="disabled"
        )
        self._txt_enh.pack(fill="both", expand=True)
        paned.add(detail_frame, weight=2)

        # ---- 底部状态与按钮栏 ----
        self._var_status = tk.StringVar(value="提示：选中一条记录即可对照查看并一键复制。")
        ttk.Label(container, textvariable=self._var_status, foreground="#2563EB").pack(
            fill="x", pady=(0, 6)
        )

        btn_bar = ttk.Frame(container)
        btn_bar.pack(fill="x")
        ttk.Button(btn_bar, text="复制改写结果", command=lambda: self._copy_selected("enhanced")).pack(
            side="left"
        )
        ttk.Button(btn_bar, text="复制原始输入", command=lambda: self._copy_selected("original")).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(btn_bar, text="删除该条", command=self._on_delete_selected).pack(
            side="left", padx=(12, 0)
        )
        ttk.Button(btn_bar, text="关闭", command=self._close).pack(side="right")

        self._reload_list()
        win.lift()
        win.focus_force()

    def _reload_list(self) -> None:
        if self._win is None or not self._win.winfo_exists():
            return
        kw = self._var_search.get().strip()
        self._items = search_history(kw)
        self._item_map.clear()

        for row in self._tree.get_children():
            self._tree.delete(row)

        for item in self._items:
            iid = str(item.get("id", ""))
            self._item_map[iid] = item
            summary = str(item.get("original", "")).replace("\n", " ")
            if len(summary) > 40:
                summary = summary[:40] + "..."
            self._tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    item.get("timestamp", ""),
                    item.get("scene_name", ""),
                    item.get("engine", ""),
                    summary,
                ),
            )

        self._var_count.set(f"共 {len(self._items)} 条")
        if self._items:
            first_id = str(self._items[0].get("id", ""))
            self._tree.selection_set(first_id)
            self._show_item_detail(self._items[0])
        else:
            self._set_text_pair("", "")

    def _set_text_pair(self, orig: str, enh: str) -> None:
        for widget, content in ((self._txt_orig, orig), (self._txt_enh, enh)):
            widget.configure(state="normal")
            widget.delete("1.0", "end")
            if content:
                widget.insert("1.0", content)
            widget.configure(state="disabled")

    def _get_selected_item(self) -> Optional[Dict[str, Any]]:
        sel = self._tree.selection()
        if not sel:
            return None
        return self._item_map.get(sel[0])

    def _show_item_detail(self, item: Dict[str, Any]) -> None:
        self._set_text_pair(str(item.get("original", "")), str(item.get("enhanced", "")))
        meta = " · ".join(
            part
            for part in (
                item.get("timestamp", ""),
                item.get("style_label", ""),
                item.get("channel", ""),
            )
            if part
        )
        self._var_status.set(f"详情：{meta}")

    def _on_select_row(self, _event=None) -> None:
        item = self._get_selected_item()
        if item:
            self._show_item_detail(item)

    def _copy_selected(self, field: str) -> None:
        item = self._get_selected_item()
        if not item:
            self._var_status.set("⚠️ 请先在列表中选中一条记录。")
            return
        text = str(item.get(field, "")).strip()
        if not text:
            return
        label = "改写结果" if field == "enhanced" else "原始输入"
        if set_clipboard_text(text):
            msg = f"✅ 已复制{label}到剪贴板"
            self._var_status.set(msg)
            if self._on_copy_notify:
                self._on_copy_notify(msg)
        else:
            self._var_status.set(f"❌ 复制{label}失败，请重试。")

    def _on_delete_selected(self) -> None:
        item = self._get_selected_item()
        if not item:
            self._var_status.set("⚠️ 请先在列表中选中一条记录。")
            return
        iid = str(item.get("id", ""))
        if delete_history_item(iid):
            self._var_status.set("已删除选中记录。")
            self._reload_list()

    def _on_clear_all(self) -> None:
        if not self._items:
            return
        if not messagebox.askyesno("确认清空", "确定要清空全部改写历史记录吗？", parent=self._win):
            return
        clear_history()
        self._var_status.set("已清空全部历史记录。")
        self._reload_list()

    def _close(self) -> None:
        if self._win is not None:
            try:
                self._win.destroy()
            except Exception:
                pass
            self._win = None
