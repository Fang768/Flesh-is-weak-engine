"""剧本编译：把 JSON 变成**带条件的场景图**，并在编译期校验。

为什么要有这一层（而不是继续用 core.story 的扁平化）：

* 旧 core.story 只做了 id -> dict 的索引，剧本写错（出口指向不存在的场景、
  死路、不可达）**不会报错**，玩家会在运行时静默卡死。
* 剧情状态机需要的是「从当前场景出发，满足什么条件就能去哪」，也就是**边**。
  旧代码没有边的概念，只有一堆临时拼的关键词匹配。

产物（全部是纯数据，不含数据库 / LLM）：

    Story
      .scenes   scene_id -> Scene
      .edges    from_id  -> list[Edge]
      .acts     [Act]（含 goal）
      .endings  key -> text
      .npcs     key -> dict

每条 Edge 都带一个 when 条件（engine.conditions），条件只读世界状态。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .check_spec import CheckSpec, CheckSpecError, parse_check
from .conditions import (
    Always,
    Battle,
    Condition,
    ConditionError,
    Skill,
    parse_when,
)

STORY_DIR = Path(__file__).resolve().parent.parent / "story"


class StoryError(ValueError):
    """剧本结构不合法。编译期抛，不允许带病运行。"""


# -- 数据模型 ----------------------------------------------------------


@dataclass(frozen=True)
class Clue:
    """一条可查的线索：查得到，但不挡路。"""

    id: str
    text: str = ""
    skill: str = ""
    skills: tuple = ()
    stat: str = ""
    dv: int = 0
    keywords: tuple = ()
    #: 是否已经暴露给 DM/玩家；None = 一直可见
    visible_if: Condition | None = None
    #: 已知后能否调查；None = 无条件可试
    when: Condition | None = None


@dataclass(frozen=True)
class Encounter:
    """一场遭遇。on_win / on_lose 是**战斗退出条件**——由剧情层持有。"""

    groups: tuple = ()
    on_win: str = ""
    on_lose: str = ""
    on_withdraw: str = ""
    note: str = ""
    range_m: int = 0
    modifiers: tuple = ()
    #: 简化网行：接入点 / 控制节点 / 黑冰（数据驱动，执行在战斗状态机）
    net: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Edge:
    """一条出边：满足 when 就能去 to。

    kind 的四种来源（剧本只有这些，不允许新增动词）：

    * exit    —— 玩家说去哪（when 默认 always）
    * gate    —— 技能闸门，可能带检定（check）
    * battle  —— 战斗结果驱动（when = battle:won / lost / withdraw）
    * ending  —— 收尾，to 是结局 key，不是场景 id
    """

    from_id: str
    to: str
    when: Condition
    #: 玩家/DM 是否已经知道这条边；False 时完全不出现在视线中
    visible_if: Condition = field(default_factory=Always)
    kind: str = "exit"
    label: str = ""
    #: 走这条边要不要检定（None = 不检定，直接过去）
    check: CheckSpec | None = None
    #: 检定失败的落点（None = 留在原地）
    on_fail: str = ""
    #: 不检定时的固定代价（例如 {"eb": 50}）
    cost: dict | None = None
    #: 走这条边前后要执行的通用原子步骤（例如交票）
    steps: tuple = ()
    #: 来源 id（gate id / encounter note / exit 提示），给 DM 看
    source: str = ""

    move = property(lambda self: self.to)

    def describe(self) -> str:
        head = self.from_id + " -[" + self.when.describe() + "]-> " + self.to
        if self.check:
            head += " (检定 " + str(self.check.get("skill")) + " DV" + str(
                self.check.get("dv")) + ")"
        if self.on_fail:
            head += " 失败->" + self.on_fail
        if self.kind == "ending":
            head += " (结局)"
        return head


@dataclass(frozen=True)
class Topic:
    """NPC 的一个话题：聊它会发生什么（检定 / 揭示 / 写状态）。"""

    id: str
    label: str = ""
    keywords: tuple = ()
    check: dict | None = None
    when: Condition | None = None
    reveals: tuple = ()
    sets: tuple = ()
    steps: tuple = ()


@dataclass(frozen=True)
class Interactable:
    """场景里的可互动点：NPC 或静物（object）。

    NPC 的简单/重要不靠类型区分，靠 ``memory`` 字段：

    * 没有 ``memory`` → 简单 NPC，不落记忆；
    * 有 ``memory``    → 重要 NPC，写 ``npc_memory``。
    """

    id: str
    type: str = "object"          # npc | object
    label: str = ""
    keywords: tuple = ()
    visible_if: Condition | None = None
    # npc
    voice: str = ""
    personality: str = ""
    memory: dict | None = None
    topics: tuple = ()
    # object（静物）：能力由 actions 数据定义
    actions: tuple = ()
    #: 作者补充的自由字段（knows / affiliations / description …）
    extra: dict = field(default_factory=dict)
    # 可选地图坐标
    x: int = -1
    y: int = -1

    def as_npc(self) -> dict:
        """给眼睛和旧 NPC 流程读的统一 NPC 视图。"""
        out = dict(self.extra)
        out.update({
            "key": self.id,
            "name": self.label or self.id,
            "voice": self.voice,
            "personality": self.personality,
            "keywords": list(self.keywords),
            "memory": dict(self.memory) if self.memory is not None else None,
            "topics": [
                {
                    "id": topic.id,
                    "label": topic.label,
                    "keywords": list(topic.keywords),
                    "check": topic.check.to_dict() if topic.check else None,
                    "when": topic.when.describe() if topic.when else "",
                }
                for topic in self.topics
            ],
            "_interactable": True,
        })
        return out


@dataclass(frozen=True)
class Trigger:
    """静态触发描述：事件 + 匹配条件 + 后续步骤。

    这里不执行任何东西。剧情/战斗状态机发出事件时，再用 event 和 match
    找到对应 Trigger，并交给通用 Action executor 执行 steps。
    """

    id: str
    event: str
    match: dict = field(default_factory=dict)
    #: 事件发生后何时结算：immediate / soon / scene_end。
    #: soon 是静态叙事语义，不换算成具体轮数或分钟。
    timing: str = "immediate"
    when: Condition | None = None
    steps: tuple = ()
    once: bool = True
    note: str = ""
    source: str = ""


@dataclass(frozen=True)
class Secret:
    """DM 静态秘密：玩家尚未得知的剧本真相。"""

    id: str
    text: str
    source: str = ""
    tags: tuple = ()


@dataclass
class Scene:
    id: str
    name: str = ""
    text: str = ""
    act: str = ""
    act_title: str = ""
    npcs: tuple = ()            # ((key, inline_dict), ...)
    clues: tuple = ()
    #: 场景里的可互动点（npc/object）；空 = 旧扁平格式
    interactables: tuple = ()
    #: 静态触发声明；不包含运行时触发历史
    triggers: tuple = ()
    encounter: Encounter | None = None
    ending: str = ""
    rewards: dict = field(default_factory=dict)
    #: 场景奖励的发放条件（None = 无条件）。原文里「只有钉了心脏才有青睐」
    #: 这种结构就落在这里——条件不满足时 rewards 一条都不结算。
    rewards_when: Condition | None = None
    #: 人情那一份的发放条件（None = 无条件）。原文：「如果他们记得刺穿
    #: 鲁思文勋爵的心脏…那他们就赢得了爱乐吸血鬼的青睐」——钱照付，
    #: 青睐要给条件。
    favor_when: Condition | None = None
    map_id: str = ""

    def npc_keys(self) -> list:
        out = [key for key, _ in self.npcs]
        for item in self.interactables:
            if item.type == "npc" and item.id not in out:
                out.append(item.id)
        return out

    def npc(self, key: str) -> dict:
        for k, inline in self.npcs:
            if k == key:
                return inline
        return {}

    def interactable(self, ident: str):
        for it in self.interactables:
            if it.id == ident:
                return it
        return None


@dataclass
class Act:
    id: str
    title: str = ""
    goal: str = ""
    scenes: tuple = ()


@dataclass
class Story:
    id: str
    title: str = ""
    premise: str = ""
    acts: tuple = ()
    scenes: dict = field(default_factory=dict)
    edges: dict = field(default_factory=dict)
    npcs: dict = field(default_factory=dict)
    secrets: tuple = ()
    endings: dict = field(default_factory=dict)

    # -- 查询接口（剧情状态机只通过这些说话） --------------------------

    def scene(self, scene_id: str):
        return self.scenes.get(scene_id)

    def first_scene(self) -> str:
        for act in self.acts:
            if act.scenes:
                return act.scenes[0]
        raise StoryError("剧本里没有任何场景")

    def act_of(self, scene_id: str):
        sc = self.scenes.get(scene_id)
        if sc is None:
            return None
        for act in self.acts:
            if act.id == sc.act:
                return act
        return None

    def goal_of(self, scene_id: str) -> str:
        """这一节所属幕的目标（给 DM 提示词用）。"""
        act = self.act_of(scene_id)
        return act.goal if act else ""

    def triggers_for(self, scene_id: str, event: str = "") -> list:
        scene = self.scenes.get(scene_id)
        if scene is None:
            return []
        return [
            trigger for trigger in scene.triggers
            if not event or trigger.event == event
        ]

    def outgoing(self, scene_id: str) -> list:
        return list(self.edges.get(scene_id, ()))

    def exits(self, scene_id: str) -> list:
        """本场「玩家说去哪」的出口。"""
        return [e for e in self.outgoing(scene_id) if e.kind == "exit"]

    def gates(self, scene_id: str) -> list:
        """本场的技能闸门（可能带检定）。"""
        return [e for e in self.outgoing(scene_id) if e.kind == "gate"]

    def ending_text(self, key: str) -> str:
        return self.endings.get(key, "")

    def actions_of(self, scene_id: str) -> list:
        """本场的复杂动作。**由旧格式编译出来**（延迟导入，避免环）。

        exits / gates / clues / encounter 各自编译成一份 Action，
        所以 opera.json 一行不用改就获得了「可执行」能力。
        """
        scene = self.scenes.get(scene_id)
        if scene is None:
            return []
        from .action import build_actions

        return build_actions(self, scene)

    def action_moves(self, scene_id: str) -> list:
        """Action 内部声明的换场目标（不依赖场景 exits）。"""
        out = []
        for action in self.actions_of(scene_id):
            for step in action.steps:
                if step.op != "move":
                    continue
                target = str(step.args.get("to") or "").strip()
                if target and target not in out:
                    out.append(target)
        return out

    def trigger_moves(self, scene_id: str) -> list:
        """Trigger 静态步骤中声明的潜在换场目标。"""
        from .action import parse_step

        out = []
        for trigger in self.triggers_for(scene_id):
            for raw in trigger.steps:
                step = parse_step(raw)
                if step.op != "move":
                    continue
                target = str(step.args.get("to") or "").strip()
                if target and target not in out:
                    out.append(target)
        return out

    def available(self, scene_id: str, ctx) -> list:
        """当前世界状态下**能走**的边。

        这是剧情状态机唯一的「去哪」入口：判定由条件做，副作用不在
        这里发生。战斗边不在此返回——战斗是否结束由战斗状态机告知。
        """
        out = []
        for edge in self.outgoing(scene_id):
            if edge.kind == "battle":
                continue
            if not edge.visible_if.matches(ctx):
                continue
            if edge.when.matches(ctx):
                out.append(edge)
        return out

    def npc(self, key: str, scene_id: str = "") -> dict:
        """NPC 定义：场景内联优先，其次剧本顶层。"""
        if scene_id:
            sc = self.scenes.get(scene_id)
            if sc is not None:
                interactable = sc.interactable(key)
                if interactable is not None and interactable.type == "npc":
                    return interactable.as_npc()
                if key in sc.npc_keys():
                    inline = sc.npc(key)
                    if inline:
                        return inline
        return dict(self.npcs.get(key) or {})

    # -- 诊断 ----------------------------------------------------------

    def graph(self) -> dict:
        """from_id -> [to, ...]，给测试/文档看整条剧情线。"""
        out = {}
        for sid in self.scenes:
            targets = [e.to for e in self.outgoing(sid)]
            targets.extend(self.action_moves(sid))
            targets.extend(self.trigger_moves(sid))
            out[sid] = list(dict.fromkeys(targets))
        return out

    def reachable(self) -> set:
        """从第一场景出发能走到的场景（含结局 key）。"""
        start = self.first_scene()
        seen = {start}
        queue = [start]
        while queue:
            cur = queue.pop()
            targets = [e.to for e in self.outgoing(cur)]
            targets.extend(self.action_moves(cur))
            targets.extend(self.trigger_moves(cur))
            for target in targets:
                if target not in seen:
                    seen.add(target)
                    if target in self.scenes:
                        queue.append(target)
        return seen


# -- 编译 --------------------------------------------------------------


def compile_story(story_id: str, *, story_dir=None):
    """读 JSON 并编译成 Story。任何结构问题都在这里抛 StoryError。"""
    base = Path(story_dir) if story_dir is not None else STORY_DIR
    path = base / (story_id + ".json")
    if not path.exists():
        raise StoryError("没有剧本 " + story_id + "（" + str(path) + "）")
    with path.open(encoding="utf-8") as fh:
        raw = json.load(fh)
    return compile_dict(raw, story_id=story_id)


def compile_dict(raw: dict, *, story_id: str = "") -> Story:
    """从已经读进来的 dict 编译（测试用，也方便将来从 DB 读剧本）。"""
    sid = str(raw.get("id") or story_id or "")
    if not sid:
        raise StoryError("剧本缺少 id")

    acts: list = []
    scenes: dict = {}
    for act_raw in raw.get("acts") or []:
        act_id = str(act_raw.get("id") or "")
        if not act_id:
            raise StoryError("幕缺少 id")
        scene_ids: list = []
        for sc_raw in act_raw.get("scenes") or []:
            scene = _build_scene(
                sc_raw,
                act_id=act_id,
                act_title=str(act_raw.get("title") or ""),
            )
            if scene.id in scenes:
                raise StoryError("场景 id 重复：" + scene.id)
            scenes[scene.id] = scene
            scene_ids.append(scene.id)
        acts.append(
            Act(
                id=act_id,
                title=str(act_raw.get("title") or ""),
                goal=str(act_raw.get("goal") or ""),
                scenes=tuple(scene_ids),
            )
        )

    if not scenes:
        raise StoryError("剧本里没有任何场景")

    edges: dict = {}
    for scene in scenes.values():
        out: list = []
        out.extend(_edges_from_exits(scene))
        out.extend(_edges_from_gates(scene))
        out.extend(_edges_from_encounter(scene))
        edges[scene.id] = out

    story = Story(
        id=sid,
        title=str(raw.get("title") or ""),
        premise=str(raw.get("premise") or ""),
        acts=tuple(acts),
        scenes=scenes,
        edges=edges,
        npcs={str(k): dict(v) for k, v in (raw.get("npcs") or {}).items()},
        secrets=_compile_secrets(raw.get("secrets")),
        endings={str(k): str(v) for k, v in (raw.get("endings") or {}).items()},
    )
    validate(story)
    return story


def _build_scene(raw: dict, *, act_id: str, act_title: str) -> Scene:
    sid = str(raw.get("id") or "")
    if not sid:
        raise StoryError("场景缺少 id")

    npcs: list = []
    seen_keys = set()
    for item in raw.get("npcs") or []:
        if isinstance(item, dict):
            key = str(item.get("key") or item.get("id") or "").strip()
            if not key:
                raise StoryError(sid + " 的内联 NPC 缺少 key")
            if key not in seen_keys:
                npcs.append((key, dict(item)))
                seen_keys.add(key)
        else:
            key = str(item or "").strip()
            if key and key not in seen_keys:
                npcs.append((key, {}))
                seen_keys.add(key)

    clues: list = []
    clue_ids: set = set()
    for c in raw.get("clues") or []:
        cid = str(c.get("id") or "")
        if not cid:
            raise StoryError(sid + " 的线索缺少 id")
        if cid in clue_ids:
            raise StoryError(sid + " 的线索 id 重复：" + cid)
        clue_ids.add(cid)
        raw_skills = tuple(
            str(x) for x in (c.get("skills") or ()) if str(x).strip()
        )
        skill = str(c.get("skill") or "").strip()
        dv = int(c.get("dv") or 0)
        if isinstance(c.get("check"), dict):
            parsed = _parse_check(
                c["check"], sid + "/clue/" + cid)
            raw_skills = parsed.skills
            skill = parsed.skill
            dv = parsed.dv
        clues.append(
            Clue(
                id=cid,
                text=str(c.get("text") or ""),
                skill=skill,
                skills=raw_skills,
                stat=str(c.get("stat") or ""),
                dv=dv,
                keywords=tuple(str(k) for k in (c.get("keywords") or [])),
                visible_if=_parse_optional_when(
                    c.get("visible_if"), sid + "/clue/" + cid + "/visible_if"),
                when=_parse_optional_when(
                    c.get("when"), sid + "/clue/" + cid + "/when"),
            )
        )

    encounter = None
    enc = raw.get("encounter")
    if isinstance(enc, dict):
        encounter = Encounter(
            groups=tuple(enc.get("groups") or ()),
            on_win=str(enc.get("on_win") or ""),
            on_lose=str(enc.get("on_lose") or ""),
            on_withdraw=str(enc.get("on_withdraw") or ""),
            note=str(enc.get("note") or ""),
            range_m=int(enc.get("range_m") or 0),
            modifiers=tuple(enc.get("modifiers") or ()),
            net=dict(enc.get("net") or {}) if isinstance(enc.get("net"), dict) else {},
        )

    interactables: list = []
    reserved = {
        "id", "type", "label", "name", "keywords", "visible_if", "voice",
        "personality", "memory", "topics", "actions", "x", "y",
    }
    seen_int: set = set()
    for item in raw.get("interactables") or []:
        if not isinstance(item, dict):
            raise StoryError(sid + " 的 interactables 条目必须是对象")
        iid = str(item.get("id") or "").strip()
        typ = str(item.get("type") or "object").strip().lower()
        if not iid:
            raise StoryError(sid + " 的 interactable 缺少 id")
        if iid in seen_int:
            raise StoryError(sid + " 的 interactable id 重复：" + iid)
        if typ not in ("npc", "object"):
            raise StoryError(sid + " 的 interactable 类型只能是 npc/object：" + typ)
        seen_int.add(iid)
        topics: list = []
        seen_topic: set = set()
        for t in item.get("topics") or []:
            if not isinstance(t, dict):
                raise StoryError(sid + "/" + iid + " 的 topic 必须是对象")
            tid = str(t.get("id") or "").strip()
            if not tid:
                raise StoryError(sid + "/" + iid + " 的 topic 缺少 id")
            if tid in seen_topic:
                raise StoryError(sid + "/" + iid + " 的 topic id 重复：" + tid)
            seen_topic.add(tid)
            reveals = tuple(_reveal_entry(r) for r in (t.get("reveals") or []))
            for reveal in reveals:
                keys = [k for k in ("clue", "ref", "text") if reveal.get(k)]
                if len(keys) != 1:
                    raise StoryError(
                        sid + "/" + iid + "/" + tid
                        + " 的 reveal 必须且只能写 clue/ref/text 之一"
                    )
                clue_id = str(reveal.get("clue") or "").strip()
                if clue_id and clue_id not in clue_ids:
                    raise StoryError(
                        sid + "/" + iid + "/" + tid
                        + " 揭示了本场未登记的线索：" + clue_id
                    )
            sets = tuple(_set_entry(s) for s in (t.get("sets") or []))
            for setting in sets:
                keys = [k for k in ("talked", "flag", "clue") if setting.get(k)]
                if len(keys) != 1:
                    raise StoryError(
                        sid + "/" + iid + "/" + tid
                        + " 的 set 必须且只能写 talked/flag/clue 之一"
                    )
                if setting.get("talked"):
                    talked = setting["talked"]
                    if isinstance(talked, dict) and not str(
                            talked.get("npc") or "").strip():
                        raise StoryError(
                            sid + "/" + iid + "/" + tid
                            + " 的 talked set 缺少 npc"
                        )
            topics.append(Topic(
                id=tid,
                label=str(t.get("label") or ""),
                keywords=tuple(str(k) for k in (t.get("keywords") or [])),
                check=_parse_check(t.get("check"), sid + "/" + iid + "/" + tid),
                when=_parse_when_field(t.get("when"), sid + "/" + iid + "/" + tid),
                reveals=reveals,
                sets=sets,
                steps=tuple(dict(x) for x in (t.get("steps") or [])
                            if isinstance(x, dict)),
            ))
        actions: list = []
        for a in item.get("actions") or []:
            if not isinstance(a, dict):
                raise StoryError(sid + "/" + iid + " 的 action 必须是对象")
            actions.append(dict(a))
        memory_raw = item.get("memory")
        if isinstance(memory_raw, dict):
            memory = dict(memory_raw)
        elif memory_raw:
            memory = {"enabled": True}
        else:
            memory = None
        interactables.append(Interactable(
            id=iid, type=typ,
            label=str(item.get("label") or item.get("name") or iid),
            keywords=tuple(str(k) for k in (item.get("keywords") or [])),
            visible_if=_parse_when_field(item.get("visible_if"), sid + "/" + iid),
            voice=str(item.get("voice") or ""),
            personality=str(item.get("personality") or ""),
            memory=memory,
            topics=tuple(topics),
            actions=tuple(actions),
            extra={
                str(k): v for k, v in item.items() if str(k) not in reserved
            },
            x=int(item.get("x") or -1),
            y=int(item.get("y") or -1),
        ))

    triggers: list = []
    seen_triggers: set = set()
    trigger_events = {
        "scene_enter", "scene_beat", "zone_enter",
        "action_completed", "topic_result", "combat_event",
    }
    trigger_timings = {"immediate", "soon", "scene_end"}
    for item in raw.get("triggers") or []:
        if not isinstance(item, dict):
            raise StoryError(sid + " 的 trigger 必须是对象")
        tid = str(item.get("id") or "").strip()
        event = str(item.get("event") or "").strip()
        if not tid:
            raise StoryError(sid + " 的 trigger 缺少 id")
        if tid in seen_triggers:
            raise StoryError(sid + " 的 trigger id 重复：" + tid)
        if event not in trigger_events:
            raise StoryError(
                sid + "/" + tid + " 的 trigger.event 不认识：" + event)
        timing = str(item.get("timing") or "immediate").strip()
        if timing not in trigger_timings:
            raise StoryError(
                sid + "/" + tid + " 的 trigger.timing 不认识：" + timing)
        steps = tuple(
            dict(x) for x in (item.get("steps") or [])
            if isinstance(x, dict)
        )
        if not steps:
            raise StoryError(sid + "/" + tid + " 的 trigger 没有 steps")
        seen_triggers.add(tid)
        triggers.append(Trigger(
            id=tid,
            event=event,
            match=dict(item.get("match") or {}),
            timing=timing,
            when=_parse_when_field(
                item.get("when"), sid + "/trigger/" + tid),
            steps=steps,
            once=bool(item.get("once", True)),
            note=str(item.get("note") or ""),
            source=str(item.get("source") or ""),
        ))

    scene = Scene(
        id=sid,
        name=str(raw.get("name") or sid),
        text=str(raw.get("text") or ""),
        act=act_id,
        act_title=act_title,
        npcs=tuple(npcs),
        clues=tuple(clues),
        interactables=tuple(interactables),
        triggers=tuple(triggers),
        encounter=encounter,
        ending=str(raw.get("ending") or ""),
        rewards=dict(raw.get("rewards") or {}),
        map_id=str(raw.get("map") or ""),
    )
    # 原始 transitions 留在对象上，供边构建器读完就丢（不进对外接口）
    rewards_raw = raw.get("rewards")
    if isinstance(rewards_raw, dict):
        if rewards_raw.get("when") is not None:
            try:
                scene.rewards_when = parse_when(rewards_raw.get("when"))
            except ConditionError as exc:
                raise StoryError(f"{sid} 的 rewards.when 写错了：{exc}") from exc
        favor_raw = rewards_raw.get("favor")
        if isinstance(favor_raw, dict) and favor_raw.get("when") is not None:
            try:
                scene.favor_when = parse_when(favor_raw.get("when"))
            except ConditionError as exc:
                raise StoryError(f"{sid} 的 favor.when 写错了：{exc}") from exc
    scene._raw_exits = list(raw.get("exits") or [])       # noqa: SLF001
    scene._raw_gates = list(raw.get("gates") or [])       # noqa: SLF001
    scene._raw_actions = list(raw.get("actions") or [])   # noqa: SLF001
    return scene


def _parse_when_field(spec, where: str):
    """可选的 when 字段：None = 无条件；写错直接编译期报错。"""
    if spec is None:
        return None
    try:
        return parse_when(spec)
    except ConditionError as exc:
        raise StoryError(where + " 的 when 写错了：" + str(exc)) from exc


def _parse_optional_when(spec, where: str):
    """解析可选条件；None 原样返回 None，写错转成 StoryError。"""
    if spec is None:
        return None
    try:
        return parse_when(spec)
    except ConditionError as exc:
        raise StoryError(where + " 写错了：" + str(exc)) from exc


def _parse_check(spec, where: str):
    """NPC 话题的检定：单技能或多技能等价检定。"""
    if spec is None:
        return None
    try:
        return parse_check(spec, where=where + " 的 check")
    except CheckSpecError as exc:
        raise StoryError(str(exc)) from exc


def _reveal_entry(raw) -> dict:
    if isinstance(raw, dict):
        return dict(raw)
    return {"text": str(raw)}


def _set_entry(raw) -> dict:
    if isinstance(raw, dict):
        return dict(raw)
    return {"flag": str(raw)}


def _compile_secrets(raw) -> tuple:
    """剧本级 DM-only 秘密；不参与条件判定，也不自动向玩家揭示。"""
    rows = []
    if isinstance(raw, dict):
        source = raw.items()
    else:
        source = (
            (str(item.get("id") or ""), item)
            for item in (raw or ())
            if isinstance(item, dict)
        )
    seen: set = set()
    for ident, item in source:
        sid = str(ident or "").strip()
        if not sid:
            raise StoryError("秘密缺少 id")
        if sid in seen:
            raise StoryError("秘密 id 重复：" + sid)
        if isinstance(item, str):
            text = item
            meta = {}
        elif isinstance(item, dict):
            text = str(item.get("text") or "")
            meta = item
        else:
            raise StoryError("秘密必须是文本或对象：" + sid)
        if not text.strip():
            raise StoryError("秘密没有正文：" + sid)
        seen.add(sid)
        rows.append(Secret(
            id=sid,
            text=text,
            source=str(meta.get("source") or ""),
            tags=tuple(str(x) for x in (meta.get("tags") or ())),
        ))
    return tuple(rows)


def _edges_from_exits(scene: Scene) -> list:
    """出口：玩家说去哪就去哪。

    剧本两种写法都认：

    * `"exits": ["a2.noodles"]`                          —— 纯 id
    * `"exits": [{"to": "a2.office", "label": "去看看"}]` —— 带提示

    可选 `when` 把「玩家说去」收紧成「满足条件才能去」——这就是
    原文里「如果对此进行跟进，请前往支线」的表达方式。
    ``"exits": [{"to": "a2.office", "when": {"talked": {"npc": "student"}}}]``
    """
    out: list = []
    for item in getattr(scene, "_raw_exits", []) or []:
        if isinstance(item, dict):
            to = str(item.get("to") or "").strip()
            label = str(item.get("label") or "")
            when_spec = item.get("when")
            visible_spec = item.get("visible_if")
            check = item.get("check")
            cost = item.get("cost")
            steps = item.get("steps")
        else:
            to = str(item or "").strip()
            label = ""
            when_spec = None
            visible_spec = None
            check = None
            cost = None
            steps = None
        if not to:
            continue
        where = scene.id + "/exit/" + to
        out.append(
            Edge(
                from_id=scene.id,
                to=to,
                when=_parse_optional_when(when_spec, where + "/when") or Always(),
                visible_if=(
                    _parse_optional_when(
                        visible_spec, where + "/visible_if") or Always()
                ),
                kind="exit",
                label=label,
                check=dict(check) if isinstance(check, dict) else None,
                cost=dict(cost) if isinstance(cost, dict) else None,
                steps=tuple(dict(s) for s in (steps or ())
                            if isinstance(s, dict)),
            )
        )
    return out


def _edges_from_gates(scene: Scene) -> list:
    """技能闸门：成功走 next，失败走 fail（fail 可能指回自己）。"""
    out: list = []
    for gate in getattr(scene, "_raw_gates", []) or []:
        if not isinstance(gate, dict):
            continue
        skills = [str(s) for s in (gate.get("skills") or []) if str(s)]
        if not skills:
            one = str(gate.get("skill") or "")
            if one:
                skills = [one]
        when = (Skill(skills[0]) if len(skills) == 1
                else _any_skills(skills)) if skills else Always()
        visible_if = _parse_optional_when(
            gate.get("visible_if"),
            scene.id + "/gate/" + str(gate.get("id") or "") + "/visible_if",
        ) or Always()
        check = {"skill": skills[0] if skills else "",
                 "dv": int(gate.get("dv") or 0)}
        source = str(gate.get("id") or "") or str(check["skill"])
        for target_key in ("next", "fail"):
            to = str(gate.get(target_key) or "").strip()
            if not to:
                continue
            out.append(
                Edge(
                    from_id=scene.id,
                    to=to,
                    when=when,
                    visible_if=visible_if,
                    kind="gate",
                    label=str(gate.get("label") or ""),
                    check=dict(check),
                    on_fail=to if target_key == "fail" else "",
                    source=source,
                )
            )
    return out


def _edges_from_encounter(scene: Scene) -> list:
    """遭遇：战斗的退出条件由**剧情层**持有（战斗本身不推进剧情）。"""
    enc = scene.encounter
    if enc is None:
        return []
    out: list = []
    for result, target in (("won", enc.on_win), ("lost", enc.on_lose),
                           ("withdraw", enc.on_withdraw)):
        to = str(target or "").strip()
        if not to:
            continue
        kind, dest = ("ending", to.split(":", 1)[1].strip()) \
            if to.startswith("ending:") else ("battle", to)
        if not dest:
            continue
        out.append(
            Edge(
                from_id=scene.id,
                to=dest,
                when=Battle(result),
                kind=kind,
                label=enc.note,
                source="encounter:" + result,
            )
        )
    return out


def _any_skills(skills: list):
    from .conditions import AnyOf
    return AnyOf(tuple(Skill(s) for s in skills))


def validate(story: Story) -> None:
    """结构校验。**宁可在编译期炸，也不要运行时静默卡死。**"""
    problems: list = []

    known = set(story.scenes)
    ending_keys = set(story.endings)

    # 1) 边必须指向真实存在的场景或结局
    for sid, edges in story.edges.items():
        for edge in edges:
            if edge.kind == "ending":
                if edge.to not in ending_keys:
                    problems.append(
                        edge.describe() + " -> 结局不存在：" + edge.to)
                continue
            if edge.to not in known:
                problems.append(edge.describe() + " -> 场景不存在：" + edge.to)
            if edge.on_fail and edge.on_fail not in known:
                problems.append(
                    edge.describe() + " -> 失败落点不存在：" + edge.on_fail)

    # 2) 场景自己的 ending 字段也要存在
    for scene in story.scenes.values():
        if scene.ending and scene.ending not in ending_keys:
            problems.append(
                scene.id + " 的 ending 不存在：" + scene.ending)

    # 3) Action 定义与内部换场目标
    from .action import ActionError, build_actions, parse_step

    scene_actions: dict = {}
    for scene in story.scenes.values():
        try:
            actions = build_actions(story, scene)
            scene_actions[scene.id] = actions
        except ActionError as exc:
            problems.append(scene.id + " 的动作定义有问题：" + str(exc))
            continue
        for action in actions:
            for step in action.steps:
                if step.op != "move":
                    continue
                target = str(step.args.get("to") or "").strip()
                if target and target not in known:
                    problems.append(
                        "Action " + action.id + " 的换场目标不存在：" + target)
        for trigger in scene.triggers:
            try:
                steps = tuple(parse_step(step) for step in trigger.steps)
            except ActionError as exc:
                problems.append(
                    "Trigger " + trigger.id + " 的步骤有问题：" + str(exc))
                continue
            for step in steps:
                if step.op != "move":
                    continue
                target = str(step.args.get("to") or "").strip()
                if target and target not in known:
                    problems.append(
                        "Trigger " + trigger.id
                        + " 的换场目标不存在：" + target)

    # 4) 死路：既没有出边、Action 换场，也不是结局场景
    for scene in story.scenes.values():
        moves = [
            str(step.args.get("to") or "")
            for action in scene_actions.get(scene.id, ())
            for step in action.steps
            if step.op == "move"
        ]
        moves.extend(
            str(step.get("to") or "")
            for trigger in scene.triggers
            for step in trigger.steps
            if step.get("op") == "move"
        )
        if story.outgoing(scene.id) or moves:
            continue
        if scene.ending:
            continue
        problems.append(
            scene.id + " 是死路：没有 exits / gates / on_win / ending")

    # 5) 不可达
    reachable = story.reachable()
    for sid in story.scenes:
        if sid not in reachable:
            problems.append(sid + " 不可达：从第一场景走不到")

    if problems:
        raise StoryError("剧本 " + story.id + " 有问题：\n  - "
                         + "\n  - ".join(problems))
