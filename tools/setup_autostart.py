"""一键设置开机自启：NapCat（管理员）+ 盯群链接（普通）。

为什么要分开：
  NapCat 要往 QQ 里注入 DLL，必须管理员权限。放注册表 Run 里每次开机会弹
  UAC，很烦；所以用「任务计划程序」创建 /RL HIGHEST 的登录触发任务，
  开机登录后静默以管理员身份启动，不弹 UAC。
  盯群链接不需要管理员，放注册表 HKCU\\...\\Run 就行。

用法（需要管理员）：
    python tools\\setup_autostart.py          # 安装
    python tools\\setup_autostart.py --remove  # 卸载
"""
from __future__ import annotations

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from core import autostart                       # noqa: E402

TASK_NAME = "NapCatBot"
NAPCAT_BAT = r"D:\NapCat\napiLoader.bat"
WATCHER = os.path.join(ROOT, "qq_watcher.py")
RUN_VALUE = "DingQunLianJie"


def is_admin() -> bool:
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def run(cmd: list[str]) -> tuple[int, str]:
    p = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="gbk", errors="replace")
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def install() -> int:
    if not is_admin():
        print("✗ 需要管理员权限。请右键「setup-autostart.bat」→ 以管理员身份运行。")
        return 1

    # 1) NapCat：登录时以最高权限静默启动
    if os.path.exists(NAPCAT_BAT):
        code, out = run(["schtasks", "/create", "/f", "/tn", TASK_NAME,
                         "/tr", f'"{NAPCAT_BAT}"',
                         "/sc", "onlogon", "/rl", "highest"])
        print(("✓ 已创建计划任务 " + TASK_NAME) if code == 0 else
              ("✗ 创建计划任务失败：\n" + out))
    else:
        print(f"! 没找到 {NAPCAT_BAT}，跳过 NapCat 自启")

    # 2) 盯群链接：注册表 Run（启动后会自动重试连 NapCat）
    winreg = autostart._reg()
    cmd = autostart.build_command(WATCHER, "--auto")   # 开机后自动开始盯群
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, autostart.RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, cmd)
    print(f"✓ 已设置开机自启（盯群链接）\n   {cmd}")
    print("\n下次开机：NapCat 静默启动 → 盯群链接 自动连上 → 群里发链接就动手。")
    print("注意：QQ 里那个小号要设成「自动登录」，否则开机还得手动点一下。")
    return 0


def remove() -> int:
    if is_admin():
        code, _out = run(["schtasks", "/delete", "/f", "/tn", TASK_NAME])
        print("✓ 已删除计划任务" if code == 0 else "! 计划任务不存在或删除失败")
    winreg = autostart._reg()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, autostart.RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, RUN_VALUE)
        print("✓ 已取消盯群链接的自启")
    except FileNotFoundError:
        print("! 注册表里没有这一项")
    return 0


if __name__ == "__main__":
    raise SystemExit(remove() if "--remove" in sys.argv else install())
