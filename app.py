"""抢报助手 · 图形界面。

设计上尽量"能看见发生什么"：每一步都往日志里写，出错会把截图留在 debug/ 里。
真正干活的是 core.engine.Grabber，这个文件只负责配置和界面。
"""

from __future__ import annotations

import calendar
import ctypes
import datetime
import os
import queue
import re
import sys
import threading
import tkinter as tk
import winsound
from tkinter import messagebox, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from core import ocr, screen
from core.overlay import AttentionOverlay  # noqa: E402
from core.config import Config, Person, default_path  # noqa: E402
from core.engine import Grabber, LayoutError, detect_layout  # noqa: E402

APP_TITLE = "抢报助手 · 志愿服务报名"
FONT = ("Microsoft YaHei UI", 10)
FONT_SMALL = ("Microsoft YaHei UI", 9)
FONT_MONO = ("Consolas", 9)

STATE_TEXT = {
    "idle": ("空闲", "#8a8f99"),
    "watching": ("盯群中…", "#1677ff"),
    "opening": ("打开文档…", "#1677ff"),
    "loading": ("等文档加载…", "#1677ff"),
    "filling": ("正在填写…", "#d46b08"),
    "done": ("完成", "#2ea121"),
    "error": ("出错", "#d93026"),
}


# --------------------------------------------------------------------------
# "别动鼠标" 横幅
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# 小日历：点一天就填成「12月9日」
# --------------------------------------------------------------------------

class CalendarDialog(tk.Toplevel):
    WEEK = ("一", "二", "三", "四", "五", "六", "日")

    def __init__(self, master, initial: str = ""):
        super().__init__(master)
        self.title("选日期")
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()
        self.result: str | None = None

        today = datetime.date.today()
        self.year, self.month = today.year, today.month
        m = re.search(r"(\d{1,2})\s*月", initial or "")
        if m:
            self.month = max(1, min(12, int(m.group(1))))
        y = re.search(r"(\d{4})\s*年", initial or "")
        if y:
            self.year = int(y.group(1))

        head = tk.Frame(self)
        head.pack(fill="x", padx=10, pady=(10, 4))
        ttk.Button(head, text="◀", width=3, command=lambda: self._shift(-1)).pack(side="left")
        self.lbl_month = tk.Label(head, font=("Microsoft YaHei UI", 11, "bold"))
        self.lbl_month.pack(side="left", expand=True)
        ttk.Button(head, text="▶", width=3, command=lambda: self._shift(1)).pack(side="right")

        self.grid_frame = tk.Frame(self)
        self.grid_frame.pack(padx=10, pady=4)

        bottom = tk.Frame(self)
        bottom.pack(fill="x", padx=10, pady=(4, 10))
        ttk.Button(bottom, text="取消", width=8, command=self.destroy).pack(side="right")

        self._render()
        self.bind("<Escape>", lambda e: self.destroy())
        self.update_idletasks()
        x = master.winfo_rootx() + (master.winfo_width() - self.winfo_width()) // 2
        y = master.winfo_rooty() + (master.winfo_height() - self.winfo_height()) // 3
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.wait_window(self)

    def _shift(self, delta: int) -> None:
        self.month += delta
        if self.month < 1:
            self.month, self.year = 12, self.year - 1
        elif self.month > 12:
            self.month, self.year = 1, self.year + 1
        self._render()

    def _pick(self, day: int) -> None:
        self.result = f"{self.month}月{day}日"
        self.destroy()

    def _render(self) -> None:
        for w in self.grid_frame.winfo_children():
            w.destroy()
        self.lbl_month.config(text=f"{self.year} 年 {self.month} 月")
        for i, wd in enumerate(self.WEEK):
            fg = "#d93026" if i >= 5 else "#8a8f99"
            tk.Label(self.grid_frame, text=wd, width=4, font=FONT_SMALL,
                     fg=fg).grid(row=0, column=i, pady=(0, 2))
        weeks = calendar.Calendar(firstweekday=0).monthdayscalendar(self.year, self.month)
        for r, week in enumerate(weeks, start=1):
            for c, day in enumerate(week):
                if day == 0:
                    continue
                ttk.Button(self.grid_frame, text=str(day), width=4,
                           command=lambda d=day: self._pick(d)).grid(
                    row=r, column=c, padx=1, pady=1)


# --------------------------------------------------------------------------
# 人员编辑对话框
# --------------------------------------------------------------------------

class PersonDialog(tk.Toplevel):
    FIELDS = [
        ("name", "姓名", "报名表里要填的名字"),
        ("sid", "志愿者编号", "15 位那个；有的表叫学号"),
        ("phone", "联系方式", "手机号，按你们表格要求"),
        ("qq", "QQ号", "没有就留空"),
        ("slot", "想报的时段/岗位", "点右边的日历选日期；岗位表就直接打字"),
        ("note", "备注", "只给自己看，不会填进表"),
    ]

    def __init__(self, master, person: Person | None = None, title="添加人员"):
        super().__init__(master)
        self.title(title)
        self.resizable(False, False)
        self.result: Person | None = None
        self.transient(master)
        self.grab_set()

        src = person or Person()
        self.vars: dict[str, tk.StringVar] = {}
        for i, (key, label, hint) in enumerate(self.FIELDS):
            tk.Label(self, text=label, font=FONT, anchor="e", width=12).grid(
                row=i, column=0, sticky="e", padx=(16, 8), pady=(10 if i == 0 else 4))
            var = tk.StringVar(value=getattr(src, key))
            self.vars[key] = var
            if key == "slot":
                box = tk.Frame(self)
                box.grid(row=i, column=1, sticky="we", pady=(10 if i == 0 else 4))
                entry = ttk.Entry(box, textvariable=var, width=24, font=FONT)
                entry.pack(side="left", fill="x", expand=True)
                ttk.Button(box, text="日历", width=6,
                           command=self._pick_date).pack(side="left", padx=(6, 0))
            else:
                entry = ttk.Entry(self, textvariable=var, width=34, font=FONT)
                entry.grid(row=i, column=1, sticky="we", pady=(10 if i == 0 else 4))
            tk.Label(self, text=hint, font=FONT_SMALL, fg="#8a8f99", anchor="w").grid(
                row=i, column=2, sticky="w", padx=(10, 16))
            if i == 0:
                entry.focus_set()

        btns = tk.Frame(self)
        btns.grid(row=len(self.FIELDS), column=0, columnspan=3, pady=(14, 14))
        ttk.Button(btns, text="确定", command=self._ok, width=12).pack(side="left", padx=6)
        ttk.Button(btns, text="取消", command=self.destroy, width=12).pack(side="left", padx=6)

        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self.update_idletasks()
        x = master.winfo_rootx() + (master.winfo_width() - self.winfo_width()) // 2
        y = master.winfo_rooty() + (master.winfo_height() - self.winfo_height()) // 3
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.wait_window(self)

    def _pick_date(self) -> None:
        dlg = CalendarDialog(self, self.vars["slot"].get())
        if dlg.result:
            self.vars["slot"].set(dlg.result)

    def _ok(self) -> None:
        data = {k: v.get().strip() for k, v in self.vars.items()}
        if not data["name"]:
            messagebox.showwarning("缺少姓名", "姓名不能空。", parent=self)
            return
        p = Person(**data)
        p.enabled = True
        self.result = p
        self.destroy()


# --------------------------------------------------------------------------
# 主窗口
# --------------------------------------------------------------------------

def _aliases_to_text(aliases) -> str:
    """{"姓名": ["名字","学生姓名"]} -> "姓名 = 名字,学生姓名" """
    if not aliases:
        return ""
    return "\n".join(f"{k} = {','.join(v or [])}" for k, v in aliases.items())


def _parse_aliases(text) -> dict:
    """把「姓名 = 名字,学生姓名」这种文本解析成字典。

    = ＝ ： : 都当分隔符，逗号/顿号/分号/空格都能分隔多个别名。
    """
    out: dict = {}
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        for sep in ("=", "＝", "：", ":"):
            if sep in line:
                key, val = line.split(sep, 1)
                key = key.strip()
                vals = [x.strip() for x in re.split(r"[,，、;；\s]+", val) if x.strip()]
                if key and vals:
                    out.setdefault(key, [])
                    for v in vals:
                        if v not in out[key]:
                            out[key].append(v)
                break
    return out


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg_path = default_path()
        self.cfg = Config.load(self.cfg_path)
        self.grabber: Grabber | None = None
        self.worker: threading.Thread | None = None
        self.q: queue.Queue = queue.Queue()

        root.title(APP_TITLE)
        root.geometry("1100x780")
        root.minsize(940, 660)
        root.option_add("*Font", FONT)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self._build_toolbar()
        self._build_notebook()
        self._build_statusbar()
        self.overlay = AttentionOverlay(root)
        try:
            from core import autostart

            on, cmd = autostart.query()
            self.var_autostart.set(on)
            self.var_autostart_watch.set("--auto" in (cmd or ""))
        except Exception:
            pass

        self._load_ui_from_cfg()
        self._refresh_people()
        self._set_state("idle")
        self._drain_log()

    # -- 界面搭建 ---------------------------------------------------------
    def _build_toolbar(self) -> None:
        bar = tk.Frame(self.root, bg="#f7f8fa", height=56)
        bar.pack(side="top", fill="x")
        bar.pack_propagate(False)

        tk.Label(bar, text="抢报助手", font=("Microsoft YaHei UI", 13, "bold"),
                 bg="#f7f8fa").pack(side="left", padx=(18, 6), pady=12)
        tk.Label(bar, text="盯群 → 抢链接 → 自动填表", font=FONT_SMALL,
                 fg="#8a8f99", bg="#f7f8fa").pack(side="left", pady=(18, 0))

        self.btn_stop = ttk.Button(bar, text="停止", command=self.on_stop, width=10)
        self.btn_stop.pack(side="right", padx=(6, 18))
        self.btn_stop.state(["disabled"])

        self.btn_start = ttk.Button(bar, text="开始抢报", command=self.on_start, width=12)
        self.btn_start.pack(side="right", padx=6)

        self.var_dry = tk.BooleanVar(value=False)
        tk.Checkbutton(bar, text="演练（不真的操作）", variable=self.var_dry,
                       bg="#f7f8fa", font=FONT_SMALL,
                       command=self.on_dry_toggle).pack(side="right", padx=(0, 14))

    def _build_notebook(self) -> None:
        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True, padx=12, pady=(10, 6))
        self.tab_people = tk.Frame(self.nb)
        self.tab_settings = tk.Frame(self.nb)
        self.tab_emergency = tk.Frame(self.nb)
        self.tab_log = tk.Frame(self.nb)
        self.nb.add(self.tab_people, text="  人员  ")
        self.nb.add(self.tab_settings, text="  设置  ")
        self.nb.add(self.tab_emergency, text="  应急  ")
        self.nb.add(self.tab_log, text="  日志  ")
        self._build_people_tab()
        self._build_settings_tab()
        self._build_emergency_tab()
        self._build_log_tab()

    def _build_emergency_tab(self) -> None:
        wrap = tk.Frame(self.tab_emergency)
        wrap.pack(fill="both", expand=True, padx=12, pady=12)
        tk.Label(wrap, text="应急线路", font=("Microsoft YaHei UI", 11, "bold"),
                 anchor="w").pack(fill="x")
        tk.Label(wrap, anchor="w", justify="left", font=FONT_SMALL, fg="#5a5f66",
                 text="盯群没抓到、或者你想手动指定时：把群里那条消息**整段**复制粘到下面，"
                      "点「用这里的链接开始」。程序只挑里面的 kdocs 链接，其余文字一律忽略。"
                 ).pack(fill="x", pady=(4, 8))
        self.txt_msg = tk.Text(wrap, height=8, font=FONT, wrap="word")
        self.txt_msg.pack(fill="both", expand=True)
        btns = tk.Frame(wrap)
        btns.pack(fill="x", pady=(8, 4))
        ttk.Button(btns, text="从剪贴板取", width=14,
                   command=self.on_fill_from_clipboard).pack(side="left")
        ttk.Button(btns, text="用这里的链接开始", width=18,
                   command=self.on_start_from_text).pack(side="left", padx=8)
        self.lbl_link = tk.Label(wrap, text="", font=FONT_SMALL, fg="#1677ff", anchor="w")
        self.lbl_link.pack(fill="x")

    def _current_link(self) -> str | None:
        text = self.txt_msg.get("1.0", "end")
        links = ocr.find_links(text)
        if links:
            self.lbl_link.config(text=f"识别到链接：{links[0]}", fg="#1677ff")
            return links[0]
        self.lbl_link.config(text="这段文字里没找到 kdocs 链接", fg="#d93026")
        return None

    def on_fill_from_clipboard(self) -> None:
        try:
            import pyperclip

            text = pyperclip.paste() or ""
        except Exception as e:
            messagebox.showerror("读取剪贴板失败", str(e))
            return
        self.txt_msg.delete("1.0", "end")
        self.txt_msg.insert("1.0", text)
        self._current_link()

    def on_start_from_text(self) -> None:
        url = self._current_link()
        if not url:
            messagebox.showwarning("没有链接", "贴进来的文字里没找到 kdocs 链接。")
            return
        self.on_start(force_url=url)

    def _build_people_tab(self) -> None:
        wrap = tk.Frame(self.tab_people)
        wrap.pack(fill="both", expand=True, padx=8, pady=8)

        tk.Label(wrap, text="要报名的人（可以随时增删，开源版就是给这个列表加人用的）",
                 font=FONT_SMALL, fg="#8a8f99", anchor="w").pack(fill="x", pady=(0, 6))

        cols = ("enabled", "name", "sid", "phone", "qq", "slot", "note")
        heads = ("启用", "姓名", "志愿者编号", "联系方式", "QQ号", "时段/岗位", "备注")
        widths = (46, 80, 150, 110, 100, 110, 150)
        self.tree = ttk.Treeview(wrap, columns=cols, show="headings", height=12)
        for c, h, w in zip(cols, heads, widths):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=w, anchor="center" if c == "enabled" else "w")
        self.tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        sb.pack(side="left", fill="y")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<Double-1>", lambda e: self.on_edit_person())

        side = tk.Frame(wrap)
        side.pack(side="left", fill="y", padx=(10, 0))
        for text, cmd in (("添加", self.on_add_person), ("编辑", self.on_edit_person),
                          ("删除", self.on_del_person), ("上移", lambda: self._move(-1)),
                          ("下移", lambda: self._move(1))):
            ttk.Button(side, text=text, command=cmd, width=8).pack(pady=3)

        tk.Label(side, text="顺位就是抢的顺序", font=FONT_SMALL,
                 fg="#8a8f99", wraplength=80).pack(pady=(12, 0))

    def _build_settings_tab(self) -> None:
        canvas = tk.Canvas(self.tab_settings, highlightthickness=0)
        inner = tk.Frame(canvas)
        vs = ttk.Scrollbar(self.tab_settings, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vs.set)
        vs.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        self.vars: dict[str, tk.Variable] = {}
        row = 0

        def section(title: str):
            nonlocal row
            tk.Label(inner, text=title, font=("Microsoft YaHei UI", 10, "bold"),
                     anchor="w").grid(row=row, column=0, columnspan=3, sticky="w",
                                      padx=14, pady=(16 if row else 8, 4))
            row += 1

        def field(key: str, label: str, hint: str, width=30, var_type="str"):
            nonlocal row
            tk.Label(inner, text=label, font=FONT, anchor="e", width=15).grid(
                row=row, column=0, sticky="e", padx=(14, 8), pady=4)
            var = tk.StringVar() if var_type == "str" else tk.BooleanVar()
            self.vars[key] = var
            e = ttk.Entry(inner, textvariable=var, width=width, font=FONT)
            e.grid(row=row, column=1, sticky="w", pady=4)
            tk.Label(inner, text=hint, font=FONT_SMALL, fg="#8a8f99", anchor="w",
                     wraplength=230, justify="left").grid(
                row=row, column=2, sticky="w", padx=(10, 14))
            row += 1
            return e

        section("① 找链接")
        tk.Label(inner, text="工作模式", font=FONT, anchor="e", width=15).grid(
            row=row, column=0, sticky="e", padx=(14, 8), pady=4)
        self.var_mode = tk.StringVar(value="table")
        ttk.Combobox(inner, textvariable=self.var_mode, width=10, font=FONT,
                     state="readonly", values=("table", "onebot")).grid(
            row=row, column=1, sticky="w", pady=4)
        tk.Label(inner, text="table = 你点开表格我接管\nonebot = 盯群消息（配 NapCat）",
                 font=FONT_SMALL, fg="#8a8f99", wraplength=300, justify="left").grid(
            row=row, column=2, sticky="w", padx=(10, 14))
        row += 1
        field("doc_url", "文档链接（可空）", "填了就直接开它，不等群消息")

        section("② 填表")
        field("header_anchor", "表头关键词", "默认 姓名")
        field("row_height", "行高（可空）", "空=自动推算")
        self.lbl_table = tk.Label(inner, text="未标定（默认用整个文档窗口）",
                                  font=FONT_SMALL, fg="#8a8f99", anchor="w")
        self.lbl_table.grid(row=row, column=1, sticky="w", pady=(0, 4))
        row += 1
        reg2 = tk.Frame(inner)
        reg2.grid(row=row, column=1, columnspan=2, sticky="w", pady=4)
        ttk.Button(reg2, text="标定表格区域", width=16,
                   command=lambda: self.on_calibrate("table_region")).pack(side="left", padx=(0, 6))
        ttk.Button(reg2, text="清除", width=6,
                   command=lambda: self.on_clear_region("table_region")).pack(side="left", padx=(0, 6))
        ttk.Button(reg2, text="预览", width=6,
                   command=self.on_preview_table).pack(side="left")
        row += 1

        tk.Label(inner, text="读表方式", font=FONT, anchor="e", width=15).grid(
            row=row, column=0, sticky="e", padx=(14, 8), pady=4)
        self.var_readmode = tk.StringVar(value="auto")
        ttk.Combobox(inner, textvariable=self.var_readmode, width=12, font=FONT,
                     state="readonly", values=("auto", "clipboard", "ocr")).grid(
            row=row, column=1, sticky="w", pady=4)
        tk.Label(inner, text="auto=先复制读剪贴板，失败再 OCR", font=FONT_SMALL,
                 fg="#8a8f99", wraplength=230, justify="left").grid(
            row=row, column=2, sticky="w", padx=(10, 14))
        row += 1

        field("typing_cps", "打字速度（字/秒）", "5 ≈ 真人手速")

        # ---- 表头别名：教它认别人家的表 ----
        tk.Label(inner, text="表头别名", font=FONT, anchor="ne", width=15).grid(
            row=row, column=0, sticky="ne", padx=(14, 8), pady=4)
        self.txt_alias = tk.Text(inner, height=5, width=36,
                                 font=("Consolas", 9), wrap="none")
        self.txt_alias.grid(row=row, column=1, sticky="w", pady=4)
        tk.Label(inner,
                 text="每行一条：我这边的列名 = 对方表头的写法（多个用逗号）\n"
                      "例如：姓名 = 名字,学生姓名\n"
                      "　　　志愿者编号 = 学号,编号\n"
                      "　　　联系方式 = 手机号,电话\n"
                      "　　　QQ号 = 联系qq",
                 font=FONT_SMALL, fg="#8a8f99", justify="left", wraplength=230).grid(
            row=row, column=2, sticky="nw", padx=(10, 14), pady=4)
        row += 1

        chk = tk.Frame(inner)
        chk.grid(row=row, column=1, columnspan=2, sticky="w", pady=6)
        self.var_verify = tk.BooleanVar(value=True)
        self.var_strict = tk.BooleanVar(value=True)
        self.var_leader = tk.BooleanVar(value=True)
        tk.Checkbutton(chk, text="填完校验", variable=self.var_verify,
                       font=FONT_SMALL).pack(side="left", padx=(0, 12))
        tk.Checkbutton(chk, text="时段抢完就放弃（不随便塞别的时段）",
                       variable=self.var_strict, font=FONT_SMALL).pack(side="left")
        row += 1

        chk2 = tk.Frame(inner)
        chk2.grid(row=row, column=1, columnspan=2, sticky="w", pady=(0, 6))
        tk.Checkbutton(chk2, text="不报负责人行（每段第 1 行、标黄、序号=1）",
                       variable=self.var_leader, font=FONT_SMALL).pack(side="left")
        row += 1

        section("③ 其它")
        btns = tk.Frame(inner)
        btns.grid(row=row, column=0, columnspan=3, sticky="w", padx=14, pady=8)
        ttk.Button(btns, text="保存配置", command=self.on_save_config).pack(side="left", padx=(0, 8))
        ttk.Button(btns, text="测试表格识别", command=self.on_test_layout).pack(side="left", padx=(0, 8))
        ttk.Button(btns, text="重置为默认", command=self.on_reset).pack(side="left")
        row += 1

        chk3 = tk.Frame(inner)
        chk3.grid(row=row, column=0, columnspan=3, sticky="w", padx=14, pady=(2, 6))
        self.var_autostart = tk.BooleanVar(value=False)
        self.var_autostart_watch = tk.BooleanVar(value=False)
        tk.Checkbutton(chk3, text="开机自启动", variable=self.var_autostart,
                       font=FONT_SMALL, command=self.on_toggle_autostart).pack(side="left")
        tk.Checkbutton(chk3, text="开机后自动开始盯群（全自动，不用点按钮）",
                       variable=self.var_autostart_watch, font=FONT_SMALL,
                       command=self.on_toggle_autostart).pack(side="left", padx=(16, 0))
        row += 1
        tk.Label(inner, text=f"配置文件：{self.cfg_path}", font=FONT_SMALL,
                 fg="#8a8f99", anchor="w").grid(row=row, column=0, columnspan=3,
                                                sticky="w", padx=14, pady=(4, 16))

    def _build_log_tab(self) -> None:
        wrap = tk.Frame(self.tab_log)
        wrap.pack(fill="both", expand=True, padx=8, pady=8)
        self.txt = tk.Text(wrap, font=FONT_MONO, wrap="word", bg="#1f2328", fg="#d7dae0",
                           insertbackground="#d7dae0", relief="flat", padx=10, pady=8)
        self.txt.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.txt.yview)
        sb.pack(side="left", fill="y")
        self.txt.configure(yscrollcommand=sb.set, state="disabled")
        bottom = tk.Frame(self.tab_log)
        bottom.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(bottom, text="清空日志", command=self._log_clear).pack(side="right")

    def _build_statusbar(self) -> None:
        bar = tk.Frame(self.root, bg="#f7f8fa", height=30)
        bar.pack(side="bottom", fill="x")
        bar.pack_propagate(False)
        self.dot = tk.Canvas(bar, width=12, height=12, bg="#f7f8fa", highlightthickness=0)
        self.dot.pack(side="left", padx=(16, 6))
        self.dot_circle = self.dot.create_oval(2, 2, 10, 10, fill="#8a8f99", width=0)
        self.lbl_state = tk.Label(bar, text="空闲", font=FONT_SMALL, bg="#f7f8fa")
        self.lbl_state.pack(side="left")
        self.lbl_hint = tk.Label(bar, text="", font=FONT_SMALL, fg="#8a8f99", bg="#f7f8fa")
        self.lbl_hint.pack(side="right", padx=16)

    # -- 配置 <-> 界面 ----------------------------------------------------
    def _load_ui_from_cfg(self) -> None:
        c = self.cfg
        self.vars["doc_url"].set(c.doc_url)
        self.vars["header_anchor"].set(c.header_anchor)
        self.vars["row_height"].set(str(c.row_height) if c.row_height else "")
        self.vars["typing_cps"].set(str(c.typing_cps))
        self.var_readmode.set(c.read_mode)
        self.var_mode.set(c.watch_mode)
        self.var_verify.set(c.verify_after_fill)
        self.var_strict.set(c.strict_slot)
        self.var_leader.set(c.skip_leader_rows)
        self.var_dry.set(c.dry_run)
        self.txt_alias.delete("1.0", "end")
        self.txt_alias.insert("1.0", _aliases_to_text(c.header_aliases))
        self._refresh_region_labels()

    def _sync_cfg_from_ui(self) -> None:
        c = self.cfg
        c.doc_url = self.vars["doc_url"].get().strip()
        c.header_anchor = self.vars["header_anchor"].get().strip() or "姓名"
        c.header_aliases = _parse_aliases(self.txt_alias.get("1.0", "end"))
        rh = self.vars["row_height"].get().strip()
        c.row_height = int(rh) if rh.isdigit() else None
        try:
            c.typing_cps = max(0.5, float(self.vars["typing_cps"].get().strip() or "5"))
        except ValueError:
            c.typing_cps = 5.0
        c.read_mode = self.var_readmode.get()
        c.watch_mode = self.var_mode.get()
        c.verify_after_fill = bool(self.var_verify.get())
        c.strict_slot = bool(self.var_strict.get())
        c.skip_leader_rows = bool(self.var_leader.get())
        c.dry_run = bool(self.var_dry.get())

    def _refresh_region_labels(self) -> None:
        def fmt(r):
            if not r:
                return None
            return f"{r[0]},{r[1]} → {r[2]},{r[3]}  ({r[2] - r[0]}×{r[3] - r[1]})"

        t = fmt(self.cfg.table_region)
        self.lbl_table.config(text=t or "未标定（默认用整个文档窗口）",
                              fg="#1f2328" if t else "#8a8f99")

    # -- 人员列表 ---------------------------------------------------------
    def _refresh_people(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for i, p in enumerate(self.cfg.people):
            self.tree.insert("", "end", iid=str(i), values=(
                "✓" if p.enabled else "—", p.name, p.sid, p.phone, p.qq, p.slot, p.note))

    def _selected_index(self) -> int | None:
        sel = self.tree.selection()
        if not sel:
            return None
        return int(sel[0])

    def on_add_person(self) -> None:
        dlg = PersonDialog(self.root, title="添加人员")
        if dlg.result:
            self.cfg.people.append(dlg.result)
            self._refresh_people()
            self.tree.selection_set(str(len(self.cfg.people) - 1))

    def on_edit_person(self) -> None:
        i = self._selected_index()
        if i is None:
            messagebox.showinfo("提示", "先在列表里选一个人。")
            return
        old = self.cfg.people[i]
        dlg = PersonDialog(self.root, old, title="编辑人员")
        if dlg.result:
            dlg.result.enabled = old.enabled
            self.cfg.people[i] = dlg.result
            self._refresh_people()
            self.tree.selection_set(str(i))

    def on_del_person(self) -> None:
        i = self._selected_index()
        if i is None:
            return
        p = self.cfg.people[i]
        if messagebox.askyesno("删除", f"删除「{p.name}」？"):
            del self.cfg.people[i]
            self._refresh_people()

    def _move(self, delta: int) -> None:
        i = self._selected_index()
        if i is None:
            return
        j = i + delta
        if not (0 <= j < len(self.cfg.people)):
            return
        self.cfg.people[i], self.cfg.people[j] = self.cfg.people[j], self.cfg.people[i]
        self._refresh_people()
        self.tree.selection_set(str(j))

    # -- 标定区域 ---------------------------------------------------------
    def on_calibrate(self, attr: str) -> None:
        """全屏半透明遮罩上拖一个框，记下物理像素坐标。"""
        top = tk.Toplevel(self.root)
        top.attributes("-fullscreen", True)
        top.attributes("-alpha", 0.35)
        top.attributes("-topmost", True)
        top.configure(bg="#000000")
        top.title("拖拽选择区域，Esc 取消")

        cv = tk.Canvas(top, bg="#000000", highlightthickness=0, cursor="crosshair")
        cv.pack(fill="both", expand=True)
        cv.create_text(40, 40, anchor="nw", fill="#ffffff", font=("Microsoft YaHei UI", 15),
                       text="按住鼠标拖出一个矩形（Esc 取消）\n要框住表格本体（含表头）")
        state = {"x0": 0, "y0": 0, "rect": None}

        def on_down(e):
            state["x0"], state["y0"] = e.x_root, e.y_root
            state["rect"] = cv.create_rectangle(e.x, e.y, e.x, e.y, outline="#1677ff", width=2)

        def on_move(e):
            if state["rect"]:
                cv.coords(state["rect"], state["x0"], state["y0"], e.x_root, e.y_root)

        def on_up(e):
            x0, y0 = state["x0"], state["y0"]
            x1, y1 = e.x_root, e.y_root
            left, right = sorted((x0, x1))
            top_, bottom = sorted((y0, y1))
            top.destroy()
            if right - left < 30 or bottom - top_ < 30:
                self._log("区域太小，已取消")
                return
            setattr(self.cfg, attr, [left, top_, right, bottom])
            self._refresh_region_labels()
            self._log(f"已标定 {attr} = {[left, top_, right, bottom]}")

        cv.bind("<ButtonPress-1>", on_down)
        cv.bind("<B1-Motion>", on_move)
        cv.bind("<ButtonRelease-1>", on_up)
        top.bind("<Escape>", lambda e: top.destroy())
        top.focus_force()

    def on_clear_region(self, attr: str) -> None:
        setattr(self.cfg, attr, None)
        self._refresh_region_labels()

    def on_preview_table(self) -> None:
        region = self.cfg.table_region
        if not region:
            w = None
            try:
                from core import win as winmod
                w = winmod.find_window(["Edge"], class_contains="Chrome_WidgetWin")
            except Exception:
                pass
            if w is None:
                messagebox.showinfo("提示", "先标定表格区域，或者先把文档窗口打开。")
                return
            region = w.rect
        self._show_image(screen.grab(region), "表格区域预览")

    def _show_image(self, img, title: str) -> None:
        try:
            from PIL import ImageTk
        except Exception as e:
            messagebox.showerror("预览失败", str(e))
            return
        top = tk.Toplevel(self.root)
        top.title(title)
        scale = min(1.0, 1100 / img.width, 700 / img.height)
        show = img.resize((int(img.width * scale), int(img.height * scale)))
        photo = ImageTk.PhotoImage(show)
        lbl = tk.Label(top, image=photo)
        lbl.image = photo
        lbl.pack()

    # -- 跑起来 -----------------------------------------------------------
    def on_start(self, force_url: str | None = None) -> None:
        if self.worker and self.worker.is_alive():
            return
        self._sync_cfg_from_ui()
        if not self.cfg.active_people():
            messagebox.showwarning("还没有人", "先在「人员」页添加至少一个人。")
            self.nb.select(self.tab_people)
            return
        if force_url:
            self.cfg.doc_url = force_url
        self.cfg.save(self.cfg_path)
        self._log_clear()
        self.nb.select(self.tab_log)
        self.btn_start.state(["disabled"])
        self.btn_stop.state(["!disabled"])
        self.lbl_hint.config(text=f"共 {len(self.cfg.active_people())} 人"
                                  + ("（指定链接）" if force_url else ""))

        self.grabber = Grabber(self.cfg,
                               log=lambda m: self.q.put(("log", str(m))),
                               on_state=lambda s: self.q.put(("state", s)),
                               on_attention=lambda on: self.q.put(("attention", on)))
        self.worker = threading.Thread(target=self._worker, daemon=True)
        self.worker.start()

    def _worker(self) -> None:
        try:
            assert self.grabber is not None
            self.grabber.run()
        except Exception as e:
            self.q.put(("log", f"❌ 线程异常：{e}"))
            self.q.put(("state", "error"))
        finally:
            self.q.put(("finished", None))

    def on_stop(self) -> None:
        if self.grabber:
            self.grabber.stop()
            self._log("…已请求停止")

    def _on_finished(self) -> None:
        self.btn_start.state(["!disabled"])
        self.btn_stop.state(["disabled"])
        self.lbl_hint.config(text="")
        self.overlay.hide()

    def on_dry_toggle(self) -> None:
        self.cfg.dry_run = bool(self.var_dry.get())

    def on_save_config(self) -> None:
        self._sync_cfg_from_ui()
        self.cfg.save(self.cfg_path)
        self._log(f"配置已保存到 {self.cfg_path}")
        messagebox.showinfo("已保存", "配置已保存。")

    def on_reset(self) -> None:
        if not messagebox.askyesno("重置", "恢复默认设置？人员列表也会清空。"):
            return
        self.cfg = Config()
        self._load_ui_from_cfg()
        self._refresh_people()

    def on_toggle_autostart(self) -> None:
        from core import autostart

        try:
            if self.var_autostart.get():
                extra = "--auto" if self.var_autostart_watch.get() else ""
                cmd = autostart.enable(os.path.join(HERE, "app.py"), extra)
                self._log(f"已设置开机自启动：{cmd}")
            else:
                self.var_autostart_watch.set(False)
                autostart.disable()
                self._log("已取消开机自启动")
        except Exception as e:
            messagebox.showerror("设置失败", f"{e}")
            self.var_autostart.set(not self.var_autostart.get())

    def auto_start(self) -> None:
        """--auto：开机后等 QQ 起来就自动开始盯群。"""
        if not self.cfg.active_people():
            self._log("自动模式：还没配人员，先停在窗口里等你设置")
            return
        self._log("自动模式：等 QQ 启动…")
        self.nb.select(self.tab_log)

        def worker():
            from core import win as winmod

            for _ in range(180):          # 最多等 15 分钟
                ws = winmod.find_windows_by_process(["QQ.exe", "QQNT.exe"])
                if any(not winmod.is_hidden(w) and not winmod.is_minimized(w.hwnd)
                       for w in ws):
                    self.q.put(("autostart_ready", None))
                    return
                time.sleep(5)
            self.q.put(("log", "自动模式：等了 15 分钟没等到可用的 QQ 窗口，改成手动点「开始抢报」"))

        threading.Thread(target=worker, daemon=True).start()

    def on_test_layout(self) -> None:
        self._sync_cfg_from_ui()

        def work():
            try:
                from core import win as winmod
                region = self.cfg.table_region
                if not region:
                    w = winmod.find_window(["Edge"], class_contains="Chrome_WidgetWin")
                    if w is None:
                        self.q.put(("log", "没找到 Edge 窗口，先打开文档或标定区域"))
                        return
                    region = w.rect
                layout = detect_layout(self.cfg, tuple(region), log=lambda m: self.q.put(("log", m)))
                self.q.put(("log", f"识别成功：{layout.describe()}"))
                for i in sorted(layout.occupied)[:8]:
                    self.q.put(("log", f"  第{i + 1}行: {layout.occupied[i]}"))
            except LayoutError as e:
                self.q.put(("log", f"识别失败：{e}"))
            except Exception as e:
                self.q.put(("log", f"出错：{e}"))

        self._log("开始测试表格识别…")
        threading.Thread(target=work, daemon=True).start()

    # -- 日志 / 状态 ------------------------------------------------------
    def _log(self, msg: str) -> None:
        self.txt.configure(state="normal")
        self.txt.insert("end", msg + "\n")
        self.txt.see("end")
        self.txt.configure(state="disabled")

    def _log_clear(self) -> None:
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.configure(state="disabled")

    def _set_state(self, s: str) -> None:
        text, color = STATE_TEXT.get(s, (s, "#8a8f99"))
        self.lbl_state.config(text=text)
        self.dot.itemconfig(self.dot_circle, fill=color)

    def _drain_log(self) -> None:
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._log(payload)
                elif kind == "state":
                    self._set_state(payload)
                elif kind == "attention":
                    if payload:
                        self.overlay.show()
                        self.nb.select(self.tab_log)
                    else:
                        self.overlay.hide()
                elif kind == "autostart_ready":
                    if not (self.worker and self.worker.is_alive()):
                        self._log("自动模式：QQ 已就绪，开始盯群")
                        self.on_start()
                elif kind == "finished":
                    self._on_finished()
        except queue.Empty:
            pass
        self.root.after(100, self._drain_log)

    def on_close(self) -> None:
        if self.grabber:
            self.grabber.stop()
        try:
            self._sync_cfg_from_ui()
            self.cfg.save(self.cfg_path)
        except Exception:
            pass
        self.root.destroy()


def main() -> None:
    screen.enable_dpi_awareness()
    root = tk.Tk()
    app = App(root)

    # 方便截图/调试：--tab=settings / --tab=log
    for arg in sys.argv[1:]:
        if arg.startswith("--tab="):
            idx = {"people": 0, "settings": 1, "emergency": 2, "log": 3}.get(arg.split("=", 1)[1], 0)
            app.nb.select(idx)
        if arg == "--demo-overlay":
            root.after(8000, app.overlay.show)
            root.after(20000, root.destroy)
        if arg == "--auto":
            app.auto_start()

    root.update_idletasks()
    w, h = root.winfo_width(), root.winfo_height()
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry(f"+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback

        tb = traceback.format_exc()
        try:
            os.makedirs(os.path.join(HERE, "debug"), exist_ok=True)
            with open(os.path.join(HERE, "debug", "crash.log"), "a", encoding="utf-8") as f:
                f.write(tb + "\n")
        except Exception:
            pass
        try:
            from tkinter import messagebox
            messagebox.showerror("启动失败", tb[-1500:])
        except Exception:
            pass
        raise
