"""群里盯链接（独立小程序）：绑定机器人 QQ → 勾选要听的群 → 盯链接。

启动顺序（和 QQ 登录的体验类似）：
    1. 弹一个框，只问「用哪个 QQ 号」              ← 你的要求
    2. 进主界面后自动连 NapCat，拉取这个号所在的群列表
    3. 群列表勾过的会记住，下次打开直接是勾选状态   ← 不用每次输入

它只做一件事：群里有金山文档链接 → 打开文档 → 交给抢报助手填表。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from core import autostart, napcat, onebot                     # noqa: E402
from core.config import Config                       # noqa: E402
from core.engine import find_edge                    # noqa: E402
from core.overlay import AttentionOverlay             # noqa: E402

FONT = ("Microsoft YaHei UI", 10)
FONT_SMALL = ("Microsoft YaHei UI", 9)
CFG_PATH = os.path.join(HERE, "config.json")
AUTOSTART_VALUE = "DingQunLianJie"


# ---------------------------------------------------------------- 登录框
def ask_bot_qq(prefill: str = "") -> str:
    """启动时先问「用哪个 QQ 号」——只问这一件事。"""
    win = tk.Tk()
    win.title("绑定机器人 QQ")
    win.resizable(False, False)
    win.configure(bg="#f7f8fa")
    frame = tk.Frame(win, bg="#f7f8fa")
    frame.pack(padx=24, pady=20)

    tk.Label(frame, text="用哪个 QQ 号来盯群？", font=("Microsoft YaHei UI", 12, "bold"),
             bg="#f7f8fa").grid(row=0, column=0, columnspan=2, sticky="w")
    tk.Label(frame, text="填 NapCat 里登录的那个号。\n"
                         "注意：这里只是告诉程序去哪儿找配置，"
                         "不能替你切换 QQ 登录——换号请在 QQ 里「退出登录」。",
             font=FONT_SMALL, fg="#8a8f99", bg="#f7f8fa",
             wraplength=340, justify="left").grid(row=1, column=0, columnspan=2,
                                                 sticky="w", pady=(4, 12))
    var = tk.StringVar(value=prefill)
    entry = tk.Entry(frame, textvariable=var, font=("Consolas", 12), width=22)
    entry.grid(row=2, column=0, columnspan=2, sticky="w")
    entry.focus_set()
    entry.select_range(0, "end")

    out = {"qq": ""}

    def ok(_e=None) -> None:
        digits = "".join(ch for ch in var.get() if ch.isdigit())
        if len(digits) < 5:
            tk.messagebox.showwarning("QQ 号不对", "应该是 5 位以上的数字", parent=win)
            return
        out["qq"] = digits
        win.destroy()

    def cancel(_e=None) -> None:
        win.destroy()

    btns = tk.Frame(frame, bg="#f7f8fa")
    btns.grid(row=3, column=0, columnspan=2, sticky="e", pady=(14, 0))
    tk.Button(btns, text="确定", font=FONT, width=9, command=ok).pack(side="right")
    tk.Button(btns, text="取消", font=FONT, width=9,
              command=cancel).pack(side="right", padx=(0, 8))

    win.bind("<Return>", ok)
    win.bind("<Escape>", cancel)
    win.update_idletasks()
    x = (win.winfo_screenwidth() - win.winfo_width()) // 2
    y = (win.winfo_screenheight() - win.winfo_height()) // 3
    win.geometry(f"+{x}+{y}")
    win.grab_set()
    win.wait_window()
    return out["qq"]


def _port_open(port: int, host: str = "127.0.0.1") -> bool:
    import socket as _s

    try:
        with _s.create_connection((host, port), timeout=0.4):
            return True
    except OSError:
        return False


# ---------------------------------------------------------------- 主界面
class App:
    def __init__(self, root: tk.Tk, bot_qq: str) -> None:
        self.root = root
        self.cfg = Config.load(CFG_PATH)
        self.cfg.bot_qq = bot_qq
        self.stop_flag = threading.Event()
        self.thread: threading.Thread | None = None
        self.opened: dict[str, float] = {}
        self.filling = False
        self.groups: dict[str, str] = {}          # 群号 -> 群名
        self.selected: set[str] = set(self.cfg.onebot_group_ids)
        self.visible: list[str] = []
        self._client: onebot.OneBotClient | None = None

        root.title(f"盯群链接 · 机器人 {bot_qq}")
        root.geometry("790x660")

        head = tk.Frame(root)
        head.pack(fill="x", padx=12, pady=(10, 4))
        tk.Label(head, text=f"🤖 机器人 {bot_qq}", font=("Microsoft YaHei UI", 12, "bold")
                 ).pack(side="left")
        tk.Label(head, text="  只盯下面勾选的群", font=FONT_SMALL,
                 fg="#8a8f99").pack(side="left")
        ttk.Button(head, text="填表设置", width=10,
                   command=self.open_settings).pack(side="right", padx=(0, 6))
        ttk.Button(head, text="改绑定号", width=10,
                   command=self.on_switch_qq).pack(side="right")
        tk.Label(root, text="要换 QQ：在 QQ 里「退出登录」→ 登另一个号 → 回来点「开始盯群」，"
                            "这里会自动跟着变成实际的号。",
                 font=FONT_SMALL, fg="#8a8f99").pack(anchor="w", padx=14)

        adv = tk.Frame(root)
        adv.pack(fill="x", padx=12)
        tk.Label(adv, text="OneBot", font=FONT_SMALL).grid(row=0, column=0, sticky="e")
        self.var_url = tk.StringVar(value=self.cfg.onebot_url)
        tk.Entry(adv, textvariable=self.var_url, font=FONT_SMALL, width=24).grid(
            row=0, column=1, padx=4, sticky="w")
        tk.Label(adv, text="Token", font=FONT_SMALL).grid(row=0, column=2, sticky="e")
        self.var_token = tk.StringVar(value=self.cfg.onebot_token)
        tk.Entry(adv, textvariable=self.var_token, font=FONT_SMALL, width=12,
                 show="*").grid(row=0, column=3, padx=4, sticky="w")
        ttk.Button(adv, text="绑定并写入配置", width=16,
                   command=self.on_bind_qq).grid(row=0, column=4, padx=(8, 4))
        self.lbl_bind = tk.Label(adv, text="", font=FONT_SMALL, fg="#8a8f99")
        self.lbl_bind.grid(row=0, column=5, sticky="w")

        # ---- 群列表 ----
        box = tk.LabelFrame(root, text="要监听哪些群（连上后自动拉取；打勾的会记住）",
                            font=FONT_SMALL, fg="#555")
        box.pack(fill="both", expand=True, padx=12, pady=(8, 0))
        listbar = tk.Frame(box)
        listbar.pack(fill="x", padx=6, pady=(4, 2))
        self.lbl_groups = tk.Label(listbar, text="还没连接", font=FONT_SMALL, fg="#8a8f99")
        self.lbl_groups.pack(side="left")
        ttk.Button(listbar, text="全选", width=6,
                   command=lambda: self._select_all(True)).pack(side="right")
        ttk.Button(listbar, text="全不选", width=7,
                   command=lambda: self._select_all(False)).pack(side="right", padx=4)

        # 群多的时候（实测 123 个）必须能搜
        searchbar = tk.Frame(box)
        searchbar.pack(fill="x", padx=6, pady=(0, 4))
        tk.Label(searchbar, text="搜索", font=FONT_SMALL).pack(side="left")
        self.var_search = tk.StringVar()
        self.var_search.trace_add("write", lambda *_a: self._refresh_list())
        tk.Entry(searchbar, textvariable=self.var_search, font=FONT_SMALL,
                 width=22).pack(side="left", padx=6)
        tk.Label(searchbar, text="群名或群号，支持部分匹配；勾选不会被搜索清掉",
                 font=FONT_SMALL, fg="#8a8f99").pack(side="left")

        mid = tk.Frame(box)
        mid.pack(fill="both", expand=True, padx=6, pady=(0, 6))

        left = tk.Frame(mid)
        left.pack(side="left", fill="both", expand=True)
        # exportselection=False 很关键：默认 True 时，一点搜索框（焦点离开），
        # Listbox 的选中高亮会被"导出"并消失，用户就不知道自己选了哪些。
        self.listbox = tk.Listbox(left, selectmode="multiple", font=FONT_SMALL,
                                  activestyle="none", height=7, exportselection=False)
        self.listbox.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(left, orient="vertical", command=self.listbox.yview)
        sb.pack(side="right", fill="y")
        self.listbox.config(yscrollcommand=sb.set)
        self.listbox.bind("<<ListboxSelect>>", self._on_group_select)

        # ---- 右边：已勾选的群（常驻显示，不怕焦点跑掉）----
        right = tk.Frame(mid)
        right.pack(side="right", fill="y", padx=(10, 0))
        self.lbl_picked = tk.Label(right, text="已勾选 0 个", font=FONT_SMALL, fg="#555")
        self.lbl_picked.pack(anchor="w")
        sel_wrap = tk.Frame(right)
        sel_wrap.pack(fill="both", expand=True)
        self.sel_list = tk.Listbox(sel_wrap, font=FONT_SMALL, width=24, height=7,
                                   activestyle="none", exportselection=False,
                                   bg="#f2f8f2")
        self.sel_list.pack(side="left", fill="both", expand=True)
        sb2 = ttk.Scrollbar(sel_wrap, orient="vertical", command=self.sel_list.yview)
        sb2.pack(side="right", fill="y")
        self.sel_list.config(yscrollcommand=sb2.set)
        ttk.Button(right, text="移除选中", width=10,
                   command=self._remove_picked).pack(anchor="w", pady=(4, 0))

        # ---- 选项 / 按钮 ----
        opt = tk.Frame(root)
        opt.pack(fill="x", padx=12, pady=(6, 0))
        self.var_fill = tk.BooleanVar(value=True)
        tk.Checkbutton(opt, text="发现链接就自动填表（调用抢报助手的填表模块）",
                       font=FONT_SMALL, variable=self.var_fill).pack(anchor="w")
        self.var_open = tk.BooleanVar(value=False)
        tk.Checkbutton(opt, text="不填表，只用浏览器打开文档",
                       font=FONT_SMALL, variable=self.var_open).pack(anchor="w")

        bar = tk.Frame(root)
        bar.pack(fill="x", padx=12, pady=6)
        self.btn = tk.Button(bar, text="开始盯群", font=FONT, width=12,
                             command=self.on_start)
        self.btn.pack(side="left")
        tk.Button(bar, text="清空日志", font=FONT_SMALL,
                  command=lambda: self.log_box.delete("1.0", "end")).pack(side="left", padx=8)
        self.var_state = tk.StringVar(value="未启动")
        tk.Label(bar, textvariable=self.var_state, font=FONT_SMALL,
                 fg="#666").pack(side="right")

        # ---- 开机自启 ----
        auto = tk.Frame(root)
        auto.pack(fill="x", padx=12)
        self.var_auto = tk.BooleanVar(value=self._autostart_on())
        tk.Checkbutton(auto, text="开机自动启动并开始盯群",
                       font=FONT_SMALL, variable=self.var_auto,
                       command=self.on_toggle_autostart).pack(side="left")
        ttk.Button(auto, text="NapCat 自启(需管理员)", width=20,
                   command=self.on_napcat_autostart).pack(side="left", padx=(10, 0))
        self.lbl_auto = tk.Label(auto, text="", font=FONT_SMALL, fg="#8a8f99")
        self.lbl_auto.pack(side="left", padx=8)

        # ---- 应急线路：不等群消息，直接把链接丢进去填 ----
        emg = tk.LabelFrame(root, text="应急：手上已经有链接，直接填（不用等群消息）",
                            font=FONT_SMALL, fg="#8a6d3b")
        emg.pack(fill="x", padx=12, pady=(0, 6))
        self.var_urgent = tk.StringVar()
        tk.Entry(emg, textvariable=self.var_urgent, font=FONT_SMALL).pack(
            side="left", fill="x", expand=True, padx=6, pady=6)
        tk.Button(emg, text="立即开文档并填", font=FONT_SMALL,
                  command=self.on_urgent).pack(side="right", padx=6, pady=6)

        self.log_box = tk.Text(root, font=("Consolas", 9), wrap="word", height=9,
                               bg="#1e1e1e", fg="#d6d6d6", insertbackground="#d6d6d6")
        self.log_box.pack(fill="both", expand=True, padx=12, pady=(0, 10))

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        # 填表时右下角弹「手离开鼠标键盘」——以前只有抢报助手有，
        # 这里直接调填表模块就没人提醒了。
        self.overlay = AttentionOverlay(root)
        self.log(f"机器人 QQ：{bot_qq}")
        self.log("点「开始盯群」→ 自动连 NapCat → 拉取群列表")
        self._check_napcat()

    # ------------------------------------------------------------------
    def log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.log_box.insert("end", f"[{ts}] {msg}\n")
        self.log_box.see("end")

    def _log_from_thread(self, msg: str) -> None:
        try:
            self.root.after(0, lambda: self.log(msg))
        except Exception:
            pass

    def _attention_from_thread(self, on: bool) -> None:
        """填表线程里回调，横幅必须在界面线程里显示。"""
        def apply() -> None:
            try:
                self.overlay.show() if on else self.overlay.hide()
            except Exception:
                pass

        try:
            self.root.after(0, apply)
        except Exception:
            pass

    # -- 群列表 --
    def _fill_groups(self, groups: list[dict]) -> None:
        self.groups = {str(g.get("group_id")): str(g.get("group_name") or "")
                       for g in groups if g.get("group_id")}
        self._refresh_list()
        self._sync_picked_panel()
        if not self.groups:
            self.lbl_groups.config(text="这个号一个群都没有")

    def _refresh_list(self) -> None:
        """按搜索词过滤显示；被过滤掉但已勾选的群仍然保持勾选。"""
        q = (self.var_search.get() or "").strip().lower()
        self.visible = [gid for gid, name in self.groups.items()
                        if not q or q in name.lower() or q in gid]
        self.listbox.delete(0, "end")
        for gid in self.visible:
            self.listbox.insert("end", f"{self.groups[gid]}（{gid}）")
            if gid in self.selected:
                self.listbox.selection_set("end")
        total = len(self.groups)
        shown = len(self.visible)
        text = f"共 {total} 个群，已勾 {len(self.selected)} 个"
        if q:
            text = f"共 {total} 个群，筛出 {shown} 个，已勾 {len(self.selected)} 个"
        self.lbl_groups.config(text=text)

    def _select_all(self, on: bool) -> None:
        if on:      # 只全选"当前筛出来的"，方便先搜再批量勾
            self.listbox.selection_set(0, "end")
        else:       # 全不选 = 清空所有
            self.selected.clear()
            self.listbox.selection_clear(0, "end")
        self._on_group_select()

    def _on_group_select(self, _evt=None) -> None:
        picked = {self.visible[i] for i in self.listbox.curselection()
                  if i < len(self.visible)}
        # 保留被搜索过滤掉的那些已勾选项
        self.selected = (self.selected - set(self.visible)) | picked
        self._refresh_label_only()

    def _refresh_label_only(self) -> None:
        q = (self.var_search.get() or "").strip()
        total = len(self.groups)
        shown = len(self.visible)
        text = f"共 {total} 个群，已勾 {len(self.selected)} 个"
        if q:
            text = f"共 {total} 个群，筛出 {shown} 个，已勾 {len(self.selected)} 个"
        self.lbl_groups.config(text=text)
        self._sync_picked_panel()
        self._save_settings()

    def _sync_picked_panel(self) -> None:
        """右边常驻显示"已经勾了哪些群"——选中高亮会因焦点变化而消失，
        这个列表不会。"""
        self.sel_list.delete(0, "end")
        for gid in sorted(self.selected):
            name = self.groups.get(gid)
            self.sel_list.insert("end", f"{name}（{gid}）" if name else f"（{gid}）")
        self.lbl_picked.config(text=f"已勾选 {len(self.selected)} 个")

    def _remove_picked(self) -> None:
        """把右边选中的群从"要盯的群"里去掉。"""
        idx = list(self.sel_list.curselection())
        if not idx:
            self.lbl_picked.config(text="先在右边选中要移除的群")
            return
        ids = sorted(self.selected)
        drop = {ids[i] for i in idx if i < len(ids)}
        self.selected -= drop
        self._refresh_list()
        self._sync_picked_panel()
        self._save_settings()

    # -- 配置 --
    def _save_settings(self) -> None:
        try:
            cfg = Config.load(CFG_PATH)
            cfg.onebot_url = self.var_url.get().strip() or "ws://127.0.0.1:3001"
            cfg.onebot_token = self.var_token.get().strip()
            cfg.onebot_group_ids = sorted(self.selected)
            cfg.bot_qq = self.cfg.bot_qq
            cfg.save(CFG_PATH)
            self.cfg = cfg
        except Exception as e:
            self.log(f"（设置没保存成功：{e}）")

    # -- 开机自启 --
    def _autostart_on(self) -> bool:
        on, _cmd = autostart.query(AUTOSTART_VALUE)
        return on

    def on_toggle_autostart(self) -> None:
        """勾上=开机自动启动盯群链接，并且**自动开始盯群**（带 --auto）。"""
        if self.var_auto.get():
            cmd = autostart.enable(os.path.join(HERE, "qq_watcher.py"),
                                   "--auto", value_name=AUTOSTART_VALUE)
            self.lbl_auto.config(text="已加入开机启动", fg="#27ae60")
            self.log(f"✓ 已设为开机自启：{cmd}")
            self.log("   注意：NapCat 也必须开机起来，否则连不上——"
                     "点右边「NapCat 自启」或运行 setup-autostart.bat")
        else:
            autostart.disable(value_name=AUTOSTART_VALUE)
            self.lbl_auto.config(text="已取消", fg="#8a8f99")
            self.log("已取消开机自启")

    def on_napcat_autostart(self) -> None:
        """NapCat 要注入 DLL，必须管理员，所以转交给 setup-autostart.bat。"""
        bat = os.path.join(HERE, "setup-autostart.bat")
        if not os.path.exists(bat):
            self.log("✗ 找不到 setup-autostart.bat")
            return
        try:
            subprocess.Popen(["cmd", "/c", "start", "", bat], shell=False)
            self.log("已请求管理员权限运行 setup-autostart.bat（会弹 UAC）")
            self.log("   它会给 NapCat 建登录触发的计划任务，不弹 UAC 地自动启动")
        except Exception as e:
            self.log(f"✗ 启动失败：{e}")

    def on_urgent(self) -> None:
        """应急：手上已经有链接，直接填，不用等群里发。"""
        url = self.var_urgent.get().strip()
        if not url.startswith("http"):
            self.log("⚠ 先粘一条 http(s) 链接进去")
            return
        self.log(f"⚡ 应急填表：{url}")
        if self.var_fill.get():
            self.start_fill(url)
        else:
            self.open_doc(url)

    def open_settings(self) -> None:
        """打开抢报助手的「设置」页（打字速度、表头别名、校验开关都在那儿）。

        不在这里重做一套设置界面——两处各改一份，早晚会不一致。
        """
        try:
            subprocess.Popen([sys.executable, os.path.join(HERE, "app.py"),
                              "--tab=settings"], cwd=HERE)
            self.log("已打开「抢报助手 · 设置」页")
            self.log("  改完点「保存配置」；别在那个窗口里点「开始抢报」，"
                     "会和这里抢着填表")
        except Exception as e:
            self.log(f"✗ 打不开设置窗口：{e}")

    def on_switch_qq(self) -> None:
        new = ask_bot_qq(self.cfg.bot_qq)
        if not new or new == self.cfg.bot_qq:
            return
        self.cfg.bot_qq = new
        self.root.title(f"盯群链接 · 机器人 {new}")
        self._save_settings()
        self.log(f"已切换到机器人 {new}（重新开始盯群后生效）")

    def _check_napcat(self) -> None:
        try:
            accs = napcat.known_accounts(self.cfg.napcat_dir)
            port = int(self.var_url.get().rsplit(":", 1)[-1].split("/")[0])
        except Exception:
            return
        if not accs:
            self.log("⚠ NapCat 里还没有账号记录：先用小号登录一次，再点「绑定并写入配置」")
            return
        ready = [a for a in accs if napcat.has_ws(self.cfg.napcat_dir, a, port)]
        self.log(f"NapCat 已知账号 {accs}，其中 {ready or '（无）'} 已配好 {port} 端口")
        if self.cfg.bot_qq and self.cfg.bot_qq not in ready:
            self.log(f"⚠ 机器人 {self.cfg.bot_qq} 还没配好 → 点「绑定并写入配置」再重启 NapCat")

    def on_bind_qq(self) -> None:
        qq = self.cfg.bot_qq
        if not qq:
            self.lbl_bind.config(text="先填 QQ 号", fg="#c0392b")
            return
        port = 3001
        try:
            port = int(self.var_url.get().rsplit(":", 1)[-1].split("/")[0])
        except Exception:
            pass
        # NapCat 只读"当前登录那个号"的配置，所以给所有登录过的号都写一遍
        ok, msg = napcat.ensure_all(qq, self.cfg.napcat_dir, port=port,
                                    token=self.var_token.get().strip())
        self.lbl_bind.config(text="已绑定" if ok else "失败",
                             fg="#27ae60" if ok else "#c0392b")
        self.log(("✓ " if ok else "✗ ") + msg)
        if ok:
            self.log("   重启 NapCat（launch-all.bat）后生效")

    # -- 启动/停止 --
    def on_start(self) -> None:
        if self.thread and self.thread.is_alive():
            self.stop_flag.set()
            self.var_state.set("正在停止…")
            self.btn.config(text="开始盯群")
            return
        self.stop_flag.clear()
        self.btn.config(text="停止")
        self.var_state.set("连接中…")
        self._save_settings()
        self.thread = threading.Thread(target=self.worker, daemon=True)
        self.thread.start()

    def worker(self) -> None:
        url = self.var_url.get().strip() or "ws://127.0.0.1:3001"
        token = self.var_token.get().strip()
        client = onebot.OneBotClient(url, token)
        while not self.stop_flag.is_set():
            try:
                self.log(f"连接 {url} …")
                client.connect()
                break
            except Exception as e:
                self.log(f"✗ 连接失败：{e}")
                # 区分两种完全不同的原因，否则用户只能瞎猜
                if _port_open(6099):
                    self.log("   NapCat 在跑，但没开 3001 → 点「改绑定号」旁边的"
                             "「绑定并写入配置」，然后重启 NapCat")
                else:
                    self.log("   NapCat 没在运行（6099 也不通）→ QQ 不是通过 NapCat 启动的。"
                             "请完全退出 QQ，双击「launch-all.bat」")
                self.log("   5 秒后重试（点「停止」可退出）")
                if self.stop_flag.wait(5):
                    self._reset()
                    return
        else:
            self._reset()
            return

        self._client = client
        self.var_state.set("盯着群里…")
        self.log("✓ 已连上，正在拉取群列表…")

        # 先问清"到底登的是哪个号"——QQ 会快速登录上次的账号，
        # 不一定是你绑的那个。发现不一致就当场说清楚，并自动补配置。
        try:
            info = client.call("get_login_info", timeout=6) or {}
            uid = str(info.get("user_id") or "")
            nick = str(info.get("nickname") or "")
            if uid:
                self.log(f"实际登录：{nick}（{uid}）")
                if self.cfg.bot_qq and uid != self.cfg.bot_qq:
                    self.log(f"⚠ 和你绑的 {self.cfg.bot_qq} 不是同一个号"
                             "（多半是你在 QQ 里换了号）")
                    # 跟着实际登录的号走——用户换号后不该还要手动改绑定
                    self.cfg.bot_qq = uid
                    self._save_settings()
                    self.log(f"  绑定号已自动更新为 {uid}")
                    ok, msg = napcat.ensure_all(
                        uid, self.cfg.napcat_dir,
                        port=int(self.var_url.get().rsplit(":", 1)[-1].split("/")[0])
                        if ":" in self.var_url.get() else 3001,
                        token=self.var_token.get().strip())
                    self.log(("  已为它补好配置：" if ok else "  补配置失败：") + msg)
                self.root.after(0, lambda: self.root.title(
                    f"盯群链接 · 机器人 {uid}（{nick}）"))
        except Exception as e:
            self.log(f"（取登录信息失败：{e}）")

        try:
            groups = client.call("get_group_list", timeout=8) or []
            self.root.after(0, lambda: self._fill_groups(list(groups)))
            self.log(f"取到 {len(groups)} 个群")
        except Exception as e:
            self.log(f"拉群列表失败：{e}（不影响盯群，只是没得勾）")

        self.log("开始盯群（没勾群 = 所有群都收）")
        try:
            while not self.stop_flag.is_set():
                ev = client.recv_event(timeout=1.0)
                if ev is None:
                    if client._closed:
                        self.log("✗ 和 QQ 框架的连接断了（框架退出了？）")
                        break
                    continue
                if ev.get("post_type") != "message" or ev.get("message_type") != "group":
                    continue
                if not onebot.group_ok(ev, sorted(self.selected)):
                    continue
                links = onebot.extract_links(ev)
                if not links:
                    continue
                gid = str(ev.get("group_id"))
                who = (ev.get("sender") or {}).get("card") or \
                      (ev.get("sender") or {}).get("nickname") or "?"
                link = links[0]
                self.log(f"🔔 群 {self.groups.get(gid, gid)} · {who}：{link}")
                last = self.opened.get(link, 0)
                if time.time() - last < 120:
                    self.log("   （同一个链接刚处理过，跳过）")
                    continue
                self.opened[link] = time.time()
                if self.var_fill.get():
                    self.start_fill(link)
                elif self.var_open.get():
                    self.open_doc(link)
        finally:
            client.close()
            self._reset()

    def _reset(self) -> None:
        self.var_state.set("未启动")
        try:
            self.btn.config(text="开始盯群")
        except Exception:
            pass

    # -- 收到链接之后 --
    def start_fill(self, url: str) -> None:
        """直接拿链接去填表，不做任何屏幕识别。"""
        if self.filling:
            self.log("   上一条还在填，这条先跳过")
            return
        self.filling = True

        def work() -> None:
            try:
                from core.engine import Grabber

                cfg = Config.load(CFG_PATH)
                g = Grabber(cfg, log=self._log_from_thread,
                            on_attention=self._attention_from_thread)
                res = g.run(url=url)
                self._log_from_thread(
                    f"   ✓ 填表结束：成功 {res.get('done')}，失败 {res.get('failed')}，"
                    f"校验不符 {res.get('verify_failed')}")
            except Exception as e:
                self._log_from_thread(f"   ✗ 填表出错：{e}")
            finally:
                self.filling = False

        threading.Thread(target=work, daemon=True).start()

    def open_doc(self, url: str) -> None:
        try:
            edge = find_edge(self.cfg)
            subprocess.Popen([edge, f"--app={url}"])
            self.log("   已用浏览器打开")
        except Exception as e:
            self.log(f"   ✗ 打开浏览器失败：{e}")

    def on_close(self) -> None:
        self.stop_flag.set()
        self._save_settings()
        self.root.destroy()


def main() -> int:
    cfg = Config.load(CFG_PATH)
    qq = cfg.bot_qq.strip()
    if not qq:
        qq = ask_bot_qq("")
        if not qq:
            return 0
    root = tk.Tk()
    app = App(root, qq)
    if "--auto" in sys.argv:
        root.after(1200, app.on_start)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
