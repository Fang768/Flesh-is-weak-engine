"""gear 列表的读口径：库里既有裸字符串，也有引擎写的 dict 物品。

引擎的 ``ops.grant`` 会给剧情道具写 ``{name, kind, ...}`` dict（演出票、木桩、
人头），而旧商店/角色卡一直把 gear 当字符串列表。任何按名字查/增/删/展示的
地方都走这里，避免 ``str(dict)`` 把装备读坏。
"""

from __future__ import annotations


def entry_name(entry) -> str:
    if isinstance(entry, dict):
        return str(entry.get("name") or "").strip()
    return str(entry or "").strip()


def names(gear) -> list:
    out = []
    for entry in gear or []:
        name = entry_name(entry)
        if name and name not in out:
            out.append(name)
    return out


def has(gear, name: str) -> bool:
    want = str(name or "").strip()
    return bool(want) and any(entry_name(e) == want for e in gear or [])


def remove(gear, name: str):
    want = str(name or "").strip()
    return [e for e in gear or [] if entry_name(e) != want]
