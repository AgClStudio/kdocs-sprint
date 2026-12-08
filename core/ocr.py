"""Windows 自带 OCR（Windows.Media.Ocr）的封装。

为什么用它：Windows 10/11 内置，不用联网、不用下模型、不用装 paddleocr 那套
几百兆的东西。实测 1600x1000 的区域约 0.5 秒，够用。

坐标说明：返回的坐标是相对于「传进来的这张图」的，调用方自己加偏移量。
"""

from __future__ import annotations

import asyncio
import io
import re
import threading
from dataclasses import dataclass, field
from typing import List, Optional

from PIL import Image

# 常见 OCR 误读修正：只做「几乎不可能是别的字符」的那几个
_OCR_FIX = str.maketrans({
    "|": "/",
    "｜": "/",
    "。": ".",
    "，": ",",
    "：": ":",
})


@dataclass
class Word:
    """OCR 识别出的一个词（空格分隔的一段），带像素框。"""

    text: str
    x: int
    y: int
    w: int
    h: int

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2

    def offset(self, dx: int, dy: int) -> "Word":
        return Word(self.text, self.x + dx, self.y + dy, self.w, self.h)


@dataclass
class Line:
    """一行识别结果。x/y/w/h 均为物理像素。"""

    text: str
    x: int
    y: int
    w: int
    h: int
    words: List["Word"] = field(default_factory=list)

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2

    def offset(self, dx: int, dy: int) -> "Line":
        return Line(self.text, self.x + dx, self.y + dy, self.w, self.h,
                    [w.offset(dx, dy) for w in self.words])


def squeeze(text: str) -> str:
    """去掉所有空白并把全角字符转半角，方便做正则匹配。

    Windows OCR 会把中文逐字用空格隔开，链接也会被拆开，所以必须压缩。
    """
    if not text:
        return ""
    out = []
    for ch in text:
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:  # 全角 ASCII
            out.append(chr(code - 0xFEE0))
        elif code == 0x3000:  # 全角空格
            out.append(" ")
        else:
            out.append(ch)
    s = "".join(out)
    s = re.sub(r"\s+", "", s)
    return s.translate(_OCR_FIX)


class OcrEngine:
    """线程安全的 OCR 引擎（每个线程各自持有一个 WinRT 引擎实例）。

    WinRT 对象跟线程绑定，所以用 threading.local 而不是全局单例。
    """

    def __init__(self, language: str = "zh-Hans-CN"):
        self.language = language
        self._tls = threading.local()

    # -- 内部 -------------------------------------------------------------

    def _ctx(self):
        ctx = getattr(self._tls, "ctx", None)
        if ctx is None:
            loop = asyncio.new_event_loop()
            engine = self._make_engine()
            ctx = (loop, engine)
            self._tls.ctx = ctx
        return ctx

    def _make_engine(self):
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine as _Engine

        engine = None
        try:
            engine = _Engine.try_create_from_language(Language(self.language))
        except Exception:
            engine = None
        if engine is None:
            engine = _Engine.try_create_from_user_profile_languages()
        if engine is None:
            raise RuntimeError(
                "系统没有可用的 OCR 语言包。请在「设置 → 时间和语言 → 语言」里"
                "给中文添加「光学字符识别」可选功能。"
            )
        return engine

    async def _recognize(self, engine, png: bytes) -> List[Line]:
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream.get_output_stream_at(0))
        writer.write_bytes(png)
        await writer.store_async()
        await writer.flush_async()
        stream.seek(0)

        decoder = await BitmapDecoder.create_async(stream)
        bitmap = await decoder.get_software_bitmap_async()
        result = await engine.recognize_async(bitmap)

        lines: List[Line] = []
        for line in result.lines:
            words = list(line.words)
            if not words:
                continue
            rects = [w.bounding_rect for w in words]
            x0 = int(min(r.x for r in rects))
            y0 = int(min(r.y for r in rects))
            x1 = int(max(r.x + r.width for r in rects))
            y1 = int(max(r.y + r.height for r in rects))
            ws = [Word(w.text, int(w.bounding_rect.x), int(w.bounding_rect.y),
                       int(w.bounding_rect.width), int(w.bounding_rect.height))
                  for w in words]
            lines.append(Line(line.text, x0, y0, x1 - x0, y1 - y0, ws))
        return lines

    # -- 对外 -------------------------------------------------------------

    def recognize(self, img: Image.Image, scale: float = 1.0) -> List[Line]:
        """同步接口：给一张 PIL 图，返回识别到的行。

        scale > 1 时先把图放大再识别，坐标会自动换算回原图尺寸。
        实测小字号（14px 左右）1x 识别中文会大量漏字，2x 有明显改善。
        """
        if img.width < 8 or img.height < 8:
            return []
        if img.mode != "RGB":
            img = img.convert("RGB")
        if scale != 1.0:
            img = img.resize((max(8, int(img.width * scale)),
                              max(8, int(img.height * scale))), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        loop, engine = self._ctx()
        lines = loop.run_until_complete(self._recognize(engine, buf.getvalue()))
        if scale != 1.0:
            lines = [Line(ln.text, int(ln.x / scale), int(ln.y / scale),
                          int(ln.w / scale), int(ln.h / scale)) for ln in lines]
        return lines

    def recognize_region(self, region, scale: float = 1.0, hwnd: int | None = None) -> List[Line]:
        """抓屏 + 识别，返回绝对屏幕坐标。

        给了 hwnd 就优先"后台抓窗口"（窗口被挡住也能抓），失败再退回屏幕截图。
        """
        from . import capture

        img, ox, oy = capture.grab(region, hwnd)
        return [ln.offset(ox, oy) for ln in self.recognize(img, scale=scale)]

    def text(self, img_or_region) -> str:
        """只要一行大字符串（已压缩空白）。"""
        if isinstance(img_or_region, Image.Image):
            lines = self.recognize(img_or_region)
        else:
            lines = self.recognize_region(img_or_region)
        return "\n".join(ln.text for ln in lines)


# 全局共享实例（内部按线程隔离）
_engine: Optional[OcrEngine] = None
_lock = threading.Lock()


def engine() -> OcrEngine:
    global _engine
    if _engine is None:
        with _lock:
            if _engine is None:
                _engine = OcrEngine()
    return _engine


# --------------------------------------------------------------------------
# 链接识别
# --------------------------------------------------------------------------

# 默认只认金山文档。想放宽就把这个正则换掉。
# OCR 容易把路径里的 l 认成 I/1/i，所以这里放宽。squeeze() 已经去掉了空格。
DEFAULT_LINK_RE = re.compile(
    r"(?:https?://)?(?:www\.)?kdocs\.cn/(?:l|I|1|i|office|share|doc|s)/[A-Za-z0-9_\-]{4,}",
    re.IGNORECASE,
)


def find_links(text: str, pattern: Optional[re.Pattern] = None) -> List[str]:
    """从（可能是 OCR 出来的）一段文字里把所有链接抠出来，去重后返回。"""
    pat = pattern or DEFAULT_LINK_RE
    flat = squeeze(text)
    found: List[str] = []
    for m in pat.finditer(flat):
        url = m.group(0)
        if not url.lower().startswith("http"):
            url = "https://" + url
        if url not in found:
            found.append(url)
    return found
