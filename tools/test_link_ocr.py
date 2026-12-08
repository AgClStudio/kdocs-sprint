"""验证「盯群」这条链路：把一句假群消息画成图片 → OCR → 抓出链接。

这样不用真开 QQ 也能确认 OCR + 正则这一段是通的。
跑法：python tools/test_link_ocr.py
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from core import ocr                        # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FONT_PATH = r"C:\Windows\Fonts\msyh.ttc"

MESSAGES = [
    ("【通知】附校12.7—12.11伴学志愿者报名开始，手慢无！", False),
    ("报名表：https://www.kdocs.cn/l/cpR7so0SF42R 大家自己填", True),
    ("链接 https://www.kdocs.cn/l/cpR7so0SF42R 复制到浏览器打开", True),
    ("今天的报名表 www.kdocs.cn/l/cpR7so0SF42R", True),
]


def render(lines: list[str], width=900, line_h=34, size=16) -> Image.Image:
    font = ImageFont.truetype(FONT_PATH, size)
    img = Image.new("RGB", (width, line_h * len(lines) + 20), "white")
    d = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        d.text((12, 10 + i * line_h), line, fill="#1f2328", font=font)
    return img


def main() -> int:
    ok = 0
    exact = 0
    fails = []
    real = "cpR7so0SF42R"
    for msg, should in MESSAGES:
        img = render(["张三 12:01", msg])
        t = time.time()
        lines = ocr.engine().recognize(img, scale=1.5)
        ms = int((time.time() - t) * 1000)
        text = "\n".join(ln.text for ln in lines)
        links = ocr.find_links(text)
        hit = bool(links) == should
        ok += hit
        exact += any(real in u for u in links)
        print(f"[{'OK ' if hit else 'FAIL'}] {ms:4d}ms  期望{'有' if should else '无'}链接  原文: {msg}")
        print(f"          OCR: {text!r}")
        print(f"          认出: {links}")
        if not hit:
            fails.append(msg)

    print(f"\n发现链接：{ok}/{len(MESSAGES)}")
    print(f"其中地址逐字正确：{exact}/{len(MESSAGES)}  "
          f"← 这就是为什么不拿 OCR 出的地址去开文档，而是去点原链接")
    if fails:
        print("失败样例：")
        for f in fails:
            print("  -", f)
    return 0 if ok == len(MESSAGES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
