"""赛博组件（义体）条目：中文名、人性损失与检索。

数据源 ``rules/red_core/data/cyberware_hl.json``（书内页 112-115 赛博组件表，
带 ``_meta.source`` 与条目级 ``line`` 溯源）。统一到 RED 后不再读 V3 的
``cp_v3/data/cyberware_zh.json``。
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[2] / "rules" / "red_core" / "data"
HL_FILE = DATA_DIR / "cyberware_hl.json"


@lru_cache(maxsize=1)
def hl_table() -> dict[str, dict]:
    """RED 赛博组件表：中文名 -> {section, facility, hl, hl_dice, cost, line}。"""
    if not HL_FILE.exists():
        return {}
    return dict(json.loads(HL_FILE.read_text(encoding="utf-8")).get("items", {}))


def items() -> dict[str, dict]:
    """统一后的义体表就是 HL 表（保留旧调用点，避免语义漂移）。"""
    return hl_table()


def all_entries() -> list[dict]:
    return [{"zh": name, **meta} for name, meta in hl_table().items()]


def _bare(name: str) -> str:
    """去括注：「赛博义眼（单颗）」->「赛博义眼」。"""
    return (name or "").split("（")[0].split("(")[0].strip()


def get(name: str) -> dict | None:
    """按中文名精确取一件；支持去括注与唯一包含匹配。"""
    want = (name or "").strip()
    if not want:
        return None
    table = hl_table()
    if want in table:
        return {"zh": want, **table[want]}
    bare = _bare(want)
    if bare and bare in table:
        return {"zh": bare, **table[bare]}
    hits = [k for k in table if want in k or k in want]
    if len(hits) == 1:
        return {"zh": hits[0], **table[hits[0]]}
    return None


def search(keyword: str, limit: int = 8) -> list[dict]:
    """按中文名或类别（section）检索。"""
    key = (keyword or "").strip()
    if not key:
        return []
    entries = all_entries()
    exact = [e for e in entries if e["zh"] == key]
    loose = [e for e in entries
             if e not in exact
             and (key in e["zh"] or key in str(e.get("section") or ""))]
    hits = exact + loose
    hits.sort(key=lambda e: (0 if key in e["zh"] else 1, e["zh"]))
    return hits[:limit]


def format_entry(entry: dict) -> str:
    """单行展示：名字 + 类别 + 人性损失 + 费用。"""
    line = "🦾 " + str(entry.get("zh") or "")
    section = str(entry.get("section") or "")
    if section:
        line += "（" + section + "）"
    if entry.get("hl") is not None:
        line += " · 人性损失 " + str(entry["hl"])
    if entry.get("cost") is not None:
        line += " · " + str(entry["cost"]) + " €"
    return line


def markdown_table() -> str:
    rows = ["| 中文名 | 类别 | 人性损失 | 费用 |", "| --- | --- | --- | --- |"]
    for entry in sorted(all_entries(), key=lambda e: e["zh"]):
        rows.append(f"| {entry['zh']} | {entry.get('section', '')} | "
                    f"{entry.get('hl', '')} | {entry.get('cost', '')} |")
    return chr(10).join(rows)


# ---------- 人性损失（HL） ----------
#
# 书内页 112（``rules/red_core/raw/full.txt:9834-9835``）：
#   「HL（人性损失）: 这个装置对你的心理影响有多严重。在角色生成中，人性损失是预设的。
#     在角色生成以后，人性点数损失由预设数字后括号中的骰子决定。」
# 也就是说：建卡时直接扣 ``hl`` 点；游戏里临时加装则改投 ``hl_dice``，扣骰出来的点数。


def hl_of(name: str) -> dict | None:
    """按中文名查 HL。先精确，再去括注，最后唯一包含匹配。"""
    return get(name)


def roll_hl(entry: dict, roller=None) -> int:
    """算出这次安装该扣多少人性。

    * 没有 ``hl_dice``（书里写 ``N/A``）-> 扣 ``hl`` 点（本来就是 0 的时尚装置就是 0）。
    * 有 ``hl_dice`` -> 按骰子表达式投，返回骰出来的点数（书内页 112 的「游戏后安装用法」）。
    """
    from . import dice as _dice  # 延迟导入，避免循环

    if entry is None:
        return 0
    spec = entry.get("hl_dice")
    if not spec:
        return int(entry.get("hl") or 0)
    r = roller or _dice.RandomRoller()
    total = 0
    for part in str(spec).split("+"):
        part = part.strip().lower()
        if "d" not in part:
            total += int(part or 0)
            continue
        head, _, tail = part.partition("d")
        count = int(head or 1)
        divisor = 1
        if "/" in tail:
            tail, _, div = tail.partition("/")
            divisor = max(1, int(div or 1))
        sides = int(tail)
        subtotal = sum(r.roll(sides) for _ in range(max(1, count)))
        total += -(-subtotal // divisor)  # 向上取整（书内页 112 的表头写着「向上取整」）
    return total
