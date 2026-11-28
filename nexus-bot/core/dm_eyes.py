"""把旧战斗接进引擎的眼睛。

引擎自身不 import core/；战斗实时值（血、弹、位置、环境修正、地图）都在
`core/combat` 里。这个模块是唯一的胶水：读旧战斗，注入 `Eyes` 的回调，再给出
`eye_packet()`。战斗状态机以后单独重做时，只改这里，不影响引擎。
"""

from __future__ import annotations

import sqlite3

from core import combat as combat_mod
from engine import eyes as E
from engine import save as SV
from engine import story as S


def build(conn: sqlite3.Connection, group_id: str):
    """给一个群装配带战斗注入的 Eyes；没开团返回 None。"""
    save = SV.open_save(conn, str(group_id))
    if save is None:
        return None
    row = conn.execute(
        "SELECT scenario FROM campaigns WHERE id = ?",
        (int(save.campaign_id),),
    ).fetchone()
    scenario = str(row["scenario"] or "demo") if row else "demo"
    try:
        story = S.compile_story(scenario)
    except S.StoryError:
        story = S.compile_story("demo")
    return E.Eyes(
        save=save,
        story=story,
        live=lambda owner: _live(conn, group_id, owner),
        live_all=lambda: _live_all(conn, group_id),
        map_view=lambda: _map_view(conn, group_id),
        fight_view=lambda: _fight_view(conn, group_id),
        env_mod=lambda skill: _env_mod(conn, group_id),
        helper_mod=None,
        actors_view=None,
    )


def packet(conn: sqlite3.Connection, group_id: str) -> dict | None:
    """一次拿全 DM 上下文；没开团返回 None。"""
    eyes = build(conn, group_id)
    return eyes.eye_packet() if eyes is not None else None


# -- 旧战斗 -> 眼睛回调 ------------------------------------------------


def _active(conn, group_id):
    return combat_mod.active(conn, group_id)


def _live(conn, group_id, owner_qq):
    combat = _active(conn, group_id)
    if combat is None:
        return None
    for c in combat.combatants:
        if c.side == "pc" and c.owner_qq == str(owner_qq):
            return _snapshot(combat, c)
    return None


def _live_all(conn, group_id):
    combat = _active(conn, group_id)
    if combat is None:
        return []
    out = []
    for c in combat.combatants:
        snap = _snapshot(combat, c)
        snap["name"] = c.name
        snap["side"] = c.side
        out.append(snap)
    return out


def _snapshot(combat, c) -> dict:
    slot = combat_mod._slots(combat).get(c.owner_qq)  # noqa: SLF001
    if slot is None:
        actions_left = 2
    else:
        actions_left = (0 if slot.move else 1) + (0 if slot.action else 1)
    wound = int(c.wound or 0) or max(1, -(-int(c.max_hp or 0) // 2))
    return {
        "hp": int(c.hp),
        "max_hp": int(c.max_hp),
        "sp": int(c.sp),
        "sp_eff": int(c.effective_sp),
        "wound": wound,
        "mortal": bool(c.mortal),
        "crits": _rich_crits(c.crits),
        "penalty": int(c.wound_penalty),
        "range_m": int(c.range_m),
        "ammo": int(c.ammo),
        "mag": int(c.mag),
        "ammo_type": str(c.ammo_type or ""),
        "dead": bool(c.dead),
        "escaped": bool(c.escaped),
        "initiative": int(c.initiative),
        "x": int(c.x),
        "y": int(c.y),
        "actions_left": int(actions_left),
    }


def _rich_crits(keys) -> list:
    out = []
    try:
        from cyberpunk.crit import BY_KEY

        for key in keys:
            inj = BY_KEY.get(str(key))
            if inj is None:
                out.append({"key": str(key), "zh": "", "penalty": {},
                            "no_dodge": False, "src": "combat"})
                continue
            out.append({
                "key": inj.key,
                "zh": inj.zh,
                "penalty": {
                    "action": inj.action_penalty,
                    "ranged": inj.ranged_penalty,
                    "melee": inj.melee_penalty,
                    "move": inj.move_penalty,
                    "visual": inj.visual_penalty,
                    "hearing": inj.hearing_penalty,
                    "speak": inj.speak_penalty,
                },
                "no_dodge": bool(inj.no_dodge),
                "src": "full.txt:15733-15930",
            })
    except Exception:  # noqa: BLE001
        out = [{"key": str(k), "zh": "", "penalty": {}, "no_dodge": False,
                "src": "combat"} for k in keys]
    return out


def _map_view(conn, group_id):
    combat = combat_mod.load(conn, group_id)
    if combat is not None and combat.active and combat.map_id:
        game = combat_mod._map_for(combat)  # noqa: SLF001
    else:
        scene = combat_mod._scene_data(conn, group_id)  # noqa: SLF001
        game = combat_mod._map_for_id(str(scene.get("map") or ""))
    if game is None:
        return None
    return {"text": combat_mod.map_text(conn, group_id)}


def _fight_view(conn, group_id):
    combat = combat_mod.load(conn, group_id)
    if combat is None or not combat.active:
        return None
    order = combat.order
    cur = combat.current
    return {
        "round": int(combat.round),
        "turn_index": int(combat.turn_index),
        "current": (
            {"owner_qq": cur.owner_qq, "name": cur.name, "side": cur.side}
            if cur is not None else None
        ),
        "combatants": [
            {
                "owner_qq": c.owner_qq,
                "name": c.name,
                "side": c.side,
                "hp": int(c.hp),
                "max_hp": int(c.max_hp),
                "sp_eff": int(c.effective_sp),
                "initiative": int(c.initiative),
                "dead": bool(c.dead),
                "escaped": bool(c.escaped),
                "x": int(c.x),
                "y": int(c.y),
            }
            for c in order
        ],
        "modifiers": combat_mod.modifier_summary(combat) or "",
    }


def _env_mod(conn, group_id) -> list:
    combat = combat_mod.load(conn, group_id)
    if combat is None or not combat.active:
        return []
    out = []
    for entry in combat_mod.modifiers_for(combat, None):
        if not combat_mod._scope_all(entry):  # noqa: SLF001
            continue
        out.append({
            "value": int(entry.get("value") or 0),
            "why": str(entry.get("label") or entry.get("id") or "环境修正"),
            "src": "encounter.modifiers",
        })
    return out
