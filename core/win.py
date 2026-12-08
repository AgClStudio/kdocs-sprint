"""窗口查找 / 激活。全是 ctypes，不需要额外的窗口库。

注意：GetWindowRect 返回的是物理像素还是被缩放过的逻辑像素，取决于进程的
DPI 感知状态。所以这里在 import 时就把 DPI 感知打开，保证和截图坐标一致。
"""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence

from .screen import enable_dpi_awareness

enable_dpi_awareness()

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

SW_RESTORE = 9
SW_MAXIMIZE = 3
SW_SHOW = 5
VK_MENU = 0x12

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]


@dataclass(frozen=True)
class Window:
    hwnd: int
    title: str
    cls: str
    rect: tuple  # (left, top, right, bottom) 物理像素

    @property
    def width(self) -> int:
        return max(0, self.rect[2] - self.rect[0])

    @property
    def height(self) -> int:
        return max(0, self.rect[3] - self.rect[1])

    def __str__(self) -> str:
        return f"{self.title!r} [{self.cls}] {self.rect}"


def _text_of(hwnd, buf_fn, size=512) -> str:
    buf = ctypes.create_unicode_buffer(size)
    buf_fn(hwnd, buf, size)
    return buf.value


def get_title(hwnd: int) -> str:
    return _text_of(hwnd, user32.GetWindowTextW)


def get_class(hwnd: int) -> str:
    return _text_of(hwnd, user32.GetClassNameW, 256)


def get_rect(hwnd: int):
    r = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return (0, 0, 0, 0)
    return (r.left, r.top, r.right, r.bottom)


def list_windows(visible_only: bool = True) -> List[Window]:
    out: List[Window] = []

    def _cb(hwnd, _lparam):
        if visible_only and not user32.IsWindowVisible(hwnd):
            return True
        title = get_title(hwnd)
        if not title.strip():
            return True
        out.append(Window(hwnd, title, get_class(hwnd), get_rect(hwnd)))
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return out


def find_windows(keywords: Sequence[str], class_contains: Optional[str] = None) -> List[Window]:
    """按窗口**标题**找窗口：任意一个关键词命中就算（OR）。

    注意这是"窗口标题"，不是群名。QQ 主窗口的标题一般就是 `QQ`，
    不管你当前打开的是哪个群。
    """
    kws = [k.lower() for k in keywords if k and k.strip()]
    out = []
    for w in list_windows():
        low = w.title.lower()
        if kws and not any(k in low for k in kws):
            continue
        if class_contains and class_contains.lower() not in w.cls.lower():
            continue
        out.append(w)
    return out


def find_window(keywords: Sequence[str], class_contains: Optional[str] = None) -> Optional[Window]:
    """优先返回没有最小化、面积最大的那个。"""
    ws = find_windows(keywords, class_contains)
    if not ws:
        return None

    def score(w: Window):
        minimized = user32.IsIconic(w.hwnd)
        return (0 if minimized else 1, w.width * w.height)

    return max(ws, key=score)


def is_minimized(hwnd: int) -> bool:
    return bool(user32.IsIconic(hwnd))


def is_hidden(w: "Window") -> bool:
    """窗口被缩到托盘/隐藏了。

    Windows 把这类窗口挪到 (-32000, -32000)，IsIconic 有时还报 False，
    光看尺寸会以为没问题——但抓出来的图是空的。
    """
    r = w.rect
    return (r[0] <= -30000 or r[1] <= -30000
            or w.width < 120 or w.height < 120)


def restore(hwnd: int) -> None:
    if is_minimized(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)


def maximize(hwnd: int) -> None:
    restore(hwnd)
    user32.ShowWindow(hwnd, SW_MAXIMIZE)


def activate(hwnd: int) -> bool:
    """把窗口切到前台。

    Windows 有个「不允许后台程序抢焦点」的保护，单纯 SetForegroundWindow 经常
    失败。标准绕法是：模拟按一下 Alt（让系统认为用户在操作），再抢焦点。
    """
    restore(hwnd)
    fg = user32.GetForegroundWindow()
    if fg == hwnd:
        return True

    # 先尝试直接抢
    user32.BringWindowToTop(hwnd)
    if user32.SetForegroundWindow(hwnd):
        return True

    # 备用方案：按一下 Alt 解除限制
    user32.keybd_event(VK_MENU, 0, 0, 0)
    try:
        user32.SetForegroundWindow(hwnd)
    finally:
        user32.keybd_event(VK_MENU, 0, 2, 0)  # KEYEVENTF_KEYUP

    return user32.GetForegroundWindow() == hwnd


def get_foreground() -> Optional[Window]:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    return Window(hwnd, get_title(hwnd), get_class(hwnd), get_rect(hwnd))


def refresh(w: Window) -> Window:
    """窗口被移动/最大化之后，重新读一遍坐标（旧坐标会让截图裁错）。"""
    return Window(w.hwnd, get_title(w.hwnd), w.cls, get_rect(w.hwnd))


def wait_window(keywords: Sequence[str], timeout: float = 8.0,
                class_contains: Optional[str] = None) -> Optional[Window]:
    """等某个窗口出现。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        w = find_window(keywords, class_contains)
        if w is not None:
            return w
        time.sleep(0.2)
    return None


def iter_titles() -> Iterable[str]:
    for w in list_windows():
        yield w.title


# --------------------------------------------------------------------------
# 按进程名找窗口（比标题可靠得多）
# --------------------------------------------------------------------------

def process_name(hwnd: int) -> str:
    """拿到窗口所属的进程名，比如 QQ.exe。拿不到返回空串。"""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(handle)


def find_windows_by_process(names: Sequence[str],
                            visible_only: bool = True) -> List[Window]:
    """按进程名找窗口（忽略大小写，OR 关系）。

    QQ 的窗口标题会变成「某某、某某 等 4 个会话」这种，靠标题找不可靠；
    进程名 QQ.exe 是稳定的。
    """
    wants = {n.lower() for n in names if n}
    if not wants:
        return []
    out: List[Window] = []
    for w in list_windows(visible_only=visible_only):
        if process_name(w.hwnd).lower() in wants:
            out.append(w)
    return out


def refresh(w: Window) -> Window:
    """窗口被移动/最大化之后，重新读一遍坐标（旧坐标会让截图裁错）。"""
    return Window(w.hwnd, get_title(w.hwnd), w.cls, get_rect(w.hwnd))
