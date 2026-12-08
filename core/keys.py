"""拟人化键鼠输入。

为什么不用 pyautogui.write()：它只能打 ASCII，中文姓名打不进去。
这里用 SendInput 的 KEYEVENTF_UNICODE 模式，直接把 Unicode 字符送进焦点窗口，
中文、生僻字、符号都能打，而且可以逐字控制速度，看起来像人在敲。

鼠标仍然用 pyautogui（它的移动曲线和 DPI 处理已经够用）。
"""

from __future__ import annotations

import ctypes
import random
import time
from ctypes import wintypes
from typing import Callable, Optional, Sequence

user32 = ctypes.WinDLL("user32", use_last_error=True)

# --- SendInput 结构体（x64 下 INPUT 必须是 40 字节，别改） -------------------
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_EXTENDEDKEY = 0x0001

ULONG_PTR = ctypes.POINTER(ctypes.c_ulong)


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT

assert ctypes.sizeof(INPUT) == 40, "INPUT 结构体大小异常，请检查是否符合 x64 布局"

# --- 常用虚拟键码 -----------------------------------------------------------
VK = {
    "enter": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "ctrl": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "a": 0x41,
    "c": 0x43,
    "f": 0x46,
    "g": 0x47,
    "v": 0x56,
    "x": 0x58,
    "z": 0x5A,
}


def _key_event(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ki = KEYBDINPUT(vk, scan, flags, 0, None)
    return inp


def send_input(*inputs: INPUT) -> None:
    arr = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        raise OSError(f"SendInput 失败，错误码 {ctypes.get_last_error()}")


def tap_once(vk: int, scan: int = 0, flags: int = 0) -> None:
    send_input(_key_event(vk, scan, flags), _key_event(vk, scan, flags | KEYEVENTF_KEYUP))


def press(key: str, times: int = 1, hold: float = 0.02) -> None:
    """敲一个功能键，比如 press('tab', 2)。"""
    vk = VK[key.lower()] if isinstance(key, str) else int(key)
    for _ in range(times):
        send_input(_key_event(vk), _key_event(vk, 0, KEYEVENTF_KEYUP))
        time.sleep(hold)


def hotkey(*keys: str, hold: float = 0.03) -> None:
    """组合键，比如 hotkey('ctrl', 'a')。"""
    vks = [VK[k.lower()] if isinstance(k, str) else int(k) for k in keys]
    for vk in vks:
        send_input(_key_event(vk))
        time.sleep(hold)
    for vk in reversed(vks):
        send_input(_key_event(vk, 0, KEYEVENTF_KEYUP))
        time.sleep(hold)


class Typist:
    """按「人类速度」往焦点窗口里打字。

    速度用 cps（每秒字符数）描述，实际每个字符的间隔在 ±40% 之间随机波动，
    偶尔还会停一下——纯粹为了不像脚本，同时也别把人家服务器打爆。
    """

    def __init__(self, cps: float = 5.0, jitter: float = 0.4,
                 long_pause_chance: float = 0.05):
        self.cps = max(0.5, cps)
        self.jitter = jitter
        self.long_pause_chance = long_pause_chance

    # 单字符 -------------------------------------------------------------
    def _char(self, ch: str) -> None:
        if ch == "\n":
            press("enter")
            return
        if ch == "\t":
            press("tab")
            return
        code = ord(ch)
        if code > 0xFFFF:  # 表情等代理对，跳过
            return
        send_input(
            _key_event(scan=code, flags=KEYEVENTF_UNICODE),
            _key_event(scan=code, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP),
        )

    def type_text(self, text: str, stop_check: Optional[Callable[[], bool]] = None) -> None:
        base = 1.0 / self.cps
        for ch in text:
            if stop_check and stop_check():
                return
            self._char(ch)
            delay = base * random.uniform(1 - self.jitter, 1 + self.jitter)
            if random.random() < self.long_pause_chance:
                delay += random.uniform(0.08, 0.25)
            time.sleep(delay)

    # 整格 ---------------------------------------------------------------
    def fill_cell(self, text: str, stop_check: Optional[Callable[[], bool]] = None) -> None:
        """先全选再打字，防止格子里原本有内容时被追加成一串。"""
        hotkey("ctrl", "a")
        time.sleep(random.uniform(0.03, 0.07))
        self.type_text(text, stop_check=stop_check)


def paste(text: str, restore: bool = True) -> None:
    """剪贴板粘贴（备用路径：有些网页控件只认 paste 事件）。

    restore=False 时不保存/恢复原剪贴板内容——刚复制完表格时，剪贴板还被
    浏览器占着，读一次旧内容要多花 0.5 秒，而且那点内容是自己的表格副本，
    不值得为它付这个代价（连续填很多格时非常明显）。
    """
    import pyperclip

    old = None
    if restore:
        try:
            old = pyperclip.paste()
        except Exception:
            pass
    pyperclip.copy(text)
    time.sleep(0.02)
    hotkey("ctrl", "v", hold=0.02)
    time.sleep(0.03)
    if restore and old is not None:
        try:
            pyperclip.copy(old)
        except Exception:
            pass


# --- 鼠标 -------------------------------------------------------------------
def _pg():
    import pyautogui

    pyautogui.FAILSAFE = False
    return pyautogui


def move_to(x: int, y: int, duration: Optional[float] = None) -> None:
    pg = _pg()
    if duration is None:
        duration = random.uniform(0.08, 0.20)   # 抢的时候没空看鼠标画曲线
    pg.moveTo(int(x), int(y), duration=duration, tween=pg.easeInOutQuad)


def click(x: int, y: int, settle: float = 0.06, jitter_px: int = 2) -> None:
    """移动到 (x, y) 附近再点一下，落点会有 ±2px 的随机偏移。"""
    pg = _pg()
    jx = x + random.randint(-jitter_px, jitter_px)
    jy = y + random.randint(-jitter_px, jitter_px)
    move_to(jx, jy)
    time.sleep(random.uniform(0.02, 0.05))
    pg.mouseDown()
    time.sleep(random.uniform(0.02, 0.04))
    pg.mouseUp()
    time.sleep(settle)


def click_fast(x: int, y: int, settle: float = 0.05) -> None:
    """瞬间点一下（不画鼠标轨迹）。

    只用于"点一下表格取键盘焦点"这种场合——pyautogui 的平滑移动一次要
    0.4~0.9 秒，而这里根本没人看鼠标怎么飞过去，纯属白白拖慢。
    """
    u = ctypes.windll.user32
    u.SetCursorPos(int(x), int(y))
    time.sleep(0.01)
    u.mouse_event(0x0002, 0, 0, 0, 0)      # LEFTDOWN
    time.sleep(0.02)
    u.mouse_event(0x0004, 0, 0, 0, 0)      # LEFTUP
    time.sleep(settle)


def double_click(x: int, y: int) -> None:
    pg = _pg()
    move_to(x, y)
    time.sleep(random.uniform(0.04, 0.09))
    pg.doubleClick()
    time.sleep(0.12)
