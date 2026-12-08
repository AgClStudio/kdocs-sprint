"""窗口截图：即使窗口被别的窗口挡住，也能抓到它自己画的画面。

原理是 Windows 的 PrintWindow + PW_RENDERFULLCONTENT：它让目标窗口把内容
渲染到我们给的内存 DC 里，不依赖屏幕上的可见性。对 Chromium / Electron
类窗口（Edge、QQ NT）有效——实测被微信完全盖住时抓到的画面依然完整。

注意：
  * 窗口**最小化**时抓不到（系统不渲染），会退回到屏幕截图。
  * flag=0 的旧式 PrintWindow 对 Chromium 抓到全黑，必须用 FULLCONTENT。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Optional, Tuple

from PIL import Image

from . import screen, win

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

PW_RENDERFULLCONTENT = 0x00000002
DIB_RGB_COLORS = 0


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def capture_window(hwnd: int) -> Optional[Image.Image]:
    """抓一个窗口的画面，窗口被遮住也有效。失败返回 None。"""
    if not hwnd or not user32.IsWindow(hwnd):
        return None
    rect = win.get_rect(hwnd)
    w, h = rect[2] - rect[0], rect[3] - rect[1]
    if w <= 8 or h <= 8:
        return None

    hdc_win = user32.GetWindowDC(hwnd)
    if not hdc_win:
        return None
    hdc_mem = gdi32.CreateCompatibleDC(hdc_win)
    hbmp = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
    old = gdi32.SelectObject(hdc_mem, hbmp)
    try:
        ok = user32.PrintWindow(hwnd, hdc_mem, PW_RENDERFULLCONTENT)
        if not ok:
            return None
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h          # 负数 = 从上往下
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0

        buf = ctypes.create_string_buffer(w * h * 4)
        got = gdi32.GetDIBits(hdc_mem, hbmp, 0, h, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
        if not got:
            return None
        return Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
    finally:
        gdi32.SelectObject(hdc_mem, old)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(hwnd, hdc_win)


def is_blank(img: Optional[Image.Image]) -> bool:
    """全黑 / 全白 / 纯色 —— 说明没抓到内容（窗口最小化、或用了旧式 flag）。"""
    if img is None:
        return True
    small = img.resize((32, 32)).convert("RGB")
    colors = set(small.getdata())
    if len(colors) <= 2:
        return True
    px = list(colors)[0]
    if px == (0, 0, 0):
        return True
    return False


def grab(region: Tuple[int, int, int, int],
         hwnd: Optional[int] = None) -> Tuple[Image.Image, int, int]:
    """抓一块区域，返回 (图, 左上角屏幕X, 左上角屏幕Y)。

    给了 hwnd 就优先"后台抓窗口"（被遮挡也行），失败再退回屏幕截图。
    """
    if hwnd:
        full = capture_window(hwnd)
        if not is_blank(full):
            wr = win.get_rect(hwnd)
            if region is None or (region[0], region[1], region[2], region[3]) == wr:
                return full, wr[0], wr[1]
            box = (max(0, region[0] - wr[0]), max(0, region[1] - wr[1]),
                   min(full.width, region[2] - wr[0]), min(full.height, region[3] - wr[1]))
            if box[2] - box[0] > 8 and box[3] - box[1] > 8:
                return full.crop(box), wr[0] + box[0], wr[1] + box[1]
            return full, wr[0], wr[1]

    img = screen.grab(region)
    return img, region[0], region[1]
