"""剧情状态机：给 DM 拼提示词，并提供三个通用动词（act / talk / move）。

眼睛只读、手写状态、LLM 做决定：

* ``prompt()`` / ``prompt_text()`` —— 把当前场景、目标、可走边、可做动作、
  待触发内容拼成 DM/LLM 的输入；
* ``act`` —— 执行一个复杂动作；
* ``talk`` —— 执行一个 NPC 话题；
* ``move`` —— 沿一条出口换场。

这三个动词不解析玩家原话、不编造数值；所有状态变化都走通用 Action 步骤。
战斗只做交接：``battle enter`` 返回遭遇单，真正的结算仍归战斗状态机。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .action import Executor
from .conditions import Context
from .save import Save
from .story import Story
from .triggers import TriggerOutcome, TriggerRuntime


@dataclass
class TurnResult:
    """一次剧情动作的回执。"""

    ok: bool
    action: str = ""
    reason: str = ""
    report: object = None
    moved_to: str = ""
    scene: str = ""
    triggers: list = field(default_factory=list)

    def describe(self) -> str:
        if not self.ok:
            return "做不了「" + self.action + "」：" + self.reason
        bits = []
        if self.report is not None and getattr(self.report, "ok", False):
            text = self.report.describe()
            if text:
                bits.append(text)
        for outcome in self.triggers:
            text = outcome.describe() if isinstance(outcome, TriggerOutcome) \
                else str(outcome)
            if text:
                bits.append("⚡ " + text)
        return "；".join(bits)


class Drama:
    """剧情状态机。不 import core/，不调 LLM，不认识具体剧情动作。"""

    def __init__(self, story: Story, save: Save, *, roller=None) -> None:
        self.story = story
        self.save = save
        self.executor = Executor(story, save, roller=roller)
        self.runtime = TriggerRuntime(
            story, save, executor=self.executor, roller=roller)

    # -- 眼睛：给 DM/LLM 的只读输入 ----------------------------------

    def prompt(self) -> dict:
        scene_id = self.save.scene()
        scene = self.story.scene(scene_id)
        ctx = Context(world=self.save.world())
        return {
            "scene": scene_id,
            "scene_name": scene.name if scene else "",
            "scene_text": scene.text if scene else "",
            "goal": self.story.goal_of(scene_id),
            "exits": [
                {"to": e.to, "label": e.label, "when": e.when.describe()}
                for e in self.story.available(scene_id, ctx)
            ],
            "actions": [
                {"id": a.id, "label": a.label}
                for a in self.executor.catalog()
            ],
            "interactables": [
                {"id": it.id, "type": it.type, "label": it.label}
                for it in (scene.interactables if scene else ())
            ],
            "zones": [
                t.match.get("zone")
                for t in (scene.triggers if scene else ())
                if t.event == "zone_enter" and t.match.get("zone")
            ],
            "clues": [
                {"id": c.id, "text": c.text}
                for c in (scene.clues if scene else ())
            ],
            "pending_triggers": self.runtime.pending(),
            "board": self.save.board(),
        }

    def prompt_text(self) -> str:
        p = self.prompt()
        lines = ["【场景】" + p["scene_name"] + "（" + p["scene"] + "）"]
        if p["goal"]:
            lines.append("【本节目标】" + p["goal"])
        if p["scene_text"]:
            lines.append("【正文】" + p["scene_text"].strip())
        if p["exits"]:
            lines.append("【可去】" + "、".join(
                e["label"] or e["to"] for e in p["exits"]))
        if p["actions"]:
            lines.append("【可做】" + "、".join(
                a["label"] or a["id"] for a in p["actions"]))
        if p["pending_triggers"]:
            lines.append("【待触发】" + "、".join(
                t["trigger_id"] + "(" + t["timing"] + ")"
                for t in p["pending_triggers"]))
        if p["board"]:
            lines.append(p["board"])
        return "\n".join(lines)

    # -- 三个通用动词 --------------------------------------------------

    def move(self, to: str, owner_qq: str = "", skill: str = "") -> TurnResult:
        target = str(to or "").strip()
        old = self.save.scene()
        if target == old:
            return TurnResult(ok=False, action="move:" + target,
                              reason="已经在 " + old, scene=old)
        action = self._exit_action(target)
        if action is None:
            return TurnResult(
                ok=False, action="move:" + target,
                reason="「" + target + "」不是本场能走的路", scene=old)
        report = self.executor.execute(action, owner_qq=owner_qq, skill=skill)
        if not report.ok:
            return TurnResult(ok=False, action=action.id, reason=report.reason,
                              report=report, scene=self.save.scene())
        new = report.moved_to or target
        triggers = []
        if new != old:
            self.runtime.flush_scene_end(old)
            triggers.append(self.runtime.emit("scene_enter", {}))
        return TurnResult(ok=True, action=action.id, report=report,
                          moved_to=new, scene=new, triggers=triggers)

    def talk(self, npc_key: str, topic_id: str, owner_qq: str = "",
             skill: str = "") -> TurnResult:
        action_id = "talk:" + str(npc_key) + ":" + str(topic_id)
        action = self.executor.find(action_id)
        if action is None:
            return TurnResult(ok=False, action=action_id,
                              reason="本场没有这个对话", scene=self.save.scene())
        report = self.executor.execute(action, owner_qq=owner_qq, skill=skill)
        result = self._roll_result(report)
        triggers = [self.runtime.emit(
            "topic_result",
            {"npc": str(npc_key), "topic": str(topic_id), "result": result},
        )]
        return TurnResult(ok=report.ok, action=action_id, reason=report.reason,
                          report=report, scene=self.save.scene(),
                          triggers=triggers)

    def act(self, action_id: str, owner_qq: str = "",
            skill: str = "") -> TurnResult:
        ident = str(action_id or "").strip()
        action = self.executor.find(ident)
        if action is None:
            return TurnResult(ok=False, action=ident,
                              reason="本场没有这个动作", scene=self.save.scene())
        old = self.save.scene()
        report = self.executor.execute(action, owner_qq=owner_qq, skill=skill)
        result = self._roll_result(report)
        triggers = []
        if report.ok:
            triggers.append(self.runtime.emit(
                "action_completed",
                {"action": action.id, "result": result}, scene=old))
        new = report.moved_to or self.save.scene()
        if report.ok and report.moved_to and report.moved_to != old:
            self.runtime.flush_scene_end(old)
            triggers.append(self.runtime.emit("scene_enter", {}))
        return TurnResult(ok=report.ok, action=action.id, reason=report.reason,
                          report=report, moved_to=report.moved_to,
                          scene=self.save.scene(), triggers=triggers)

    def advance_battle(self) -> TurnResult:
        """按当前 `battle_result` 走战斗退出边（battle:won/lost/withdraw）。"""
        result = self.save.battle_result()
        old = self.save.scene()
        if not result:
            return TurnResult(ok=False, action="battle",
                              reason="没有战斗结果", scene=old)
        ctx = Context(world=self.save.world())
        for edge in self.story.outgoing(old):
            if edge.kind not in ("battle", "ending"):
                continue
            if not edge.when.matches(ctx):
                continue
            if edge.kind == "ending":
                return TurnResult(ok=True, action="battle:" + result,
                                  reason=edge.to, scene=old)
            self.save.set_scene(edge.to)
            triggers = []
            if edge.to != old:
                self.runtime.flush_scene_end(old)
                triggers.append(self.runtime.emit("scene_enter", {}))
            return TurnResult(ok=True, action="battle:" + result,
                              moved_to=edge.to, scene=edge.to,
                              triggers=triggers)
        return TurnResult(ok=False, action="battle",
                          reason="没有对应战斗结果的出口", scene=old)

    # -- 低层事件产生器（供 DM / 测试按叙事节拍触发） -----------------

    def beat(self, beat_id: str) -> TriggerOutcome:
        return self.runtime.emit("scene_beat", {"beat": str(beat_id)})

    def zone(self, zone_id: str) -> TriggerOutcome:
        return self.runtime.emit("zone_enter", {"zone": str(zone_id)})

    def zone_turn(self, zone_id: str) -> TurnResult:
        """把「进入某区域」包装成一次回合结果，供 LLM 路由使用。"""
        outcome = self.runtime.emit("zone_enter", {"zone": str(zone_id)})
        return TurnResult(ok=True, action="zone:" + str(zone_id),
                          reason=outcome.describe(),
                          scene=self.save.scene(), triggers=[outcome])

    def emit(self, event: str, payload: dict | None = None) -> TriggerOutcome:
        return self.runtime.emit(event, payload)

    def pending(self) -> list:
        return self.runtime.pending()

    def resolve(self, trigger_id: str, owner_qq: str = "") -> TriggerOutcome:
        return self.runtime.resolve(trigger_id, owner_qq=owner_qq)

    # -- 内部 ----------------------------------------------------------

    def _exit_action(self, target: str):
        for action in self.executor.catalog():
            if action.kind != "exit":
                continue
            moves = [s for s in action.steps if s.op == "move"]
            if moves and str(moves[-1].args.get("to") or "").strip() == target:
                return action
        return None

    @staticmethod
    def _roll_result(report) -> str:
        if not report.rolled:
            return "success"
        return "success" if all(r.success for r in report.rolled) else "fail"
