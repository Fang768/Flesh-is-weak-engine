"""《歌剧院之夜》战斗数据与网行：a3 铺场、炮塔/鲁思文同场、黑入控制节点。"""

import pytest

from core import combat, db, roster, story
from core.session import Gate
from cyberpunk import dice


@pytest.fixture()
def opera():
    c = db.connect(":memory:")
    gate = Gate(c)
    camp = gate.start_new("g1", "歌剧院之夜", scenario="opera")
    gate.resume("g1")
    _card = roster.build(template="独狼", name="肆拾")
    _card.setdefault("state", {})["cyber"] = ["交互接口"]  # 网行前置
    roster.save(c, "g1", "u1", _card)
    yield c, gate, camp
    c.close()


def test_a3_encounters_fixed(opera):
    data = story.load("opera")
    entry = data["scenes"]["a3.entry"]["encounter"]
    assert entry["on_win"] == "a3.hall"
    assert entry["on_lose"] == "ending:opera_dead"
    assert [g.get("ref") for g in entry["groups"] if g.get("ref")] == [
        "opera_clown", "opera_monk"]
    assert any(str(g.get("count", "")).startswith("=pc-2") for g in entry["groups"])

    # 炮塔与鲁思文是同一场：鲁思文改为触发器驱动，炮塔全毁才入场
    church = data["scenes"]["a3.chapel"]["encounter"]
    assert church["groups"][0]["enemy"] == "自动炮塔"
    assert church["groups"][0]["count"] == 2
    assert church["groups"][1]["enemy"] == "鲁思文勋爵"
    assert church["groups"][1]["script"] == {"join": "manual"}
    triggers = data["scenes"]["a3.chapel"].get("triggers") or []
    join_trigger = next(t for t in triggers if t.get("id") == "russwin_joins")
    assert join_trigger["event"] == "combat_event"
    assert join_trigger["match"] == {"all_dead": "自动炮塔"}
    assert {"op": "battle", "action": "join", "actor": "鲁思文勋爵"} in \
        join_trigger["steps"]
    assert church["on_win"] == "a3.ending"
    assert church["on_lose"] == "ending:opera_dead"
    assert "a3.boss" not in data["scenes"]
    assert data["scenes"]["a1.opera"]["encounter"]["on_lose"] == "ending:opera_dead"


def test_net_access_then_control_stops_turrets(opera):
    c, gate, camp = opera
    gate.set_scene(camp.id, "a3.chapel")
    # 两波同场：炮塔 + 等炮塔全毁才入场的鲁思文（原文 :102）
    combat.start(
        c, "g1", campaign_id=camp.id, scene="a3.chapel",
        enemies=[
            {"name": "自动炮塔", "count": 2, "faction": "turret"},
            {"name": "鲁思文勋爵", "count": 1, "faction": "russwin",
             "script": {"join_when": {"all_dead": "自动炮塔"}}},
        ], roller=dice.RandomRoller(),
    )
    first = combat.net_action(c, "g1", "u1", "接入接线盒",
                              roller=dice.ScriptedRoller([10]))
    assert "接入成功" in first
    connected = combat.load(c, "g1").net["u1"]
    assert connected["connected"] is True

    second = combat.net_action(c, "g1", "u1", "切断电缆",
                               roller=dice.ScriptedRoller([10]))
    assert "熄火停机" in second
    # 炮塔停了**不等于**打赢：鲁思文是同一场的第二波（原文 :102）
    fight = combat.load(c, "g1")
    boss = next(x for x in fight.combatants if "鲁思文" in x.name)
    assert combat.present(fight, boss), "炮塔停火后鲁思文入场"
    assert fight.active, "鲁思文还站着，战斗没结束"


def test_hack_ignores_other_text(opera):
    c, gate, camp = opera
    gate.set_scene(camp.id, "a3.chapel")
    combat.start(
        c, "g1", campaign_id=camp.id, scene="a3.chapel",
        enemies=(("自动炮塔", 1),), roller=dice.RandomRoller(),
    )
    assert combat.net_action(c, "g1", "u1", "我看看四周") is None
