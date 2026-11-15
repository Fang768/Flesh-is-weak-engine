"""术语/技能名归一：统一到 Cyberpunk RED 核心书。

RED 是中文键，不再维护英文映射。属性中文名来自 ``stats.STAT_ZH``，
技能归一/关联属性统一走 ``skills.py``（``rules/red_core/data/skills.json``）。
本模块只保留旧调用点，避免上游大规模改名。
"""

from __future__ import annotations

from . import skills as _skills
from .stats import STAT_ZH

#: 属性中文口语别名（只保留 RED 口径，不再收 V3 的 STR/CON）
STAT_ALIASES = {"酷": "COOL", "身体": "BODY"}


def stats_en_to_zh() -> dict[str, str]:
    """属性代码 -> 中文名（RED 十属性）。"""
    return dict(STAT_ZH)


def resolve_skill(text: str) -> str | None:
    """玩家输入（中文/别名/片段）-> RED 正典技能名；认不出返回 None。"""
    raw = (text or "").strip()
    if not raw:
        return None
    canon = _skills.canonical(raw)
    if canon and canon in _skills.skill_table():
        return canon
    hits = [k for k in _skills.skill_table() if raw in k or k in raw]
    if len(hits) == 1:
        return hits[0]
    return None


def to_zh(name: str) -> str:
    """中文技能名归一到 RED 正典；认不出就原样返回。"""
    text = (name or "").strip()
    if not text:
        return ""
    canon = _skills.canonical(text)
    return canon if canon in _skills.skill_table() else text


def normalize_template_skill(raw: str) -> str:
    """模板/别名技能名 -> RED 正典中文名；认不出原样返回。"""
    return to_zh(raw)


def stat_of(skill_zh_name: str) -> str | None:
    return _skills.stat_of(skill_zh_name)


def category_of(skill_zh_name: str) -> str | None:
    return _skills.category_of(skill_zh_name)


def stat_code(text: str) -> str | None:
    """中文/英文属性写法 -> 属性代码。"""
    key = (text or "").strip()
    if not key:
        return None
    up = key.upper()
    if up in STAT_ZH:
        return up
    if key in STAT_ALIASES:
        return STAT_ALIASES[key]
    for code, zh in STAT_ZH.items():
        if key == zh or key in zh:
            return code
    return None
