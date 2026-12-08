"""屏幕截图 + DPI 处理。

所有坐标统一使用「物理像素」，坐标系原点为主显示器左上角。
程序启动时必须先调用 enable_dpi_awareness()，否则在 125%/150% 缩放的屏幕上
截图坐标和鼠标坐标会差一个缩放系数，点格子会点偏。
"""

from __future__ import annotations

import ctypes
from typing import Optional, Tuple

from PIL import Image, ImageGrab

Rect = Tuple[int, int, int, int]  # (left, top, right, bottom)

_dpi_done = False


def enable_dpi_awareness() -> None:
    """让当前进程按物理像素工作。重复调用无副作用。"""
    global _dpi_done
    if _dpi_done:
        return
    try:
        # 2 = PROCESS_PER_MONITOR_DPI_AWARE
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    _dpi_done = True


def screen_size() -> Tuple[int, int]:
    enable_dpi_awareness()
    u = ctypes.windll.user32
    return u.GetSystemMetrics(0), u.GetSystemMetrics(1)


def grab(region: Optional[Rect] = None) -> Image.Image:
    """抓屏。region 为物理像素矩形，None 表示整块虚拟桌面。"""
    enable_dpi_awareness()
    return ImageGrab.grab(bbox=region, all_screens=True)


def save_debug(img: Image.Image, path: str) -> None:
    """调试用：把截图存下来，方便确认标定区域对不对。"""
    img.save(path)
