"""配置：一个 JSON 文件，GUI 和命令行共用。

设计原则：默认值都写在这儿，配置文件里缺的键自动补默认值，
这样以后加字段不会把老用户的配置文件搞坏。

关于表格结构：厦门大学这类报名表通常是「一个人一行」，但左边会有一列
**纵向合并**的标签（活动时间 / 岗位 / 日期…），例如：

    活动时间 | 序号 | 姓名 | 志愿者编号 | 联系方式 | QQ号
    12月7日  |  1   | 张三 | 3501210... | 1380000... | 10001
             |  2   | (空) |            |            |
             |  3   | (空) |            |            |

合并单元格只有第一行有值，所以读出来以后要向下"继承"，见 engine.apply_tsv。
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

CONFIG_NAME = "config.json"

# 列映射默认值。header 填表头里能认出来的关键词（包含即可），field 填 Person 字段名。
# 注意：关键词要写得"短一点"，靠包含关系匹配，比如 "联系" 能匹配上 "联系方式"。
DEFAULT_COLUMNS = [
    {"header": "姓名", "field": "name"},
    {"header": "志愿者编号", "field": "sid"},
    {"header": "联系方式", "field": "phone"},
    {"header": "QQ号", "field": "qq"},
]

# 哪些表头可能承担"块标签"的角色（纵向合并那一列）。按顺序找，找到第一个算数。
DEFAULT_SLOT_COLUMNS = ["活动时间", "日期", "时段", "岗位", "时间"]


@dataclass
class Person:
    """一个要报名的人。没填的列会自动跳过。"""

    name: str = ""
    sid: str = ""        # 志愿者编号（有的表叫学号）
    phone: str = ""      # 联系方式
    qq: str = ""         # QQ号
    slot: str = ""       # 想报的块标签：12月7日 / 助教志愿者 / 12.7 上午
    note: str = ""
    enabled: bool = True

    def is_blank(self) -> bool:
        return not (self.name.strip() or self.sid.strip() or self.phone.strip())

    def value_of(self, field_name: str) -> str:
        return str(getattr(self, field_name, "") or "")


@dataclass
class Config:
    version: int = 1

    # 工作模式
    #   table  = 半自动：一直盯着屏幕，你手动点开报名表，表格一出现就立刻接管
    #   onebot = 连本地 QQ 框架（NapCat/Lagrange）的 WebSocket，直接读群消息，
    #            空闲几乎不耗电，QQ 最小化也照常工作（推荐）
    #   qq     = 盯 QQ 窗口截图（费电、QQ 最小化就失效，留着兜底）
    watch_mode: str = "table"

    # --- 消息接入（OneBot v11） ---
    onebot_url: str = "ws://127.0.0.1:3001"
    onebot_token: str = ""
    onebot_group_ids: List[str] = field(default_factory=list)  # 空=所有群都收
    bot_qq: str = ""              # 机器人（小号）QQ 号
    napcat_dir: str = ""          # NapCat 目录，留空=自动找 D:\NapCat

    # --- 打开文档 ---
    doc_url: str = ""                             # 手动指定就跳过监听
    edge_path: str = ""
    doc_load_timeout: float = 30.0
    header_anchor: str = "姓名"                    # 用来判断"表加载好了"的关键词

    # --- 表格布局 ---
    table_region: Optional[List[int]] = None       # 留空 = 整个 Edge 窗口
    row_height: Optional[int] = None               # 留空 = 自动推算
    max_rows: int = 80
    columns: List[Dict[str, str]] = field(default_factory=lambda: [dict(c) for c in DEFAULT_COLUMNS])
    # 你自己教它认列名：{"姓名": ["名字","学生姓名"], "QQ号": ["联系qq"]}
    # 不同群的表叫法不一样，把对方表头的写法加进来就能认，不用改代码。
    header_aliases: Dict[str, List[str]] = field(default_factory=dict)
    slot_column_candidates: List[str] = field(
        default_factory=lambda: list(DEFAULT_SLOT_COLUMNS))
    inherit_group_column: bool = True               # 合并单元格的值往下继承
    # 跳过"负责人"行。这类表每段第一行是标黄的负责人，序号固定是 1，
    # 而且要点名、要确认其他人到场，多数人不想摊上。
    skip_leader_rows: bool = True
    serial_column_keyword: str = "序号"              # 用哪一列判断"是不是第一行"
    leading_apostrophe: bool = False                # 长数字前加 ' 防止被表格识别成科学计数法

    # --- 读表方式 ---
    # auto: 先试「Ctrl+A 全选 + Ctrl+C 复制」读剪贴板（精确），失败再用 OCR
    # clipboard: 只用剪贴板 ; ocr: 只用 OCR
    read_mode: str = "auto"
    ocr_scale: float = 2.0                          # 表格识别放大倍数，小字号建议 2.0

    # --- 行为 ---
    typing_cps: float = 5.0
    # 长字段（编号/手机号/QQ）用剪贴板粘贴，比逐字打快一个数量级。
    # 名字短，还是逐字打，看起来像人。
    use_paste: bool = True
    paste_threshold: int = 8
    # 整行一次粘贴（用 Tab 分隔，表格会自己拆到各列），比逐格粘快一倍
    paste_row: bool = True
    pause_between_people: List[float] = field(default_factory=lambda: [0.6, 1.6])
    verify_after_fill: bool = True                  # 填完再读一遍确认（慢一点但稳）
    strict_slot: bool = True                        # 想报的时段被抢完了就直接放弃，不随便塞到别的时段
    dry_run: bool = False                           # 只走流程不真的点不真的打字
    debug_dir: str = "debug"

    # --- 人员 ---
    people: List[Person] = field(default_factory=list)

    # ---------------------------------------------------------------- 存取
    @classmethod
    def load(cls, path: str) -> "Config":
        if not os.path.exists(path):
            return cls()
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        return cls.from_dict(raw)

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "Config":
        raw = dict(raw)
        people_raw = raw.pop("people", []) or []
        known = {f for f in cls.__dataclass_fields__}
        data = {k: v for k, v in raw.items() if k in known}
        cfg = cls(**data)
        cfg.people = [Person(**_person_kwargs(p)) for p in people_raw]
        return cfg

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, ensure_ascii=False, indent=2)

    # ---------------------------------------------------------------- 工具
    def active_people(self) -> List[Person]:
        return [p for p in self.people if p.enabled and not p.is_blank()]

    def column_field(self, header_keyword: str) -> Optional[str]:
        for c in self.columns:
            if c.get("header") == header_keyword:
                return c.get("field")
        return None


def _person_kwargs(raw: Dict[str, Any]) -> Dict[str, Any]:
    known = {f for f in Person.__dataclass_fields__}
    return {k: v for k, v in raw.items() if k in known}


def default_path() -> str:
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(here, CONFIG_NAME)
