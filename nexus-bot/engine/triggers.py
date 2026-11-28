"""触发器运行时：把剧本里的静态 Trigger 变成可执行的事件消费者。

剧本只声明 ``event + match + timing + when + steps + once``；这一层负责在
运行时发出事件、按事件匹配、尊重 when/once、按 timing 分派，并把 steps
交给通用 Action executor 执行。

timing 三态：

* ``immediate`` —— 事件一到就执行；
* ``soon``       —— 只排进待触发队列，由 DM 在合适的叙事节拍调 ``resolve()``；
* ``scene_end``  —— 只排进待触发队列，离开该场景时由 ``flush_scene_end()`` 执行。

``soon`` 不换算成具体轮数或分钟——原文只说「很快」，由状态机按叙事节奏解释。

约定：``scene_enter`` 事件没有稳定载荷，其 ``match`` 只作为节拍说明，不参与
过滤——进入场景即视为命中。其余事件按 ``match`` 做载荷子集匹配。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .action import Action, Executor, parse_step
from .conditions import Context
from .save import Save
from .story import Story


@dataclass
class TriggerOutcome:
    """一次事件派发的回执。"""

    ran: list = field(default_factory=list)
    pending: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    reports: list = field(default_factory=list)

    def describe(self) -> str:
        bits = []
        if self.ran:
            bits.append("已触发：" + "、".join(self.ran))
        if self.pending:
            bits.append("排队中：" + "、".join(self.pending))
        if self.skipped:
            bits.append("跳过：" + "、".join(self.skipped))
        return "；".join(bits)


class TriggerRuntime:
    """按数据消费触发器。不包含任何具体剧情动作。"""

    def __init__(self, story: Story, save: Save, *, executor: Executor | None = None,
                 roller=None) -> None:
        self.story = story
        self.save = save
        self.executor = executor or Executor(story, save, roller=roller)

    # -- 事件派发 ------------------------------------------------------

    def emit(self, event: str, payload: dict | None = None,
             scene: str = "") -> TriggerOutcome:
        """在当前场景（或指定场景）按事件派发触发器。"""
        scene_id = str(scene or self.save.scene())
        payload = dict(payload or {})
        outcome = TriggerOutcome()
        for trigger in self.story.triggers_for(scene_id, event):
            if trigger.once and self.save.trigger_fired(trigger.id):
                outcome.skipped.append(trigger.id)
                continue
            if not self._match(trigger, payload):
                continue
            if trigger.when is not None and not trigger.when.matches(
                    Context(world=self.save.world())):
                outcome.skipped.append(trigger.id)
                continue
            if trigger.timing == "immediate":
                report = self._run(trigger)
                outcome.ran.append(trigger.id)
                outcome.reports.append(report)
                if trigger.once and report.ok:
                    self.save.mark_trigger_fired(
                        trigger.id, scene_id, "immediate")
            else:
                self.save.mark_trigger_pending(
                    trigger.id, scene_id, trigger.timing)
                outcome.pending.append(trigger.id)
        return outcome

    def _match(self, trigger, payload: dict) -> bool:
        """match 是事件的静态字段子集；每个键都要和载荷相等。"""
        if trigger.event == "scene_enter":
            return True
        for key, value in trigger.match.items():
            got = payload.get(key)
            if isinstance(got, list):
                if value not in got:
                    return False
            elif got != value:
                return False
        return True

    # -- 队列 ----------------------------------------------------------

    def pending(self) -> list:
        return self.save.pending_triggers()

    def resolve(self, trigger_id: str, owner_qq: str = "") -> TriggerOutcome:
        """执行一个排队中的 ``soon`` 触发器。找不到返回空回执。"""
        tid = str(trigger_id or "").strip()
        for row in self.save.pending_triggers():
            if row.get("trigger_id") != tid or row.get("timing") != "soon":
                continue
            trigger = self._find(tid)
            if trigger is None:
                self.save.clear_pending_trigger(tid)
                return TriggerOutcome(skipped=[tid])
            report = self._run(trigger, owner_qq=owner_qq)
            if trigger.once and report.ok:
                self.save.mark_trigger_fired(
                    tid, str(row.get("scene") or ""), "soon")
            self.save.clear_pending_trigger(tid)
            return TriggerOutcome(ran=[tid], reports=[report])
        return TriggerOutcome()

    def flush_scene_end(self, scene_id: str = "") -> TriggerOutcome:
        """离开场景时执行该场景排队的 ``scene_end`` 触发器。"""
        target = str(scene_id or self.save.scene())
        outcome = TriggerOutcome()
        for row in self.save.pending_triggers():
            if row.get("scene") != target or row.get("timing") != "scene_end":
                continue
            tid = str(row.get("trigger_id") or "")
            trigger = self._find(tid)
            if trigger is None:
                self.save.clear_pending_trigger(tid)
                outcome.skipped.append(tid)
                continue
            report = self._run(trigger)
            if trigger.once and report.ok:
                self.save.mark_trigger_fired(tid, target, "scene_end")
            self.save.clear_pending_trigger(tid)
            outcome.ran.append(tid)
            outcome.reports.append(report)
        return outcome

    # -- 执行 ----------------------------------------------------------

    def _run(self, trigger, owner_qq: str = ""):
        """把 trigger.steps 包成临时 Action 交给通用执行器。"""
        steps = tuple(parse_step(s) for s in trigger.steps)
        action = Action(
            id="trigger:" + trigger.id,
            steps=steps,
            when=None,
            kind="trigger",
        )
        return self.executor.execute(action, owner_qq=owner_qq,
                                     require_cards=False)

    def _find(self, trigger_id: str):
        for scene in self.story.scenes.values():
            for trigger in scene.triggers:
                if trigger.id == trigger_id:
                    return trigger
        return None
