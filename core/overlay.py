"""抢表时浮在右下角的「别动鼠标」横幅。

原来只写在 app.py 里，导致"盯群链接"直接调用填表模块时没有提示——用户
不知道机器正在动键鼠。放到 core 里，两个入口都能用。

三个关键属性（靠 Win32 扩展样式实现）：
  WS_EX_NOACTIVATE  不抢焦点 —— 否则会把浏览器的焦点抢走，输入就跑了
  WS_EX_TRANSPARENT 鼠标穿透 —— 点它等于点它后面的东西，不会挡住要点的格子
  WS_EX_TOOLWINDOW  不出现在 Alt+Tab 里
"""
from __future__ import annotations

import ctypes
import tkinter as tk
import winsound

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000


class AttentionOverlay:
    """右下角红色横幅：填表期间提醒用户别碰键鼠。"""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.top = tk.Toplevel(root)
        self.top.withdraw()
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        self.top.configure(bg="#c62828")

        tk.Label(self.top, text="🖱  手离开鼠标键盘", bg="#c62828", fg="white",
                 font=("Microsoft YaHei UI", 16, "bold")).pack(pady=(12, 0))
        tk.Label(self.top, text="正在自动填表，动一下就会点歪", bg="#c62828",
                 fg="#ffd9d9", font=("Microsoft YaHei UI", 9)).pack(pady=(2, 12))
        self.top.geometry("430x92")
        self._make_passive()

    def _make_passive(self) -> None:
        try:
            hwnd = ctypes.windll.user32.GetParent(self.top.winfo_id())
            u = ctypes.windll.user32
            style = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
            u.SetWindowLongW(hwnd, GWL_EXSTYLE,
                             style | WS_EX_NOACTIVATE
                             | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW)
        except Exception:
            pass

    def show(self) -> None:
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.top.geometry(f"430x92+{max(0, sw - 450)}+{max(0, sh - 150)}")
        self.top.deiconify()
        self.top.lift()
        self.top.attributes("-topmost", True)
        try:
            winsound.Beep(880, 110)
            winsound.Beep(1180, 130)
        except Exception:
            pass

    def hide(self) -> None:
        try:
            self.top.withdraw()
        except Exception:
            pass
