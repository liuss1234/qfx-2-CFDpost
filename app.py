# -*- coding: utf-8 -*-
"""QFlux → Fluent → CFD-Post 桌面小程序。"""
from __future__ import annotations

from pathlib import Path
from queue import Empty, Queue
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import json
import sys
import threading
import time
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from pipeline import (
    APP_DIR,
    DEFAULT_FIELDS,
    RESOURCE_DIR,
    ConversionPipeline,
    CONFIG_FILE,
    PipelinePaths,
    load_config,
    resolve_bundled_asset,
)

# 可调界面参数。
WINDOW_SIZE = "1280x800"
MIN_WIDTH = 1100
MIN_HEIGHT = 680
COLORS = {
    "background": "#0B1220",
    "panel": "#121D2F",
    "panel_alt": "#17243A",
    "border": "#263A57",
    "text": "#EAF2FF",
    "muted": "#8BA2C1",
    "accent": "#45D6C8",
    "accent_dark": "#1C9F96",
    "blue": "#4B9BFF",
    "warning": "#FFB35C",
    "danger": "#FF6B7A",
    "success": "#6BE29A",
    "log": "#07101C",
}


class QFluxBridgeApp(tk.Tk):
    """主窗口和后台任务调度。"""

    def __init__(self):
        super().__init__()
        self.title("QFlux → CFD-Post 转换器")
        icon = RESOURCE_DIR / "app_icon.ico"
        if icon.is_file():
            try:
                self.iconbitmap(str(icon))
            except tk.TclError:
                pass
        self.geometry(WINDOW_SIZE)
        self.minsize(MIN_WIDTH, MIN_HEIGHT)
        self.configure(bg=COLORS["background"])

        self.qfx_var = tk.StringVar()
        self.dat_var = tk.StringVar()
        self.output_var = tk.StringVar(
            value=str(APP_DIR / "output" / time.strftime("%Y%m%d"))
        )
        self.stem_var = tk.StringVar(value="等待选择 DAT")
        self.mode_var = tk.StringVar(value="推荐字段")
        self.custom_fields_var = tk.StringVar(value=DEFAULT_FIELDS)
        self.status_var = tk.StringVar(value="就绪")
        self.queue: Queue = Queue()
        self.worker: threading.Thread | None = None
        self.busy = False
        self.stage_widgets: dict[int, dict] = {}

        self.qfx_var.trace_add("write", lambda *_: self.update_names())
        self.dat_var.trace_add("write", lambda *_: self.update_names())
        self.output_var.trace_add("write", lambda *_: self.update_names())
        self.mode_var.trace_add("write", lambda *_: self.update_mode())

        self._configure_style()
        self._build_ui()
        self.update_mode()
        self.update_names()
        self.after(100, self._poll_queue)

    def _configure_style(self):
        """统一 ttk 控件的深色主题。"""
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(
            "TCombobox",
            fieldbackground=COLORS["panel_alt"],
            background=COLORS["panel_alt"],
            foreground=COLORS["text"],
            arrowcolor=COLORS["text"],
            bordercolor=COLORS["border"],
            lightcolor=COLORS["border"],
            darkcolor=COLORS["border"],
            padding=6,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", COLORS["panel_alt"])],
            foreground=[("readonly", COLORS["text"])],
        )
        style.configure(
            "Bridge.Horizontal.TProgressbar",
            troughcolor=COLORS["panel_alt"],
            background=COLORS["accent"],
            bordercolor=COLORS["panel_alt"],
            lightcolor=COLORS["accent"],
            darkcolor=COLORS["accent"],
            thickness=8,
        )
        style.configure(
            "Treeview",
            background=COLORS["panel"],
            fieldbackground=COLORS["panel"],
            foreground=COLORS["text"],
            bordercolor=COLORS["border"],
            rowheight=27,
        )
        style.configure(
            "Treeview.Heading",
            background=COLORS["panel_alt"],
            foreground=COLORS["muted"],
            relief="flat",
        )
        style.map(
            "Treeview",
            background=[("selected", COLORS["accent_dark"])],
            foreground=[("selected", COLORS["text"])],
        )

    def _build_ui(self):
        """构建自上而下的参数、横向流水线和日志区域。"""
        header = tk.Frame(self, bg=COLORS["background"], height=76)
        header.pack(fill="x", padx=28, pady=(12, 6))
        header.pack_propagate(False)

        title_box = tk.Frame(header, bg=COLORS["background"])
        title_box.pack(side="left", fill="y")
        tk.Label(
            title_box,
            text="QFLUX  ·  CFD-POST  BRIDGE",
            bg=COLORS["background"],
            fg=COLORS["accent"],
            font=("Segoe UI Semibold", 11),
        ).pack(anchor="w")
        tk.Label(
            title_box,
            text="QFlux 结果场转换小程序",
            bg=COLORS["background"],
            fg=COLORS["text"],
            font=("Microsoft YaHei UI", 21, "bold"),
        ).pack(anchor="w", pady=(3, 0))
        tk.Label(
            title_box,
            text="命名边界网格 + 真实结果场 + CFD-Post 自动验收",
            bg=COLORS["background"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 10),
        ).pack(anchor="w")

        badge = tk.Label(
            header,
            text="Windows  ·  ANSYS 2025 R2",
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            padx=14,
            pady=8,
            font=("Microsoft YaHei UI", 9),
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        badge.pack(side="right", anchor="n", pady=8)
        tk.Button(
            header,
            text="程序目录",
            command=self.open_settings,
            bg=COLORS["panel"],
            fg=COLORS["text"],
            activebackground=COLORS["panel_alt"],
            activeforeground=COLORS["text"],
            relief="flat",
            padx=14,
            pady=7,
            cursor="hand2",
        ).pack(side="right", anchor="n", pady=8, padx=(0, 10))
        tk.Button(
            header,
            text="多工况",
            command=self.open_batch_dialog,
            bg=COLORS["accent_dark"],
            fg=COLORS["text"],
            activebackground=COLORS["accent"],
            activeforeground=COLORS["background"],
            relief="flat",
            padx=14,
            pady=7,
            cursor="hand2",
        ).pack(side="right", anchor="n", pady=8, padx=(0, 10))

        body = tk.Frame(self, bg=COLORS["background"])
        self.body_frame = body
        body.pack(fill="both", expand=True, padx=28, pady=(0, 14))

        self._build_form(body)
        self._build_flow(body)
        self._build_actions(body)
        self._build_log(body)

    def _panel(self, parent, title: str, subtitle: str = "") -> tk.Frame:
        """创建统一卡片容器。"""
        card = tk.Frame(
            parent,
            bg=COLORS["panel"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        heading = tk.Frame(card, bg=COLORS["panel"])
        heading.pack(fill="x", padx=16, pady=(12, 8))
        tk.Label(
            heading,
            text=title,
            bg=COLORS["panel"],
            fg=COLORS["text"],
            font=("Microsoft YaHei UI", 11, "bold"),
        ).pack(side="left")
        if subtitle:
            tk.Label(
                heading,
                text=subtitle,
                bg=COLORS["panel"],
                fg=COLORS["muted"],
                font=("Microsoft YaHei UI", 9),
            ).pack(side="right")
        return card

    def _entry_row(self, parent, row: int, label: str, variable: tk.StringVar, kind: str):
        """创建文件选择行。"""
        tk.Label(
            parent,
            text=label,
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 9),
            width=13,
            anchor="w",
        ).grid(row=row, column=0, padx=(16, 8), pady=3, sticky="w")
        entry = tk.Entry(
            parent,
            textvariable=variable,
            bg=COLORS["panel_alt"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            relief="flat",
            font=("Consolas", 10),
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        entry.grid(row=row, column=1, padx=(0, 8), pady=3, sticky="ew")
        command = {
            "qfx": self._browse_qfx,
            "dat": self._browse_dat,
            "dir": self._browse_output,
        }[kind]
        tk.Button(
            parent,
            text="选择",
            command=command,
            bg=COLORS["panel_alt"],
            fg=COLORS["text"],
            activebackground=COLORS["border"],
            activeforeground=COLORS["text"],
            relief="flat",
            padx=15,
            pady=3,
            cursor="hand2",
        ).grid(row=row, column=2, padx=(0, 16), pady=3)

    def _build_form(self, parent):
        """文件选择、字段策略和命名预览。"""
        form_card = self._panel(
            parent, "输入与命名", "输出名称自动继承 DAT 主文件名"
        )
        form_card.pack(fill="x", pady=(2, 9))
        form = tk.Frame(form_card, bg=COLORS["panel"])
        form.pack(fill="x")
        form.grid_columnconfigure(1, weight=1)
        self._entry_row(form, 0, "QFlux 工程", self.qfx_var, "qfx")
        self._entry_row(form, 1, "QFlux 结果 DAT", self.dat_var, "dat")
        self._entry_row(form, 2, "输出目录", self.output_var, "dir")

        tk.Label(
            form,
            text="结果字段",
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 9),
            width=13,
            anchor="w",
        ).grid(row=3, column=0, padx=(16, 8), pady=(2, 9), sticky="w")
        controls = tk.Frame(form, bg=COLORS["panel"])
        controls.grid(
            row=3,
            column=1,
            columnspan=2,
            padx=(0, 16),
            pady=(2, 9),
            sticky="ew",
        )
        mode = ttk.Combobox(
            controls,
            textvariable=self.mode_var,
            values=("推荐字段", "全部字段", "自定义字段"),
            state="readonly",
            width=12,
        )
        mode.pack(side="left", padx=(0, 10))
        self.custom_entry = tk.Entry(
            controls,
            textvariable=self.custom_fields_var,
            bg=COLORS["panel_alt"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            relief="flat",
            font=("Consolas", 9),
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        self.custom_entry.pack(side="left", fill="x", expand=True)

        preview = tk.Frame(form, bg=COLORS["panel_alt"], height=32)
        preview.grid(row=4, column=1, columnspan=2, padx=(0, 16), pady=(0, 9), sticky="ew")
        preview.pack_propagate(False)
        tk.Label(
            preview,
            text="继承名称",
            bg=COLORS["panel_alt"],
            fg=COLORS["muted"],
            padx=10,
            font=("Microsoft YaHei UI", 9),
        ).pack(side="left")
        tk.Label(
            preview,
            textvariable=self.stem_var,
            bg=COLORS["panel_alt"],
            fg=COLORS["accent"],
            font=("Consolas", 10, "bold"),
        ).pack(side="left")

    def _build_flow(self, parent):
        """四段从左到右的转换卡片。"""
        heading = tk.Frame(parent, bg=COLORS["background"])
        heading.pack(fill="x", pady=(0, 6))
        tk.Label(
            heading,
            text="转换流程",
            bg=COLORS["background"],
            fg=COLORS["text"],
            font=("Microsoft YaHei UI", 12, "bold"),
        ).pack(side="left")
        tk.Label(
            heading,
            textvariable=self.status_var,
            bg=COLORS["background"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 9),
        ).pack(side="right")

        flow = tk.Frame(parent, bg=COLORS["background"], height=153)
        self.flow_frame = flow
        flow.pack(fill="x", pady=(0, 8))
        flow.grid_propagate(False)
        for column in (0, 2, 4, 6):
            flow.grid_columnconfigure(column, weight=1, uniform="stage")
        for column in (1, 3, 5):
            flow.grid_columnconfigure(column, minsize=36)

        specs = (
            (1, "QFlux 输入", "工程与真实结果 DAT"),
            (2, "中间交换", "命名 MSH + 结果 CGNS"),
            (3, "Fluent 桥接", "同名 CAS + DATA"),
            (4, "CFD-Post", "域 / 变量 / 边界验收"),
        )
        for index, (number, title, subtitle) in enumerate(specs):
            card = self._stage_card(flow, number, title, subtitle)
            card.grid(
                row=0,
                column=index * 2,
                padx=(0 if index == 0 else 2, 0),
                sticky="nsew",
            )
            if index < 3:
                tk.Label(
                    flow,
                    text="→",
                    bg=COLORS["background"],
                    fg=COLORS["accent"],
                    font=("Segoe UI", 22, "bold"),
                ).grid(row=0, column=index * 2 + 1)

    def _stage_card(self, parent, number: int, title: str, subtitle: str) -> tk.Frame:
        """创建单个阶段卡片并保存动态控件。"""
        card = tk.Frame(
            parent,
            bg=COLORS["panel"],
            width=250,
            height=145,
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        card.pack_propagate(False)
        top = tk.Frame(card, bg=COLORS["panel"])
        top.pack(fill="x", padx=12, pady=(9, 4))
        tk.Label(
            top,
            text=f"{number:02d}",
            bg=COLORS["accent"],
            fg=COLORS["background"],
            font=("Segoe UI", 9, "bold"),
            padx=7,
            pady=2,
        ).pack(side="left")
        status = tk.Label(
            top,
            text="等待",
            bg=COLORS["panel_alt"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 8),
            padx=8,
            pady=2,
        )
        status.pack(side="right")
        tk.Label(
            card,
            text=title,
            bg=COLORS["panel"],
            fg=COLORS["text"],
            font=("Microsoft YaHei UI", 11, "bold"),
        ).pack(anchor="w", padx=12)
        tk.Label(
            card,
            text=subtitle,
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 8),
        ).pack(anchor="w", padx=12, pady=(0, 7))
        detail = tk.Label(
            card,
            text="",
            justify="left",
            anchor="nw",
            bg=COLORS["panel"],
            fg=COLORS["blue"],
            font=("Consolas", 8),
            wraplength=218,
        )
        detail.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        self.stage_widgets[number] = {"card": card, "status": status, "detail": detail}
        return card

    def _build_actions(self, parent):
        """操作按钮和进度条。"""
        actions = tk.Frame(parent, bg=COLORS["background"])
        actions.pack(fill="x", pady=(0, 8))
        self.primary_button = self._button(
            actions, "一键转换并打开 CFD-Post", self.start_full, primary=True
        )
        self.primary_button.pack(side="left", padx=(0, 8))
        self.local_button = self._button(actions, "仅生成中间文件", self.start_local)
        self.local_button.pack(side="left", padx=4)
        self.fluent_button = self._button(actions, "Fluent 转换", self.start_fluent)
        self.fluent_button.pack(side="left", padx=4)
        self.open_button = self._button(actions, "打开 CFD-Post", self.start_open)
        self.open_button.pack(side="left", padx=4)
        self.cfdpost_button = self._button(actions, "CFD-Post 验收", self.start_cfdpost)
        self.cfdpost_button.pack(side="left", padx=4)
        tk.Button(
            actions,
            text="打开输出目录",
            command=self.open_output,
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            activebackground=COLORS["panel_alt"],
            activeforeground=COLORS["text"],
            relief="flat",
            padx=14,
            pady=8,
            cursor="hand2",
        ).pack(side="right")
        self.progress = ttk.Progressbar(
            parent,
            style="Bridge.Horizontal.TProgressbar",
            mode="determinate",
            maximum=100,
        )
        self.progress.pack(fill="x", pady=(0, 8))

    def _button(self, parent, text: str, command, primary: bool = False) -> tk.Button:
        """创建统一按钮。"""
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg=COLORS["accent"] if primary else COLORS["panel"],
            fg=COLORS["background"] if primary else COLORS["text"],
            activebackground=COLORS["accent_dark"] if primary else COLORS["panel_alt"],
            activeforeground=COLORS["background"] if primary else COLORS["text"],
            relief="flat",
            padx=18,
            pady=7,
            font=("Microsoft YaHei UI", 9, "bold"),
            cursor="hand2",
        )

    def _build_log(self, parent):
        """运行日志控制台。"""
        frame = tk.Frame(
            parent,
            bg=COLORS["log"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        frame.pack(fill="both", expand=True)
        top = tk.Frame(frame, bg=COLORS["log"])
        top.pack(fill="x", padx=12, pady=(9, 5))
        tk.Label(
            top,
            text="运行日志",
            bg=COLORS["log"],
            fg=COLORS["text"],
            font=("Microsoft YaHei UI", 10, "bold"),
        ).pack(side="left")
        tk.Label(
            top,
            text="命令输出会同步保存到输出目录",
            bg=COLORS["log"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 8),
        ).pack(side="right")
        text_frame = tk.Frame(frame, bg=COLORS["log"])
        text_frame.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.log_text = tk.Text(
            text_frame,
            bg=COLORS["log"],
            fg="#BBD3F1",
            insertbackground=COLORS["text"],
            relief="flat",
            font=("Consolas", 9),
            wrap="word",
            height=7,
        )
        scroll = tk.Scrollbar(text_frame, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self._append_log("程序就绪。请选择 QFlux 工程和结果 DAT。")

    def _browse_qfx(self):
        path = filedialog.askopenfilename(
            title="选择 QFlux 工程",
            filetypes=[("QFlux 工程", "*.qfx"), ("所有文件", "*.*")],
        )
        if path:
            self.qfx_var.set(path)

    def _browse_dat(self):
        path = filedialog.askopenfilename(
            title="选择 QFlux 结果 DAT",
            filetypes=[("QFlux 结果", "*.dat"), ("所有文件", "*.*")],
        )
        if path:
            self.dat_var.set(path)

    def _browse_output(self):
        path = filedialog.askdirectory(title="选择输出目录")
        if path:
            self.output_var.set(path)

    def open_settings(self):
        """配置本机 QFlux、Fluent 和 CFD-Post 安装目录。"""
        config = load_config()
        dialog = tk.Toplevel(self)
        dialog.title("程序目录设置")
        dialog.configure(bg=COLORS["background"])
        dialog.geometry("760x485")
        dialog.transient(self)
        dialog.grab_set()

        tk.Label(
            dialog,
            text="程序目录",
            bg=COLORS["background"],
            fg=COLORS["text"],
            font=("Microsoft YaHei UI", 18, "bold"),
        ).pack(anchor="w", padx=24, pady=(20, 2))
        tk.Label(
            dialog,
            text="填写安装目录即可，程序会自动寻找 qfx2msh.exe、pyQFlux.exe、fluent.exe 和 cfdpost.exe。",
            bg=COLORS["background"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 9),
        ).pack(anchor="w", padx=24, pady=(0, 14))

        card = tk.Frame(
            dialog,
            bg=COLORS["panel"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        card.pack(fill="x", padx=24, pady=(0, 14))
        card.grid_columnconfigure(1, weight=1)

        fields = {
            "qflux": tk.StringVar(value=config.get("qflux_dir", "")),
            "fluent": tk.StringVar(value=config.get("local_fluent_dir", "")),
            "cfdpost": tk.StringVar(value=config.get("local_cfdpost_dir", "")),
        }
        fluent_cores = tk.StringVar(value=str(config.get("fluent_cores", 4)))
        rows = (
            ("QFlux 安装目录", "qflux"),
            ("Fluent 安装目录", "fluent"),
            ("CFD-Post 安装目录", "cfdpost"),
        )
        for row, (label, key) in enumerate(rows):
            tk.Label(
                card,
                text=label,
                bg=COLORS["panel"],
                fg=COLORS["muted"],
                width=18,
                anchor="w",
                font=("Microsoft YaHei UI", 9),
            ).grid(row=row, column=0, padx=(16, 10), pady=12, sticky="w")
            tk.Entry(
                card,
                textvariable=fields[key],
                bg=COLORS["panel_alt"],
                fg=COLORS["text"],
                insertbackground=COLORS["text"],
                relief="flat",
                font=("Consolas", 9),
                highlightbackground=COLORS["border"],
                highlightthickness=1,
            ).grid(row=row, column=1, padx=(0, 8), pady=12, sticky="ew")

            def browse(variable=fields[key]):
                selected = filedialog.askdirectory(parent=dialog, title="选择程序目录")
                if selected:
                    variable.set(selected)

            tk.Button(
                card,
                text="选择",
                command=browse,
                bg=COLORS["panel_alt"],
                fg=COLORS["text"],
                activebackground=COLORS["border"],
                activeforeground=COLORS["text"],
                relief="flat",
                padx=14,
                pady=3,
            ).grid(row=row, column=2, padx=(0, 16), pady=12)

        tk.Label(
            card,
            text="Fluent 批处理核数",
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            width=18,
            anchor="w",
            font=("Microsoft YaHei UI", 9),
        ).grid(row=len(rows), column=0, padx=(16, 10), pady=12, sticky="w")
        ttk.Combobox(
            card,
            textvariable=fluent_cores,
            values=("1", "2", "3", "4"),
            state="readonly",
            width=8,
        ).grid(row=len(rows), column=1, padx=(0, 8), pady=12, sticky="w")
        tk.Label(
            card,
            text="仅改变速度，不会使已完成工况缓存失效",
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 8),
        ).grid(row=len(rows), column=2, padx=(0, 16), pady=12, sticky="w")

        tk.Label(
            dialog,
            text="场导出脚本和 CFD-Post 探针已内置，无需另行填写。",
            bg=COLORS["background"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 9),
        ).pack(anchor="w", padx=24, pady=(0, 12))

        buttons = tk.Frame(dialog, bg=COLORS["background"])
        buttons.pack(fill="x", padx=24, pady=(0, 18))

        def save():
            config["qflux_dir"] = fields["qflux"].get().strip()
            config["local_fluent_dir"] = fields["fluent"].get().strip()
            config["local_cfdpost_dir"] = fields["cfdpost"].get().strip()
            config["fluent_cores"] = max(1, min(int(fluent_cores.get()), 4))
            config.pop("execution_mode", None)
            config.pop("remote", None)
            CONFIG_FILE.write_text(
                json.dumps(config, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self._append_log(f"程序目录配置已保存：{CONFIG_FILE}")
            dialog.destroy()

        tk.Button(
            buttons,
            text="保存配置",
            command=save,
            bg=COLORS["accent"],
            fg=COLORS["background"],
            activebackground=COLORS["accent_dark"],
            relief="flat",
            padx=22,
            pady=9,
            font=("Microsoft YaHei UI", 9, "bold"),
        ).pack(side="right")
        tk.Button(
            buttons,
            text="取消",
            command=dialog.destroy,
            bg=COLORS["panel"],
            fg=COLORS["text"],
            activebackground=COLORS["panel_alt"],
            relief="flat",
            padx=18,
            pady=9,
        ).pack(side="right", padx=8)

    def open_batch_dialog(self):
        """批量选择同一 QFX 下的多个 DAT，并一次打开 CFD-Post 对比。"""
        dialog = tk.Toplevel(self)
        dialog.title("多工况转换与 CFD-Post 对比")
        dialog.configure(bg=COLORS["background"])
        dialog.geometry("1050x650")
        dialog.transient(self)

        batch_qfx = tk.StringVar(value=self.qfx_var.get().strip())
        batch_output = tk.StringVar(value=self.output_var.get().strip())
        batch_mode = tk.StringVar(value="同一工程多结果")
        cases: list[dict] = []
        batch_queue: Queue = Queue()
        running = {"value": False}

        tk.Label(
            dialog,
            text="多工况转换",
            bg=COLORS["background"],
            fg=COLORS["text"],
            font=("Microsoft YaHei UI", 18, "bold"),
        ).pack(anchor="w", padx=24, pady=(18, 2))
        tk.Label(
            dialog,
            text="同一 QFlux 工程选择多个结果 DAT，共享命名网格，逐工况生成 CAS/DATA。",
            bg=COLORS["background"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 9),
        ).pack(anchor="w", padx=24, pady=(0, 12))

        form = tk.Frame(
            dialog,
            bg=COLORS["panel"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        form.pack(fill="x", padx=24, pady=(0, 10))
        form.grid_columnconfigure(1, weight=1)

        def browse_qfx():
            path = filedialog.askopenfilename(
                parent=dialog,
                title="选择 QFlux 工程",
                filetypes=[("QFlux 工程", "*.qfx"), ("所有文件", "*.*")],
            )
            if path:
                batch_qfx.set(path)

        def browse_output():
            path = filedialog.askdirectory(parent=dialog, title="选择批量输出目录")
            if path:
                batch_output.set(path)

        form_widgets = {}
        for row, (key, label, variable, command) in enumerate(
            (
                ("qfx", "默认 QFlux 工程", batch_qfx, browse_qfx),
                ("output", "输出目录", batch_output, browse_output),
            )
        ):
            tk.Label(
                form,
                text=label,
                bg=COLORS["panel"],
                fg=COLORS["muted"],
                width=14,
                anchor="w",
                font=("Microsoft YaHei UI", 9),
            ).grid(row=row, column=0, padx=(14, 8), pady=8, sticky="w")
            entry = tk.Entry(
                form,
                textvariable=variable,
                bg=COLORS["panel_alt"],
                fg=COLORS["text"],
                insertbackground=COLORS["text"],
                relief="flat",
                font=("Consolas", 9),
            )
            entry.grid(row=row, column=1, padx=(0, 8), pady=8, sticky="ew")
            button = tk.Button(
                form,
                text="选择",
                command=command,
                bg=COLORS["panel_alt"],
                fg=COLORS["text"],
                relief="flat",
                padx=14,
                pady=3,
            )
            button.grid(row=row, column=2, padx=(0, 14), pady=8)
            form_widgets[key] = (entry, button)

        toolbar = tk.Frame(dialog, bg=COLORS["background"])
        toolbar.pack(fill="x", padx=24, pady=(0, 8))
        table_holder = tk.Frame(
            dialog,
            bg=COLORS["panel"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        table_holder.pack(fill="both", expand=True, padx=24, pady=(0, 10))

        columns = ("index", "qfx", "case", "dat", "status", "output")
        table = ttk.Treeview(
            table_holder,
            columns=columns,
            show="headings",
            selectmode="extended",
        )
        headings = {
            "index": "序号",
            "qfx": "QFlux 工程",
            "case": "工况名称",
            "dat": "结果 DAT",
            "status": "状态",
            "output": "CFD-Post DATA",
        }
        widths = {
            "index": 55,
            "qfx": 170,
            "case": 190,
            "dat": 250,
            "status": 90,
            "output": 300,
        }
        for column in columns:
            table.heading(column, text=headings[column])
            table.column(column, width=widths[column], anchor="w")
        scroll = tk.Scrollbar(table_holder, command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        table.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        def refresh_table():
            selected = set(table.selection())
            for child in table.get_children():
                table.delete(child)
            for index, case in enumerate(cases):
                item = str(index)
                table.insert(
                    "",
                    "end",
                    iid=item,
                    values=(
                        index + 1,
                        case.get("qfx", Path(batch_qfx.get().strip())).name,
                        case["dat"].stem,
                        str(case["dat"]),
                        case.get("status", "等待"),
                        case.get("data_path", "-"),
                    ),
                )
                if item in selected:
                    table.selection_add(item)

        def add_dats():
            if batch_mode.get() != "同一工程多结果":
                messagebox.showinfo(
                    "模式提示",
                    "多工程模式请使用“添加工程 + 结果”。",
                    parent=dialog,
                )
                return
            qfx = Path(batch_qfx.get().strip())
            if not qfx.is_file():
                messagebox.showwarning("缺少工程", "请先选择 QFlux 工程。", parent=dialog)
                return
            selected = filedialog.askopenfilenames(
                parent=dialog,
                title="选择一个或多个 QFlux 结果 DAT",
                filetypes=[("QFlux 结果", "*.dat"), ("所有文件", "*.*")],
            )
            known = {str(case["dat"]).lower() for case in cases}
            for path in selected:
                if path.lower() not in known:
                    cases.append(
                        {"qfx": qfx, "dat": Path(path), "status": "等待"}
                    )
                    known.add(path.lower())
            refresh_table()

        def add_pairs():
            if batch_mode.get() != "多工程多结果":
                messagebox.showinfo(
                    "模式提示",
                    "同一工程模式请使用“添加多个 DAT”。",
                    parent=dialog,
                )
                return
            qfx_path = filedialog.askopenfilename(
                parent=dialog,
                title="选择 QFlux 工程",
                filetypes=[("QFlux 工程", "*.qfx"), ("所有文件", "*.*")],
            )
            if not qfx_path:
                return
            qfx = Path(qfx_path)
            selected = filedialog.askopenfilenames(
                parent=dialog,
                title="选择该工程的一个或多个结果 DAT",
                filetypes=[("QFlux 结果", "*.dat"), ("所有文件", "*.*")],
            )
            known = {
                (str(case.get("qfx", "")).lower(), str(case["dat"]).lower())
                for case in cases
            }
            for path in selected:
                key = (str(qfx).lower(), path.lower())
                if key not in known:
                    cases.append(
                        {"qfx": qfx, "dat": Path(path), "status": "等待"}
                    )
                    known.add(key)
            refresh_table()

        def remove_selected():
            selected = sorted((int(item) for item in table.selection()), reverse=True)
            for index in selected:
                if 0 <= index < len(cases):
                    cases.pop(index)
            refresh_table()

        def clear_cases():
            cases.clear()
            refresh_table()

        add_dats_button = tk.Button(
            toolbar,
            text="添加多个 DAT",
            command=add_dats,
            bg=COLORS["accent"],
            fg=COLORS["background"],
            relief="flat",
            padx=16,
            pady=7,
            font=("Microsoft YaHei UI", 9, "bold"),
        )
        add_dats_button.pack(side="left")
        ttk.Combobox(
            toolbar,
            textvariable=batch_mode,
            values=("同一工程多结果", "多工程多结果"),
            state="readonly",
            width=16,
        ).pack(side="left", padx=(12, 8))
        add_pair_button = tk.Button(
            toolbar,
            text="添加工程 + 结果",
            command=add_pairs,
            bg=COLORS["panel_alt"],
            fg=COLORS["text"],
            relief="flat",
            padx=14,
            pady=7,
        )
        add_pair_button.pack(side="left", padx=(0, 8))
        tk.Button(
            toolbar,
            text="移除选中",
            command=remove_selected,
            bg=COLORS["panel"],
            fg=COLORS["text"],
            relief="flat",
            padx=14,
            pady=7,
        ).pack(side="left", padx=8)
        tk.Button(
            toolbar,
            text="清空",
            command=clear_cases,
            bg=COLORS["panel"],
            fg=COLORS["text"],
            relief="flat",
            padx=14,
            pady=7,
        ).pack(side="left")

        status_text = tk.StringVar(value="等待添加工况")
        mode_hint = tk.StringVar(
            value="同一工程模式：使用上方 QFX，点击“添加多个 DAT”。"
        )
        tk.Label(
            dialog,
            textvariable=mode_hint,
            bg=COLORS["background"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 8),
        ).pack(anchor="w", padx=24, pady=(0, 5))
        tk.Label(
            toolbar,
            textvariable=status_text,
            bg=COLORS["background"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 9),
        ).pack(side="right")

        def update_mode_ui():
            same_project = batch_mode.get() == "同一工程多结果"
            qfx_entry, qfx_browse = form_widgets["qfx"]
            qfx_entry.configure(state="normal" if same_project else "disabled")
            qfx_browse.configure(state="normal" if same_project else "disabled")
            add_dats_button.configure(state="normal" if same_project else "disabled")
            add_pair_button.configure(state="normal" if not same_project else "disabled")
            mode_hint.set(
                "同一工程模式：使用上方 QFX，点击“添加多个 DAT”。"
                if same_project
                else "多工程模式：上方 QFX 不参与；点击“添加工程 + 结果”逐项建立工况。"
            )

        batch_mode.trace_add("write", lambda *_: update_mode_ui())
        update_mode_ui()

        actions = tk.Frame(dialog, bg=COLORS["background"])
        actions.pack(fill="x", padx=24, pady=(0, 18))
        convert_button = tk.Button(
            actions,
            text="批量转换并打开 CFD-Post",
            bg=COLORS["accent"],
            fg=COLORS["background"],
            activebackground=COLORS["accent_dark"],
            relief="flat",
            padx=20,
            pady=9,
            font=("Microsoft YaHei UI", 9, "bold"),
        )
        convert_button.pack(side="left")
        open_button = tk.Button(
            actions,
            text="打开已完成工况",
            bg=COLORS["panel"],
            fg=COLORS["text"],
            activebackground=COLORS["panel_alt"],
            relief="flat",
            padx=18,
            pady=9,
        )
        open_button.pack(side="left", padx=8)
        close_button = tk.Button(
            actions,
            text="关闭",
            command=dialog.destroy,
            bg=COLORS["panel"],
            fg=COLORS["text"],
            relief="flat",
            padx=18,
            pady=9,
        )
        close_button.pack(side="right")

        def set_running(value: bool):
            running["value"] = value
            state = "disabled" if value else "normal"
            for button in (convert_button, open_button, close_button):
                button.configure(state=state)

        def build_pipeline(
            case: dict,
            qfx_path: Path | None = None,
            output_path: Path | None = None,
        ) -> tuple[PipelinePaths, ConversionPipeline]:
            qfx_path = qfx_path or case.get("qfx") or Path(batch_qfx.get().strip())
            output_path = output_path or Path(batch_output.get().strip())
            base_case_stem = case["dat"].stem
            if not case.get("case_stem"):
                duplicate = (
                    sum(1 for other in cases if other["dat"].stem == base_case_stem) > 1
                )
                case["case_stem"] = (
                    f"{qfx_path.stem}__{base_case_stem}"
                    if duplicate
                    else base_case_stem
                )
            case_stem = case["case_stem"]
            paths = PipelinePaths.build(
                qfx_path,
                case["dat"],
                output_path,
                mesh_stem=qfx_path.stem,
                case_stem=case_stem,
            )
            pipeline = ConversionPipeline(
                paths,
                scalar_filter=self._current_scalar_filter(),
                log=lambda message: batch_queue.put(("log", message)),
            )
            return paths, pipeline

        def assign_unique_case_stems():
            """为重名 DAT 生成稳定且不覆盖的继承文件主名。"""
            dat_counts: dict[str, int] = {}
            pair_counts: dict[tuple[str, str], int] = {}
            pair_seen: dict[tuple[str, str], int] = {}
            for case in cases:
                qfx_path = case.get("qfx") or Path(batch_qfx.get().strip())
                dat_stem = case["dat"].stem
                dat_counts[dat_stem] = dat_counts.get(dat_stem, 0) + 1
                pair = (str(qfx_path.resolve()).lower(), dat_stem.lower())
                pair_counts[pair] = pair_counts.get(pair, 0) + 1
            for case in cases:
                qfx_path = case.get("qfx") or Path(batch_qfx.get().strip())
                dat_stem = case["dat"].stem
                if dat_counts[dat_stem] == 1:
                    case["case_stem"] = dat_stem
                    continue
                pair = (str(qfx_path.resolve()).lower(), dat_stem.lower())
                case_stem = f"{qfx_path.stem}__{dat_stem}"
                if pair_counts[pair] > 1:
                    pair_seen[pair] = pair_seen.get(pair, 0) + 1
                    case_stem += f"__{pair_seen[pair]}"
                case["case_stem"] = case_stem

        def open_completed():
            completed = [
                Path(case["data_path"])
                for case in cases
                if case.get("data_path") and Path(case["data_path"]).is_file()
            ]
            if not completed:
                messagebox.showinfo(
                    "没有结果", "当前没有已完成的 CFD-Post DATA。", parent=dialog
                )
                return
            try:
                _, pipeline = build_pipeline(next(case for case in cases if case.get("data_path")))
                pipeline.open_cfdpost_many(completed)
                status_text.set(f"已在 CFD-Post 中打开 {len(completed)} 个工况")
            except Exception as error:
                messagebox.showerror("打开失败", str(error), parent=dialog)

        def batch_worker(
            pipeline_jobs: list[tuple[int, ConversionPipeline]],
            output_path: Path,
        ):
            """按 QFX 批量准备，再用最多两个 Fluent 实例重叠转换。"""
            failed_count = {"value": 0}
            counters = {"new": 0, "skipped": 0}

            def mark_failed(index: int, message: str):
                failed_count["value"] += 1
                batch_queue.put(("status", (index, "失败")))
                batch_queue.put(("log", message))

            def mark_ready(index: int, status: str):
                batch_queue.put(("status", (index, status)))

            try:
                if not pipeline_jobs:
                    raise ValueError("请至少添加一个 DAT")

                groups: dict[str, list[tuple[int, ConversionPipeline]]] = {}
                for index, pipeline in pipeline_jobs:
                    group_key = str(pipeline.paths.qfx.resolve()).lower()
                    groups.setdefault(group_key, []).append((index, pipeline))

                ready_for_fluent: list[tuple[int, ConversionPipeline]] = []
                completed_jobs: list[tuple[int, ConversionPipeline]] = []

                # 第一阶段：同一 QFX 只打开一次 QFlux，批量导出所有待更新 DAT。
                for group in groups.values():
                    active = []
                    skipped = []
                    for index, pipeline in group:
                        if pipeline.is_up_to_date():
                            skipped.append((index, pipeline))
                            counters["skipped"] += 1
                            batch_queue.put(("status", (index, "已跳过")))
                            batch_queue.put(
                                ("finished_case", (index, str(pipeline.paths.fluent_data)))
                            )
                        else:
                            active.append((index, pipeline))
                            batch_queue.put(("status", (index, "准备中")))

                    completed_jobs.extend(skipped)
                    if not active:
                        continue
                    try:
                        failures = ConversionPipeline.prepare_results_batch(
                            [pipeline for _, pipeline in active]
                        )
                    except Exception as error:
                        for index, pipeline in active:
                            mark_failed(
                                index,
                                f"{pipeline.paths.qfx.name}: 批量准备失败：{error}",
                            )
                        continue
                    for index, pipeline in active:
                        failure = failures.get(pipeline.paths.stem)
                        if failure:
                            mark_failed(
                                index,
                                f"{pipeline.paths.dat.name}: {failure}",
                            )
                        else:
                            ready_for_fluent.append((index, pipeline))
                            mark_ready(index, "等待 Fluent")

                # 第二阶段：Fluent 最多两路并发，单实例核数由 config.json 控制。
                if ready_for_fluent:
                    batch_queue.put(
                        (
                            "log",
                            (
                                f"Fluent 双工况重叠已启用：{len(ready_for_fluent)} 个待转换"
                                if len(ready_for_fluent) > 1
                                else "Fluent 单工况转换"
                            ),
                        )
                    )
                    with ThreadPoolExecutor(
                        max_workers=min(2, len(ready_for_fluent))
                    ) as executor:
                        futures = {}
                        for index, pipeline in ready_for_fluent:
                            batch_queue.put(("status", (index, "Fluent 转换中")))
                            future = executor.submit(pipeline.convert_fluent)
                            futures[future] = (index, pipeline)
                        for future in as_completed(futures):
                            index, pipeline = futures[future]
                            try:
                                future.result()
                            except Exception as error:
                                mark_failed(
                                    index,
                                    f"{pipeline.paths.dat.name}: {error}",
                                )
                            else:
                                completed_jobs.append((index, pipeline))
                                counters["new"] += 1
                                batch_queue.put(("status", (index, "完成")))
                                batch_queue.put(
                                    (
                                        "finished_case",
                                        (index, str(pipeline.paths.fluent_data)),
                                    )
                                )

                completed_jobs.sort(key=lambda item: item[0])
                if completed_jobs:
                    first_pipeline = completed_jobs[0][1]
                    first_pipeline.open_cfdpost_many(
                        [pipeline.paths.fluent_data for _, pipeline in completed_jobs]
                    )
                    batch_queue.put(
                        (
                            "done",
                            "完成并打开 CFD-Post："
                            f"新增 {counters['new']}，缓存跳过 {counters['skipped']}，"
                            f"失败 {failed_count['value']}",
                        )
                    )
                else:
                    batch_queue.put(
                        (
                            "done",
                            f"没有工况转换成功，失败 {failed_count['value']}",
                        )
                    )
            except Exception:
                batch_queue.put(("error", traceback.format_exc()))

        def start_batch():
            if running["value"]:
                return
            if not cases:
                messagebox.showwarning("缺少工况", "请先添加 DAT。", parent=dialog)
                return
            if not batch_output.get().strip():
                messagebox.showwarning("缺少目录", "请选择输出目录。", parent=dialog)
                return
            qfx_path = (
                Path(batch_qfx.get().strip())
                if (
                    batch_mode.get() == "同一工程多结果"
                    and Path(batch_qfx.get().strip()).is_file()
                )
                else None
            )
            if (
                batch_mode.get() == "同一工程多结果"
                and qfx_path is None
            ):
                messagebox.showwarning(
                    "缺少工程",
                    "同一工程模式需要先选择 QFlux 工程。",
                    parent=dialog,
                )
                return
            output_path = Path(batch_output.get().strip())
            try:
                assign_unique_case_stems()
                pipeline_jobs = [
                    (index, build_pipeline(case, qfx_path, output_path)[1])
                    for index, case in enumerate(cases)
                ]
            except Exception as error:
                messagebox.showerror("工况配置错误", str(error), parent=dialog)
                return
            for case in cases:
                case["status"] = "等待"
                case.pop("data_path", None)
            refresh_table()
            set_running(True)
            status_text.set("批量转换中")
            threading.Thread(
                target=batch_worker,
                args=(pipeline_jobs, output_path),
                daemon=True,
            ).start()

        def poll_batch():
            try:
                while True:
                    kind, payload = batch_queue.get_nowait()
                    if kind == "status":
                        index, status = payload
                        cases[index]["status"] = status
                        refresh_table()
                    elif kind == "finished_case":
                        index, data_path = payload
                        cases[index]["data_path"] = data_path
                        refresh_table()
                    elif kind == "log":
                        self._append_log(str(payload))
                    elif kind == "done":
                        status_text.set(str(payload))
                        self._append_log(str(payload))
                        set_running(False)
                    elif kind == "error":
                        self._append_log(str(payload))
                        status_text.set("批量转换失败")
                        set_running(False)
            except Empty:
                pass
            if dialog.winfo_exists():
                dialog.after(150, poll_batch)

        convert_button.configure(command=start_batch)
        open_button.configure(command=open_completed)
        dialog.after(150, poll_batch)
        refresh_table()

    def open_settings_legacy(self):
        """打开程序目录设置窗口并保存到外部 config.json。"""
        config = load_config()
        dialog = tk.Toplevel(self)
        dialog.title("程序目录设置")
        dialog.configure(bg=COLORS["background"])
        dialog.geometry("900x690")
        dialog.transient(self)
        dialog.grab_set()

        tk.Label(
            dialog,
            text="程序目录",
            bg=COLORS["background"],
            fg=COLORS["text"],
            font=("Microsoft YaHei UI", 18, "bold"),
        ).pack(anchor="w", padx=24, pady=(20, 2))
        tk.Label(
            dialog,
            text="填写安装目录即可，程序会自动寻找 qfx2msh.exe、pyQFlux.exe、fluent.exe 和 cfdpost.exe。",
            bg=COLORS["background"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 9),
        ).pack(anchor="w", padx=24, pady=(0, 14))

        card = tk.Frame(
            dialog,
            bg=COLORS["panel"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        card.pack(fill="both", expand=True, padx=24, pady=(0, 14))
        card.grid_columnconfigure(1, weight=1)

        fields = {
            "qflux": tk.StringVar(value=config.get("qflux_dir", "")),
            "local_fluent": tk.StringVar(value=config.get("local_fluent_dir", "")),
            "local_cfdpost": tk.StringVar(value=config.get("local_cfdpost_dir", "")),
            "host": tk.StringVar(value=config["remote"].get("host", "")),
            "fluent": tk.StringVar(
                value=config["remote"].get("fluent_dir")
                or config["remote"].get("fluent", "")
            ),
            "cfdpost": tk.StringVar(
                value=config["remote"].get("cfdpost_dir")
                or config["remote"].get("cfdpost", "")
            ),
            "remote_root": tk.StringVar(value=config["remote"].get("remote_root", "")),
            "ssh": tk.StringVar(value=config["remote"].get("ssh", "")),
            "scp": tk.StringVar(value=config["remote"].get("scp", "")),
        }
        mode_var = tk.StringVar(
            value="本机" if config.get("execution_mode", "remote") == "local" else "远程"
        )

        def browse_dir(variable: tk.StringVar):
            selected = filedialog.askdirectory(parent=dialog, title="选择程序目录")
            if selected:
                variable.set(selected)

        def browse_file(variable: tk.StringVar, title: str):
            selected = filedialog.askopenfilename(
                parent=dialog,
                title=title,
                filetypes=[("可执行文件", "*.exe"), ("所有文件", "*.*")],
            )
            if selected:
                variable.set(selected)

        tk.Label(
            card,
            text="运行模式",
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            width=18,
            anchor="w",
            font=("Microsoft YaHei UI", 9),
        ).grid(row=0, column=0, padx=(16, 10), pady=7, sticky="w")
        ttk.Combobox(
            card,
            textvariable=mode_var,
            values=("本机", "远程"),
            state="readonly",
            width=12,
        ).grid(row=0, column=1, padx=(0, 8), pady=7, sticky="w")
        tk.Label(
            card,
            text="本机模式直接调用本机 ANSYS；远程模式使用 SSH",
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            font=("Microsoft YaHei UI", 8),
        ).grid(row=0, column=2, padx=(0, 16), pady=7, sticky="w")

        rows = (
            ("QFlux 目录", "qflux", "dir", "本机，例如 C:\\Program Files\\TenFong\\QFLUX"),
            ("本机 Fluent 目录", "local_fluent", "dir", "本机模式使用"),
            ("本机 CFD-Post 目录", "local_cfdpost", "dir", "可选；留空则使用远程 CFD-Post"),
            ("远程主机", "host", None, "user@host"),
            ("远程 Fluent 目录", "fluent", None, "例如 D:\\Program Files\\ANSYS Inc\\v252\\fluent"),
            ("远程 CFD-Post 目录", "cfdpost", None, "例如 D:\\Program Files\\ANSYS Inc\\v252\\CFD-Post"),
            ("远程任务根目录", "remote_root", None, "例如 E:\\CFD_Cases\\QFlux_CFDPost_App"),
            ("SSH 程序", "ssh", "file", "ssh.exe"),
            ("SCP 程序", "scp", "file", "scp.exe"),
        )
        for row, (label, key, browse_kind, hint) in enumerate(rows, start=1):
            tk.Label(
                card,
                text=label,
                bg=COLORS["panel"],
                fg=COLORS["muted"],
                width=18,
                anchor="w",
                font=("Microsoft YaHei UI", 9),
            ).grid(row=row, column=0, padx=(16, 10), pady=7, sticky="w")
            entry = tk.Entry(
                card,
                textvariable=fields[key],
                bg=COLORS["panel_alt"],
                fg=COLORS["text"],
                insertbackground=COLORS["text"],
                relief="flat",
                font=("Consolas", 9),
                highlightbackground=COLORS["border"],
                highlightthickness=1,
            )
            entry.grid(row=row, column=1, padx=(0, 8), pady=7, sticky="ew")
            if browse_kind:
                tk.Button(
                    card,
                    text="选择",
                    command=(
                        (lambda var=fields[key]: browse_file(var, label))
                        if browse_kind == "file"
                        else (lambda var=fields[key]: browse_dir(var))
                    ),
                    bg=COLORS["panel_alt"],
                    fg=COLORS["text"],
                    activebackground=COLORS["border"],
                    activeforeground=COLORS["text"],
                    relief="flat",
                    padx=14,
                    pady=3,
                ).grid(row=row, column=2, padx=(0, 16), pady=7)
            else:
                tk.Label(
                    card,
                    text=hint,
                    bg=COLORS["panel"],
                    fg=COLORS["muted"],
                    font=("Microsoft YaHei UI", 8),
                ).grid(row=row, column=2, padx=(0, 16), pady=7, sticky="w")

        buttons = tk.Frame(dialog, bg=COLORS["background"])
        buttons.pack(fill="x", padx=24, pady=(0, 18))

        def save():
            config["qflux_dir"] = fields["qflux"].get().strip()
            config["execution_mode"] = "local" if mode_var.get() == "本机" else "remote"
            config["local_fluent_dir"] = fields["local_fluent"].get().strip()
            config["local_cfdpost_dir"] = fields["local_cfdpost"].get().strip()
            remote = config.setdefault("remote", {})
            remote["host"] = fields["host"].get().strip()
            remote["fluent_dir"] = fields["fluent"].get().strip()
            remote.pop("fluent", None)
            remote["cfdpost_dir"] = fields["cfdpost"].get().strip()
            remote.pop("cfdpost", None)
            remote["remote_root"] = fields["remote_root"].get().strip()
            remote["ssh"] = fields["ssh"].get().strip()
            remote["scp"] = fields["scp"].get().strip()
            CONFIG_FILE.write_text(
                json.dumps(config, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self._append_log(f"程序目录配置已保存：{CONFIG_FILE}")
            dialog.destroy()

        tk.Button(
            buttons,
            text="保存配置",
            command=save,
            bg=COLORS["accent"],
            fg=COLORS["background"],
            activebackground=COLORS["accent_dark"],
            relief="flat",
            padx=22,
            pady=9,
            font=("Microsoft YaHei UI", 9, "bold"),
        ).pack(side="right")
        tk.Button(
            buttons,
            text="取消",
            command=dialog.destroy,
            bg=COLORS["panel"],
            fg=COLORS["text"],
            activebackground=COLORS["panel_alt"],
            relief="flat",
            padx=18,
            pady=9,
        ).pack(side="right", padx=8)

    def update_mode(self):
        """只允许在自定义模式下编辑字段列表。"""
        state = "normal" if self.mode_var.get() == "自定义字段" else "disabled"
        self.custom_entry.configure(state=state)

    def _current_scalar_filter(self) -> str:
        """根据界面模式生成 QFlux 字段过滤字符串。"""
        if self.mode_var.get() == "全部字段":
            return ""
        if self.mode_var.get() == "自定义字段":
            return self.custom_fields_var.get().strip()
        return DEFAULT_FIELDS

    def _make_paths(self) -> PipelinePaths:
        """校验输入并生成继承命名。"""
        qfx = Path(self.qfx_var.get().strip())
        dat = Path(self.dat_var.get().strip())
        output = Path(self.output_var.get().strip())
        if not qfx.is_file():
            raise ValueError("请选择有效的 QFlux .qfx 文件")
        if not dat.is_file():
            raise ValueError("请选择有效的 QFlux .dat 结果文件")
        if not output:
            raise ValueError("请选择输出目录")
        return PipelinePaths.build(qfx, dat, output)

    def update_names(self):
        """实时更新继承名称和各阶段文件路径。"""
        dat_text = self.dat_var.get().strip()
        qfx_text = self.qfx_var.get().strip()
        stem = Path(dat_text).stem if dat_text else ""
        if not stem and qfx_text:
            stem = Path(qfx_text).stem
        self.stem_var.set(stem or "等待选择 DAT")
        if not stem:
            details = ("未选择", "等待命名", "等待命名", "等待生成")
        else:
            details = (
                f"{Path(qfx_text).name if qfx_text else '未选择 QFX'}\n{Path(dat_text).name if dat_text else '未选择 DAT'}",
                f"全局缓存：{Path(qfx_text).stem}.named.msh\n{stem}.results.cgns",
                f"{stem}.named.cas.h5\n{stem}.named.dat.h5",
                f"{stem}.cfdpost.log\n{stem}.cfdpost.json",
            )
        for number, text in zip((1, 2, 3, 4), details):
            self.stage_widgets[number]["detail"].configure(text=text)
        output_text = self.output_var.get().strip()
        self._set_stage(3, "等待", "muted")
        self._set_stage(4, "等待", "muted")
        if stem and output_text:
            output = Path(output_text)
            if (output / f"{stem}.named.cas.h5").is_file():
                self._set_stage(3, "已存在", "success")
            if (output / f"{stem}.cfdpost.json").is_file():
                self._set_stage(4, "已存在", "success")

    def _append_log(self, message: str):
        """向日志区追加带时间的消息。"""
        line = f"[{time.strftime('%H:%M:%S')}] {message}\n"
        self.log_text.insert("end", line)
        self.log_text.see("end")

    def _set_stage(self, number: int, text: str, state: str = "muted"):
        """更新阶段状态颜色。"""
        widget = self.stage_widgets[number]["status"]
        foreground = {
            "success": COLORS["success"],
            "running": COLORS["warning"],
            "error": COLORS["danger"],
            "muted": COLORS["muted"],
        }[state]
        widget.configure(text=text, fg=foreground)

    def _set_busy(self, busy: bool):
        """切换运行态，防止并行提交任务。"""
        self.busy = busy
        state = "disabled" if busy else "normal"
        for button in (
            self.primary_button,
            self.local_button,
            self.fluent_button,
            self.open_button,
            self.cfdpost_button,
        ):
            button.configure(state=state)

    def _start(self, kind: str, label: str):
        """启动后台任务线程。"""
        if self.busy:
            messagebox.showinfo("任务进行中", "请等待当前转换结束。")
            return
        try:
            paths = self._make_paths()
        except Exception as error:
            messagebox.showerror("输入错误", str(error))
            return
        self._set_busy(True)
        self.progress["value"] = 0
        self.status_var.set(label)
        self._append_log(f"开始：{label}")
        pipeline = ConversionPipeline(
            paths,
            scalar_filter=self._current_scalar_filter(),
            log=lambda message: self.queue.put(("log", message)),
        )
        self.worker = threading.Thread(
            target=self._worker_run,
            args=(kind, pipeline),
            daemon=True,
        )
        self.worker.start()

    def start_full(self):
        self._start("full_open", "一键转换并打开 CFD-Post")

    def start_local(self):
        self._start("local", "生成中间文件")

    def start_fluent(self):
        self._start("fluent", "Fluent 转换")

    def start_open(self):
        self._start("open", "打开 CFD-Post")

    def start_cfdpost(self):
        self._start("cfdpost", "CFD-Post 验收")

    def _worker_run(self, kind: str, pipeline: ConversionPipeline):
        """后台顺序执行，并通过队列回传界面消息。"""
        try:
            local_missing = (
                not pipeline.paths.results_cgns.is_file()
                or not pipeline.paths.cgns_report.is_file()
            )
            fluent_missing = (
                not pipeline.paths.fluent_case.is_file()
                or not pipeline.paths.fluent_data.is_file()
            )
            if kind in ("local", "full", "full_open") or (kind == "open" and local_missing):
                self.queue.put(("stage", (1, "完成", "success")))
                self.queue.put(("stage", (2, "进行中", "running")))
                self.queue.put(("progress", 12))
                pipeline.prepare_local()
                self.queue.put(("stage", (2, "完成", "success")))
                self.queue.put(("progress", 38))
            if kind in ("fluent", "full", "full_open") or (kind == "open" and fluent_missing):
                self.queue.put(("stage", (3, "进行中", "running")))
                pipeline.convert_fluent()
                self.queue.put(("stage", (3, "完成", "success")))
                self.queue.put(("progress", 74))
            if kind in ("cfdpost", "full"):
                self.queue.put(("stage", (4, "进行中", "running")))
                summary = pipeline.validate_cfdpost()
                self.queue.put(("stage", (4, "完成", "success")))
                self.queue.put(("progress", 100))
                self.queue.put(("log", f"验收域：{', '.join(summary['domains'])}"))
                self.queue.put(("log", f"验收边界：{', '.join(summary['boundaries'])}"))
            if kind in ("open", "full_open"):
                self.queue.put(("stage", (4, "进行中", "running")))
                opened = pipeline.open_cfdpost()
                self.queue.put(("stage", (4, "已打开", "success")))
                self.queue.put(("progress", 100))
                self.queue.put(("log", f"已在本机打开 CFD-Post：{opened['results']}"))
            self.queue.put(("done", "转换完成"))
        except Exception:
            details = traceback.format_exc()
            self.queue.put(("error", details))

    def _poll_queue(self):
        """消费后台消息，保持 Tk 主线程单线程更新。"""
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "log":
                    self._append_log(str(payload))
                elif kind == "progress":
                    self.progress["value"] = int(payload)
                elif kind == "stage":
                    number, text, state = payload
                    self._set_stage(number, text, state)
                elif kind == "done":
                    self.status_var.set(str(payload))
                    self._append_log(str(payload))
                    self._set_busy(False)
                    messagebox.showinfo("完成", str(payload))
                elif kind == "error":
                    self.status_var.set("执行失败")
                    self._append_log(str(payload))
                    self._set_busy(False)
                    messagebox.showerror("转换失败", "详细错误已写入运行日志。")
        except Empty:
            pass
        self.after(100, self._poll_queue)

    def open_output(self):
        """在资源管理器中打开输出目录。"""
        path = Path(self.output_var.get().strip())
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(path)


def main() -> int:
    """启动 GUI；--self-test 仅构建界面后立即退出。"""
    app = QFluxBridgeApp()
    if "--self-test" in sys.argv:
        app.update_idletasks()
        app.update()
        config = load_config()
        exporter = resolve_bundled_asset(
            config.get("exporter_script", ""),
            "qflux_export_cgns_with_fields.py",
        )
        cse = resolve_bundled_asset(
            config.get("cfdpost_probe_cse", ""),
            "cfdpost_qflux_result_probe.cse",
        )
        print(
            json_summary := (
                f"STAGES={len(app.stage_widgets)} "
                f"STEM={app.stem_var.get()} SIZE={app.winfo_reqwidth()}x{app.winfo_reqheight()}"
            )
        )
        print(
            "LAYOUT "
            f"window={app.winfo_width()}x{app.winfo_height()} "
            f"body={app.body_frame.winfo_width()}x{app.body_frame.winfo_height()} "
            f"flow={app.flow_frame.winfo_width()}x{app.flow_frame.winfo_height()} "
            f"cards={[widget['card'].winfo_width() for widget in app.stage_widgets.values()]}"
        )
        print(f"LOCAL_FLUENT={config.get('local_fluent_dir', '')}")
        print(f"LOCAL_CFDPOST={config.get('local_cfdpost_dir', '')}")
        print(f"FLUENT_CORES={config.get('fluent_cores', 4)}")
        print(f"ASSETS={exporter.is_file()},{cse.is_file()}")
        app.destroy()
        return 0 if len(app.stage_widgets) == 4 else 1
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
