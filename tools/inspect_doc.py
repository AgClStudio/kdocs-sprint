"""只读检查：打开一个金山文档链接，截屏 + OCR，把看到的东西倒出来。

绝对不做任何输入操作，只截图和识别，不会修改文档。
用法：python tools/inspect_doc.py <url> [输出前缀]
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import screen, win, ocr              # noqa: E402
from core.config import Config                # noqa: E402
from core.engine import find_edge, detect_layout, LayoutError  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: python tools/inspect_doc.py <url> [tag]")
        return 2
    url = sys.argv[1]
    tag = sys.argv[2] if len(sys.argv) > 2 else "doc"

    out = []

    def log(m):
        print(m, flush=True)
        out.append(str(m))

    before = {w.hwnd for w in win.list_windows()}
    log(f"打开（只读检查）: {url}")
    # --app 会开一个没有标签栏的独立窗口，不会被开成后台标签页
    subprocess.Popen([find_edge(Config()), f"--app={url}"])

    w = None
    deadline = time.time() + 25
    while time.time() < deadline and w is None:
        for x in win.list_windows():
            if x.hwnd not in before and "Chrome_WidgetWin" in x.cls and x.width > 500:
                w = x
                break
        time.sleep(0.4)
    if w is None:
        log("没等到窗口")
        return 1

    win.maximize(w.hwnd)
    win.activate(w.hwnd)
    log("等 8 秒让它把表格渲染出来…")
    time.sleep(8)

    w = win.Window(w.hwnd, win.get_title(w.hwnd), w.cls, win.get_rect(w.hwnd))
    log(f"窗口: {w.title!r}  rect={w.rect}  尺寸={w.width}x{w.height}")

    img = screen.grab(w.rect)
    shot = os.path.join(HERE, f"inspect_{tag}.png")
    img.save(shot)
    log(f"截图: {shot}")

    lines = ocr.engine().recognize(img, scale=2.0)
    log(f"OCR 行数: {len(lines)}")
    log("--- 全部文字 ---")
    for ln in sorted(lines, key=lambda l: (l.cy, l.cx)):
        log(f"  y={ln.cy:5d} x={ln.cx:5d} h={ln.h:3d} | {ln.text}")

    cfg = Config()
    try:
        layout = detect_layout(cfg, w.rect, log=log)
        log("--- 识别结果 ---")
        log(layout.describe())
        for i in sorted(layout.occupied)[:15]:
            log(f"  第{i + 1}行: {layout.occupied[i]}")
    except LayoutError as e:
        log(f"--- 识别失败: {e} ---")

    with open(os.path.join(HERE, f"inspect_{tag}.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
