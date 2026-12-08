"""OneBot v11 客户端：从本地 QQ 框架（NapCat / Lagrange）拿群消息。

为什么不"看屏幕"：
  - QQ 最小化到托盘时截图拿不到画面；
  - 每 0.5 秒截图 + OCR 是真耗电，用户要全屏看 PPT / 视频，扛不住。

为什么不用"账号密码"：
  - 密码要落盘，腾讯还有设备验证/滑块，根本过不去；
  - 本项目要开源，存密码的功能会被骂死。
  所以走扫码登录的本地框架，只连它暴露的 WebSocket，**不接触任何凭证**。

本文件只用标准库：自己实现 RFC6455 的握手和帧解析（客户端→服务器要加掩码，
服务器→客户端不加），这样项目不需要额外依赖。
"""
from __future__ import annotations

import base64
import json
import os
import re
import socket
import struct
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

from . import ocr

# ---------------------------------------------------------------- 帧编解码


def pack_frame(opcode: int, payload: bytes, mask: bool = True) -> bytes:
    """打包一个 WebSocket 帧（客户端发出的必须加掩码）。"""
    head = bytearray()
    head.append(0x80 | opcode)          # FIN + opcode
    n = len(payload)
    mask_bit = 0x80 if mask else 0x00
    if n < 126:
        head.append(mask_bit | n)
    elif n < (1 << 16):
        head.append(mask_bit | 126)
        head += struct.pack("!H", n)
    else:
        head.append(mask_bit | 127)
        head += struct.pack("!Q", n)
    if not mask:
        return bytes(head) + payload
    key = os.urandom(4)
    head += key
    masked = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
    return bytes(head) + masked


def parse_frames(buf: bytes) -> Tuple[List[Tuple[int, bytes]], bytes]:
    """从缓冲区里切出完整的帧，返回 ([(opcode, payload)], 剩余字节)。"""
    out: List[Tuple[int, bytes]] = []
    i = 0
    while True:
        if len(buf) - i < 2:
            break
        b0, b1 = buf[i], buf[i + 1]
        opcode = b0 & 0x0F
        masked = bool(b1 & 0x80)
        n = b1 & 0x7F
        pos = i + 2
        if n == 126:
            if len(buf) - pos < 2:
                break
            n = struct.unpack_from("!H", buf, pos)[0]
            pos += 2
        elif n == 127:
            if len(buf) - pos < 8:
                break
            n = struct.unpack_from("!Q", buf, pos)[0]
            pos += 8
        key = b""
        if masked:
            if len(buf) - pos < 4:
                break
            key = buf[pos:pos + 4]
            pos += 4
        if len(buf) - pos < n:
            break
        payload = buf[pos:pos + n]
        if masked and key:
            payload = bytes(b ^ key[j % 4] for j, b in enumerate(payload))
        out.append((opcode, payload))
        i = pos + n
    return out, buf[i:]


# ---------------------------------------------------------------- 链接提取

KDOcs_RE = re.compile(r"https?://[^\s\"'<>]*(?:kdocs\.cn|wps\.cn)[^\s\"'<>]*", re.I)


def extract_links(event: Dict[str, Any]) -> List[str]:
    """从一条 OneBot 消息里挖出所有金山文档链接。

    分享卡片（"这个文档不错，来看看"）里的链接不在纯文本里，而是藏在
    json/xml 段落的 data 里，所以两处都要扫。
    """
    found: List[str] = []
    texts: List[str] = []

    raw = event.get("raw_message")
    if isinstance(raw, str):
        texts.append(raw)

    msg = event.get("message")
    if isinstance(msg, str):
        texts.append(msg)
    elif isinstance(msg, list):
        for seg in msg:
            if not isinstance(seg, dict):
                continue
            data = seg.get("data") or {}
            # OneBot v11 的 json/xml 卡片，内容在 data 段的 "data" 键里
            for key in ("text", "url", "json", "xml", "content", "title", "data"):
                v = data.get(key)
                if isinstance(v, str):
                    texts.append(v)

    blob = "\n".join(texts)

    for m in KDOcs_RE.finditer(blob):
        url = m.group(0).rstrip("，。、）)】]}>\"'")
        if url not in found:
            found.append(url)
    # 再兜一层：用项目里已有的链接识别（处理 OCR 那种空格分隔的情况）
    for url in ocr.find_links(blob):
        if url not in found:
            found.append(url)
    return found


def group_ok(event: Dict[str, Any], group_ids: Iterable[str]) -> bool:
    ids = [str(g).strip() for g in group_ids if str(g).strip()]
    if not ids:
        return True
    return str(event.get("group_id", "")) in ids


# ---------------------------------------------------------------- 客户端


class OneBotError(RuntimeError):
    pass


class OneBotClient:
    """极简 OneBot v11 正向 WebSocket 客户端（阻塞式，配合线程用）。"""

    def __init__(self, url: str = "ws://127.0.0.1:3001",
                 token: str = "", timeout: float = 10.0) -> None:
        self.url = url
        self.token = token
        self.timeout = timeout
        self._sock: Optional[socket.socket] = None
        self._buf = b""
        self._closed = False

    # -- 连接 --
    def connect(self) -> None:
        u = urlparse(self.url)
        if u.scheme not in ("ws", "http"):
            raise OneBotError(f"只支持 ws:// 地址，收到 {self.url!r}")
        host = u.hostname or "127.0.0.1"
        port = u.port or 3001
        path = u.path or "/"
        if u.query:
            path += "?" + u.query

        sock = socket.create_connection((host, port), timeout=self.timeout)
        sock.settimeout(self.timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        lines = [
            f"GET {path} HTTP/1.1",
            f"Host: {host}:{port}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
        ]
        if self.token:
            lines.append(f"Authorization: Bearer {self.token}")
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())

        # 读完响应头
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = sock.recv(4096)
            if not chunk:
                raise OneBotError("握手失败：连接被关闭（框架没开 WebSocket？）")
            head += chunk
            if len(head) > 65536:
                raise OneBotError("握手响应异常")
        first, _, rest = head.partition(b"\r\n\r\n")
        status = first.split(b"\r\n", 1)[0].decode("latin-1")
        if "101" not in status:
            raise OneBotError(f"握手被拒绝：{status}（token 不对？端口不对？）")
        self._sock = sock
        self._buf = rest
        self._closed = False

    # -- 收 --
    def recv_event(self, timeout: float = 1.0) -> Optional[Dict[str, Any]]:
        """收一条事件；超时返回 None。"""
        if self._sock is None:
            raise OneBotError("还没连接")
        deadline = time.time() + timeout
        while True:
            frames, self._buf = parse_frames(self._buf)
            for opcode, payload in frames:
                if opcode == 0x8:                      # close
                    self._closed = True
                    return None
                if opcode == 0x9:                      # ping -> pong
                    self._send_raw(pack_frame(0xA, payload))
                    continue
                if opcode == 0xA:                      # pong
                    continue
                if opcode in (0x1, 0x2):
                    try:
                        return json.loads(payload.decode("utf-8", "replace"))
                    except Exception:
                        continue
            if time.time() > deadline:
                return None
            self._sock.settimeout(max(0.05, min(0.3, deadline - time.time())))
            try:
                chunk = self._sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                self._closed = True
                return None
            if not chunk:
                self._closed = True
                return None
            self._buf += chunk

    def call(self, action: str, params: Optional[Dict[str, Any]] = None,
             timeout: float = 6.0) -> Any:
        """调 OneBot 接口并等响应（同一根连接上发 action，用 echo 配对）。

        只在"开始盯群之前"用（例如拉群列表）。进入消息循环后别再调，
        否则会把消息事件读走。
        """
        if self._sock is None:
            raise OneBotError("还没连接")
        echo = f"call-{os.urandom(4).hex()}"
        payload = json.dumps({"action": action, "params": params or {},
                              "echo": echo}).encode("utf-8")
        self._send_raw(pack_frame(0x1, payload))
        deadline = time.time() + timeout
        while time.time() < deadline:
            ev = self.recv_event(timeout=max(0.05, min(0.3, deadline - time.time())))
            if ev is None:
                if self._closed:
                    raise OneBotError("连接已断开")
                continue
            if str(ev.get("echo")) == echo:
                if ev.get("status") == "failed":
                    raise OneBotError(
                        f"{action} 失败：{ev.get('message') or ev.get('wording')}")
                return ev.get("data")
        raise OneBotError(f"{action} 超时（框架没回？接口不支持？）")

    def _send_raw(self, data: bytes) -> None:
        if self._sock is None:
            return
        try:
            self._sock.sendall(data)
        except OSError:
            self._closed = True

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.sendall(pack_frame(0x8, b""))
            except OSError:
                pass
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None
        self._closed = True
