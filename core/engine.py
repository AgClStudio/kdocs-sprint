"""主流程：盯群 → 抓链接 → 开文档 → 读表 → 填人。

三个关键设计（也是踩过坑之后才定下来的）：

1. 【链接不靠 OCR 认字】
   OCR 会把 kdocs 的随机 ID 认错（0→O、l→I、rn→m），照着 OCR 出来的地址
   打开会打开一个不存在的文档。所以这里只让 OCR 负责"发现群里出现了一条
   带 kdocs 链接的消息"，然后直接点那条消息里的链接——地址由 QQ 自己交给
   浏览器，绝对准确。OCR 出的地址只在点击失败时当兜底。

2. 【表格内容不靠 OCR 猜】
   用表格自己的「Ctrl+A 全选 + Ctrl+C 复制」，把整张表以 TSV 文本读到剪贴板。
   内容 100% 准确，不会出现"漏看一个名字就把别人的行覆盖掉"。

3. 【OCR 只负责算坐标】
   表头在哪、行高多少、第一行 y 值——这些差几个像素无所谓，写之前会再校验。
"""

from __future__ import annotations

import difflib
import os
import random
import re
import subprocess
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image

from . import capture, ocr, power, screen, win
from .config import Config, Person
from .keys import Typist, hotkey, paste, press
from .keys import click as mouse_click
from .keys import click_fast

Log = Callable[[str], None]

Rect = Tuple[int, int, int, int]

# 消息里出现这个就认为"可能是报名链接"


def _header_keywords(cfg: Config) -> List[str]:
    return [c.get("header", "") for c in cfg.columns if c.get("header")]


def _score_header_text(text: str, keywords: Sequence[str]) -> int:
    """这行文字里出现了几个列名。

    用"个数"而不是"有没有"来认表头——因为表格上方常有说明行，
    比如「备注：姓名 编号 联系方式请如实填写」，它也含"姓名"，
    但它只含一两个列名，真表头六列全齐。
    """
    t = ocr.squeeze(text)
    if not t:
        return 0
    return sum(1 for k in keywords if ocr.squeeze(k) and ocr.squeeze(k) in t)


def _pick_header_index(texts: Sequence[str], keywords: Sequence[str],
                       anchor: str = "") -> Tuple[int, int]:
    """在一堆候选行里挑最像表头的那一行，返回 (下标, 得分)。

    打分 = 这行出现了几个列名。打平时**取靠下的那一行**——真表头一定紧挨着
    数据区，而「备注：姓名…」这种说明行在它上面。
    （实测两份表格上方都有这种说明行，它也含"姓名"，很容易认错。）
    """
    best_i, best_score = -1, 0
    for i, text in enumerate(texts):
        score = _score_header_text(text, keywords)
        # >= 让同分时后面的行覆盖前面的行，也就是取靠下的
        if score >= best_score and score > 0:
            best_i, best_score = i, score
    return best_i, best_score


def _col_letter(idx: int) -> str:
    """0 -> A, 2 -> C, 26 -> AA"""
    n = idx + 1
    s = ""
    while n > 0:
        n, m = divmod(n - 1, 26)
        s = chr(65 + m) + s
    return s


def _layout_plausible(layout: Optional[Layout]) -> bool:
    """识别结果像不像一张正常的表。

    实测踩过：文档还在渲染时就去识别，OCR 会抓到半张表——表头认错、
    行高算成 11（真实 27），于是"第 0 行"的坐标全错、点下去根本不在表格里。
    宁可多等一秒，也不要在烂布局上动手。
    """
    if layout is None:
        return False
    if len(layout.columns) < 2:
        return False          # 连两列都没认出来，肯定不对
    if not (14 <= layout.row_h <= 70):
        return False          # 行高不合理
    if layout.header_cy <= 0:
        return False
    return True


def _fingerprint(img: Image.Image, size: int = 56) -> bytes:
    """把画面缩成 56x56 灰度当"指纹"，用来飞快判断画面变没变。"""
    return img.convert("L").resize((size, size)).tobytes()


def _diff_ratio(a: bytes, b: bytes, thresh: int = 26) -> float:
    """两张指纹差多少（0~1）。"""
    if not a or not b or len(a) != len(b):
        return 1.0
    diff = sum(1 for x, y in zip(a, b) if abs(x - y) > thresh)
    return diff / len(a)


# --------------------------------------------------------------------------
# 表格布局
# --------------------------------------------------------------------------

@dataclass
class Cell:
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


@dataclass
class Layout:
    """识别出来的表格结构 + 表格内容。"""

    region: Rect
    header_cy: int
    row_h: int
    columns: List[Tuple[str, Cell]] = field(default_factory=list)
    label_columns: List[Tuple[str, Cell]] = field(default_factory=list)  # 活动时间/岗位这类块标签列
    row_count: int = 0
    anchor_y: Optional[int] = None
    occupied: Dict[int, Dict[str, str]] = field(default_factory=dict)
    serials: Dict[int, str] = field(default_factory=dict)      # 行号 -> 序号列的值
    highlights: Dict[int, bool] = field(default_factory=dict)  # 行号 -> 是不是标黄（负责人）
    header_row: int = 0          # 表头在"复制出来的内容"里是第几行（0 基）
    source: str = "ocr"          # ocr / clipboard
    tsv_mapping: Dict[str, int] = field(default_factory=dict)  # 表头关键词 -> TSV 列号

    def col(self, keyword: str) -> Optional[Cell]:
        for kw, cell in self.columns:
            if kw == keyword:
                return cell
        return None

    def all_columns(self) -> List[Tuple[str, Cell]]:
        return list(self.columns) + list(self.label_columns)

    def row_y(self, index: int) -> int:
        base = self.anchor_y if self.anchor_y is not None else self.header_cy + self.row_h
        return base + self.row_h * index

    def text_at(self, index: int, keyword: str) -> str:
        return (self.occupied.get(index) or {}).get(keyword, "")

    def is_empty(self, index: int, keyword: str) -> bool:
        return not self.text_at(index, keyword).strip()

    def describe(self) -> str:
        cols = " | ".join(f"{kw}@{c.cx}" for kw, c in self.columns)
        labels = " | ".join(kw for kw, _c in self.label_columns)
        filled = sorted(k for k, v in self.occupied.items() if any(v.values()))
        return (f"表头 y={self.header_cy}, 行高={self.row_h}, 列: {cols}, "
                f"块标签列: {labels or '无'}, "
                f"已填行={filled}, 内容来源={self.source}")


def _cluster(lines: Sequence[ocr.Line], tol: int) -> List[List[ocr.Line]]:
    ordered = sorted(lines, key=lambda ln: ln.cy)
    groups: List[List[ocr.Line]] = []
    for ln in ordered:
        if groups and abs(ln.cy - groups[-1][-1].cy) <= tol:
            groups[-1].append(ln)
        else:
            groups.append([ln])
    return groups


def _median(nums: Sequence[float]) -> float:
    if not nums:
        return 0.0
    s = sorted(nums)
    n = len(s)
    return float(s[n // 2]) if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


class LayoutError(RuntimeError):
    pass


def _estimate_row_h(gaps: Sequence[float], header_h: int,
                    override: Optional[int] = None) -> int:
    """估算行高。

    不能直接取"最小间距"——纵向合并的标签列（活动时间/岗位）文字是垂直居中的，
    会落在两行中间，制造出一个半行的假间距。所以这里只用锚列（姓名）那些
    单行单元格的间距，再用表头字高校准一次。
    """
    if override:
        return max(8, int(override))
    header_h = max(6, header_h)
    h: Optional[float] = None
    if gaps:
        base = min(gaps)
        near = [g for g in gaps if g <= base * 1.6]
        h = _median(near)
    if not h:
        h = header_h * 1.95
    # 行高通常是字高的 1.3~3.4 倍（紧凑表格 ~2 倍，宽松表格能到 3 倍多）。
    # 超过 3.6 倍才认为"只看到了隔行的内容"，折半再试——阈值太小会把
    # 正常行高（比如 32px 行配 10px 字）误判成两行。
    for _ in range(4):
        if h > header_h * 3.6 and h / 2 >= header_h * 1.5:
            h /= 2
        else:
            break
    return max(8, int(round(h)))


def detect_layout(cfg: Config, region: Rect, log: Log = lambda m: None,
                  hwnd: Optional[int] = None) -> Layout:
    """OCR 一遍，算出表头位置、列坐标、行高。"""
    lines = ocr.engine().recognize_region(region, scale=cfg.ocr_scale, hwnd=hwnd)
    if not lines:
        raise LayoutError("这块区域里没识别到任何文字")

    heights = [ln.h for ln in lines if ln.h > 0]
    tol = max(5, int(_median(heights) * 0.6))
    clusters = _cluster(lines, tol)
    if not clusters:
        raise LayoutError("聚类后没有行")

    anchor_kw = cfg.header_anchor
    keywords = _header_keywords(cfg)
    texts = ["".join(ln.text for ln in grp) for grp in clusters]
    header_idx, header_score = _pick_header_index(texts, keywords, anchor_kw)
    if header_idx < 0 or header_score < 1:
        heads = [ocr.squeeze(g[0].text)[:12] for g in clusters[:6]]
        raise LayoutError(
            f"没找到表头（关键词「{anchor_kw}」和外加列名都没出现）。"
            f"识别到的前几行是 {heads}，检查标定区域或改一下 header_anchor"
        )
    log(f"  表头候选打分最高的是第 {header_idx + 1} 个文字行（命中 {header_score} 个列名）")

    header_grp = clusters[header_idx]
    header_cy = int(_median([ln.cy for ln in header_grp]))

    columns: List[Tuple[str, Cell]] = []
    for spec in cfg.columns:
        kw = spec.get("header", "").strip()
        if not kw:
            continue
        match = None
        for ln in header_grp:
            if kw in ocr.squeeze(ln.text):
                match = ln
                break
        if match is None:
            for ln in header_grp:
                if any(ch in ocr.squeeze(ln.text) for ch in kw):
                    match = ln
                    break
        if match is None:
            log(f"⚠ 表头里没找到列「{kw}」，这一列跳过（内容仍会从剪贴板读到）")
            continue
        columns.append((kw, Cell(match.text, match.x, match.y, match.w, match.h)))

    columns.sort(key=lambda kv: kv[1].cx)
    if not columns:
        raise LayoutError("一列都没定位到")

    col_widths = [abs(b[1].cx - a[1].cx) for a, b in zip(columns, columns[1:])]
    half_w = (_median(col_widths) / 2.0) if col_widths else 60.0

    # 「活动时间 / 岗位」这类纵向合并的块标签列通常不在 columns 里，单独记下来。
    # 注意：OCR 可能把「活动时间」和「序号」连成一行文字，所以只认第一个命中的候选，
    # 否则「活动时间」和「时间」会双双命中同一行，记成两列。
    label_columns: List[Tuple[str, Cell]] = []
    for cand in cfg.slot_column_candidates:
        if any(kw == cand for kw, _ in columns):
            continue
        hit = None
        for ln in header_grp:
            if cand in ocr.squeeze(ln.text):
                hit = ln
                break
        if hit is not None:
            label_columns.append((cand, Cell(hit.text, hit.x, hit.y, hit.w, hit.h)))
            break

    data_groups = clusters[header_idx + 1:]

    # 行高只按锚列（默认姓名）的量：那是单行单元格，不受合并居中影响
    anchor_cell = None
    for kw, cell in columns:
        if kw == cfg.header_anchor:
            anchor_cell = cell
            break
    if anchor_cell is None:
        anchor_cell = columns[0][1]

    anchor_ys: List[int] = []
    for grp in data_groups:
        if any(abs(ln.cx - anchor_cell.cx) <= max(half_w, 40) for ln in grp):
            anchor_ys.append(int(_median([ln.cy for ln in grp])))
    anchor_gaps = [b - a for a, b in zip(anchor_ys, anchor_ys[1:]) if b > a]

    # 「序号」列可以当行高标尺（每行一个数字），但只有表里真的填了名字时
    # 才有把握；而且 OCR 常把「活动时间」和「序号」两个表头连成一行，
    # 导致取到的 x 落在两列中间，所以这里只认"纯数字"的行。
    serial_gaps: List[int] = []
    serial_cell = None
    for ln in header_grp:
        if "序号" in ocr.squeeze(ln.text):
            serial_cell = ln
            break
    if serial_cell is not None:
        serial_ys = []
        for grp in data_groups:
            near = [l for l in grp
                    if abs(l.cx - serial_cell.cx) <= max(half_w, 40)
                    and ocr.squeeze(l.text).isdigit()]
            if near:
                serial_ys.append(int(_median([l.cy for l in near])))
        serial_ys.sort()
        serial_gaps = [b - a for a, b in zip(serial_ys, serial_ys[1:]) if b > a]

    header_h = int(_median([ln.h for ln in header_grp])) or 20
    # 姓名列是单行单元格，最可靠；序号列只在"表还是空的"时候兜底
    if len(anchor_gaps) >= 2:
        gaps = anchor_gaps
        src = "姓名列"
    elif len(serial_gaps) >= 3:
        gaps = serial_gaps
        src = "序号列"
    else:
        gaps = anchor_gaps or serial_gaps
        src = "估算"
    row_h = _estimate_row_h(gaps, header_h, cfg.row_height)
    log(f"  行高={row_h}（按{src}算，间距样本={sorted(gaps)[:8]}，表头字高={header_h}）")

    anchor_y: Optional[int] = None
    occupied: Dict[int, Dict[str, str]] = {}
    for grp in data_groups:
        cy = int(_median([ln.cy for ln in grp]))
        idx = int(round((cy - header_cy) / float(row_h))) - 1
        if idx < 0:
            continue
        if anchor_y is None and idx == 0:
            anchor_y = cy
        for ln in grp:
            kw = None
            for name, cell in columns:
                if abs(ln.cx - cell.cx) <= max(half_w, 40):
                    kw = name
                    break
            if kw is None:
                continue
            occupied.setdefault(idx, {})[kw] = ln.text.strip()

    layout = Layout(region=region, header_cy=header_cy, row_h=row_h, columns=columns,
                    label_columns=label_columns, row_count=cfg.max_rows,
                    anchor_y=anchor_y, occupied=occupied, source="ocr")
    log("✓ 表格结构: " + layout.describe())
    return layout


# --------------------------------------------------------------------------
# 剪贴板读表
# --------------------------------------------------------------------------

def _strip_cell(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1]
    return s


def parse_tsv(text: str) -> List[List[str]]:
    """把剪贴板里的表格文本切成二维数组。兼容 CRLF 和空行。"""
    if not text:
        return []
    rows: List[List[str]] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        # 全空的"行"只有一堆制表符，不能丢——丢了行号就对不上了
        if not raw.strip() and "\t" not in raw:
            continue
        rows.append([_strip_cell(c) for c in raw.split("\t")])
    return rows


# 表头别名：不同的表叫法不一样，不用改配置也能认出来。
# 这是"不局限于某两种表格"的第一层——先靠同义词，认不出再考虑让 AI 判断。
HEADER_ALIASES: Dict[str, List[str]] = {
    "姓名": ["名字", "学生姓名", "真实姓名", "姓 名", "name", "Name"],
    "志愿者编号": ["学号", "编号", "志愿编号", "志愿者号", "身份证号",
                   "学生编号", "id", "ID"],
    "联系方式": ["手机", "手机号", "手机号码", "电话", "联系电话",
                 "联系号码", "电话号码", "微信"],
    "QQ号": ["qq", "QQ", "联系qq", "QQ号码", "QQ 号", "qq号"],
    "活动时间": ["日期", "时间", "服务时间", "值班时间", "活动日期"],
    "岗位": ["服务岗位", "志愿岗位", "岗位名称", "职务", "工作内容"],
    "时段": ["时间段", "服务时段", "班次", "班次时间"],
}


def _kw_variants(kw: str, extra: Optional[Dict[str, List[str]]] = None) -> List[str]:
    """一个列名的所有可能写法：内置别名 + 用户自己配的别名。"""
    out = [kw]
    out.extend(HEADER_ALIASES.get(kw, []))
    if extra:
        # 用户配的 key 可能带空格/大小写差异，宽松比对一下
        for key, alts in extra.items():
            if ocr.squeeze(key).lower() == ocr.squeeze(kw).lower():
                out.extend(alts or [])
    lowered = ocr.squeeze(kw).lower()
    for key, alts in HEADER_ALIASES.items():
        if ocr.squeeze(key).lower() == lowered:
            out.extend(alts)
    # 去重但保序
    seen = set()
    uniq: List[str] = []
    for v in out:
        v2 = str(v).strip()
        if v2 and v2 not in seen:
            seen.add(v2)
            uniq.append(v2)
    return uniq


def _similar(a: str, b: str) -> float:
    a, b = ocr.squeeze(a), ocr.squeeze(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:
        return 0.9
    hit = sum(1 for ch in a if ch in b)
    return hit / max(len(a), len(b)) * 0.8


def _match_keywords(cfg: Config) -> List[str]:
    """做列映射时要比对的全部列名（含块标签列）。"""
    kws = _header_keywords(cfg)
    for cand in cfg.slot_column_candidates:
        if cand not in kws:
            kws.append(cand)
    return kws


def match_columns(layout: Layout, headers: Sequence[str],
                  keywords: Optional[Sequence[str]] = None,
                  aliases: Optional[Dict[str, List[str]]] = None,
                  warn_only: Optional[Sequence[str]] = None,
                  log: Log = lambda m: None) -> Dict[str, int]:
    """把列名对到 TSV 的列号上。

    比对的"列名"直接取配置（姓名/志愿者编号/联系方式/QQ号），**不再依赖
    OCR 认表头**——OCR 在深色主题或密排表头里经常漏字，而剪贴板里的表头
    是精确的。
    """
    kws = list(keywords) if keywords else [kw for kw, _c in layout.all_columns()]
    mapping: Dict[str, int] = {}
    used = set()
    for kw in kws:
        best_i, best_s = -1, 0.0
        variants = _kw_variants(kw, aliases)
        for i, h in enumerate(headers):
            if i in used:
                continue
            s = max(_similar(v, h) for v in variants)
            if s > best_s:
                best_i, best_s = i, s
        if best_i >= 0 and best_s >= 0.5:
            mapping[kw] = best_i
            used.add(best_i)
            if ocr.squeeze(kw) != ocr.squeeze(headers[best_i]):
                log(f"  列「{kw}」← 表头「{headers[best_i]}」（别名匹配）")
        elif warn_only is None or kw in warn_only:
            log(f"  ⚠ 列「{kw}」对不上剪贴板里的表头 {list(headers)}")
    return mapping


def resolve_slot_column(layout: "Layout", cfg: Config) -> Optional[str]:
    """找出哪一列是"块标签"（活动时间 / 岗位 / 日期…）。

    这类列通常是纵向合并的：一个标签跨 8 行，只有第一行有字。
    """
    for want in cfg.slot_column_candidates:
        for kw, _cell in layout.all_columns():
            if want in kw or kw in want:
                return kw
    return None


def apply_tsv(layout: Layout, rows: List[List[str]], mapping: Dict[str, int],
              anchor: str, slot_kw: Optional[str] = None, inherit: bool = True,
              header_i: Optional[int] = None,
              keywords: Optional[Sequence[str]] = None,
              log: Log = lambda m: None) -> None:
    """用精确的 TSV 内容覆盖 layout.occupied。

    合并单元格的处理：Excel 复制合并区域时只有左上角那一格有值，其余是空的。
    所以块标签列要"向下继承"——遇到空值就沿用上一个非空值。

    注意：复制出来的内容通常从 A1 开始，前面可能有合并的大标题行和备注行，
    所以表头不一定在第 0 行，得往下找。
    """
    if header_i is None:
        idx, _score = _pick_header_index(
            ["".join(r) for r in rows[:12]], keywords or [anchor], anchor)
        header_i = idx
    if header_i < 0:
        log("  ⚠ 剪贴板内容里找不到表头行，放弃这次读到的内容")
        return

    occupied: Dict[int, Dict[str, str]] = {}
    serials: Dict[int, str] = {}
    last_slot = ""

    # 「序号」列用来判断"这一行是不是每段的第一行（负责人）"
    serial_idx = None
    for i, h in enumerate(rows[header_i]):
        if "序号" in ocr.squeeze(h):
            serial_idx = i
            break

    for offset, row in enumerate(rows[header_i + 1:]):
        item: Dict[str, str] = {}
        for kw, ci in mapping.items():
            if ci < len(row):
                item[kw] = row[ci].strip()

        if serial_idx is not None and serial_idx < len(row):
            serials[offset] = row[serial_idx].strip()

        if slot_kw and slot_kw in mapping:
            val = item.get(slot_kw, "").strip()
            if val:
                last_slot = val
            elif inherit and last_slot:
                item[slot_kw] = last_slot

        if any(v for v in item.values()):
            occupied[offset] = item

    layout.occupied = occupied
    layout.serials = serials
    layout.header_row = header_i
    layout.source = "clipboard"
    # 表格到底有多少行，以复制到的内容为准。不能用 max_rows 兜底——
    # 否则会把"表格外面"的空行当成可选行，一填就填到看不见的地方去。
    data_rows = max(0, len(rows) - header_i - 1)   # 减去表头这一行
    layout.row_count = max(data_rows, (max(occupied) + 1) if occupied else 0)
    log(f"✓ 剪贴板读到 {len(occupied)} 行有内容，表格共 {data_rows} 行（精确内容，非 OCR）")


# --------------------------------------------------------------------------
# 主控制器
# --------------------------------------------------------------------------

def find_edge(cfg: Config) -> str:
    if cfg.edge_path and os.path.exists(cfg.edge_path):
        return cfg.edge_path
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if os.path.exists(p):
            return p
    raise FileNotFoundError("没找到 Edge，请在设置里手动指定 msedge.exe 路径")


class Grabber:
    """跑一次完整流程。GUI 和命令行都调这个类。"""

    def __init__(self, cfg: Config, log: Optional[Log] = None,
                 on_state: Optional[Callable[[str], None]] = None,
                 on_attention: Optional[Callable[[bool], None]] = None):
        self.cfg = cfg
        self._log = log or (lambda m: print(m, flush=True))
        self._state = on_state or (lambda s: None)
        self._attention = on_attention or (lambda on: None)
        self._stop = False
        self.typist = Typist(cps=cfg.typing_cps)
        self.summary: Dict[str, object] = {}
        self._attention_on = False
        self._name_box: Optional[Tuple[int, int]] = None

    def attention(self, on: bool) -> None:
        """通知界面：马上要接管鼠标键盘了 / 已经不用接管了。"""
        if on == self._attention_on:
            return
        self._attention_on = on
        try:
            self._attention(on)
        except Exception:
            pass

    # -- 基础 -------------------------------------------------------------
    def log(self, msg: str) -> None:
        self._log(msg)

    def stop(self) -> None:
        self._stop = True

    def stopped(self) -> bool:
        return self._stop

    def set_state(self, s: str) -> None:
        self._state(s)

    def _sleep(self, seconds: float) -> None:
        end = time.time() + seconds
        while time.time() < end and not self._stop:
            time.sleep(min(0.05, max(0.0, end - time.time())))

    def _shot(self, region: Rect, tag: str) -> None:
        try:
            os.makedirs(self.cfg.debug_dir, exist_ok=True)
            path = os.path.join(self.cfg.debug_dir, f"{tag}_{int(time.time())}.png")
            screen.grab(region).save(path)
            self.log(f"  [调试] 截图 {path}")
        except Exception:
            pass

    # -- 0. 半自动：等屏幕上出现报名表 -----------------------------------
    def _is_browser(self, w: win.Window) -> bool:
        proc = win.process_name(w.hwnd).lower()
        if any(k in proc for k in ("msedge", "chrome", "firefox", "brave")):
            return True
        return "Chrome_WidgetWin" in w.cls or "MozillaWindowClass" in w.cls

    def _candidate_windows(self, limit: int = 4) -> List[win.Window]:
        """候选窗口，前台优先，其余按面积从大到小。"""
        out: List[win.Window] = []
        fg = win.get_foreground()
        if (fg and self._is_browser(fg) and not win.is_hidden(fg)
                and not win.is_minimized(fg.hwnd) and fg.width > 400):
            out.append(fg)
        others = [w for w in win.list_windows()
                  if self._is_browser(w) and not win.is_hidden(w)
                  and not win.is_minimized(w.hwnd) and w.width > 500 and w.height > 300
                  and (fg is None or w.hwnd != fg.hwnd)]
        others.sort(key=lambda w: w.width * w.height, reverse=True)
        seen = {(w.rect, w.title) for w in out}
        for w in others:
            if len(out) >= limit:
                break
            key = (w.rect, w.title)
            if key in seen:
                continue
            seen.add(key)
            out.append(w)
        return out

    def wait_for_table(self) -> Optional[win.Window]:
        """只"看"不动：盯着前台窗口的左上角，认出表头才接管。

        ⚠ 绝对不能在等待阶段去试读窗口（Ctrl+A / Ctrl+C）——你一换窗口就
        被全选一次，等于在别人正在用的每个程序里乱按，根本没法工作。
        所以这里只截图识别，不碰剪贴板、不碰键盘鼠标。
        """
        self.set_state("watching")
        kws = _header_keywords(self.cfg)
        # 「志愿者编号」这种词在聊天里几乎不会和别的列名挤在同一行，
        # 用它做额外保险，避免把聊天窗口误认成表格。
        must = [k for k in ("志愿者编号", "QQ号", "联系方式") if k in kws] or kws
        self.log("盯着屏幕（只看不动）：你点开报名表，我立刻接管")
        miss_log = 0
        while not self._stop:
            fg = win.get_foreground()
            if fg is None or not self._is_browser(fg) or win.is_hidden(fg):
                self._sleep(0.7)
                continue
            try:
                img, ox, oy = capture.grab(fg.rect, fg.hwnd)
            except Exception:
                self._sleep(0.7)
                continue
            # 只看左上 55%x55%：表头一定在这块里；图小了 OCR 才认得准
            part = img.crop((0, 0, max(200, int(img.width * 0.55)),
                             max(150, int(img.height * 0.55))))
            try:
                lines = [ln.offset(ox, oy) for ln in
                         ocr.engine().recognize(part, scale=self.cfg.ocr_scale)]
            except Exception:
                lines = []
            groups: Dict[int, List[ocr.Line]] = {}
            for ln in lines:
                groups.setdefault(int(ln.cy // 14), []).append(ln)
            best = 0
            best_text = ""
            for grp in groups.values():
                text = "".join(l.text for l in grp)
                score = _score_header_text(text, kws)
                if score > best:
                    best, best_text = score, text
            if best >= 2 and _score_header_text(best_text, must) >= 1:
                self.log(f"🔔 看到表头了（{fg.title[:32]!r}），接管")
                return fg
            miss_log += 1
            if miss_log % 15 == 1:
                self.log(f"  …还在盯（{fg.title[:22]!r}），最多命中 {best} 个列名")
            self._sleep(0.7)
        return None

    def open_document(self, url: str) -> win.Window:
        self.set_state("opening")
        before = {w.hwnd for w in win.list_windows()}
        edge = find_edge(self.cfg)
        self.log(f"用 Edge 打开: {url}")
        # --app 会开一个没有标签栏的独立窗口：不会被开成后台标签页，
        # 也不会把用户正在用的浏览器标签搅乱。
        subprocess.Popen([edge, f"--app={url}"])

        deadline = time.time() + 25
        while time.time() < deadline and not self._stop:
            for w in win.list_windows():
                if w.hwnd in before or "Chrome_WidgetWin" not in w.cls:
                    continue
                if w.width < 400 or w.height < 300:
                    continue
                # 只认 Edge 进程的窗口，避免抓到别的 Electron 应用
                proc = win.process_name(w.hwnd).lower()
                if proc and "msedge" not in proc:
                    continue
                self.log(f"窗口已打开: {w.title[:40]!r}")
                win.maximize(w.hwnd)
                win.activate(w.hwnd)
                self._sleep(0.35)
                return win.refresh(w)
            self._sleep(0.25)
        raise RuntimeError("等不到文档窗口，Edge 可能没启动或链接打不开")

    def table_region(self, doc_window: Optional[win.Window]) -> Rect:
        if self.cfg.table_region:
            return tuple(self.cfg.table_region)  # type: ignore[return-value]
        if doc_window is not None:
            return doc_window.rect  # type: ignore[return-value]
        raise RuntimeError("既没标定表格区域，也没有文档窗口")

    def wait_doc_ready(self, region: Rect, hwnd: Optional[int] = None) -> None:
        self.set_state("loading")
        self.log("等文档加载（找表头）…")
        deadline = time.time() + self.cfg.doc_load_timeout
        tries = 0
        kws = _header_keywords(self.cfg)
        while time.time() < deadline and not self._stop:
            tries += 1
            try:
                lines = ocr.engine().recognize_region(region, scale=self.cfg.ocr_scale,
                                                      hwnd=hwnd)
            except Exception:
                lines = []
            flat = "".join(ln.text for ln in lines)
            # 要求至少命中两个列名，光看到"姓名"两个字不算——半张表、说明行里
            # 都可能出现这两个字，早放行会导致后面识别出烂布局。
            score = _score_header_text(flat, kws)
            if score >= 2:
                self.log(f"✓ 表头出现了（第 {tries} 次探测，命中 {score} 个列名）")
                return
            self._sleep(0.35)
        raise RuntimeError("文档一直没加载出表格，超时")

    # -- 3. 读表 ----------------------------------------------------------
    def _clipboard_set(self, text: str) -> bool:
        """写剪贴板，失败重试几次（别的程序经常短暂占用剪贴板）。"""
        import pyperclip

        for i in range(5):
            try:
                pyperclip.copy(text)
                return True
            except Exception:
                self._sleep(0.08)
        return False

    def _clipboard_get(self) -> str:
        import pyperclip

        for _ in range(4):
            try:
                return pyperclip.paste() or ""
            except Exception:
                self._sleep(0.05)
        return ""

    def read_via_clipboard(self, layout: Layout) -> bool:
        """全选 + 复制 + 读剪贴板，拿到精确的表格内容。"""
        import pyperclip

        anchor = self.cfg.header_anchor
        marker = f"__grab_{random.randint(100000, 999999)}__"
        if not self._clipboard_set(marker):
            self.log("  剪贴板被别的程序占着，这次读不了")
            return False

        _t0 = time.time()
        self._click_center(layout.region)   # 点窗口中央取焦点，不依赖 OCR 坐标
        _t1 = time.time()
        self._sleep(0.10)
        hotkey("ctrl", "a")
        self._sleep(0.10)
        hotkey("ctrl", "c")
        _t2 = time.time()

        text = ""
        deadline = time.time() + 2.5
        while time.time() < deadline and not self._stop:
            try:
                cur = self._clipboard_get()
            except Exception:
                cur = ""
            if cur and cur != marker and "\t" in cur and len(cur) > 5:
                text = cur
                break
            self._sleep(0.06)

        # 用「按一下方向键」代替「Esc + 再点一次窗口」：
        #   Esc 会把键盘焦点踢出表格，还得重新点回来（0.5 秒）；
        #   方向键既能取消全选，焦点也还在表格里。
        _t3 = time.time()
        press("right")
        self._sleep(0.03)

        if not text:
            self.log("  剪贴板没读到表格内容（可能复制没生效）")
            return False

        rows = parse_tsv(text)
        if len(rows) < 2:
            self.log(f"  剪贴板内容不像表格（{len(rows)} 行）")
            return False

        # 表头不一定在第 0 行，而且上方可能还有一行"备注：姓名…"的说明文字。
        # 按"这一行出现了几个列名"打分，选最像表头的那行。
        keywords = _header_keywords(self.cfg)
        header_i, hscore = _pick_header_index(
            ["".join(r) for r in rows[:12]], keywords, anchor)
        if header_i < 0 or hscore < 1:
            self.log(f"  剪贴板里找不到表头「{anchor}」，前几行是 {rows[:3]}")
            return False
        self.log(f"  表头锁定第 {header_i + 1} 行（命中 {hscore} 个列名）: {rows[header_i][:8]}")
        # 列名直接取配置，不再依赖 OCR 认表头（OCR 会漏字，剪贴板不会）
        keywords = _match_keywords(self.cfg)
        mapping = match_columns(layout, rows[header_i], keywords=keywords,
                                aliases=self.cfg.header_aliases,
                                warn_only=_header_keywords(self.cfg), log=self.log)
        if not mapping:
            return False
        # 块标签列以"它有没有对上剪贴板里的表头"为准（活动时间/日期/时段/岗位/时间）
        slot_kw = next((k for k in self.cfg.slot_column_candidates
                        if k in mapping), None)
        apply_tsv(layout, rows, mapping, anchor, slot_kw=slot_kw,
                  inherit=self.cfg.inherit_group_column, header_i=header_i,
                  keywords=keywords, log=self.log)
        layout.tsv_mapping = mapping
        return layout.source == "clipboard"

    # -- 4. 填表 ----------------------------------------------------------
    def _row0_click_point(self, layout: Layout) -> Tuple[int, int]:
        """第一行数据（第 0 行）的点击位置。

        有 OCR 到的真实行 y 就用它；否则用表头 y + 行高估一个。
        """
        name_cell = layout.col(self.cfg.header_anchor) or layout.columns[0][1]
        y = layout.anchor_y if layout.anchor_y is not None else layout.header_cy + layout.row_h
        return name_cell.cx, y

    def _click_center(self, region: Rect, hwnd: Optional[int] = None) -> Optional[Tuple[int, int]]:
        """点窗口正中央，把键盘焦点交给表格。

        不依赖任何 OCR 坐标——最大化后的文档窗口，正中央几乎一定落在表格
        区域内，点一下只是选中某个格子，不会改内容。以前用 OCR 算出的
        "第 0 行"去点，识别一歪就点到表格外面，焦点没进表格，后面按
        Ctrl+Home 白按（这就是"整体跑到右边去"的真正原因）。
        """
        try:
            cx = region[0] + (region[2] - region[0]) // 2
            # 不要点正中央：短表格（比如只有 10 行）窗口中间已经是空白页了，
            # 点了不算选中单元格，焦点没进表格，后面按键全落空。
            # 上方 35% 处：不管表格长短，真实网格都铺到那里。
            cy = region[1] + int((region[3] - region[1]) * 0.25)
            click_fast(cx, cy)
            # 点完必须给表格一点时间：实测等 0.2 秒时紧接着的 Ctrl+Home 会被吞掉
            self._sleep(0.45)
            return cx, cy
        except Exception:
            return None

    def _focus_grid(self, layout: Layout) -> None:
        self._click_center(layout.region)

    def _locate_name_box(self, region: Rect, hwnd: Optional[int]) -> Optional[Tuple[int, int]]:
        return None

    def _locate_name_box(self, region: Rect, hwnd: Optional[int]) -> Optional[Tuple[int, int]]:
        """找表格左上角那个"单元格地址框"（显示 A1 / C21 的那种）。

        点它、输入地址、回车，就能精确跳到那一格——比"Ctrl+Home 再按几十次
        方向键"可靠得多。实测 WPS 网页版里 Ctrl+Home 有时根本没反应，
        结果整行右移、写到表格外面去了。
        """
        try:
            img, ox, oy = capture.grab(region, hwnd)
        except Exception:
            return None
        top = img.crop((0, 0, img.width, max(40, int(img.height * 0.16))))
        try:
            lines = ocr.engine().recognize(top, scale=2.0)
        except Exception:
            return None
        for ln in lines:
            t = ocr.squeeze(ln.text)
            if re.fullmatch(r"[A-Za-z]{1,3}\d{1,5}", t):
                self.log(f"  找到单元格地址框: {t!r}")
                return ox + ln.cx, oy + ln.cy
        return None

    def _jump_by_name_box(self, layout: Layout, data_row: int, col_idx: int) -> bool:
        if not self._name_box:
            return False
        try:
            x, y = self._name_box
            addr = f"{_col_letter(col_idx)}{layout.header_row + data_row + 2}"
            mouse_click(x, y)
            self._sleep(0.04)
            hotkey("ctrl", "a")
            paste(addr)
            press("enter")
            self._sleep(0.05)
            return True
        except Exception as e:
            self.log(f"  地址框跳转失败，改用 Ctrl+Home: {e}")
            self._name_box = None
            return False

    def _goto_cell(self, layout: Layout, data_row: int, col_idx: int) -> None:
        """把光标移到「第 data_row 行、第 col_idx 列」。

        用 Ctrl+Home 回到 A1，再按已知的整数偏移往右/往下走。
        （注意：不要用 Home 回 A 列——活动时间那列是纵向合并的，
         往下走会一次跳过整块。）
        """
        # 实测：只按一次 Ctrl+Home（按住 0.03s）会被吞掉，指针留在原地，
        # 于是"右移 N 格"就从错误的列开始 —— 整块右移 5 格就是这么来的。
        # 连按两次、每次按住 0.08s 才能稳定回到 A1。
        hotkey("ctrl", "home", hold=0.08)
        self._sleep(0.05)
        hotkey("ctrl", "home", hold=0.08)
        self._sleep(0.02)
        # 顺序很关键：
        #   ① A1 那格标题是横向合并的（A1:F1），在那一行按"→"会**跳过整个
        #      合并区**（A1 右移一次就直接到 G），所以不能在标题行横着走。
        #   ② 活动时间那一列是纵向合并的，也不能在它里面往下走。
        # 正确顺序：先向下到表头行（该行没有合并）→ 右移到目标列 → 再向下。
        if layout.header_row > 0:
            press("down", layout.header_row, hold=0.018)
        if col_idx > 0:
            press("right", col_idx, hold=0.018)
        press("down", 1 + data_row, hold=0.018)
        self._sleep(0.03)

    def _type_at(self, layout: Layout, data_row: int, col_idx: int, text: str) -> bool:
        if self._stop:
            return False
        self._goto_cell(layout, data_row, col_idx)
        self._write_text(text)
        press("enter")
        self._sleep(0.02)
        return True

    def _write_text(self, text: str) -> None:
        """长字段用粘贴（快），短字段逐字打（像人）。"""
        if self.cfg.use_paste and len(text) >= self.cfg.paste_threshold:
            try:
                paste(text, restore=False)
                return
            except Exception:
                pass
        self.typist.type_text(text, stop_check=self.stopped)

    def _fill_row(self, layout: Layout, data_row: int,
                  items: Sequence[Tuple[int, str]],
                  pos: Optional[Tuple[int, int]] = None) -> Optional[Tuple[int, int]]:
        """把一行的几个字段填完，返回填完后的光标位置 (行, 列)。

        一整行只粘一次：把 `编号\\t电话\\tQQ` 一起粘贴到第一个格子里，表格会
        自己按 Tab 拆到右侧各列。这样只抢一次剪贴板——每次粘贴要 0.7 秒
        （Edge 刚复制过、还占着剪贴板），三次就是 2 秒多。
        """
        if not items:
            return pos
        if pos is None:
            self._goto_cell(layout, data_row, items[0][0])
        else:
            dr = data_row - pos[0]
            if dr > 0:
                press("down", dr, hold=0.018)
            elif dr < 0:
                press("up", -dr, hold=0.018)
            dc = items[0][0] - pos[1]
            if dc > 0:
                press("right", dc, hold=0.018)
            elif dc < 0:
                press("left", -dc, hold=0.018)

        cols = [c for c, _ in items]
        contiguous = all(cols[i + 1] == cols[i] + 1 for i in range(len(cols) - 1))
        if self.cfg.paste_row and len(items) > 1 and contiguous:
            text = "\t".join(t for _c, t in items)
            paste(text, restore=False)
            press("enter")
            return (data_row + 1, cols[-1] + 1)

        cur = items[0][0]
        for col, text in items:
            if self._stop:
                return None
            delta = col - cur
            if delta > 0:
                press("right", delta, hold=0.018)
            elif delta < 0:
                press("left", -delta, hold=0.018)
            self._write_text(text)
            press("right")          # 提交并右移一格
            cur = col + 1
        press("enter")
        return (data_row + 1, cur)

    def _cell_text(self, person: Person, kw: str) -> str:
        field = self.cfg.column_field(kw) or kw
        text = person.value_of(field).strip()
        if field == "sid" and self.cfg.leading_apostrophe and text[:1].isdigit():
            text = "'" + text   # 长数字，防止被表格当成数字变成科学计数法
        return text

    def fill_one(self, layout: Layout, person: Person, row: int) -> bool:
        """（保留给单独调用）把一个人的所有列填上。"""
        name_col = layout.tsv_mapping.get(self.cfg.header_anchor)
        if name_col is None:
            return False
        if not self._type_at(layout, row, name_col, person.name):
            return False
        for kw, _cell in layout.columns:
            if kw == self.cfg.header_anchor:
                continue
            text = self._cell_text(person, kw)
            col = layout.tsv_mapping.get(kw)
            if not text or col is None:
                continue
            self._type_at(layout, row, col, text)
        return True

    def _verify_all(self, layout: Layout, placed: Sequence[Tuple[Person, int]]) -> List[str]:
        """全部填完后统一读一遍表做校验，返回"没写对"的人。

        以前是每填一个人就 Ctrl+A 复制一次、失败再整行重写——那正是
        "名字被写了两遍"的来源。现在只在一轮结束后校验一次，且只报告不重写。
        """
        bad: List[str] = []
        if not self.cfg.verify_after_fill or not placed:
            return bad
        try:
            probe = Layout(region=layout.region, header_cy=layout.header_cy,
                           row_h=layout.row_h, columns=layout.columns,
                           label_columns=layout.label_columns,
                           row_count=layout.row_count, anchor_y=layout.anchor_y,
                           occupied={}, source="ocr")
            if not self.read_via_clipboard(probe):
                self.log("  （收尾校验：读不到表格，跳过）")
                return bad
            for person, row in placed:
                got = probe.text_at(row, self.cfg.header_anchor)
                ok = ocr.squeeze(person.name) in ocr.squeeze(got)
                detail = (f"第{row + 1}行 {person.name}: "
                          + (f"✓「{got}」" if ok else f"✗ 实际是「{got}」"))
                if ok:
                    # 顺便核对整行：整行一次粘贴时，万一表格没按 Tab 拆列，
                    # 编号/电话/QQ 会全挤进一个格子，这里能当场发现。
                    wrong = []
                    for kw, _cell in layout.columns:
                        if kw == self.cfg.header_anchor:
                            continue
                        want = self._cell_text(person, kw)
                        if not want:
                            continue
                        have = ocr.squeeze(probe.text_at(row, kw))
                        if ocr.squeeze(want) and ocr.squeeze(want) not in have:
                            wrong.append(f"{kw}错（实际「{probe.text_at(row, kw)}」）")
                    if wrong:
                        ok = False
                        detail += "　整行核对不符：" + "；".join(wrong[:2])
                self.log("  校验 " + detail)
                if not ok:
                    bad.append(person.name)
        except Exception as e:
            self.log(f"  收尾校验出错: {e}")
        return bad

    def fill_all(self, doc: win.Window) -> Dict[str, object]:
        t0 = time.time()
        self.attention(True)   # 马上要接管鼠标键盘
        win.activate(doc.hwnd)
        try:
            win.maximize(doc.hwnd)
        except Exception:
            pass
        self._sleep(0.2)
        doc = win.refresh(doc)   # 最大化后坐标变了，必须重新读

        region = self.table_region(doc)

        self.set_state("filling")
        # 不再 Ctrl+0 重置缩放——那是给 OCR 用的，现在定位靠剪贴板里的
        # 精确行列号，缩放多大都不影响。省掉一次按键 + 0.3 秒。

        # ------------------------------------------------------------------
        # 关键：不再用 OCR 去"算表格结构"。只要能从剪贴板读出 TSV——
        #   行号（表头在第几行）、列号（姓名在第几列）全是精确的，
        # 所以定位只需要：点窗口中央取焦点 + Ctrl+Home 回 A1 + 按整数偏移走。
        # ------------------------------------------------------------------
        layout = Layout(region=region, header_cy=0, row_h=0,
                        columns=[(k, Cell(k, 0, 0, 0, 0)) for k in _header_keywords(self.cfg)],
                        label_columns=[])
        ok = False
        tries = 0
        # 最多试 3 次：每次读表都要全选+复制（1~3 秒），不能无限重试，
        # 那就是"一直在 Ctrl+A"的来源。
        while tries < 3 and not self._stop:
            tries += 1
            if self.read_via_clipboard(layout) and self.cfg.header_anchor in layout.tsv_mapping:
                ok = True
                break
            self.log(f"  还没读到表格，重试（第 {tries}/3 次）")
            self._sleep(0.8)
        if not ok:
            raise RuntimeError(
                "读不到表格内容（Ctrl+A / Ctrl+C 没拿到表格）。\n"
                "可能原因：① 文档还没加载完 ② 表格不在前台 ③ 表格为空\n"
                "为避免写错位置，已经中止、什么都没写。")
        self.log(f"  读表用了 {time.time() - t0:.1f} 秒")
        self.log(f"✓ 表格内容已读到，共 {layout.row_count} 行，"
                 f"表头在复制内容的第 {layout.header_row + 1} 行")
        # 块标签列（活动时间/岗位）以"它有没有对上剪贴板里的表头"为准
        slot_kw = next((k for k in self.cfg.slot_column_candidates
                        if k in layout.tsv_mapping), None)
        self.log(f"  列映射: {layout.tsv_mapping}")
        if slot_kw:
            self.log(f"  块标签列: {slot_kw}")
        else:
            self.log("  ⚠ 没找到块标签列（活动时间/岗位），只能按第一个空行填")

        done, failed = [], []
        placed: List[Tuple[Person, int]] = []

        if self.cfg.dry_run:
            for person in self.cfg.active_people():
                row = choose_row(layout, person, slot_kw, strict=self.cfg.strict_slot,
                                 skip_leader=self.cfg.skip_leader_rows, log=self.log)
                if row is None:
                    failed.append(person.name)
                    continue
                self.log(f"[演练] 「{person.name}」→ 第 {row + 1} 行")
                done.append(person.name)
            self.summary = {"done": done, "failed": failed,
                            "rows": dict(layout.occupied)}
            return self.summary

        name_col = layout.tsv_mapping.get(self.cfg.header_anchor)
        if name_col is None:
            raise RuntimeError(f"定位不到「{self.cfg.header_anchor}」这一列，没法填")

        # ---------- 第一轮：先把名字占住 ----------
        # 先占位再补信息：抢占最值钱的是"这一行是我的"。
        # 名字两三个字，一个人 1 秒内就能占完，比整行填完再轮到下一个快得多。
        t_fill = time.time()
        self._focus_grid(layout)
        self.log(f"第一轮：先占住 {len(self.cfg.active_people())} 个人的位置")
        for person in self.cfg.active_people():
            if self._stop:
                break
            row = choose_row(layout, person, slot_kw,
                             strict=self.cfg.strict_slot,
                             skip_leader=self.cfg.skip_leader_rows,
                             log=self.log)
            if row is None:
                self.log(f"⚠ 没有可用空行，「{person.name}」没报上")
                failed.append(person.name)
                continue
            _t1 = time.time()
            self.log(f"  占位「{person.name}」→ 第 {row + 1} 行")
            if not self._type_at(layout, row, name_col, person.name):
                failed.append(person.name)
                continue
            layout.occupied.setdefault(row, {})["姓名"] = person.name
            # 注意：不要把 person.slot 写进这一行的分组列！写了会污染下面的
            # "这张表的分组维度"判断——第二个人比较时表里就凭空多了个
            # 「12月15日」，于是又退回"这个时段已被抢完"的分支（第二、三个
            # 人就报不上，实测踩过）。这一行已经靠"姓名非空"被排除了。
            placed.append((person, row))
            self._sleep(0.05)

        # ---------- 第二轮：补齐其余列 ----------
        if placed:
            self.log("第二轮：补齐编号 / 联系方式 / QQ")
        pos: Optional[Tuple[int, int]] = None
        for person, row in placed:
            if self._stop:
                break
            items: List[Tuple[int, str]] = []
            for kw, _cell in layout.columns:
                if kw == self.cfg.header_anchor:
                    continue
                text = self._cell_text(person, kw)
                col = layout.tsv_mapping.get(kw)
                if text and col is not None:
                    items.append((col, text))
            items.sort()
            # 注意：这里每个人仍然重新定位一次。曾经试过"三个人连着占位、
            # 第二个人直接从上一行往下挪"，但实测第二个人的编号会落进姓名列
            # （列偏移算错一格），所以退回来，正确优先。
            _t2 = time.time()
            pos = self._fill_row(layout, row, items, None)
            (done if pos is not None else failed).append(person.name)
            self._sleep(random.uniform(0.05, 0.15))

        # ---------- 收尾：统一校验一次 ----------
        self.log(f"填写完成，用了 {time.time() - t_fill:.1f} 秒")
        bad = self._verify_all(layout, placed)

        # 再读一遍，让汇总显示表格的真实状态
        try:
            probe = Layout(region=layout.region, header_cy=layout.header_cy,
                           row_h=layout.row_h, columns=layout.columns,
                           label_columns=layout.label_columns,
                           row_count=layout.row_count, anchor_y=layout.anchor_y,
                           occupied={}, source="ocr")
            if self.read_via_clipboard(probe):
                layout.occupied = probe.occupied
        except Exception:
            pass

        self.summary = {"done": done, "failed": failed,
                        "verify_failed": bad, "rows": dict(layout.occupied)}
        return self.summary

    # -- 入口 -------------------------------------------------------------
    def run(self, url: Optional[str] = None) -> Dict[str, object]:
        try:
            url = url or self.cfg.doc_url or None
            if url:
                doc = self.open_document(url)
            elif self.cfg.watch_mode == "table":
                # 半自动：你手动点开报名表，这边一看到表格就接管
                doc = self.wait_for_table()
                if doc is None:
                    self.log("已停止，没等到表格")
                    self.set_state("idle")
                    return {"done": [], "failed": [], "url": None}
                url = "<你打开的文档>"
            result = self.fill_all(doc)
            result["url"] = url
            self.set_state("done")
            self.log(f"完成：成功 {result['done']}，失败 {result['failed']}")
            return result
        except Exception as e:
            self.set_state("error")
            self.log(f"❌ 出错：{e}")
            return {"done": [], "failed": [], "error": str(e)}
        finally:
            self.attention(False)


def is_leader_row(layout: Layout, index: int) -> bool:
    """这一行是不是每段的第一行（负责人行）。

    两个信号取"或"：
      - 「序号」列的值是 1（这类表每段序号从 1 重新开始）
      - 该行背景是标黄的
    表里序号空着的时候，颜色就是唯一的线索。
    """
    v = ocr.squeeze(layout.serials.get(index, ""))
    if v.isdigit() and int(v) == 1:
        return True
    return bool(layout.highlights.get(index))


def _looks_yellow(rgb: Tuple[float, float, float]) -> bool:
    r, g, b = rgb
    return r > 200 and g > 170 and b < 155


def _same_dimension(want: str, value: str) -> bool:
    """两个"时段/岗位"值是不是同一套分类（用来判断表的分组维度）。

    「12.9 上午」vs「12.7 上午」→ 都有"上午"，同一维度。
    「12月9日」vs「助教志愿者」  → 不含相同的汉字也不含相同的数字，不同维度。
    """
    if not want or not value:
        return False
    if want in value or value in want:
        return True
    wc = set(re.findall(r"[\u4e00-\u9fff]", want))
    vc = set(re.findall(r"[\u4e00-\u9fff]", value))
    if wc & vc:
        return True
    wd = set(re.findall(r"\d+", want))
    vd = set(re.findall(r"\d+", value))
    return bool(wd & vd)


def choose_row(layout: Layout, person: Person, slot_keyword: Optional[str],
               strict: bool = True, skip_leader: bool = True,
               log: Log = lambda m: None) -> Optional[int]:
    """给这个人挑一行：时段对得上优先，其次第一个空行。

    strict=True 时，如果指定了时段但该时段的行已经被抢完，直接返回 None
    （宁可不报，也不给报个错的时段）。

    skip_leader=True 时跳过每段的第 1 行（序号=1 的标黄负责人行）。
    """
    empty_rows = [i for i in range(layout.row_count) if layout.is_empty(i, "姓名")]
    if not empty_rows:
        return None

    if skip_leader:
        kept = [i for i in empty_rows if not is_leader_row(layout, i)]
        if len(kept) != len(empty_rows):
            log(f"  跳过 {len(empty_rows) - len(kept)} 个负责人行（标黄、序号=1）")
        if not kept:
            log("  ✗ 剩下的空位全是负责人行，按设置不要")
            return None
        empty_rows = kept

    want = ocr.squeeze(person.slot).lower()
    if want and slot_keyword:
        # 先判断这张表的分组列跟"人填的时段"是不是同一个维度：
        #   表里是「主讲/助教志愿者」，人要「12月9日」→ 维度不同（这张表按岗位分），
        #     那就忽略时段，按空行报名，而不是判定"已被抢完"。
        #   表里是「12.7 上午」，人要「12.9 上午」→ 同一维度（都有"上午"），
        #     这才该判定"这个时段没了"。
        present = {layout.text_at(i, slot_keyword).strip()
                   for i in range(layout.row_count)}
        present.discard("")
        if present and not any(_same_dimension(want, ocr.squeeze(v).lower())
                               for v in present):
            log(f"  这张表的分组是 {sorted(present)[:3]}，和「{person.slot}」不是一套"
                f" → 忽略时段，按空行报名")
            want = ""

    if want and slot_keyword:
        for i in empty_rows:
            have = ocr.squeeze(layout.text_at(i, slot_keyword)).lower()
            if have and (want in have or have in want):
                log(f"  第 {i + 1} 行时段「{layout.text_at(i, slot_keyword)}」匹配")
                return i
        empty_slot_rows = [i for i in empty_rows
                           if not layout.text_at(i, slot_keyword).strip()]
        if empty_slot_rows:
            log(f"  时段「{person.slot}」没有现成的行，用第 {empty_slot_rows[0] + 1} 行空行")
            return empty_slot_rows[0]
        if strict:
            log(f"  ✗ 时段「{person.slot}」已被抢完，按设置跳过（不做降级）")
            return None
        log(f"  ⚠ 时段「{person.slot}」没匹配上，仍用第一个空行")
    return empty_rows[0]
