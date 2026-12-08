"""开机自启动。

用注册表 HKCU\\...\\Run 实现（不需要管理员权限，也容易取消）。
写进去的是 `pythonw.exe "app.py"`，所以开机时不弹黑框。
"""

from __future__ import annotations

import os
import sys
from typing import Tuple

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "QiangBaoZhuShou"


def _reg():
    import winreg

    return winreg


def _pythonw() -> str:
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        cand = exe[:-len("python.exe")] + "pythonw.exe"
        if os.path.exists(cand):
            return cand
    return exe


def build_command(app_py: str, extra: str = "") -> str:
    cmd = f'"{_pythonw()}" "{os.path.abspath(app_py)}"'
    if extra:
        cmd += " " + extra
    return cmd


def enable(app_py: str, extra: str = "", value_name: str = VALUE_NAME) -> str:
    winreg = _reg()
    cmd = build_command(app_py, extra)
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, cmd)
    return cmd


def disable(value_name: str = VALUE_NAME) -> None:
    winreg = _reg()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, value_name)
    except FileNotFoundError:
        pass


def query(value_name: str = VALUE_NAME) -> Tuple[bool, str]:
    """返回 (是否已设置, 命令行)。"""
    winreg = _reg()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_QUERY_VALUE) as key:
            value, _ = winreg.QueryValueEx(key, value_name)
            return True, str(value)
    except FileNotFoundError:
        return False, ""
    except OSError:
        return False, ""
