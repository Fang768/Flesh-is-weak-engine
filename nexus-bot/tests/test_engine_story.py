"""数据层：剧本编译成场景图 + 剧情条件。

这一层不碰数据库、不碰 LLM。测的是「剧本能不能被正确抽象成一条剧情线」。

关键约束（2026-11-14 定）：**引擎不认识具体动作**。
「买票」「撬锁」「炸炮塔」都不是方法，它们是数据里的边 + 条件。
本测试文件同时是这条红线的看门人：出现 `def buy_ticket` 这类东西，
test_no_verb_specific_api 会失败。
"""

from __future__ import annotations

import inspect

import pytest

from engine import conditions as C
from engine import check_spec as CS
from engine import story as S


# ---------- 条件：解析 ----------


def test_parse_when_always_and_never():
    assert isinstance(C.parse_when(None), C.Always)
    assert isinstance(C.parse_when("always"), C.Always)
    assert isinstance(C.parse_when("never"), C.Never)


def test_parse_when_simple_forms():
    assert C.parse_when({"battle": "won"}) == C.Battle("won")
    assert C.parse_when({"skill": "撬锁"}) == C.Skill("撬锁")
    assert C.parse_when({"clue": "office_photo"}) == C.Clue("office_photo")
    assert C.parse_when({"flag": "task:office"}) == C.Flag("task:office")
    assert C.parse_when({"talked": "student"}) == C.Talked("student")
    assert C.parse_when({"talked": {"npc": "student", "topic": "论文"}}) == \
        C.Talked("student", "论文")


def test_parse_member_and_environment_conditions():
    got = C.parse_when({"member": {
        "gear_tag": "近战武器",
        "cyberware": "水平阻尼降噪",
        "role": "独狼",
        "state": "wounded",
        "stat": {"code": "COOL", "op": ">=", "value": 7},
    }})
    assert isinstance(got, C.Member)
    assert got.mode == "any"
    assert C.parse_when({"environment": "黑暗"}) == C.Environment("黑暗")


def test_check_spec_normalizes_single_and_multi_skill():
    one = CS.parse_check({"skill": "运动", "dv": 13})
    assert one.skills == ("运动",) and one.skill == "运动"
    many = CS.parse_check({
        "skills": ["犯罪学", "图书馆检索", "街头智慧"],
        "dv": 13,
    })
    assert many.skills == ("犯罪学", "图书馆检索", "街头智慧")
    assert many.to_dict()["skill"] == "犯罪学"
    with pytest.raises(CS.CheckSpecError):
        CS.parse_check({"skills": [], "dv": 13})
    with pytest.raises(CS.CheckSpecError):
        CS.parse_check({
            "skill": "运动",
            "skills": ["犯罪学", "街头智慧"],
            "dv": 13,
        })


def test_parse_when_combinators():
    got = C.parse_when({"all": [{"clue": "a"}, {"battle": "won"}]})
    assert isinstance(got, C.All) and len(got.parts) == 2
    got = C.parse_when({"any": [{"clue": "a"}, {"flag": "b"}]})
    assert isinstance(got, C.AnyOf)
    got = C.parse_when({"not": {"battle": "lost"}})
    assert isinstance(got, C.Not)


def test_parse_when_rejects_unknown():
    """认不出的条件必须炸——不许静默降级成「永远走不通」。"""
    with pytest.raises(C.ConditionError):
        C.parse_when({"teleport": "moon"})
    with pytest.raises(C.ConditionError):
        C.parse_when("todo")
    with pytest.raises(C.ConditionError):
        C.parse_when({"clue": "a", "flag": "b"})


# ---------- 条件：判定 ----------


def _ctx(**kw):
    world = C.World(**{k: v for k, v in kw.items() if k in
                       ("clues", "talked", "flags", "battle", "visited",
                        "actors", "environment")})
    return C.Context(world=world, skill=kw.get("skill", ""),
                     text=kw.get("text", ""))


def test_always_matches_and_never_does_not():
    assert C.Always().matches(_ctx())
    assert not C.Never().matches(_ctx())


def test_skill_matches_only_that_skill():
    assert C.Skill("撬锁").matches(_ctx(skill="撬锁"))
    assert not C.Skill("撬锁").matches(_ctx(skill="交易"))
    assert not C.Skill("撬锁").matches(_ctx())


def test_clue_flag_battle_read_world():
    assert C.Clue("x").matches(_ctx(clues={"x"}))
    assert not C.Clue("x").matches(_ctx(clues={"y"}))
    assert C.Flag("won_game").matches(_ctx(flags={"won_game"}))
    assert C.Battle("won").matches(_ctx(battle="won"))
    assert not C.Battle("won").matches(_ctx(battle=""))


def test_member_condition_matches_any_or_all_actor():
    actors = (
        {"role": "独狼", "stats": {"COOL": 8}, "states": {"alive"},
         "gear_tags": {"近战武器"}, "cyberware": set(),
         "cyberware_tags": set()},
        {"role": "网行者", "stats": {"COOL": 5}, "states": {"wounded"},
         "gear_tags": {"远程武器"}, "cyberware": {"交互接口"},
         "cyberware_tags": {"神经链路"}},
    )
    ctx = _ctx(actors=actors)
    assert C.Member((("gear_tag", "近战武器"),)).matches(ctx)
    assert C.Member((("cyberware", "交互接口"),)).matches(ctx)
    assert C.Member((("cyberware", "*"),)).matches(ctx)
    assert C.Member((("gear_tag", "*"),)).matches(ctx)
    assert C.Member((("role", "网行者"),
                     ("state", "wounded"))).matches(ctx)
    assert not C.Member((("role", "网行者"),
                        ("state", "wounded")), mode="all").matches(ctx)
    assert C.Member((("stat", "COOL", ">=", 8),)).matches(ctx)


def test_environment_condition_reads_world_tags():
    assert C.Environment("黑暗").matches(_ctx(environment={"黑暗"}))
    assert not C.Environment("下雨").matches(_ctx(environment={"黑暗"}))


def test_invalid_member_condition_is_rejected():
    with pytest.raises(C.ConditionError):
        C.parse_when({"member": {"spaceship": True}})
    with pytest.raises(C.ConditionError):
        C.parse_when({"member": {"stat": {"code": "COOL"}}})


def test_talked_with_and_without_topic():
    world = _ctx(talked={"student": set()})
    assert C.Talked("student").matches(world)
    assert not C.Talked("student", "论文").matches(world)   # 没记话题
    noted = _ctx(talked={"student": {"论文"}})
    assert C.Talked("student", "论文").matches(noted)
    assert not C.Talked("student", "演出").matches(noted)


def test_combinators():
    ctx = _ctx(clues={"a"}, battle="won")
    assert C.All((C.Clue("a"), C.Battle("won"))).matches(ctx)
    assert not C.All((C.Clue("a"), C.Battle("lost"))).matches(ctx)
    assert C.AnyOf((C.Clue("zzz"), C.Battle("won"))).matches(ctx)
    assert not C.Not(C.Battle("won")).matches(ctx)


def test_describe_is_human_readable():
    assert C.Clue("office_photo").describe() == "clue:office_photo"
    assert C.Talked("student", "论文").describe() == "talked:student/论文"
    text = C.All((C.Clue("a"), C.Battle("won"))).describe()
    assert "clue:a" in text and "battle:won" in text


# ---------- 剧本编译 ----------


def test_opera_compiles():
    story = S.compile_story("opera")
    assert story.id == "opera"
    assert story.first_scene() == "a1.hook"
    # 大厅与地下教堂拆开；炮塔与鲁思文仍在同一场地下教堂战斗
    assert len(story.scenes) == 13
    assert [a.id for a in story.acts] == ["act1", "act2", "act3"]


def test_opera_graph_matches_the_hand_computed_line():
    """整条剧情线：这一条是本次重构的验收标准。

    a1.hook -> a1.students -> a1.opera_intro -> a1.opera
                                  -> a1.aftermath -> a2.noodles
                                              ↘ ending:opera_dead
            -> a2.master
            -> a3.entry -> a3.hall -> a3.chapel -> a3.ending
                        ↘ a2.office -> a2.office_in ↘

    注意 a3.chapel 一场打完直接进结局——鲁思文是这一场的第二波
    （join_when: all_dead 炮塔），不是另一个房间。
    """
    story = S.compile_story("opera")
    graph = story.graph()
    assert graph["a1.hook"] == ["a1.students"]
    assert set(graph["a1.students"]) == {"a1.opera_intro", "a2.office"}
    assert graph["a1.opera_intro"] == ["a1.opera"]
    assert "a1.aftermath" in graph["a1.opera"]
    assert graph["a1.aftermath"] == ["a2.noodles"]
    # 拉面车也能去办公室（原文 :69/:71「如果对此进行跟进」）
    assert set(graph["a2.noodles"]) == {"a2.master", "a2.office"}
    assert set(graph["a2.office"]) == {"a2.master", "a2.office_in"}
    assert graph["a2.office_in"] == ["a2.master"]
    assert graph["a2.master"] == ["a3.entry"]
    assert "a3.hall" in graph["a3.entry"]
    assert graph["a3.hall"] == ["a3.chapel"]
    assert "a3.ending" in graph["a3.chapel"]
    assert "a3.boss" not in graph


def test_battle_edges_carry_their_result_condition():
    """战斗退出条件归剧情层：不是「打赢了就一定推进」，而是带 battle:won 的边。"""
    story = S.compile_story("opera")
    edges = {e.to: e for e in story.outgoing("a3.chapel") if e.kind != "ending"}
    assert "a3.ending" in edges
    assert edges["a3.ending"].when == C.Battle("won")
    lose = [e for e in story.outgoing("a3.chapel") if e.kind == "ending"]
    assert lose and lose[0].to == "opera_dead"
    assert lose[0].when == C.Battle("lost")


def test_office_door_has_three_data_driven_actions():
    """办公室门不再依赖单个 gate，而是 object 的三个 Action。"""
    story = S.compile_story("opera")
    door = story.scene("a2.office").interactable("office_door")
    assert door.type == "object"
    actions = {a["id"]: a for a in door.actions}
    assert set(actions) == {
        "pick_office_lock", "force_office_door", "break_office_door",
    }
    assert actions["pick_office_lock"]["steps"][0] == {
        "op": "roll", "skill": "撬锁", "dv": 9,
    }
    assert actions["force_office_door"]["steps"][0]["dv"] == 13
    assert actions["break_office_door"]["when"] == {
        "member": {"gear_tag": "近战武器"},
    }


def test_demo_gates_become_edges_with_multiple_skills():
    """demo 的一节有多道门（潜行/交谈/手枪）——它们都是边，不是 if。"""
    story = S.compile_story("demo")
    gates = [e for e in story.outgoing("act1.dock") if e.kind == "gate"]
    assert {e.check["skill"] for e in gates} == {"潜行", "交谈", "手枪"}
    assert all(e.to == "act1.warehouse" or e.on_fail for e in gates)


def test_goal_is_available_for_the_dm():
    """每个场景都能问出「这一节要干什么」——DM 需要它才不会瞎演。"""
    story = S.compile_story("opera")
    assert "委托" in story.goal_of("a1.hook")
    assert "邀请" in story.goal_of("a2.noodles")
    assert "露西" in story.goal_of("a3.ending")


def test_npcs_are_visible_with_inline_override():
    story = S.compile_story("opera")
    students = story.scene("a1.students")
    assert students.npc_keys() == [
        "student", "student_skeptic", "student_fashion",
        "student_night", "student_vamp", "student_muscle",
    ]
    assert story.npc("student", "a1.students")["name"] == "抱着论文夹的学生"
    # 顶层定义也能取到
    assert story.npc("rayfield")["name"] == "雷菲尔德"


def test_clues_are_structured_not_text():
    story = S.compile_story("opera")
    office = story.scene("a2.office_in")
    by_id = {c.id: c for c in office.clues}
    assert by_id["office_photo"].skill == "觉察"
    assert by_id["office_photo"].dv == 9
    assert "芭芭拉" in by_id["office_photo"].text


def test_opera_students_use_the_three_layer_shape():
    story = S.compile_story("opera")
    scene = story.scene("a1.students")
    assert scene.npcs == ()
    assert scene.interactable("student").type == "npc"
    assert scene.interactable("student").memory is None
    assert scene.interactable("poster").type == "object"
    assert [t.id for t in scene.interactable("student").topics] == ["论文"]
    assert [t.id for t in scene.interactable("student_vamp").topics] == [
        "吸血鬼"]
    assert [t.id for t in scene.interactable("student_fashion").topics] == [
        "演出"]
    assert scene.interactable("poster").actions[0]["id"] == "buy_ticket"
    opera_exit = next(e for e in story.outgoing(scene.id)
                      if e.to == "a1.opera_intro")
    assert [s["op"] for s in opera_exit.steps] == ["take"]


def test_opera_office_objects_share_one_type():
    story = S.compile_story("opera")
    scene = story.scene("a2.office_in")
    by_id = {it.id: it for it in scene.interactables}
    assert set(by_id) == {"desk", "wardrobe", "fridge"}
    assert {it.type for it in by_id.values()} == {"object"}
    assert {a["id"] for a in by_id["fridge"].actions} >= {
        "search_fridge", "open_fridge_muscle", "open_fridge_lockpick",
        "break_fridge", "loot_fridge",
    }


def test_opera_aftermath_is_a_separate_scene():
    story = S.compile_story("opera")
    aftermath = story.scene("a1.aftermath")
    assert aftermath.interactable("master").type == "npc"
    assert [e.to for e in story.exits("a1.aftermath")] == ["a2.noodles"]
    win = next(e for e in story.outgoing("a1.opera") if e.when == C.Battle("won"))
    assert win.to == "a1.aftermath"


def test_opera_story_secrets_compile_as_dm_only_data():
    story = S.compile_story("opera")
    by_id = {secret.id: secret for secret in story.secrets}
    assert "master_plan" in by_id
    assert "russwin_goal" in by_id
    assert "barbara_husband" in by_id
    assert by_id["master_plan"].source.startswith("playbook_opera.txt:")


def test_story_triggers_are_static_data_not_executor_methods():
    story = S.compile_story("opera")
    opera = story.triggers_for("a1.opera_intro", "scene_beat")
    assert len(opera) == 1
    assert opera[0].id == "opera_gunshots"
    assert opera[0].match == {"beat": "演出被枪声打断"}
    assert [step["op"] for step in opera[0].steps] == [
        "record", "move", "battle"]
    assert opera[0].timing == "immediate"

    altar = story.triggers_for("a3.chapel", "zone_enter")
    assert altar[0].id == "altar_turrets"
    assert altar[0].match == {"zone": "approach_altar"}
    assert altar[0].once is True

    victim = story.triggers_for("a3.hall", "scene_enter")
    assert victim[0].id == "hanging_victim_dies"
    assert victim[0].timing == "soon"
    assert victim[0].match == {"subject": "被吊起的帮派成员"}


def test_invalid_trigger_is_rejected_at_compile_time():
    raw = _base()
    raw["acts"][0]["scenes"][0]["triggers"] = [{
        "id": "bad",
        "event": "teleport",
        "steps": [{"op": "record", "kind": "note", "text": "x"}],
    }]
    with pytest.raises(S.StoryError) as exc:
        S.compile_dict(raw)
    assert "trigger.event" in str(exc.value)


def test_invalid_trigger_timing_is_rejected():
    raw = _base()
    raw["acts"][0]["scenes"][0]["triggers"] = [{
        "id": "bad_time",
        "event": "scene_enter",
        "timing": "three_seconds",
        "steps": [{"op": "record", "kind": "note", "text": "x"}],
    }]
    with pytest.raises(S.StoryError) as exc:
        S.compile_dict(raw)
    assert "trigger.timing" in str(exc.value)


def test_opera_noodles_uses_interactables_and_hides_rayfield_until_contact():
    story = S.compile_story("opera")
    scene = story.scene("a2.noodles")
    assert scene.npcs == ()
    by_id = {it.id: it for it in scene.interactables}
    assert by_id["counter"].type == "object"
    assert by_id["student"].type == "npc"
    assert by_id["vampire_crowd"].type == "npc"
    assert by_id["vampire_crowd"].topics == ()
    assert by_id["vampire_crowd"].extra["count"] == "=pc*2"
    assert by_id["vampire_crowd"].extra["if_combat"]["method"] == "烟雾弹"
    assert by_id["rayfield"].visible_if == C.Flag("met:rayfield")
    assert by_id["rayfield"].memory == {}


def test_opera_entry_survivors_override_previous_combat_script():
    story = S.compile_story("opera")
    groups = story.scene("a3.entry").encounter.groups
    refs = {g["ref"]: g for g in groups if isinstance(g, dict) and g.get("ref")}
    assert refs["opera_clown"]["script"] == {}
    assert refs["opera_monk"]["script"] == {}


# ---------- 三层剧本结构：场景 / 互动点 / 互动内容 ----------


def _three_layer_story(**scene_over):
    scene = {
        "id": "s1",
        "name": "公交站",
        "text": "",
        "clues": [{"id": "paper", "text": "导师不看邮件。"}],
        "interactables": [
            {
                "id": "student",
                "type": "npc",
                "label": "学生",
                "voice": "叽叽喳喳",
                "personality": "爱八卦但怕惹事",
                "topics": [{
                    "id": "论文",
                    "keywords": ["导师", "邮件"],
                    "check": {"skill": "察言观色", "dv": 13},
                    "reveals": [{"clue": "paper"}],
                    "sets": [{"talked": {"npc": "student", "topic": "论文"}}],
                }],
            },
            {
                "id": "poster",
                "type": "object",
                "label": "演出海报",
                "actions": [{
                    "id": "buy_ticket",
                    "trigger": ["买票"],
                    "steps": [
                        {"op": "charge", "eb": 50},
                        {"op": "grant", "item": "演出票"},
                    ],
                }],
            },
        ],
        "exits": [{
            "to": "s2",
            "when": {"item": "演出票"},
            "steps": [{"op": "take", "item": "演出票"}],
        }],
    }
    scene.update(scene_over)
    return {
        "id": "three",
        "acts": [{"id": "a1", "goal": "g", "scenes": [
            scene,
            {"id": "s2", "name": "剧院", "ending": "e"},
        ]}],
        "endings": {"e": "完"},
    }


def test_three_layer_scene_compiles():
    story = S.compile_dict(_three_layer_story())
    scene = story.scene("s1")
    assert [it.id for it in scene.interactables] == ["student", "poster"]
    student = scene.interactable("student")
    assert student.type == "npc"
    assert student.label == "学生"
    assert student.memory is None                 # 简单 NPC
    assert student.topics[0].id == "论文"
    poster = scene.interactable("poster")
    assert poster.type == "object"
    assert poster.actions[0]["id"] == "buy_ticket"


def test_topic_check_can_offer_multiple_equivalent_skills():
    raw = _three_layer_story()
    topic = raw["acts"][0]["scenes"][0]["interactables"][0]["topics"][0]
    topic["check"] = {
        "skills": ["犯罪学", "图书馆检索", "街头智慧"],
        "dv": 13,
    }
    story = S.compile_dict(raw)
    check = story.scene("s1").interactable("student").topics[0].check
    assert check.skills == ("犯罪学", "图书馆检索", "街头智慧")
    assert check.dv == 13


def test_interactable_npc_is_visible_through_story_npc_api():
    story = S.compile_dict(_three_layer_story())
    npc = story.npc("student", "s1")
    assert npc["name"] == "学生"
    assert npc["voice"] == "叽叽喳喳"
    assert npc["topics"][0]["id"] == "论文"


def test_important_npc_is_distinguished_only_by_memory_field():
    raw = _three_layer_story()
    raw["acts"][0]["scenes"][0]["interactables"][0]["memory"] = {}
    story = S.compile_dict(raw)
    student = story.scene("s1").interactable("student")
    assert student.memory == {}


@pytest.mark.parametrize("kind", ["container", "device", "npc2"])
def test_interactable_type_is_closed_set(kind):
    raw = _three_layer_story()
    raw["acts"][0]["scenes"][0]["interactables"][1]["type"] = kind
    with pytest.raises(S.StoryError) as exc:
        S.compile_dict(raw)
    assert "npc/object" in str(exc.value)


def test_duplicate_interactable_id_is_rejected():
    raw = _three_layer_story()
    raw["acts"][0]["scenes"][0]["interactables"][1]["id"] = "student"
    with pytest.raises(S.StoryError) as exc:
        S.compile_dict(raw)
    assert "interactable id 重复" in str(exc.value)


def test_topic_cannot_reveal_unregistered_clue():
    raw = _three_layer_story()
    topic = raw["acts"][0]["scenes"][0]["interactables"][0]["topics"][0]
    topic["reveals"] = [{"clue": "not_here"}]
    with pytest.raises(S.StoryError) as exc:
        S.compile_dict(raw)
    assert "未登记的线索" in str(exc.value)


def test_action_move_target_is_validated_at_compile_time():
    raw = _three_layer_story()
    raw["acts"][0]["scenes"][0]["interactables"].append({
        "id": "lever",
        "type": "object",
        "label": "机关",
        "actions": [{
            "id": "pull_lever",
            "steps": [{"op": "move", "to": "ghost_scene"}],
        }],
    })
    with pytest.raises(S.StoryError) as exc:
        S.compile_dict(raw)
    assert "pull_lever" in str(exc.value)
    assert "ghost_scene" in str(exc.value)


# ---------- 编译期校验（写错要炸） ----------


def _base(**over):
    raw = {
        "id": "t",
        "title": "测试",
        "acts": [{"id": "a1", "title": "一", "goal": "g",
                  "scenes": [{"id": "s1", "name": "起点", "text": "",
                              "exits": ["s2"]},
                             {"id": "s2", "name": "终点", "text": "",
                              "ending": "e1"}]}],
        "endings": {"e1": "完"},
    }
    raw.update(over)
    return raw


def test_compile_minimal_story():
    story = S.compile_dict(_base())
    assert story.graph() == {"s1": ["s2"], "s2": []}


def test_dangling_exit_is_rejected():
    raw = _base()
    raw["acts"][0]["scenes"][0]["exits"] = ["ghost"]
    with pytest.raises(S.StoryError) as exc:
        S.compile_dict(raw)
    assert "场景不存在" in str(exc.value)
    assert "ghost" in str(exc.value)


def test_dangling_ending_is_rejected():
    raw = _base()
    raw["acts"][0]["scenes"][1]["ending"] = "nope"
    with pytest.raises(S.StoryError) as exc:
        S.compile_dict(raw)
    assert "ending 不存在" in str(exc.value)


def test_dead_end_is_rejected():
    """没有出边、也不是结局的场景 = 玩家会卡死。编译期就要拦。"""
    raw = _base()
    raw["acts"][0]["scenes"][1].pop("ending")
    with pytest.raises(S.StoryError) as exc:
        S.compile_dict(raw)
    assert "死路" in str(exc.value)


def test_unreachable_scene_is_rejected():
    raw = _base()
    raw["acts"][0]["scenes"].append({"id": "island", "name": "孤岛", "text": "",
                                     "ending": "e1"})
    with pytest.raises(S.StoryError) as exc:
        S.compile_dict(raw)
    assert "不可达" in str(exc.value)


def test_duplicate_scene_id_is_rejected():
    raw = _base()
    raw["acts"][0]["scenes"].append({"id": "s1", "name": "重复", "text": "",
                                     "ending": "e1"})
    with pytest.raises(S.StoryError) as exc:
        S.compile_dict(raw)
    assert "重复" in str(exc.value)


def test_conditional_exit_is_supported():
    """「如果跟进就前往支线」——条件写在边上，不是隐藏 if。"""
    raw = _base()
    raw["acts"][0]["scenes"][0]["exits"] = [
        {"to": "s2", "when": {"talked": {"npc": "student", "topic": "论文"}}}]
    story = S.compile_dict(raw)
    edge = story.outgoing("s1")[0]
    assert edge.when == C.Talked("student", "论文")


def test_exit_visibility_is_separate_from_traversal_condition():
    raw = _base()
    raw["acts"][0]["scenes"][0]["exits"] = [{
        "to": "s2",
        "visible_if": {"flag": "route:known"},
        "when": {"item": "钥匙"},
    }]
    story = S.compile_dict(raw)
    edge = story.outgoing("s1")[0]
    assert edge.visible_if == C.Flag("route:known")
    assert edge.when == C.Item("钥匙")

    hidden = C.Context(world=C.World(items={"钥匙"}))
    assert story.available("s1", hidden) == []

    known = C.Context(world=C.World(
        flags={"route:known"}, items={"钥匙"}))
    assert story.available("s1", known) == [edge]


def test_bad_exit_visibility_is_rejected_at_compile_time():
    raw = _base()
    raw["acts"][0]["scenes"][0]["exits"] = [{
        "to": "s2",
        "visible_if": {"teleport": "moon"},
    }]
    with pytest.raises(S.StoryError) as exc:
        S.compile_dict(raw)
    assert "visible_if" in str(exc.value)


def test_clue_visibility_and_investigation_condition_are_parsed():
    raw = _base()
    raw["acts"][0]["scenes"][0]["clues"] = [{
        "id": "hidden_note",
        "text": "抽屉背板后有刻字。",
        "visible_if": {"flag": "desk:opened"},
        "when": {"flag": "light:on"},
    }]
    story = S.compile_dict(raw)
    clue = story.scene("s1").clues[0]
    assert clue.visible_if == C.Flag("desk:opened")
    assert clue.when == C.Flag("light:on")


def test_non_check_exit_has_no_check():
    """Gate 跟掷骰不绑定：不写 check 的边就是「直接过去」。"""
    story = S.compile_story("opera")
    exits = [e for e in story.outgoing("a1.students") if e.kind == "exit"]
    assert exits and all(e.check is None for e in exits)


# ---------- 当前能走哪些边 ----------


def test_available_filters_by_condition():
    """条件没满足的边不可走；战斗边不在这里返回（由战斗层告知）。"""
    story = S.compile_story("opera")

    # 没聊过学生、也没票：两条出口都不满足条件
    cold = C.Context(world=C.World())
    assert story.available("a1.students", cold) == []

    # 有票 → 能进场；聊过论文 → 能去办公室
    warm = C.Context(world=C.World(items={"演出票"},
                                   talked={"student": {"论文"}}))
    assert {e.to for e in story.available("a1.students", warm)} == {
        "a1.opera_intro", "a2.office"}

    # 加了条件之后，条件不满足就不可走
    raw = _base()
    raw["acts"][0]["scenes"][0]["exits"] = [
        {"to": "s2", "when": {"talked": {"npc": "student"}}},
        {"to": "s2", "when": "always", "label": "备用"},
    ]
    story2 = S.compile_dict(raw)
    got = story2.available("s1", C.Context(world=C.World()))
    assert len(got) == 1 and got[0].label == "备用"
    warm = C.Context(world=C.World(talked={"student": set()}))
    assert len(story2.available("s1", warm)) == 2


def test_available_excludes_battle_edges():
    story = S.compile_story("opera")
    ctx = C.Context(world=C.World(battle="won"))
    got = story.available("a3.chapel", ctx)
    assert all(e.kind != "battle" for e in got)


# ---------- 红线：不许为具体动作写方法 ----------


def test_no_verb_specific_api():
    """引擎里不许出现「买票 / 撬锁 / 炸炮塔」这类专用方法。

    这些都是数据（边 + 条件），不是代码。一旦有人加 `def buy_ticket`，
    这条路就会越走越窄，最后回到 45 个 if 的老路。
    """
    forbidden = ("buy_ticket", "pick_lock", "blow_up", "haggle", "sneak_in")
    for module in (S, C):
        names = dir(module)
        for name in forbidden:
            assert name not in names, (module.__name__ + " 出现了专用方法 " + name)
    # 公开 API 里也不许有「动词 + 名词」形状的一堆函数
    public = [n for n in dir(S) if not n.startswith("_")]
    assert len(public) < 40, "公开 API 太多了，说明又开始往里堆功能了"
