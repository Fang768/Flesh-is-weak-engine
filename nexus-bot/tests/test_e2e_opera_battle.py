"""端到端（确定性主线）：真角色卡 + 真剧本遭遇 + 真战斗规则。

只固定战斗结果推进的「主线」，不在这里穷举所有战斗分支（那些由
test_combat* / test_join_when 覆盖）。链路：

    a3.chapel 靠近祭坛 → 触发器 battle enter → 真开打 → 炮塔全灭
    → 鲁思文入场 → 鲁思文倒下 → result=won → drama 推进到 a3.ending
"""

from __future__ import annotations

import pytest

from core import battle_machine, combat, db, roster, turn_runner
from cyberpunk.dice import ScriptedRoller
from engine import drama as D
from engine import save as SV
from engine import story as S

GID = "qq:E2E"
CAMP = 1


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    c.execute(
        "INSERT INTO campaigns (id, title, status, scene, scenario, created_at,"
        " updated_at) VALUES (1, '歌剧', 'active', 'a3.chapel', 'opera', 'x', 'x')"
    )
    c.execute(
        "INSERT INTO group_sessions (group_id, campaign_id, mode, updated_at)"
        " VALUES (?, 1, 'active', 'x')", (GID,))
    roster.save(c, GID, "u1", roster.build(template="独狼", name="阿飞"))
    c.commit()
    return c


def _turret(fight):
    return next(c for c in fight.combatants if "炮塔" in c.name)


def _russwin(fight):
    return next(c for c in fight.combatants if "鲁思文" in c.name)


def test_opera_chapel_trigger_to_ending(conn):
    story = S.compile_story("opera")
    save = SV.open_save(conn, GID)
    drama = D.Drama(story, save, roller=ScriptedRoller([10], loop=True))

    # 1) 触发器把战斗交给状态机
    outcome = drama.zone("approach_altar")
    assert outcome.ran == ["altar_turrets"]
    battle_step = next(
        s for report in outcome.reports for s in report.steps if s.op == "battle")
    assert battle_step.data["scene"] == "a3.chapel"

    # 2) 真开打：真实铺场（炮塔在场，鲁思文等待增援）
    battle_machine.start_current(
        conn, GID, campaign_id=CAMP, scene="a3.chapel")
    fight = combat.active(conn, GID)
    assert fight is not None
    assert combat.present(fight, _turret(fight))
    assert not combat.present(fight, _russwin(fight))

    # 3) 炮塔全灭 -> 触发器让鲁思文入场，战斗不结束
    for c in fight.combatants:
        if "炮塔" in c.name:
            c.hp = 0
    combat._save(conn, fight)      # 落库，让 combat_event 读到炮塔全灭
    lines: list = []
    combat._check_over(fight, lines)
    assert fight.active
    assert not combat.present(fight, _russwin(fight))

    bm = battle_machine.BattleMachine(conn, GID)
    turn_runner._consume_combat_event(drama, bm, bm.combat_event())
    fight = combat.active(conn, GID)
    assert combat.present(fight, _russwin(fight))

    # 4) 鲁思文倒下 -> 胜 -> 剧情沿 battle:won 推进
    for c in fight.combatants:
        if c.side != "pc":
            c.hp = 0
    combat._check_over(fight, lines)
    combat._save(conn, fight)      # 把终局状态落库，供 result() 重读
    assert battle_machine.result(conn, GID) == "won"
    assert save.battle_result() == "won"

    moved = drama.advance_battle()
    assert moved.ok and moved.moved_to == "a3.ending"
    assert save.scene() == "a3.ending"
