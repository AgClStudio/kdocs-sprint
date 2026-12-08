"""纯逻辑单元测试，不需要屏幕、不需要网络、不动鼠标键盘。

跑法：python -m unittest discover -s tests -v
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import napcat, ocr, onebot                            # noqa: E402
from core.config import Config, Person                  # noqa: E402
from core.engine import (Cell, Layout, apply_tsv,       # noqa: E402
                         choose_row, match_columns, parse_tsv)


def make_layout(row_count=10) -> Layout:
    return Layout(
        region=(0, 0, 800, 600),
        header_cy=100,
        row_h=30,
        columns=[("姓名", Cell("姓名", 60, 90, 60, 20)),
                 ("学号", Cell("学号", 200, 90, 60, 20)),
                 ("时段", Cell("时段", 400, 90, 60, 20))],
        row_count=row_count,
        anchor_y=115,
    )


class TestLinkParsing(unittest.TestCase):
    def test_plain_link(self):
        text = "今天开始报名 https://www.kdocs.cn/l/cpR7so0SF42R 手慢无"
        self.assertEqual(ocr.find_links(text), ["https://www.kdocs.cn/l/cpR7so0SF42R"])

    def test_ocr_splits_chars(self):
        # Windows OCR 会把中文和链接逐字用空格隔开
        text = "报 名 表 https://www.kdocs.cn/l/abcDEF123 快 点"
        self.assertEqual(ocr.find_links(text), ["https://www.kdocs.cn/l/abcDEF123"])

    def test_ocr_confuses_l_with_I(self):
        text = "https://www.kdocs.cn/I/cpR7so0SF42R"
        self.assertEqual(len(ocr.find_links(text)), 1)

    def test_no_link(self):
        self.assertEqual(ocr.find_links("今天没有报名表，明天再说"), [])

    def test_dedup(self):
        one = "https://www.kdocs.cn/l/cpR7so0SF42R"
        self.assertEqual(ocr.find_links(f"{one} 还有 {one}"), [one])

    def test_fullwidth(self):
        # 全角字符要先转半角
        text = "ｈｔｔｐｓ：／／ｗｗｗ．ｋｄｏｃｓ．ｃｎ／ｌ／ａｂｃ１２３４"
        self.assertEqual(len(ocr.find_links(text)), 1)


class TestTsv(unittest.TestCase):
    def test_basic(self):
        rows = parse_tsv("姓名\t学号\n张三\t2024001\n")
        self.assertEqual(rows, [["姓名", "学号"], ["张三", "2024001"]])

    def test_crlf_and_blank_lines(self):
        rows = parse_tsv("a\tb\r\n\r\nc\td\r\n")
        self.assertEqual(rows, [["a", "b"], ["c", "d"]])

    def test_strips_quotes(self):
        rows = parse_tsv('"张三"\t"学号1"\n')
        self.assertEqual(rows, [["张三", "学号1"]])


class TestColumnMatch(unittest.TestCase):
    def test_match_by_similarity(self):
        lay = make_layout()
        headers = ["序号", "姓名", "学号", "联系方式", "时段", "备注"]
        mapping = match_columns(lay, headers)
        self.assertEqual(mapping["姓名"], 1)
        self.assertEqual(mapping["学号"], 2)
        self.assertEqual(mapping["时段"], 4)

    def test_match_short_header(self):
        # 表头写「联系」而表里是「联系方式」
        lay = make_layout()
        lay.columns = [("联系", Cell("联系", 60, 90, 60, 20))]
        mapping = match_columns(lay, ["姓名", "联系方式"])
        self.assertEqual(mapping["联系"], 1)

    def test_apply_tsv_skips_header(self):
        lay = make_layout()
        mapping = {"姓名": 1, "时段": 3}
        rows = [["序号", "姓名", "学号", "时段"],
                ["1", "李明", "20231101", "12.7 上午"],
                ["2", "", "", ""],
                ["3", "王雨", "20231102", "12.8 下午"]]
        apply_tsv(lay, rows, mapping, "姓名")
        self.assertEqual(lay.source, "clipboard")
        self.assertEqual(lay.text_at(0, "姓名"), "李明")
        self.assertNotIn(1, lay.occupied)      # 空行不算
        self.assertEqual(lay.text_at(2, "姓名"), "王雨")


class TestOneBot(unittest.TestCase):
    """OneBot 客户端里那些纯函数（不需要真的连 QQ）。"""

    def test_extract_from_raw_text(self):
        ev = {"raw_message": "报名表来了 https://www.kdocs.cn/l/chKtseNjKdq3 手慢无"}
        self.assertEqual(onebot.extract_links(ev), ["https://www.kdocs.cn/l/chKtseNjKdq3"])

    def test_extract_from_share_card(self):
        # 分享卡片的链接藏在 json 段里，纯文本没有
        card = json.dumps({"app": "com.tencent.structmsg",
                           "meta": {"news": {"title": "附校报名",
                                             "jumpUrl": "https://www.kdocs.cn/l/abc123"}}})
        ev = {"raw_message": "[分享卡片]", "message": [
            {"type": "json", "data": {"data": card}}]}
        self.assertEqual(onebot.extract_links(ev), ["https://www.kdocs.cn/l/abc123"])

    def test_no_link(self):
        self.assertEqual(onebot.extract_links({"raw_message": "今天不发报名"}), [])

    def test_ignores_other_urls(self):
        ev = {"raw_message": "看这个 https://www.bilibili.com/video/BV1xx"}
        self.assertEqual(onebot.extract_links(ev), [])

    def test_group_filter(self):
        ev = {"group_id": 123456}
        self.assertTrue(onebot.group_ok(ev, []))            # 没设限制=都收
        self.assertTrue(onebot.group_ok(ev, ["123456"]))
        self.assertFalse(onebot.group_ok(ev, ["999999"]))

    def test_frame_roundtrip(self):
        payload = "你好，报名表".encode()
        data = onebot.pack_frame(0x1, payload)
        frames, rest = onebot.parse_frames(data)
        self.assertEqual(frames, [(0x1, payload)])
        self.assertEqual(rest, b"")

    def test_frame_partial_buffer(self):
        # 网络分片：半帧进来时不能当成完整帧
        data = onebot.pack_frame(0x1, b"x" * 300)
        frames, rest = onebot.parse_frames(data[:50])
        self.assertEqual(frames, [])
        self.assertEqual(len(rest), 50)
        frames, rest = onebot.parse_frames(data)
        self.assertEqual(frames, [(0x1, b"x" * 300)])

    def test_unmasked_frame_from_server(self):
        # 服务器发来的帧不带掩码
        data = onebot.pack_frame(0x1, b'{"post_type":"meta_event"}', mask=False)
        frames, _ = onebot.parse_frames(data)
        self.assertEqual(frames, [(0x1, b'{"post_type":"meta_event"}')])


class TestUserAliases(unittest.TestCase):
    """用户自己教的列名（设置页「表头别名」）要能生效。"""

    def test_custom_aliases_map(self):
        lay = make_layout()
        headers = ["序号", "服务岗位", "同学名字", "校园卡号", "移动电话", "企鹅号"]
        aliases = {
            "姓名": ["同学名字"],
            "志愿者编号": ["校园卡号"],
            "联系方式": ["移动电话"],
            "QQ号": ["企鹅号"],
            "岗位": ["服务岗位"],
        }
        m = match_columns(lay, headers,
                          keywords=["姓名", "志愿者编号", "联系方式", "QQ号", "岗位"],
                          aliases=aliases)
        self.assertEqual(m["姓名"], 2)
        self.assertEqual(m["志愿者编号"], 3)
        self.assertEqual(m["联系方式"], 4)
        self.assertEqual(m["QQ号"], 5)
        self.assertEqual(m["岗位"], 1)

    def test_without_alias_cannot_map(self):
        # 反证：不教它，「校园卡号」「企鹅号」这种叫法就认不出来，
        # 说明上面那次匹配确实是靠别名起作用的。
        lay = make_layout()
        headers = ["同学名字", "校园卡号", "移动电话", "企鹅号"]
        m = match_columns(lay, headers, keywords=["姓名", "志愿者编号", "联系方式", "QQ号"])
        self.assertNotIn("志愿者编号", m)
        self.assertNotIn("QQ号", m)


class TestNapCatConfig(unittest.TestCase):
    """「绑定 QQ 号」写配置的逻辑。"""

    def test_writes_and_merges(self):
        with tempfile.TemporaryDirectory() as tmp:
            open(os.path.join(tmp, "napiloader.dll"), "w").close()
            ok, msg = napcat.ensure_ws("10001", napcat_dir=tmp, port=3001, token="abc")
            self.assertTrue(ok, msg)
            path = napcat.config_path(tmp, "10001")
            with open(path, encoding="utf-8") as f:
                ws = json.load(f)["network"]["websocketServers"]
            self.assertEqual(len(ws), 1)
            self.assertEqual(ws[0]["port"], 3001)
            self.assertEqual(ws[0]["token"], "abc")

            # 同端口再写一次：应该替换，而不是变成两条
            napcat.ensure_ws("10001", napcat_dir=tmp, port=3001, token="xyz")
            with open(path, encoding="utf-8") as f:
                ws = json.load(f)["network"]["websocketServers"]
            self.assertEqual(len(ws), 1)
            self.assertEqual(ws[0]["token"], "xyz")

    def test_rejects_bad_qq(self):
        ok, _msg = napcat.ensure_ws("12", napcat_dir="")
        self.assertFalse(ok)


class TestChooseRow(unittest.TestCase):
    def test_prefers_matching_slot(self):
        lay = make_layout()
        lay.occupied = {0: {"姓名": "李明", "时段": "12.7 上午"},
                        2: {"时段": "12.8 下午"}}
        row = choose_row(lay, Person(name="我", slot="12.8 下午"), "时段", strict=True)
        self.assertEqual(row, 2)

    def test_skips_occupied_rows(self):
        lay = make_layout()
        lay.occupied = {0: {"姓名": "李明"}}
        row = choose_row(lay, Person(name="我", slot=""), "时段", strict=False)
        self.assertEqual(row, 1)

    def test_different_dimension_falls_back_for_every_person(self):
        # 表按「岗位」分组，人却按日期报名 —— 三个人都应该按空行报上，
        # 不能因为"表里没有12月16日"就判成"这个时段抢完了"。
        # （真实踩过：第一个人靠兜底报上了，后两个又被判抢完。）
        lay = make_layout(row_count=6)
        lay.occupied = {i: {"岗位": ("主讲志愿者" if i < 3 else "助教志愿者")}
                        for i in range(6)}
        for slot in ("12月15日", "12月16日", "12月17日"):
            row = choose_row(lay, Person(name="我", slot=slot), "岗位", strict=True)
            self.assertIsNotNone(row, f"{slot} 应该能报上")
            lay.occupied[row]["姓名"] = "我"      # 占掉这一行，模拟真实填写

    def test_same_dimension_still_gives_up(self):
        # 同一维度（都是"上午"）时，"这个时段没了"仍然要放弃
        lay = make_layout(row_count=3)
        lay.occupied = {i: {"时段": "12.7 上午", "姓名": "别人"} for i in range(3)}
        row = choose_row(lay, Person(name="我", slot="12.9 上午"), "时段", strict=True)
        self.assertIsNone(row)

    def test_strict_gives_up_when_slot_gone(self):
        lay = make_layout(row_count=3)
        lay.occupied = {i: {"时段": "12.7 上午"} for i in range(3)}
        row = choose_row(lay, Person(name="我", slot="12.9 上午"), "时段", strict=True)
        self.assertIsNone(row)

    def test_lenient_fallback(self):
        lay = make_layout(row_count=3)
        lay.occupied = {i: {"时段": "12.7 上午"} for i in range(3)}
        row = choose_row(lay, Person(name="我", slot="12.9 上午"), "时段", strict=False)
        self.assertEqual(row, 0)

    def test_no_empty_rows(self):
        lay = make_layout(row_count=2)
        lay.occupied = {0: {"姓名": "甲"}, 1: {"姓名": "乙"}}
        self.assertIsNone(choose_row(lay, Person(name="我"), "时段"))

    def test_row_y(self):
        lay = make_layout()
        lay.anchor_y = 115
        self.assertEqual(lay.row_y(0), 115)
        self.assertEqual(lay.row_y(2), 175)

    def test_row_y_without_anchor(self):
        lay = make_layout()
        lay.anchor_y = None
        self.assertEqual(lay.row_y(0), 130)   # header_cy + row_h


class TestConfigRoundtrip(unittest.TestCase):
    def test_save_and_load(self):
        cfg = Config()
        cfg.header_anchor = "姓名"
        cfg.people = [Person(name="张三", sid="1", slot="12.7 上午"),
                      Person(name="李四", phone="138")]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            cfg.save(path)
            back = Config.load(path)
        self.assertEqual(len(back.people), 2)
        self.assertEqual(back.people[0].name, "张三")
        self.assertEqual(back.people[1].phone, "138")
        self.assertEqual(back.header_anchor, "姓名")

    def test_unknown_keys_ignored(self):
        cfg = Config.from_dict({"people": [{"name": "x", "出来": 1}], "未知键": 2})
        self.assertEqual(cfg.people[0].name, "x")

    def test_active_people(self):
        cfg = Config()
        cfg.people = [Person(name="a"), Person(name=""), Person(name="c", enabled=False)]
        self.assertEqual([p.name for p in cfg.active_people()], ["a"])


class TestSendInputStruct(unittest.TestCase):
    def test_struct_size(self):
        from core import keys

        self.assertEqual(ctypes.sizeof(keys.INPUT), 40)


class TestMergedLabel(unittest.TestCase):
    """纵向合并的「活动时间 / 岗位」列：只有第一行有值，其余要向下继承。"""

    def _layout(self):
        lay = make_layout()
        lay.columns = [("活动时间", Cell("活动时间", 10, 90, 80, 20)),
                       ("姓名", Cell("姓名", 140, 90, 60, 20))]
        lay.occupied = {}
        return lay

    def _rows(self):
        """真实表的样子：一个标签跨 8 行，只有第一行有标签，中间有空行。"""
        rows = [["活动时间", "序号", "姓名"],
                ["12月7日", "1", "甲"]]
        rows += [["", str(i), ""] for i in range(2, 5)]        # 12月7日 的剩余空行
        rows += [["12月8日", "1", "乙"]]
        rows += [["", str(i), ""] for i in range(2, 9)]        # 12月8日 的剩余空行
        return rows

    def test_inherit_forward(self):
        lay = self._layout()
        apply_tsv(lay, self._rows(), {"活动时间": 0, "姓名": 2}, "姓名",
                  slot_kw="活动时间", inherit=True)
        self.assertEqual(lay.text_at(0, "活动时间"), "12月7日")
        self.assertEqual(lay.text_at(1, "活动时间"), "12月7日")   # 继承
        self.assertEqual(lay.text_at(3, "活动时间"), "12月7日")   # 继承
        self.assertEqual(lay.text_at(4, "活动时间"), "12月8日")
        self.assertEqual(lay.text_at(11, "活动时间"), "12月8日")  # 最后一行也继承

    def test_no_inherit(self):
        lay = self._layout()
        apply_tsv(lay, self._rows(), {"活动时间": 0, "姓名": 2}, "姓名",
                  slot_kw="活动时间", inherit=False)
        self.assertEqual(lay.text_at(0, "活动时间"), "12月7日")
        self.assertEqual(lay.text_at(1, "活动时间"), "")

    def test_choose_row_with_inherited_label(self):
        lay = self._layout()
        apply_tsv(lay, self._rows(), {"活动时间": 0, "姓名": 2}, "姓名",
                  slot_kw="活动时间", inherit=True)
        row = choose_row(lay, Person(name="我", slot="12月8日"), "活动时间", strict=True)
        self.assertEqual(row, 5)   # 12月8日 第二行（第一行被"乙"占了）

    def test_resolve_slot_column_day(self):
        from core.engine import resolve_slot_column

        self.assertEqual(resolve_slot_column(self._layout(), Config()), "活动时间")

    def test_resolve_slot_column_role(self):
        from core.engine import resolve_slot_column

        lay = make_layout()
        lay.columns = [("岗位", Cell("岗位", 10, 90, 60, 20)),
                       ("姓名", Cell("姓名", 140, 90, 60, 20))]
        self.assertEqual(resolve_slot_column(lay, Config()), "岗位")


class TestLeaderRows(unittest.TestCase):
    """每段第 1 行是标黄的负责人（序号=1），默认不抢。"""

    def test_skip_leader(self):
        lay = make_layout(row_count=4)
        lay.serials = {0: "1", 1: "2", 2: "3", 3: "4"}
        row = choose_row(lay, Person(name="我"), None, strict=False, skip_leader=True)
        self.assertEqual(row, 1)

    def test_keep_leader_when_disabled(self):
        lay = make_layout(row_count=4)
        lay.serials = {0: "1", 1: "2", 2: "3", 3: "4"}
        row = choose_row(lay, Person(name="我"), None, strict=False, skip_leader=False)
        self.assertEqual(row, 0)

    def test_all_leader_gives_up(self):
        lay = make_layout(row_count=2)
        lay.serials = {0: "1", 1: "1"}
        row = choose_row(lay, Person(name="我"), None, strict=False, skip_leader=True)
        self.assertIsNone(row)

    def test_leader_in_matching_slot_block(self):
        lay = make_layout(row_count=3)
        lay.serials = {0: "1", 1: "2", 2: "3"}
        lay.columns = [("活动时间", Cell("活动时间", 10, 90, 80, 20)),
                       ("姓名", Cell("姓名", 140, 90, 60, 20))]
        lay.occupied = {0: {"活动时间": "12月9日"}, 1: {"活动时间": "12月9日"},
                        2: {"活动时间": "12月9日"}}
        row = choose_row(lay, Person(name="我", slot="12月9日"), "活动时间",
                         strict=True, skip_leader=True)
        self.assertEqual(row, 1)


class TestRowHeight(unittest.TestCase):
    def test_normal(self):
        from core.engine import _estimate_row_h

        # 行高 32、字高 10 —— 3.2 倍，属于正常，不能折半
        self.assertEqual(_estimate_row_h([32, 32, 64], 10), 32)

    def test_double_spacing(self):
        from core.engine import _estimate_row_h

        # 只看到隔行的内容（gap 都是 64），应折半成 32
        self.assertEqual(_estimate_row_h([64, 64, 128], 10), 32)

    def test_no_gaps(self):
        from core.engine import _estimate_row_h

        self.assertEqual(_estimate_row_h([], 14), 27)

    def test_override(self):
        from core.engine import _estimate_row_h

        self.assertEqual(_estimate_row_h([32], 10, 26), 26)


class TestTsvBlankRows(unittest.TestCase):
    def test_keep_all_empty_row(self):
        # 整行都是空的（只有制表符）不能丢，否则行号会错位
        rows = parse_tsv("a\tb\n\t\nc\td\n")
        self.assertEqual(rows, [["a", "b"], ["", ""], ["c", "d"]])

    def test_drop_truly_blank_line(self):
        rows = parse_tsv("a\tb\n\nc\td")
        self.assertEqual(rows, [["a", "b"], ["c", "d"]])


class TestFrameDiff(unittest.TestCase):
    """"画面变没变"的快速判断——盯守时靠它跳过绝大多数 OCR。"""

    def test_identical(self):
        from PIL import Image

        from core.engine import _diff_ratio, _fingerprint

        img = Image.new("RGB", (200, 120), "white")
        self.assertEqual(_diff_ratio(_fingerprint(img), _fingerprint(img)), 0.0)

    def test_obvious_change(self):
        from PIL import Image, ImageDraw

        from core.engine import _diff_ratio, _fingerprint

        a = Image.new("RGB", (200, 120), "white")
        b = Image.new("RGB", (200, 120), "white")
        ImageDraw.Draw(b).rectangle([0, 0, 199, 60], fill="black")
        self.assertGreater(_diff_ratio(_fingerprint(a), _fingerprint(b)), 0.2)

    def test_tiny_change_is_ignored(self):
        from PIL import Image, ImageDraw

        from core.engine import _diff_ratio, _fingerprint

        a = Image.new("RGB", (200, 120), "white")
        b = Image.new("RGB", (200, 120), "white")
        ImageDraw.Draw(b).point((10, 10), fill="black")
        self.assertLess(_diff_ratio(_fingerprint(a), _fingerprint(b)), 0.004)

    def test_length_mismatch(self):
        from core.engine import _diff_ratio

        self.assertEqual(_diff_ratio(b"\x00" * 10, b"\x00" * 20), 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
