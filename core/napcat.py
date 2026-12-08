"""NapCat 配置小工具：把 WebSocket 服务器写进指定 QQ 号的配置文件。

为什么需要它：
    NapCat 的配置是**按 QQ 号分文件**存的（config/onebot11_<QQ号>.json）。
    换一个号登录，就得再配一次；手动去 WebUI 点很容易忘。这里直接写文件，
    用户只需要填自己的机器人 QQ 号。
"""
from __future__ import annotations

import json
import os
import re
from typing import List, Optional, Tuple

DEFAULT_DIRS = [
    r"D:\NapCat",
    r"C:\NapCat",
    r"D:\Program Files\NapCat",
    os.path.expanduser(r"~\NapCat"),
]


def find_dir(hint: str = "") -> Optional[str]:
    """找到 NapCat 所在目录（认 napiloader.dll 或 napcat.bat）。"""
    cands: List[str] = []
    if hint:
        cands.append(hint)
    cands.extend(DEFAULT_DIRS)
    for d in cands:
        if not d or not os.path.isdir(d):
            continue
        if (os.path.exists(os.path.join(d, "napiloader.dll"))
                or os.path.exists(os.path.join(d, "napcat.bat"))):
            return d
    return None


def config_path(napcat_dir: str, qq: str) -> str:
    return os.path.join(napcat_dir, "config", f"onebot11_{qq}.json")


def known_accounts(napcat_dir: str = "") -> List[str]:
    """NapCat 配置目录里已经出现过的账号（登录过就会生成文件）。"""
    d = find_dir(napcat_dir)
    if not d:
        return []
    cfg_dir = os.path.join(d, "config")
    if not os.path.isdir(cfg_dir):
        return []
    out: List[str] = []
    for name in os.listdir(cfg_dir):
        m = re.match(r"^onebot11_(\d{5,})\.json$", name)
        if m and m.group(1) not in out:
            out.append(m.group(1))
    return sorted(out)


def has_ws(napcat_dir: str = "", qq: str = "", port: int = 3001) -> bool:
    """某个账号的配置里有没有我们需要的 WebSocket 服务器。"""
    d = find_dir(napcat_dir)
    if not d or not qq:
        return False
    path = config_path(d, qq)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f) or {}
    except Exception:
        return False
    for s in (data.get("network") or {}).get("websocketServers") or []:
        if isinstance(s, dict) and int(s.get("port", 0) or 0) == int(port) and s.get("enable"):
            return True
    return False


def ensure_all(qq: str = "", napcat_dir: str = "", host: str = "127.0.0.1",
               port: int = 3001, token: str = "") -> Tuple[bool, str]:
    """给「这个号 + 所有登录过的号」都写好 WebSocket 配置。

    为什么要全都写：NapCat 只读当前登录账号的那份配置。用户很容易记错
    /填错绑定的号（实测踩过：绑了 10000001，实际登录 1697802257）。
    全都配一遍，登哪个都能连上，省掉这类排查。
    """
    targets: List[str] = []
    qq = "".join(ch for ch in str(qq) if ch.isdigit())
    if qq:
        targets.append(qq)
    for acc in known_accounts(napcat_dir):
        if acc not in targets:
            targets.append(acc)
    if not targets:
        return False, "还没有任何账号配置：先用小号登录一次 NapCat，再回来绑定"

    done: List[str] = []
    errs: List[str] = []
    for acc in targets:
        ok, msg = ensure_ws(acc, napcat_dir, host=host, port=port, token=token)
        if ok:
            done.append(acc)
        else:
            errs.append(f"{acc}: {msg}")
    if not done:
        return False, "；".join(errs)
    text = f"已为 {len(done)} 个账号写好配置：{', '.join(done)}"
    if errs:
        text += "（失败：" + "；".join(errs) + "）"
    return True, text


def ensure_ws(qq: str, napcat_dir: str = "", host: str = "127.0.0.1",
              port: int = 3001, token: str = "") -> Tuple[bool, str]:
    """确保 onebot11_<qq>.json 里有指向本机的 WebSocket 服务器。

    返回 (成功, 说明)。已有同端口的条目会就地更新，其它配置原样保留。
    """
    qq = "".join(ch for ch in str(qq) if ch.isdigit())
    if len(qq) < 5:
        return False, "QQ 号看起来不对（应该是 5 位以上的数字）"

    d = find_dir(napcat_dir)
    if not d:
        return False, ("找不到 NapCat 目录。请确认已解压，"
                       "或在设置里填它的路径（默认找 D:\\NapCat）")

    path = config_path(d, qq)
    data: dict = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f) or {}
        except Exception:
            data = {}

    net = data.setdefault("network", {})
    for key in ("httpServers", "httpSseServers", "httpClients",
                "websocketServers", "websocketClients", "plugins"):
        net.setdefault(key, [])

    entry = {
        "name": "my-bot",
        "enable": True,
        "host": host,
        "port": int(port),
        "messagePostFormat": "array",
        "reportSelfMessage": False,
        "token": token or "",
        "enableForcePushEvent": True,
        "debug": False,
        "heartInterval": 30000,
    }
    # 同端口的老条目替换掉，避免重复监听同一个端口
    rest = [s for s in net["websocketServers"]
            if not (isinstance(s, dict) and int(s.get("port", 0) or 0) == int(port))]
    net["websocketServers"] = rest + [entry]

    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
    except Exception as e:
        return False, f"写配置文件失败：{e}"

    return True, f"已写入：{path}"
