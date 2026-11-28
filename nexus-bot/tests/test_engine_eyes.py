"""眼（engine/eyes.py）：只读查询的形状与边界。

验收三件事：
1. 每个原子都返回 {ok: bool, ...}，读不到就 ok=False + why，绝不猜
2. 派生值现算（重伤线、伤势惩罚），不依赖存档冗余列
3. 注入的回调失败不能炸眼
"""

from __future__ import annotations

import json

import pytest

from engine import eyes as E
from engine import save as SV
from engine import story as S


def _conn():
    import sqlite3

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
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
        CREATE TABLE characters (id INTEGER PRIMARY KEY, group_id TEXT,
            owner_qq TEXT, name TEXT, template TEXT, concept TEXT,
            stats TEXT, skills TEXT, gear TEXT, perks TEXT, state TEXT,
            created_at TEXT, updated_at TEXT);
        CREATE TABLE easy_cards (group_id TEXT, owner_qq TEXT, name TEXT,
            data TEXT);
        CREATE TABLE npc_memory (campaign_id INTEGER, npc_key TEXT,
            met INTEGER DEFAULT 0, attitude INTEGER DEFAULT 5,
            bounds TEXT DEFAULT '[0,10]', relations TEXT DEFAULT '[]',
            exchanges TEXT DEFAULT '[]', impression TEXT DEFAULT '[]',
            updated_at TEXT, PRIMARY KEY (campaign_id, npc_key));
        CREATE TABLE plot_marks (campaign_id INTEGER, mark_id TEXT,
            scene TEXT, what TEXT, weight INTEGER DEFAULT 1,
            keywords TEXT DEFAULT '[]', created_at TEXT,
            PRIMARY KEY (campaign_id, mark_id));
        CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT,
            campaign_id INTEGER, group_id TEXT, kind TEXT, actor TEXT,
            summary TEXT, data TEXT DEFAULT '{}', created_at TEXT);
        CREATE TABLE campaign_actors (campaign_id INTEGER, actor_id TEXT,
            name TEXT, kind TEXT, status TEXT, hp INTEGER, max_hp INTEGER,
            scene TEXT, side TEXT, preset TEXT, fate TEXT,
            withdraw_at INTEGER DEFAULT 0, script TEXT DEFAULT '{}',
            data TEXT DEFAULT '{}', updated_at TEXT,
            PRIMARY KEY (campaign_id, actor_id));
        CREATE TABLE combats (group_id TEXT PRIMARY KEY, net TEXT DEFAULT '{}',
            active INTEGER DEFAULT 1);
    """)
    conn.execute("INSERT INTO campaigns VALUES (1,'歌剧院','active','a1.hook','opera','x','y')")
    conn.execute("INSERT INTO group_sessions VALUES ('qq:1',1,'active','x')")
    conn.commit()
    return conn


def _card(conn, owner="u1", state=None, skills=None):
    if state is None:
        state = {"hp": 40, "max_hp": 40, "sp": 11, "eb": 500}
    conn.execute(
        "INSERT INTO characters (group_id, owner_qq, name, template, stats,"
        " skills, gear, perks, state) VALUES ('qq:1',?,'阿飞','独狼',?,?,"
        " '[]','[]',?)",
        (owner,
         json.dumps({"REF": 8, "DEX": 8, "INT": 7, "COOL": 6, "TECH": 5,
                     "WILL": 5, "LUCK": 5, "MOVE": 6, "BODY": 6, "EMP": 5}),
         json.dumps(skills or {"手枪": 6, "觉察": 4}),
         json.dumps(state)),
    )
    conn.commit()


@pytest.fixture()
def env():
    conn = _conn()
    _card(conn)
    save = SV.open_save(conn, "qq:1")
    story = S.compile_story("opera")
    return E.Eyes(save=save, story=story)


# ---------- 形状 ----------


def test_every_atom_returns_ok_envelope(env):
    for name in ("self", "party", "npc", "look", "map", "fight", "campaign",
                 "progress", "flags", "actors", "memory", "secrets"):
        got = getattr(env, name)()
        assert isinstance(got, dict), name
        assert "ok" in got, name
        assert isinstance(got["ok"], bool), name


def test_json_serialisable(env):
    """眼返回的东西必须能直接序列化——DM 层不想处理怪对象。"""
    for name in ("self", "party", "npc", "look", "campaign", "progress",
                 "flags", "actors", "memory", "secrets"):
        json.dumps(getattr(env, name)(), ensure_ascii=False)


# ---------- 读不到就说读不到 ----------


def test_no_cards_is_explicit():
    conn = _conn()
    save = SV.open_save(conn, "qq:1")
    story = S.compile_story("opera")
    eyes = E.Eyes(save=save, story=story)
    got = eyes.self()
    assert got["ok"] is False
    assert "角色卡" in got["why"]


def test_map_without_provider_says_why(env):
    got = env.map()
    assert got["ok"] is False
    assert "地图" in got["why"]


def test_fight_without_provider_says_why(env):
    got = env.fight()
    assert got["ok"] is False
    assert "战斗" in got["why"]


def test_provider_crash_does_not_break_eyes(env):
    def boom():
        raise RuntimeError("核心层炸了")

    env.map_view = boom
    env.fight_view = boom
    assert env.map()["ok"] is False
    assert env.fight()["ok"] is False


# ---------- 派生值现算 ----------


def test_self_derives_wound_from_max_hp(env):
    got = env.self()
    assert got["ok"] is True
    assert got["card"]["wound"] == 20          # 40 // 2


def test_self_computes_crit_penalty(env):
    conn = _conn()
    _card(conn, state={"hp": 30, "max_hp": 40, "sp": 11, "eb": 0,
                       "crits": ["arm_lost"]})
    save = SV.open_save(conn, "qq:1")
    eyes = E.Eyes(save=save, story=S.compile_story("opera"))
    got = eyes.self()
    assert got["ok"] is True
    assert got["card"]["crits"], "伤势要列出来"
    assert "penalty" in got["card"]


def test_unknown_crit_id_is_reported_not_crashed(env):
    conn = _conn()
    _card(conn, state={"hp": 30, "max_hp": 40, "crits": ["nope_not_real"]})
    save = SV.open_save(conn, "qq:1")
    eyes = E.Eyes(save=save, story=S.compile_story("opera"))
    got = eyes.self()
    assert got["ok"] is True
    assert got["card"]["crits"][0].get("why") or got["card"]["crits"][0].get("zh") == ""


# ---------- 出口可用性（剧本 when 真正生效） ----------


def test_look_marks_exit_unavailable_without_ticket(env):
    env.save.set_scene("a1.students")
    got = env.look()
    assert got["ok"] is True
    by_to = {e["to"]: e for e in got["exits"]}
    assert by_to["a1.opera_intro"]["ok"] is False
    assert "演出票" in by_to["a1.opera_intro"]["why"]


def test_look_marks_exit_available_with_ticket(env):
    env.save.set_scene("a1.students")
    env.save.mark_flag("dummy")            # 触发一次 world 重建
    from engine import conditions as C
    env.save.grant_item = None
    # 直接用 ops 给票
    from engine import ops as O
    ops = O.Ops(env.story, env.save)
    ops.grant("u1", "演出票", kind="quest")
    got = env.look()
    by_to = {e["to"]: e for e in got["exits"]}
    assert by_to["a1.opera_intro"]["ok"] is True


def test_look_shows_visible_interactables_and_their_actions(env):
    env.save.set_scene("a1.students")
    got = env.look()
    by_id = {it["id"]: it for it in got["interactables"]}
    assert by_id["student"]["type"] == "npc"
    assert by_id["student"]["memory_enabled"] is False
    assert {t["id"] for t in by_id["student"]["topics"]} == {"论文"}
    assert {t["id"] for t in by_id["student_vamp"]["topics"]} == {"吸血鬼"}
    assert {t["id"] for t in by_id["student_fashion"]["topics"]} == {"演出"}
    assert by_id["poster"]["type"] == "object"
    assert by_id["poster"]["actions"][0]["id"] == "buy_ticket"
    assert by_id["poster"]["actions"][0]["available"] is True


def test_simple_npc_has_no_memory_blob(env):
    env.save.set_scene("a1.students")
    got = env.npc("student")
    npc = got["npcs"][0]
    assert npc["name"] == "抱着论文夹的学生"
    assert npc["memory_enabled"] is False
    assert npc["memory"] is None


def test_eye_returns_story_and_npc_secrets(env):
    got = env.secrets()
    assert got["ok"] is True
    assert {s["id"] for s in got["secrets"]} >= {
        "master_plan", "russwin_goal", "barbara_husband",
    }

    env.save.set_scene("a1.opera")
    clown = env.npc("clown")["npcs"][0]
    assert clown["secret"]


def _eye_with_story(raw, scene="s1"):
    conn = _conn()
    _card(conn)
    save = SV.open_save(conn, "qq:1")
    save.set_scene(scene)
    story = S.compile_dict(raw)
    return conn, save, E.Eyes(save=save, story=story)


def test_hidden_exit_and_clue_are_not_leaked_by_look():
    raw = {
        "id": "hidden",
        "acts": [{"id": "a1", "goal": "g", "scenes": [
            {
                "id": "s1", "name": "办公室", "text": "",
                "clues": [{
                    "id": "hidden_note", "text": "刻字",
                    "visible_if": {"flag": "desk:opened"},
                }],
                "exits": [{
                    "to": "s2", "label": "隐藏通道",
                    "visible_if": {"flag": "route:known"},
                }],
            },
            {"id": "s2", "name": "暗道", "ending": "e"},
        ]}],
        "endings": {"e": "完"},
    }
    conn, save, eyes = _eye_with_story(raw)
    got = eyes.look()
    assert got["exits"] == []
    assert got["clues"] == []

    save.mark_flag("route:known")
    save.mark_flag("desk:opened")
    got = eyes.look()
    assert got["exits"][0]["state"] == "available"
    assert got["clues"][0]["state"] == "available"
    conn.close()


def test_known_but_locked_exit_is_shown_with_reason():
    raw = {
        "id": "locked",
        "acts": [{"id": "a1", "goal": "g", "scenes": [
            {
                "id": "s1", "name": "走廊", "text": "",
                "exits": [{
                    "to": "s2", "label": "上锁的门",
                    "when": {"item": "门卡"},
                }],
            },
            {"id": "s2", "name": "门后", "ending": "e"},
        ]}],
        "endings": {"e": "完"},
    }
    conn, save, eyes = _eye_with_story(raw)
    got = eyes.look()
    door = got["exits"][0]
    assert door["ok"] is False
    assert door["state"] == "known"
    assert "门卡" in door["why"]
    conn.close()


def test_known_but_locked_clue_is_shown_without_content():
    raw = {
        "id": "locked_clue",
        "acts": [{"id": "a1", "goal": "g", "scenes": [
            {
                "id": "s1", "name": "书房", "text": "",
                "clues": [{
                    "id": "dark_note",
                    "text": "灯亮后才看得见的刻字。",
                    "when": {"flag": "light:on"},
                }],
                "exits": ["s2"],
            },
            {"id": "s2", "name": "门外", "ending": "e"},
        ]}],
        "endings": {"e": "完"},
    }
    conn, save, eyes = _eye_with_story(raw)
    got = eyes.look()
    clue = got["clues"][0]
    assert clue["state"] == "known"
    assert clue["why"] == "flag:light:on"
    assert clue["text"] == ""
    conn.close()


def test_topic_only_clue_stays_hidden_until_found(env):
    env.save.set_scene("a1.students")
    got = env.look()
    assert got["clues"] == []

    env.save.mark_clue("students_paper", by="u1")
    got = env.look()
    clue = next(c for c in got["clues"] if c["id"] == "students_paper")
    assert clue["found"] is True
    assert clue["state"] == "found"
    assert "亨特弗" in clue["text"]


# ---------- 团进度 ----------


def test_campaign_reports_scene_and_status(env):
    got = env.campaign()
    assert got["ok"] is True
    assert got["campaign"]["title"] == "歌剧院"
    assert got["campaign"]["scenario"] == "opera"


def test_progress_empty_is_ok_not_error(env):
    got = env.progress()
    assert got["ok"] is True
    assert got["clues_found"] == []


def test_flags_empty_is_ok(env):
    got = env.flags()
    assert got["ok"] is True
    assert got["flags"] == {}


def test_actors_empty_is_ok(env):
    got = env.actors()
    assert got["ok"] is True
    assert got["actors"] == []


# ---------- mods 摊开四个来源 ----------


def test_mods_lists_base_and_adds(env):
    got = env.mods("手枪")
    assert got["ok"] is True
    assert got["base"]["stat"] == "REF"
    assert got["base"]["stat_value"] == 8
    assert got["base"]["level"] == 6
    assert got["total"] >= got["base"]["total"]


def test_mods_includes_helper_bonus_when_present(env):
    env.helper_mod = lambda owner: {"bonus": 1, "source": "小美", "skill": "手枪"}
    got = env.mods("手枪")
    assert any("补充技能" in a["why"] for a in got["adds"])


def test_mods_env_provider_is_used(env):
    env.env_mod = lambda skill: [{"value": -4, "why": "尖叫",
                                  "src": "encounter.modifiers:scream"}]
    got = env.mods("手枪")
    assert got["adds"][0]["value"] == -4


def test_mods_provider_crash_is_ignored(env):
    def boom(skill):
        raise RuntimeError("x")

    env.env_mod = boom
    got = env.mods("手枪")
    assert got["ok"] is True


# ---------- live 覆盖卡面 ----------


def test_live_snapshot_overrides_card_values(env):
    env.live = lambda owner: {"hp": 12, "sp_eff": 7, "initiative": 9,
                              "x": 3, "y": 4}
    got = env.self()
    assert got["card"]["hp"] == 12
    assert got["card"]["sp_eff"] == 7
    assert got["card"]["in_combat"] is True


def test_party_uses_live_when_available(env):
    env.live = lambda owner: {"hp": 5, "dead": False, "x": 1, "y": 2}
    got = env.party()
    assert got["members"][0]["hp"] == 5
    assert got["members"][0]["pos"] == [1, 2]


# ---------- 简化网行（net） ----------


def test_story_encounter_keeps_net():
    story = S.compile_story("opera")
    net = story.scene("a3.chapel").encounter.net
    assert net["access"]["name"] == "接线盒"
    assert net["access"]["dv"] == 8
    assert net["nodes"][0]["id"] == "turrets"
    assert net["nodes"][0]["effect"]["type"] == "stop_turrets"
    assert net["nodes"][0]["ice"]["atk"] == 6


def test_look_includes_encounter_and_net(env):
    env.save.set_scene("a3.chapel")
    got = env.look()
    assert got["encounter"]["on_win"] == "a3.ending"
    assert got["encounter"]["net"]["access"]["dv"] == 8


def test_net_spec_returns_current_scene_net(env):
    env.save.set_scene("a3.chapel")
    got = env.net_spec()
    assert got["ok"] is True
    assert got["net"]["nodes"][0]["name"] == "炮塔控制节点"


def test_net_spec_none_when_scene_has_no_net(env):
    env.save.set_scene("a1.hook")
    got = env.net_spec()
    assert got["ok"] is False and "why" in got


def test_net_state_reads_combats_net(env):
    env.save.conn.execute(
        "INSERT INTO combats (group_id, net, active) VALUES (?, ?, 1)",
        ("qq:1", json.dumps({
            "u1": {"connected": True, "controlled": ["turrets"]},
            "flags": {"door_open": True},
        })),
    )
    env.save.conn.commit()
    got = env.net_state("u1")
    assert got["ok"] is True and got["connected"] is True
    assert got["controlled"] == ["turrets"]
    assert got["flags"] == {"door_open": True}


def test_net_state_without_combat_says_so(env):
    got = env.net_state("u1")
    assert got["ok"] is False and "why" in got


# ---------- 数据层读口径 ----------


def test_fresh_card_uses_derived_hp(env):
    _card(env.save.conn, owner="u2", state={})
    got = env.self("u2")
    assert got["card"]["max_hp"] == 40
    assert got["card"]["hp"] == 40
    assert got["card"]["wound"] == 20


def test_odd_hp_wound_rounds_up(env):
    _card(env.save.conn, owner="u3", state={"hp": 35, "max_hp": 35})
    got = env.self("u3")
    assert got["card"]["wound"] == 18


def test_template_is_exposed(env):
    assert env.self()["card"]["template"] == "独狼"


def test_sp_eff_includes_cyberwear_armor(env):
    _card(env.save.conn, owner="u4", state={"sp": 0, "cyber": ["皮下护甲"]})
    got = env.self("u4")
    assert got["card"]["sp"] == 0
    assert got["card"]["sp_eff"] == 11


# ---------- 规则书查询 ----------


def test_rules_weapon(env):
    got = env.rules("weapon", "中型手枪")
    assert got["ok"] is True
    assert got["weapon"]["damage"] == "2D6"
    assert got["src"].endswith("weapons_catalog.json")


def test_rules_skill(env):
    got = env.rules("skill", "手枪")
    assert got["ok"] is True
    assert got["skill"]["stat"] == "REF"


def test_rules_cyberware(env):
    got = env.rules("cyberware", "赛博义眼")
    assert got["ok"] is True
    assert got["cyberware"]["hl"] == 7
    assert got["cyberware"]["section"] == "赛博光学组件"


def test_rules_role(env):
    got = env.rules("role", "独狼")
    assert got["ok"] is True
    assert got["role"]["row1"]["BODY"] == 6


def test_rules_crit(env):
    got = env.rules("crit", "气胸")
    assert got["ok"] is True
    assert got["injury"]["key"] == "pneumothorax"


def test_rules_dv(env):
    got = env.rules("dv")
    assert got["ok"] is True
    assert got["dv"]["EVERYDAY"] == 14


def test_rules_catalog(env):
    got = env.rules("catalog", "role")
    assert got["ok"] is True
    assert "独狼" in got["names"]


def test_rules_unknown_domain(env):
    got = env.rules("spaceship")
    assert got["ok"] is False and "why" in got


def test_rules_not_found_has_candidates(env):
    got = env.rules("weapon", "手枪")
    assert got["ok"] is False
    assert got.get("candidates")


# ---------- 检定修正里的伤势 ----------


def test_mods_adds_wound_penalty(env):
    _card(env.save.conn, owner="w1", state={"hp": 10, "max_hp": 40})
    got = env.mods("手枪", "w1")
    assert any(a.get("why", "").startswith("重伤") for a in got["adds"])


def test_mods_adds_critical_penalty(env):
    _card(env.save.conn, owner="w2", state={"hp": 0, "max_hp": 40})
    got = env.mods("手枪", "w2")
    assert any("致命伤" in a.get("why", "") for a in got["adds"])


def test_mods_marks_no_dodge(env):
    _card(env.save.conn, owner="w3",
          state={"hp": 40, "max_hp": 40, "crits": ["leg_lost"]})
    got = env.mods("闪避", "w3")
    assert any(a.get("blocked") for a in got["adds"])
