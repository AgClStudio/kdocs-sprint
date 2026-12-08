"""一键启动：挂起带 NapCat 的 QQ，然后自动开始盯群。

为什么用 Python 而不是 bat：
    bat 里的 `start` 会莫名报 "Not enough memory resources"（这台机器上
    复现了，但内存明明还剩 6G，是 cmd 自己的毛病）。Python 的
    subprocess 直接走 CreateProcess，没有这些幺蛾子，还能写日志。

用法：
    python tools/launch_all.py            # 正常启动
    python tools/launch_all.py --dry-run  # 只打印要做什么，不动任何进程
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
NAPCAT = r"D:\NapCat"
LOG = os.path.join(ROOT, "debug", "launcher.log")

DETACHED = 0x00000008 | 0x00000200      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def qq_exe() -> str:
    """从注册表读 QQ 安装路径，读不到再用常见位置兜底。"""
    import winreg

    for hive, key in ((winreg.HKEY_LOCAL_MACHINE,
                       r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\QQ"),
                      (winreg.HKEY_CURRENT_USER,
                       r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\QQ")):
        try:
            with winreg.OpenKey(hive, key) as k:
                val, _ = winreg.QueryValueEx(k, "UninstallString")
            folder = os.path.dirname(str(val).strip().strip('"'))
            cand = os.path.join(folder, "QQ.exe")
            if os.path.exists(cand):
                return cand
        except OSError:
            continue
    for cand in (r"D:\Program Files\Tencent\QQNT\QQ.exe",
                 r"C:\Program Files\Tencent\QQNT\QQ.exe",
                 os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tencent\QQNT\QQ.exe")):
        if os.path.exists(cand):
            return cand
    return ""


def pythonw() -> str:
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        cand = exe[:-len("python.exe")] + "pythonw.exe"
        if os.path.exists(cand):
            return cand
    return exe


def qq_running() -> bool:
    out = subprocess.run(["tasklist", "/fi", "imagename eq QQ.exe"],
                         capture_output=True, text=True, errors="replace")
    return "QQ.exe" in (out.stdout or "")


def ws_ready(host: str = "127.0.0.1", port: int = 3001) -> bool:
    """NapCat 的 WebSocket 起来了吗（登录成功后才会起来）。"""
    import socket as s

    try:
        with s.create_connection((host, port), timeout=0.4):
            return True
    except OSError:
        return False


def wait_for_login(timeout: float = 180.0) -> bool:
    """等你自己在 QQ 里点登录——登上了 NapCat 才会开 3001 端口。

    这里只观察端口，不碰你的键盘和鼠标。
    """
    log("等你在 QQ 里完成登录（我不会替你点，登完自动继续）…")
    t0 = time.time()
    last_note = 0.0
    while time.time() - t0 < timeout:
        if ws_ready():
            log(f"✓ NapCat 已就绪（用了 {time.time() - t0:.0f} 秒）")
            return True
        if time.time() - last_note > 15:
            last_note = time.time()
            log(f"  还没登录…已等 {time.time() - t0:.0f} 秒"
                "（要在弹出的 QQ 里点「登录」）")
        time.sleep(1.0)
    log("⚠ 等了 3 分钟还没检测到登录，先把监听开起来，等你登上了它会自动连")
    return False


def start_watcher(dry: bool) -> None:
    watcher = os.path.join(ROOT, "qq_watcher.py")
    log(f"启动盯群链接: {watcher}")
    if dry:
        log(f"  [dry-run] {pythonw()} {watcher} --auto")
    else:
        subprocess.Popen([pythonw(), watcher, "--auto"],
                         cwd=ROOT, creationflags=DETACHED, close_fds=True)


def find_launcher() -> tuple[str, list[str], dict[str, str]]:
    """找出 NapCat 的启动方式，返回 (说明, 命令, 环境变量)。

    两种官方包布局不一样，必须都认：
      Framework 版： napimain.exe + napiloader.dll + nativeLoader.cjs
      Node 版：     napcat\\NapCatWinBootMain.exe + NapCatWinBootHook.dll
                    （它原来靠 launcher-user.bat 设环境变量，这里照抄一份，
                      避免跑 bat 时那个 pause 一直挂着窗口）
    """
    fw_launcher = os.path.join(NAPCAT, "napimain.exe")
    if os.path.exists(fw_launcher):
        return ("Framework 版",
                [fw_launcher],
                {})

    node_dir = os.path.join(NAPCAT, "napcat")
    node_launcher = os.path.join(node_dir, "NapCatWinBootMain.exe")
    if os.path.exists(node_launcher):
        env = {
            "NAPCAT_PATCH_PACKAGE": os.path.join(node_dir, "qqnt.json"),
            "NAPCAT_LOAD_PATH": os.path.join(node_dir, "loadNapCat.js"),
            "NAPCAT_INJECT_PATH": os.path.join(node_dir, "NapCatWinBootHook.dll"),
            "NAPCAT_LAUNCHER_PATH": node_launcher,
            "NAPCAT_MAIN_PATH": os.path.join(node_dir, "napcat.mjs"),
        }
        return ("Node 版", [node_launcher], env)

    return ("", [], {})


def main() -> int:
    dry = "--dry-run" in sys.argv
    log("=== 一键启动 ===")

    kind, launcher, extra_env = find_launcher()
    if not launcher:
        log(f"✗ 在 {NAPCAT} 里找不到 NapCat 启动器")
        log("  需要的文件之一：")
        log(r"    Framework 版：napimain.exe")
        log(r"    Node 版：    napcat\NapCatWinBootMain.exe")
        log("  如果你装在别处，改本文件顶部的 NAPCAT 常量")
        return 1
    log(f"NapCat: {kind}")

    exe = qq_exe()
    if not exe:
        log("✗ 找不到 QQ.exe，先装 QQ")
        return 1
    log(f"QQ: {exe}")

    # 如果 NapCat 已经在跑（QQ 已登录），就不要再关它重开——
    # 反复杀 QQ 会触发"快速登录上次账号"，反而更难自己选号。
    if not dry and ws_ready():
        log("✓ NapCat 已经在运行（3001 已就绪），不重启 QQ，直接开监听")
        start_watcher(dry)
        log("完成：只开了盯群链接，QQ 保持你现在的状态")
        return 0

    # 1) NapCat 必须自己启动 QQ，先关掉在跑的
    if qq_running():
        log("QQ 正在运行 → 关闭它（NapCat 要自己拉起 QQ）")
        if not dry:
            subprocess.run(["taskkill", "/f", "/im", "QQ.exe"],
                           capture_output=True)
            time.sleep(2.0)
    else:
        log("QQ 没在运行，正好")

    # 2) 挂起带 NapCat 的 QQ
    if kind == "Framework 版":
        cmd = launcher + [exe,
                          os.path.join(NAPCAT, "napiloader.dll"),
                          os.path.join(NAPCAT, "nativeLoader.cjs").replace("\\", "/")]
    else:
        cmd = launcher + [exe, extra_env["NAPCAT_INJECT_PATH"]]
    log("启动 NapCat（QQ 会弹出来，用小号登录）")
    if dry:
        log("  [dry-run] " + " ".join(f'"{c}"' for c in cmd))
    else:
        env = dict(os.environ)
        env.update(extra_env)
        subprocess.Popen(cmd, cwd=NAPCAT, creationflags=DETACHED,
                         close_fds=True, env=env)
        time.sleep(3.0)
        wait_for_login()

    # 3) 起盯群链接（会自动重试连 NapCat，所以早一点起也没关系）
    start_watcher(dry)

    log("完成：① QQ 登录界面用小号登录 ② 盯群链接会自动开始")
    log("提示：QQ 会「快速登录」上次用过的账号（硬结束进程不清登录态）。")
    log("      要换号：在 QQ 里点「退出登录」再登录一次，别只关窗口。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
