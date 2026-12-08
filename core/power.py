"""盯守期间阻止系统自动睡眠。

不处理这个问题的话，电脑挂 15 分钟就睡了，之后 QQ 收不到消息、
链接也不会被看到——"不限时间等"就成了空话。

注意 SetThreadExecutionState 是**按线程**生效的，所以必须在盯守那个
工作线程里调用（engine.wait_for_link 就是在那儿调的）。
"""

from __future__ import annotations

import ctypes

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

_active = False


def keep_awake() -> bool:
    """阻止系统空闲休眠。屏幕仍然可以自动熄灭（不刺眼、省电）。"""
    global _active
    try:
        ok = ctypes.windll.kernel32.SetThreadExecutionState(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        _active = bool(ok)
        return _active
    except Exception:
        return False


def release() -> None:
    """恢复系统的正常休眠行为。"""
    global _active
    if not _active:
        return
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
    except Exception:
        pass
    _active = False
