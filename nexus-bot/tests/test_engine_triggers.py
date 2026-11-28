"""触发器运行时：事件产生 -> 匹配 -> timing/once -> 通用 Action 执行。"""

from __future__ import annotations

import sqlite3

from engine import save as SV
from engine import story as S
from engine.triggers import TriggerRuntime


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
    conn.commit()
    return conn


def _save(conn):
    return SV.Save(conn=conn, group_id="qq:1", campaign_id=1)


def _runtime(conn, scenes):
    story = S.compile_dict({
        "id": "t",
        "acts": [{"id": "a", "goal": "g", "scenes": scenes}],
        "endings": {"e": "完"},
    })
    return TriggerRuntime(story, _save(conn))


def _scene(scene_id, *, triggers=(), exits=("s2",)):
    return {
        "id": scene_id,
        "name": scene_id,
        "text": "",
        "triggers": list(triggers),
        "exits": list(exits),
    }


def _end_scene():
    return {"id": "s2", "name": "s2", "text": "", "ending": "e"}


# ---------- once / repeatable ----------


def test_immediate_trigger_fires_once():
    conn = _conn()
    rt = _runtime(conn, [
        _scene("s1", triggers=[{
            "id": "t_imm", "event": "scene_enter",
            "steps": [{"op": "record", "kind": "note", "text": "boom"}],
        }]),
        _end_scene(),
    ])
    first = rt.emit("scene_enter", {})
    assert first.ran == ["t_imm"]
    assert rt.save.trigger_fired("t_imm")
    assert [e["summary"] for e in rt.save.events(kinds=["note"])] == ["boom"]

    second = rt.emit("scene_enter", {})
    assert second.ran == []
    assert second.skipped == ["t_imm"]


def test_repeatable_trigger_fires_every_time():
    conn = _conn()
    rt = _runtime(conn, [
        _scene("s1", triggers=[{
            "id": "t_rep", "event": "scene_enter", "once": False,
            "steps": [{"op": "record", "kind": "note", "text": "again"}],
        }]),
        _end_scene(),
    ])
    assert rt.emit("scene_enter", {}).ran == ["t_rep"]
    assert rt.emit("scene_enter", {}).ran == ["t_rep"]
    assert not rt.save.trigger_fired("t_rep")


# ---------- 匹配与条件 ----------


def test_match_is_a_subset_of_payload():
    conn = _conn()
    rt = _runtime(conn, [
        _scene("s1", triggers=[{
            "id": "t_beat", "event": "scene_beat",
            "match": {"beat": "演出被枪声打断"},
            "steps": [{"op": "record", "kind": "note", "text": "bang"}],
        }]),
        _end_scene(),
    ])
    assert rt.emit("scene_beat", {"beat": "别的节拍"}).ran == []
    assert rt.emit("scene_beat", {"beat": "演出被枪声打断"}).ran == ["t_beat"]


def test_match_supports_list_membership():
    conn = _conn()
    rt = _runtime(conn, [
        _scene("s1", triggers=[{
            "id": "t_dead", "event": "combat_event",
            "match": {"all_dead": "自动炮塔"},
            "steps": [{"op": "record", "kind": "note", "text": "炮塔全灭"}],
        }]),
        _end_scene(),
    ])
    assert rt.emit("combat_event", {"all_dead": ["自动炮塔"]}).ran == ["t_dead"]
    assert rt.emit("combat_event", {"all_dead": ["鲁思文勋爵"]}).ran == []


def test_when_condition_gates_trigger():
    conn = _conn()
    rt = _runtime(conn, [
        _scene("s1", triggers=[{
            "id": "t_when", "event": "zone_enter",
            "match": {"zone": "z"},
            "when": {"flag": "gate"},
            "steps": [{"op": "record", "kind": "note", "text": "gated"}],
        }]),
        _end_scene(),
    ])
    cold = rt.emit("zone_enter", {"zone": "z"})
    assert cold.ran == [] and cold.skipped == ["t_when"]
    rt.save.mark_flag("gate")
    assert rt.emit("zone_enter", {"zone": "z"}).ran == ["t_when"]


# ---------- timing ----------


def test_soon_trigger_queues_and_resolves():
    conn = _conn()
    rt = _runtime(conn, [
        _scene("s1", triggers=[{
            "id": "t_soon", "event": "scene_enter", "timing": "soon",
            "steps": [{"op": "mark", "kind": "flag", "id": "f:soon"}],
        }]),
        _end_scene(),
    ])
    out = rt.emit("scene_enter", {})
    assert out.ran == [] and out.pending == ["t_soon"]
    assert not rt.save.has_flag("f:soon")
    assert rt.pending() == [{
        "trigger_id": "t_soon", "scene": "s1", "timing": "soon"}]

    resolved = rt.resolve("t_soon")
    assert resolved.ran == ["t_soon"]
    assert rt.save.has_flag("f:soon")
    assert rt.pending() == []
    assert rt.save.trigger_fired("t_soon")


def test_resolve_unknown_trigger_returns_empty():
    conn = _conn()
    rt = _runtime(conn, [_scene("s1"), _end_scene()])
    assert rt.resolve("nope").ran == []


def test_scene_end_trigger_flushes_when_leaving():
    conn = _conn()
    rt = _runtime(conn, [
        _scene("s1", triggers=[{
            "id": "t_end", "event": "scene_enter", "timing": "scene_end",
            "steps": [{"op": "mark", "kind": "flag", "id": "f:end"}],
        }]),
        _end_scene(),
    ])
    assert rt.emit("scene_enter", {}).pending == ["t_end"]
    assert not rt.save.has_flag("f:end")

    flushed = rt.flush_scene_end("s1")
    assert flushed.ran == ["t_end"]
    assert rt.save.has_flag("f:end")
    assert rt.pending() == []


# ---------- 换场与持久化 ----------


def test_trigger_move_can_reach_target_without_an_exit():
    conn = _conn()
    rt = _runtime(conn, [
        _scene("s1", exits=[], triggers=[{
            "id": "t_move", "event": "zone_enter",
            "match": {"zone": "approach"},
            "steps": [{"op": "move", "to": "s2"}],
        }]),
        _end_scene(),
    ])
    out = rt.emit("zone_enter", {"zone": "approach"})
    assert out.ran == ["t_move"]
    assert rt.save.scene() == "s2"


def test_trigger_history_persists_across_save_handles():
    conn = _conn()
    rt = _runtime(conn, [
        _scene("s1", triggers=[{
            "id": "t_hist", "event": "scene_enter",
            "steps": [{"op": "record", "kind": "note", "text": "x"}],
        }]),
        _end_scene(),
    ])
    assert rt.emit("scene_enter", {}).ran == ["t_hist"]
    assert _save(conn).trigger_fired("t_hist")
