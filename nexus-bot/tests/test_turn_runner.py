"""core/turn_runner：LLM 提议的解析与三动词路由。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from core import turn_runner as TR


class _StubDrama:
    def move(self, to, skill=""):
        return ("move", to, skill)

    def talk(self, npc, topic, skill=""):
        return ("talk", npc, topic, skill)

    def act(self, action, skill=""):
        return ("act", action, skill)


def test_proposal_parse_normalizes_fields():
    p = TR.Proposal.parse({
        "verb": "talk", "npc": "student", "topic": "论文", "skill": "察言观色",
    })
    assert p.verb == "talk"
    assert p.npc == "student" and p.topic == "论文"
    assert p.skill == "察言观色"


def test_proposal_parse_rejects_unknown_verb():
    p = TR.Proposal.parse({"verb": "teleport", "to": "s2"})
    assert p.verb == "act"


def test_route_maps_act_talk_move():
    drama = _StubDrama()
    assert TR.route(drama, TR.Proposal(verb="move", to="s2", skill="觉察")) == \
        ("move", "s2", "觉察")
    assert TR.route(drama, TR.Proposal(
        verb="talk", npc="student", topic="论文")) == ("talk", "student", "论文", "")
    assert TR.route(drama, TR.Proposal(
        verb="act", action="buy_ticket", skill="交易")) == ("act", "buy_ticket", "交易")


class _TurnDrama:
    def prompt(self):
        return {
            "scene": "s1", "scene_name": "起点", "scene_text": "", "goal": "",
            "exits": [{"to": "s2", "label": "出口", "when": "always"}],
            "actions": [], "interactables": [], "pending_triggers": [],
        }

    def move(self, to, skill=""):
        return SimpleNamespace(
            ok=True, action="move:" + to, describe=lambda: "前往" + to,
            moved_to=to, scene=to)


def test_resolve_turn_proposes_routes_and_narrates():
    async def propose(system, user):
        return {"verb": "move", "to": "s2", "skill": ""}

    async def narrate(system, user):
        return {"narration": "你沿着出口走去。"}

    reply = asyncio.run(TR.resolve_turn(
        _TurnDrama(), "去 s2", proposer=propose, narrator=narrate))
    assert "前往s2" in reply
    assert "你沿着出口走去" in reply


def test_resolve_turn_accepts_plain_text_narrator():
    """真实 llm.complete_text 返回字符串，不是 dict。"""
    async def propose(system, user):
        return {"verb": "move", "to": "s2", "skill": ""}

    async def narrate(system, user):
        return "你沿着出口走去。"

    reply = asyncio.run(TR.resolve_turn(
        _TurnDrama(), "去 s2", proposer=propose, narrator=narrate))
    assert "前往s2" in reply
    assert "你沿着出口走去" in reply


class _ZoneDrama:
    def prompt(self):
        return {"zones": ["approach_altar"]}

    def zone_turn(self, zone):
        return ("zone", zone)

    def move(self, to, skill=""):
        return ("move", to, skill)


def test_route_move_to_zone_emits_zone():
    assert TR.route(_ZoneDrama(), TR.Proposal(
        verb="move", to="approach_altar")) == ("zone", "approach_altar")
    assert TR.route(_ZoneDrama(), TR.Proposal(
        verb="move", to="s2")) == ("move", "s2", "")
