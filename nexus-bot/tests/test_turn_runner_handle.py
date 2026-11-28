"""turn_runner.handle 的集成链路：真 DB + 真剧本 + 真 drama，只有 LLM 是假的。

覆盖「玩家原话 -> 提议 JSON -> route -> 引擎结算 -> 旁白」整条非战斗回合，
把除真实 DeepSeek HTTP 之外的每一步都钉住。
"""

from __future__ import annotations

import asyncio
import json

import pytest

from core import db, turn_runner
from cyberpunk.dice import ScriptedRoller
from engine import save as SV

GID = "qq:handle"


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    c.execute(
        "INSERT INTO campaigns (id, title, status, scene, scenario, created_at,"
        " updated_at) VALUES (1, '歌剧', 'active', 'a1.hook', 'opera', 'x', 'x')"
    )
    c.execute(
        "INSERT INTO group_sessions (group_id, campaign_id, mode, updated_at)"
        " VALUES (?, 1, 'active', 'x')", (GID,))
    c.execute(
        "INSERT INTO characters (group_id, owner_qq, name, template, stats,"
        " skills, gear, perks, state, created_at, updated_at)"
        " VALUES (?, 'u1', '阿飞', '独狼', ?, ?, '[]', '[]', ?, 'x', 'x')",
        (
            GID,
            json.dumps({"BODY": 8, "REF": 7, "DEX": 6, "WILL": 6,
                        "INT": 5, "TECH": 4, "COOL": 6, "LUCK": 5,
                        "MOVE": 7, "EMP": 5}, ensure_ascii=False),
            json.dumps({"觉察": 6, "闪避": 6}, ensure_ascii=False),
            json.dumps({"hp": 40, "max_hp": 40, "sp": 11, "eb": 500},
                       ensure_ascii=False),
        ),
    )
    c.commit()
    return c


def test_handle_proposes_routes_and_narrates(conn):
    async def propose(system, user):
        return {"verb": "move", "to": "a1.students", "skill": ""}

    async def narrate(system, user):
        return {"narration": "你们赶到了公交站。"}

    reply = asyncio.run(turn_runner.handle(
        conn, GID, "u1", "去公交站",
        proposer=propose, narrator=narrate,
        roller=ScriptedRoller([10], loop=True),
    ))
    assert reply is not None
    assert "a1.students" in reply or "公交站" in reply
    assert SV.open_save(conn, GID).scene() == "a1.students"
