"""剧情状态机：三个通用动词 + DM 提示词 + 真实歌剧剧本的触发器接线。"""

from __future__ import annotations

import json
import sqlite3

from engine import save as SV
from engine import story as S
from engine.drama import Drama


# ---------- 夹具 ----------


def _conn(scene: str = "s1"):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE campaigns (id INTEGER PRIMARY KEY, title TEXT, status TEXT,
            scene TEXT, scenario TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE group_sessions (group_id TEXT PRIMARY KEY,
            campaign_id INTEGER, mode TEXT, updated_at TEXT);
        CREATE TABLE clues_found (group_id TEXT, campaign_id INTEGER,
            clue_id TEXT, found_by TEXT, created_at TEXT,
            PRIMARY KEY (group_id, clue_id));
        CREATE TABLE scene_progress (campaign_id INTEGER, scene TEXT,
            clues_found TEXT DEFAULT '[]', npcs_talked TEXT DEFAULT '[]',
            gates_passed TEXT DEFAULT '[]', off_track INTEGER DEFAULT 0,
            nudged TEXT DEFAULT '[]', battle_result TEXT DEFAULT '',
            updated_at TEXT, PRIMARY KEY (campaign_id, scene));
        CREATE TABLE campaign_flags (campaign_id INTEGER, name TEXT,
            value TEXT DEFAULT '', created_at TEXT,
            PRIMARY KEY (campaign_id, name));
        CREATE TABLE trigger_history (campaign_id INTEGER, trigger_id TEXT,
            scene TEXT DEFAULT '', timing TEXT DEFAULT '', fired_at TEXT,
            PRIMARY KEY (campaign_id, trigger_id));
        CREATE TABLE pending_triggers (campaign_id INTEGER, trigger_id TEXT,
            scene TEXT DEFAULT '', timing TEXT DEFAULT '', created_at TEXT,
            PRIMARY KEY (campaign_id, trigger_id));
        CREATE TABLE characters (id INTEGER PRIMARY KEY, group_id TEXT,
            owner_qq TEXT, name TEXT, template TEXT, concept TEXT, stats TEXT,
            skills TEXT, gear TEXT, perks TEXT, state TEXT,
            created_at TEXT, updated_at TEXT);
        CREATE TABLE npc_memory (campaign_id INTEGER, npc_key TEXT,
            met INTEGER DEFAULT 0, attitude INTEGER DEFAULT 5,
            bounds TEXT DEFAULT '[0,10]', relations TEXT DEFAULT '[]',
            exchanges TEXT DEFAULT '[]', impression TEXT DEFAULT '[]',
            updated_at TEXT, PRIMARY KEY (campaign_id, npc_key));
        CREATE TABLE plot_marks (campaign_id INTEGER, mark_id TEXT, scene TEXT,
            what TEXT, weight INTEGER DEFAULT 1, keywords TEXT DEFAULT '[]',
            created_at TEXT, PRIMARY KEY (campaign_id, mark_id));
        CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT,
            campaign_id INTEGER, group_id TEXT, kind TEXT, actor TEXT,
            summary TEXT, data TEXT DEFAULT '{}', created_at TEXT);
        """
    )
    conn.execute(
        "INSERT INTO campaigns VALUES (1,'团','active',?,'opera','x','x')",
        (scene,),
    )
    conn.execute(
        "INSERT INTO group_sessions VALUES ('qq:1',1,'active','x')")
    conn.execute(
        "INSERT INTO characters"
        " (group_id, owner_qq, name, template, stats, skills, gear, state,"
        "  created_at, updated_at)"
        " VALUES ('qq:1','u1','测试','独狼',?,?,?,?, 'x','x')",
        (
            json.dumps({"BODY": 8, "WILL": 6}, ensure_ascii=False),
            json.dumps({"觉察": 6, "撬锁": 6, "运动": 6}, ensure_ascii=False),
            json.dumps([], ensure_ascii=False),
            json.dumps({"hp": 40, "max_hp": 40, "sp": 11, "eb": 500,
                        "humanity": 50}, ensure_ascii=False),
        ),
    )
    conn.commit()
    return conn


def _save(conn):
    return SV.Save(conn=conn, group_id="qq:1", campaign_id=1)


def _mini_story():
    return S.compile_dict({
        "id": "d",
        "acts": [{"id": "a", "goal": "找到出口", "scenes": [
            {
                "id": "s1",
                "name": "起点",
                "text": "一个房间。",
                "triggers": [{
                    "id": "t_end", "event": "scene_enter",
                    "timing": "scene_end",
                    "steps": [{"op": "mark", "kind": "flag",
                               "id": "f:end"}],
                }],
                "interactables": [
                    {
                        "id": "student",
                        "type": "npc",
                        "label": "学生",
                        "topics": [{
                            "id": "论文",
                            "reveals": [{"text": "导师不回邮件。"}],
                            "sets": [{"talked": {"npc": "student",
                                               "topic": "论文"}}],
                        }],
                    },
                    {
                        "id": "poster",
                        "type": "object",
                        "label": "海报",
                        "actions": [{
                            "id": "buy_ticket",
                            "steps": [{"op": "record", "kind": "note",
                                       "text": "买了票"}],
                        }],
                    },
                    {
                        "id": "door",
                        "type": "object",
                        "label": "门",
                        "actions": [{
                            "id": "enter",
                            "steps": [{"op": "move", "to": "s2"}],
                        }],
                    },
                ],
                "exits": ["s2"],
            },
            {"id": "s2", "name": "终点", "text": "", "ending": "e"},
        ]}],
        "endings": {"e": "完"},
    })


# ---------- 三个通用动词 ----------


def test_move_traverses_edge_and_flushes_scene_end():
    conn = _conn("s1")
    drama = Drama(_mini_story(), _save(conn))
    drama.emit("scene_enter", {})
    result = drama.move("s2")
    assert result.ok and result.moved_to == "s2" and result.scene == "s2"
    assert drama.save.has_flag("f:end")
    assert drama.save.scene() == "s2"


def test_move_rejects_unknown_target():
    conn = _conn("s1")
    drama = Drama(_mini_story(), _save(conn))
    result = drama.move("ghost")
    assert not result.ok
    assert "不是本场能走的路" in result.reason


def test_talk_runs_topic_and_emits_topic_result():
    conn = _conn("s1")
    save = _save(conn)
    drama = Drama(_mini_story(), save)
    result = drama.talk("student", "论文")
    assert result.ok
    assert save.world().talked_about("student", "论文")
    assert result.triggers[0].ran == []


def test_act_runs_action_and_emits_action_completed():
    conn = _conn("s1")
    drama = Drama(_mini_story(), _save(conn))
    result = drama.act("buy_ticket")
    assert result.ok and result.scene == "s1"
    assert [e["summary"] for e in drama.save.events(kinds=["note"])] == ["买了票"]


def test_act_with_move_flushes_and_enters_new_scene():
    conn = _conn("s1")
    drama = Drama(_mini_story(), _save(conn))
    drama.emit("scene_enter", {})
    result = drama.act("enter")
    assert result.ok and result.moved_to == "s2"
    assert drama.save.scene() == "s2"
    assert drama.save.has_flag("f:end")


def test_prompt_contains_scene_goal_exits_actions_and_pending():
    conn = _conn("s1")
    drama = Drama(_mini_story(), _save(conn))
    prompt = drama.prompt()
    assert prompt["scene"] == "s1"
    assert prompt["scene_name"] == "起点"
    assert "出口" in prompt["goal"]
    assert [e["to"] for e in prompt["exits"]] == ["s2"]
    assert {"buy_ticket", "enter", "talk:student:论文"} <= {
        a["id"] for a in prompt["actions"]}
    text = drama.prompt_text()
    assert "起点" in text and "s2" in text


# ---------- 真实歌剧剧本 ----------


def test_opera_gunshots_beat_moves_and_starts_battle():
    conn = _conn("a1.opera_intro")
    story = S.compile_story("opera")
    drama = Drama(story, _save(conn))
    outcome = drama.beat("演出被枪声打断")
    assert outcome.ran == ["opera_gunshots"]
    assert drama.save.scene() == "a1.opera"
    assert drama.save.trigger_fired("opera_gunshots")
    report = outcome.reports[0]
    battle_step = next(s for s in report.steps if s.op == "battle")
    assert battle_step.data["groups"]


def test_opera_hanging_victim_is_soon_pending_then_resolvable():
    conn = _conn("a3.hall")
    story = S.compile_story("opera")
    drama = Drama(story, _save(conn))
    outcome = drama.emit("scene_enter", {})
    assert outcome.pending == ["hanging_victim_dies"]
    assert not drama.save.trigger_fired("hanging_victim_dies")

    resolved = drama.resolve("hanging_victim_dies")
    assert resolved.ran == ["hanging_victim_dies"]
    assert drama.save.has_flag("death:hanging_victim")
    assert drama.save.trigger_fired("hanging_victim_dies")
    assert drama.pending() == []


def test_opera_altar_turrets_fire_on_zone_enter():
    conn = _conn("a3.chapel")
    story = S.compile_story("opera")
    drama = Drama(story, _save(conn))
    outcome = drama.zone("approach_altar")
    assert outcome.ran == ["altar_turrets"]
    assert drama.save.scene() == "a3.chapel"
    report = outcome.reports[0]
    battle_step = next(s for s in report.steps if s.op == "battle")
    assert battle_step.data["groups"]


def test_opera_chapel_prompt_lists_zones():
    conn = _conn("a3.chapel")
    drama = Drama(S.compile_story("opera"), _save(conn))
    assert drama.prompt()["zones"] == ["approach_altar"]
