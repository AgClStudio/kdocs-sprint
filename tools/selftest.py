"""端到端自测：用本地模拟表格验证「打开 → 识别 → 填写 → 校验」全流程。

用法：
    python tools/selftest.py                  # 活动时间表（12月7日...）
    python tools/selftest.py --schema=role    # 岗位表（主讲/助教）
    python tools/selftest.py --dry            # 只识别不操作

注意：会真的打开 Edge、真的动鼠标键盘，大约 30-60 秒，跑的时候别碰电脑。
结果同时打印并写进 tools/selftest.log（UTF-8）。
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import win                      # noqa: E402
from core.config import Config, Person    # noqa: E402
from core.engine import Grabber           # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(HERE, "selftest.log")


def parse_args():
    dry = "--dry" in sys.argv
    schema = "day"
    for a in sys.argv[1:]:
        if a.startswith("--schema="):
            schema = a.split("=", 1)[1]
    return dry, schema


def main() -> int:
    dry, schema = parse_args()
    table_mode = "--table" in sys.argv
    mock = os.path.join(HERE, "mock_table.html")
    url = "file:///" + mock.replace("\\", "/") + f"?schema={schema}"

    if schema == "role":
        people = [
            Person(name="王小明", sid="130121001121643318", phone="13800000001", qq="3136772204",
                   slot="助教志愿者"),
            Person(name="李小红", sid="130121001121643319", phone="13800000002", qq="3136772205",
                   slot="助教志愿者"),
            Person(name="张小刚", sid="130121001121643320", phone="13800000003", qq="3136772206",
                   slot="助教志愿者"),
        ]
        expect_done, expect_failed = 3, 0
    else:
        people = [
            Person(name="王小明", sid="130121001121643318", phone="13800000001", qq="3136772204",
                   slot="12月7日"),
            Person(name="李小红", sid="130121001121643319", phone="13800000002", qq="3136772205",
                   slot="12月9日"),
            # 12月11日整天 8 行都是满的，strict_slot 打开时应该主动放弃
            Person(name="张小刚", sid="130121001121643320", phone="13800000003", qq="3136772206",
                   slot="12月11日"),
        ]
        expect_done, expect_failed = 2, 1

    lines = []

    def log(msg: str) -> None:
        print(msg, flush=True)
        lines.append(str(msg))

    cfg = Config()
    cfg.doc_url = url
    cfg.header_anchor = "姓名"
    cfg.typing_cps = 16.0
    cfg.dry_run = dry
    cfg.strict_slot = True
    cfg.people = people

    t0 = time.time()
    g = Grabber(cfg, log=log, on_state=lambda s: log(f"[状态] {s}"))

    if table_mode:
        # 半自动：先"手动"把文档打开（模拟你点开链接），再让它自己发现表格
        import subprocess

        from core.engine import find_edge

        log("[模拟] 手动打开文档…")
        subprocess.Popen([find_edge(cfg), f"--app={url}"])
        time.sleep(4.0)
        cfg.watch_mode = "table"
        cfg.doc_url = ""
        result = g.run()
    else:
        result = g.run(url=url)
    log(f"[耗时] {time.time() - t0:.1f}s")
    log(f"[结果] {result}")

    w = win.find_window(["伴学志愿者报名表"])
    if w is not None:
        # 留一张"填完之后"的截图，方便肉眼确认有没有写错位置
        try:
            from core import screen

            win.activate(w.hwnd)
            time.sleep(0.6)
            shot = os.path.join(HERE, f"after_fill_{schema}.png")
            screen.grab(w.rect).save(shot)
            log(f"[截图] {shot}")
        except Exception as e:
            log(f"[截图失败] {e}")
        log(f"[收尾] 关闭窗口")
        win.user32.PostMessageW(w.hwnd, 0x0010, 0, 0)  # WM_CLOSE

    done = result.get("done") or []
    failed = result.get("failed") or []
    # 光看 done/failed 不够——它只是"流程走完了"，还要看校验有没有真的写对
    verr = result.get("verify_failed") or []
    ok = (len(done) == expect_done and len(failed) == expect_failed and not verr)
    log(f"[判定] {'PASS' if ok else 'FAIL'}  "
        f"期望 成功{expect_done}/失败{expect_failed}，实际 成功{len(done)}/失败{len(failed)}"
        + (f"，校验不符 {verr}" if verr else ""))
    with open(LOG_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
