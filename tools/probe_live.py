"""只读探测：在真实金山文档上验证「识别表格 + Ctrl+A/C 读剪贴板」这条链路。

不会输入任何东西，不会修改文档。
用法：python tools/probe_live.py <url>
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import win                                  # noqa: E402
from core.config import Config                        # noqa: E402
from core.engine import Grabber, detect_layout        # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else ""
    if not url:
        print("用法: python tools/probe_live.py <url>")
        return 2

    out = []

    def log(m):
        print(m, flush=True)
        out.append(str(m))

    cfg = Config()
    cfg.doc_url = url
    cfg.ocr_scale = 2.0
    g = Grabber(cfg, log=log, on_state=lambda s: log(f"[状态] {s}"))

    doc = g.open_document(url)
    win.activate(doc.hwnd)
    win.maximize(doc.hwnd)
    time.sleep(1.0)

    region = g.table_region(doc)
    try:
        g.wait_doc_ready(region)
    except Exception as e:
        log(f"等表头失败: {e}")
        return 1

    layout = detect_layout(cfg, region, log=log)
    log(f"行高={layout.row_h} 表头y={layout.header_cy} anchor_y={layout.anchor_y}")

    ok = g.read_via_clipboard(layout)
    log(f"剪贴板读取: {'成功' if ok else '失败'}  source={layout.source}")
    if ok:
        log(f"列映射: {layout.tsv_mapping}")
        log(f"serials 前 10: {dict(list(layout.serials.items())[:10])}")
        log(f"表格行数: {layout.row_count}")
        log("--- 前 12 行内容 ---")
        for i in range(min(12, layout.row_count)):
            log(f"  第{i + 1}行: {layout.occupied.get(i, {})}")

    # 收尾：关掉这个 app 窗口（不保存任何东西）
    w = win.find_window(["kdocs"])
    if w is not None:
        win.user32.PostMessageW(w.hwnd, 0x0010, 0, 0)

    with open(os.path.join(HERE, "probe_live.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
