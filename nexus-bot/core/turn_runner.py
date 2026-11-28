"""自然语言回合路由：规则先分流，LLM 只提议/旁白，程序定数。

这一层不碰 QQ 适配器；QQ 网关把玩家的话传进来，这里产出回复。所有数值判定
走 engine/drama 和旧 core/combat，LLM 只输出受约束的 JSON 提议和旁白。
"""

from __future__ import annotations

import json
from dataclasses import dataclass


PROPOSE_SYSTEM = """你是赛博朋克跑团机器人的「意图解析器」。玩家说完一句话，你只判断他想做什么。

只输出一个 JSON 对象，字段固定为：
{"verb": "act|talk|move", "action": "动作id或空", "npc": "npc_id或空", "topic": "话题id或空", "to": "场景id或空", "skill": "技能名或空"}

硬规则：
1. 动作、NPC 话题、可去场景必须从给你的目录里**原样**选，选不出就填空字符串。
2. verb 只有三种：做剧本动作用 act，和 NPC 说话用 talk，换场用 move。
3. skill 必须从「可用技能」列表里原样选一个；没有就填空字符串。
4. 不许写数值、不许判定成败、不许编造场景 id / 动作 id / npc id。
5. 只输出 JSON 对象，不要任何解释文字。
"""

NARRATE_SYSTEM = """你是赛博朋克跑团的旁白。给定「已经发生的事实」，写成 1–3 句中文旁白。

硬规则：
1. 不许改数字、不改成败、不新增奖励或代价。
2. 不出现骰点、DV、系统术语。
3. 不替玩家决定下一步；结尾留一个具体的感官细节。
4. 只输出 JSON：{"narration": "旁白正文"}，不要额外字段。
"""


@dataclass
class Proposal:
    verb: str = "act"
    action: str = ""
    npc: str = ""
    topic: str = ""
    to: str = ""
    skill: str = ""

    @classmethod
    def parse(cls, raw: dict) -> "Proposal":
        verb = str((raw or {}).get("verb") or "act").strip().lower()
        if verb not in ("act", "talk", "move"):
            verb = "act"
        return cls(
            verb=verb,
            action=str((raw or {}).get("action") or "").strip(),
            npc=str((raw or {}).get("npc") or "").strip(),
            topic=str((raw or {}).get("topic") or "").strip(),
            to=str((raw or {}).get("to") or "").strip(),
            skill=str((raw or {}).get("skill") or "").strip(),
        )

    def describe(self) -> str:
        if self.verb == "move":
            return "move:" + (self.to or "?")
        if self.verb == "talk":
            return "talk:" + self.npc + "/" + self.topic
        return "act:" + (self.action or "?")


def route(drama, proposal: Proposal):
    """把 LLM 提议映射到 drama 的三个动词。程序在这里校验目录，不信任 LLM。"""
    if proposal.verb == "move":
        if proposal.to and proposal.to in _zones(drama):
            return drama.zone_turn(proposal.to)
        return drama.move(proposal.to, skill=proposal.skill)
    if proposal.verb == "talk":
        return drama.talk(proposal.npc, proposal.topic, skill=proposal.skill)
    return drama.act(proposal.action, skill=proposal.skill)


def proposal_prompt(drama) -> dict:
    """把 drama 当前目录拼成给 LLM 的提议输入（结构化，不是中文句子）。"""
    p = drama.prompt()
    return {
        "scene": p["scene"],
        "scene_name": p["scene_name"],
        "scene_text": p["scene_text"],
        "goal": p["goal"],
        "exits": [e["to"] for e in p["exits"]],
        "actions": [a["id"] for a in p["actions"]],
        "interactables": [i["id"] for i in p["interactables"]],
        "zones": list(p.get("zones") or []),
        "pending_triggers": [t["trigger_id"] for t in p["pending_triggers"]],
    }


def _zones(drama) -> set:
    try:
        return set((drama.prompt().get("zones") or []) if hasattr(
            drama, "prompt") else [])
    except Exception:  # noqa: BLE001 没有 prompt 就当没有 zones
        return set()


_HACK_WORDS = ("黑入", "接管", "切断电缆", "断开电缆", "黑炮塔", "关掉炮塔")


def combat_turn(conn, group_id: str, user_id: str, text: str, *,
                roller=None) -> str:
    """战斗内：按规则路由到旧 core.combat，不再走 LLM 提议。"""
    from core import battle_machine
    from core import combat as C

    bm = battle_machine.BattleMachine(conn, group_id, roller=roller)
    if C.looks_like_attack(text):
        target, skill = C.parse_attack_arg(text)
        return bm.player_act(user_id, "attack", target=target, skill=skill)["text"]
    if C.looks_like_suppression(text):
        return bm.player_act(user_id, "suppress")["text"]
    if C.looks_like_grenade(text):
        return bm.player_act(user_id, "grenade", text=text)["text"]
    if any(w in text for w in _HACK_WORDS):
        return bm.player_act(user_id, "hack", text=text)["text"]
    return bm.player_act(user_id, "act", text=text)["text"]


async def run_turn(drama, text: str, *, proposer, narrator):
    """非战斗一回合：LLM 提议 -> route -> 程序定数 -> LLM 旁白。

    返回 (回复文本, TurnResult)。handle 需要拿 TurnResult 判断是否刚把
    战斗交接出去，好立刻开打。
    """
    user = json.dumps(
        {"text": text, "directory": proposal_prompt(drama)},
        ensure_ascii=False,
    )
    try:
        raw = await proposer(PROPOSE_SYSTEM, user)
    except Exception as exc:  # noqa: BLE001 模型挂了只回程序行，不让整条链路崩
        return "（意图解析失败：" + str(exc) + "）", None
    prop = Proposal.parse(raw)
    result = route(drama, prop)
    if not result.ok:
        return result.describe(), result

    facts = json.dumps({
        "action": result.action,
        "outcome": result.describe(),
        "moved_to": result.moved_to,
        "scene": result.scene,
    }, ensure_ascii=False)
    try:
        raw = await narrator(NARRATE_SYSTEM, facts)
        if isinstance(raw, dict):
            narration = str(raw.get("narration") or "").strip()
        else:
            narration = str(raw or "").strip()
    except Exception:  # noqa: BLE001 旁白失败只丢旁白，不改数值
        narration = ""
    reply = (result.describe() + ("\n" + narration if narration else "")).strip()
    return reply, result


async def resolve_turn(drama, text: str, *, proposer, narrator) -> str:
    """非战斗：run_turn 的字符串版，测试与旧调用点用。"""
    reply, _ = await run_turn(drama, text, proposer=proposer, narrator=narrator)
    return reply


async def handle(conn, group_id: str, user_id: str, text: str, *,
                 roller=None, proposer=None, narrator=None) -> str | None:
    """回合入口：战斗内走规则路由，非战斗走 LLM 提议。没开团返回 None。"""
    from core import battle_machine, dm_eyes, llm
    from engine import drama as D

    proposer = proposer or llm.complete_json
    narrator = narrator or llm.complete_text
    eyes = dm_eyes.build(conn, group_id)
    if eyes is None:
        return None

    fight = _active_fight(conn, group_id)
    drama = D.Drama(eyes.story, eyes.save, roller=roller)
    if fight is not None:
        bm = battle_machine.BattleMachine(conn, group_id, roller=roller)
        kind, target, skill = _classify_combat(text)
        res = bm.player_act(user_id, kind, target=target, skill=skill,
                            text=text,
                            emit=lambda _e, p: _consume_combat_event(drama, bm, p))
        reply = res["text"]
        if res["over"]:
            moved = drama.advance_battle()
            reply = (reply or "") + "\n" + moved.describe()
        return reply
    reply, result = await run_turn(drama, text, proposer=proposer,
                                   narrator=narrator)
    if result is not None and result.ok and _battle_entered(result):
        start = battle_machine.start_current(
            conn, group_id, campaign_id=eyes.save.campaign_id,
            scene=eyes.save.scene())
        reply = (reply or "") + "\n" + start
    return reply


def _active_fight(conn, group_id: str):
    from core import combat as C

    return C.active(conn, group_id)


def _classify_combat(text: str):
    """把战斗中的一句话分类成 (kind, target, skill)。"""
    from core import combat as C

    if C.looks_like_attack(text):
        target, skill = C.parse_attack_arg(text)
        return "attack", target, skill
    if C.looks_like_suppression(text):
        return "suppress", "", None
    if C.looks_like_grenade(text):
        return "grenade", text, None
    if any(w in text for w in _HACK_WORDS):
        return "hack", text, None
    return "act", text, None


def _consume_combat_event(drama, battle, event):
    """把战斗快照喂给触发器，并执行触发器里的 battle join。"""
    outcome = drama.emit("combat_event", event)
    for report in getattr(outcome, "reports", []) or []:
        for step in getattr(report, "steps", []) or []:
            if getattr(step, "op", "") == "battle" and \
                    (step.data or {}).get("actor"):
                battle.join(str(step.data["actor"]))
    return outcome


def _battle_entered(result) -> bool:
    """这次动作（含触发器）是否刚把战斗交接出去（battle enter）。"""
    reports = []
    if getattr(result, "report", None) is not None:
        reports.append(result.report)
    for outcome in getattr(result, "triggers", []) or []:
        reports.extend(getattr(outcome, "reports", []) or [])
    for report in reports:
        for step in getattr(report, "steps", []) or []:
            if getattr(step, "op", "") == "battle" and \
                    (step.data or {}).get("scene"):
                return True
    return False
