"""gear 统一读口径：裸字符串与引擎 dict 物品共存时不读坏。"""

from __future__ import annotations

import json

from core import db, gear, roster


def test_names_and_has_handle_mixed_entries():
    mixed = [
        "中型手枪",
        {"name": "演出票", "kind": "quest", "source": "story"},
    ]
    assert gear.names(mixed) == ["中型手枪", "演出票"]
    assert gear.has(mixed, "演出票")
    assert not gear.has(mixed, "木桩")


def test_remove_preserves_dict_entries():
    mixed = [
        "中型手枪",
        {"name": "演出票", "kind": "quest", "source": "story"},
    ]
    kept = gear.remove(mixed, "中型手枪")
    assert kept == [{"name": "演出票", "kind": "quest", "source": "story"}]


def test_roster_remove_gear_keeps_quest_dict():
    conn = db.connect(":memory:")
    conn.execute(
        "INSERT INTO characters (group_id, owner_qq, name, template, stats,"
        " skills, gear, perks, state, created_at, updated_at)"
        " VALUES ('qq:1', 'u1', '阿飞', '独狼', '{}', '{}', ?, '[]', '{}',"
        " 'x', 'x')",
        (json.dumps([
            "中型手枪",
            {"name": "演出票", "kind": "quest", "source": "story"},
        ], ensure_ascii=False),),
    )
    conn.commit()
    assert roster.remove_gear(conn, "qq:1", "u1", "中型手枪") is True
    card = roster.get(conn, "qq:1", "u1")
    assert gear.names(card["gear"]) == ["演出票"]
    assert card["gear"][0] == {
        "name": "演出票", "kind": "quest", "source": "story",
    }
