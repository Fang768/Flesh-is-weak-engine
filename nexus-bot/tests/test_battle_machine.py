"""core/battle_machine：战斗生命周期外壳的两条缝。"""

from __future__ import annotations

import json

import pytest

from core import battle_machine, combat, db
from cyberpunk.dice import ScriptedRoller
from engine import save as SV


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    c.execute(
        "INSERT INTO campaigns (id, title, status, scene, scenario, created_at,"
        " updated_at) VALUES (1, '歌剧', 'active', 'a1.opera', 'opera', 'x', 'x')"
    )
    c.execute(
        "INSERT INTO group_sessions (group_id, campaign_id, mode, updated_at)"
        " VALUES ('qq:1', 1, 'active', 'x')"
    )
    c.execute(
        "INSERT INTO characters (group_id, owner_qq, name, template, stats,"
        " skills, gear, perks, state, created_at, updated_at)"
        " VALUES ('qq:1', 'u1', '阿飞', '独狼', ?, ?, '[]', '[]', ?, 'x', 'x')",
        (
            json.dumps({"BODY": 8, "REF": 7, "DEX": 6, "WILL": 6,
                        "INT": 5, "TECH": 4, "COOL": 6, "LUCK": 5,
                        "MOVE": 7, "EMP": 5}, ensure_ascii=False),
            json.dumps({"觉察": 6, "闪避": 6, "手枪": 4}, ensure_ascii=False),
            json.dumps({"hp": 40, "max_hp": 40, "sp": 11, "eb": 500},
                       ensure_ascii=False),
        ),
    )
    c.commit()
    return c


def test_result_is_empty_when_no_combat(conn):
    assert battle_machine.result(conn, "qq:1") == ""


def test_result_writes_battle_result_and_finish_clears(conn):
    combat.start(conn, "qq:1", enemies=(("打手", 1),))
    assert battle_machine.result(conn, "qq:1") == ""      # 还没打完

    conn.execute("UPDATE combats SET active = 0 WHERE group_id = 'qq:1'")
    conn.execute(
        "UPDATE combatants SET dead = 1 WHERE group_id = 'qq:1' AND side = 'enemy'")
    conn.commit()

    assert battle_machine.result(conn, "qq:1") == "won"
    save = SV.open_save(conn, "qq:1")
    assert save is not None and save.battle_result() == "won"

    battle_machine.finish(conn, "qq:1")
    assert combat.load(conn, "qq:1") is None


def test_view_and_combat_event(conn):
    combat.start(conn, "qq:1", enemies=(("打手", 1),),
                 roller=ScriptedRoller([5], loop=True))
    m = battle_machine.BattleMachine(conn, "qq:1")
    view = m.view()
    assert view.state == "in_combat"
    assert view.round == 1
    assert any(c["side"] == "enemy" for c in view.combatants)
    event = m.combat_event()
    assert event["round"] == 1
    assert event["alive"] and not event["dead"]


def test_leave_with_explicit_result_clears(conn):
    combat.start(conn, "qq:1", enemies=(("打手", 1),),
                 roller=ScriptedRoller([5], loop=True))
    m = battle_machine.BattleMachine(conn, "qq:1")
    assert m.leave("won") == {"ok": True, "result": "won"}
    assert combat.load(conn, "qq:1") is None


def test_join_pulls_pending_actor_in(conn):
    combat.start(conn, "qq:1", enemies=[
        {"name": "自动炮塔", "count": 2, "faction": "turret"},
        {"name": "鲁思文勋爵", "count": 1, "faction": "russwin",
         "script": {"join_when": {"all_dead": "自动炮塔"}}},
    ], roller=ScriptedRoller([5], loop=True))
    m = battle_machine.BattleMachine(conn, "qq:1")
    fight = combat.active(conn, "qq:1")
    boss = next(c for c in fight.combatants if "鲁思文" in c.name)
    assert not combat.present(fight, boss)

    assert m.join("鲁思文勋爵")["ok"] is True
    fight = combat.active(conn, "qq:1")
    boss = next(c for c in fight.combatants if "鲁思文" in c.name)
    assert combat.present(fight, boss)
