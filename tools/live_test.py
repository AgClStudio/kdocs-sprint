"""在真实金山文档上跑一次完整流程（会真的写入）。

用法：python tools/live_test.py <url>
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import screen, win                     # noqa: E402
from core.config import Config, Person          # noqa: E402
from core.engine import Grabber                 # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else ""
    if not url:
        print("用法: python tools/live_test.py <url>")
        return 2

    out = []

    def log(m):
        print(m, flush=True)
        out.append(str(m))

    cfg = Config()
    cfg.doc_url = url
    cfg.typing_cps = 7.0
    cfg.strict_slot = True
    cfg.skip_leader_rows = True
    cfg.people = [
        Person(name="王小明", sid="350121001199000001", phone="13800000001",
               qq="10000001", slot="12月9日"),
        Person(name="李小红", sid="350121001199000002", phone="13800000002",
               qq="10000002", slot="12月9日"),
    ]

    t0 = time.time()
    g = Grabber(cfg, log=log, on_state=lambda s: log(f"[状态] {s}"))
    res = g.run(url=url)
    log(f"[耗时] {time.time() - t0:.1f}s")
    log(f"[结果] done={res.get('done')} failed={res.get('failed')}")

    w = win.find_window(["kdocs"])
    if w is not None:
        win.activate(w.hwnd)
        time.sleep(0.8)
        shot = os.path.join(HERE, "live_after.png")
        screen.grab(w.rect).save(shot)
        log(f"[截图] {shot}")

    with open(os.path.join(HERE, "live_test.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    return 0 if res.get("done") else 1


if __name__ == "__main__":
    raise SystemExit(main())
