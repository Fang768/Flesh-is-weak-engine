"""core/dm_eyes：旧战斗注入引擎眼睛 + eye_packet 组装。"""

from __future__ import annotations

import json

import pytest

from core import db, dm_eyes


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    c.execute(
        "INSERT INTO campaigns (id, title, status, scene, scenario, created_at,"
        " updated_at) VALUES (1, '歌剧', 'active', 'a1.hook', 'opera', 'x', 'x')"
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
            json.dumps({"BODY": 8, "WILL": 6}, ensure_ascii=False),
            json.dumps({"觉察": 6, "撬锁": 6, "运动": 6}, ensure_ascii=False),
            json.dumps({"hp": 40, "max_hp": 40, "sp": 11, "eb": 500},
                       ensure_ascii=False),
        ),
    )
    c.commit()
    return c


def _start_combat(conn, *, modifiers=(), hp=25, max_hp=40, sp=11):
    conn.execute(
        "INSERT INTO combats (group_id, campaign_id, scene, round, turn_index,"
        " active, factions, labels, modifiers, net, map, covers, created_at,"
        " updated_at)"
        " VALUES ('qq:1', 1, 'a1.opera', 2, 0, 1, '{}', '{}', ?, '{}', '',"
        " '{}', 'x', 'x')",
        (json.dumps(list(modifiers), ensure_ascii=False),),
    )
    conn.execute(
        "INSERT INTO combatants (group_id, owner_qq, name, side, initiative,"
        " hp, max_hp, sp, sp_wear, damage, dead, script, stat, escaped,"
        " actor_id, fate, withdraw_at, x, y)"
        " VALUES ('qq:1', 'u1', '阿飞', 'pc', 12, ?, ?, ?, 0, '', 0, '{}',"
        " '{}', 0, '', '', 0, 1, 1)",
        (hp, max_hp, sp),
    )
    conn.commit()


def test_packet_when_no_combat(conn):
    packet = dm_eyes.packet(conn, "qq:1")
    assert packet is not None and packet["ok"] is True
    assert packet["scene"]["id"] == "a1.hook"
    assert packet["fight"] is None
    assert packet["party"][0]["name"] == "阿飞"


def test_combat_live_values_are_injected(conn):
    _start_combat(conn, hp=25)
    eyes = dm_eyes.build(conn, "qq:1")
    got = eyes.self("u1")
    assert got["ok"] is True
    assert got["card"]["hp"] == 25
    assert got["card"]["sp_eff"] == 11
    assert got["card"]["in_combat"] is True

    packet = eyes.eye_packet()
    fight = packet["fight"]
    assert fight["round"] == 2
    assert fight["combatants"][0]["hp"] == 25


def test_env_modifier_is_injected(conn):
    _start_combat(conn, modifiers=[{
        "value": -4, "rounds": "1-3", "label": "尖叫声",
    }])
    eyes = dm_eyes.build(conn, "qq:1")
    got = eyes.mods("觉察", "u1")
    assert got["ok"] is True
    assert any(a.get("value") == -4 for a in got["adds"])
