"""偏离提醒 + 闸门副作用。

设计（主人 2026-11-14）：

* **偏离提醒**：玩家做的事跟剧本无关时委婉拨回来。连续 3 次空转触发，
  本场每类一次（内容引导 / 时间压力），不剧透。
* **闸门副作用**：``on_success`` / ``on_fail`` **只做两件事**——
  写剧情标记、调 NPC 态度。不做策反、不改战斗数值。
"""

from __future__ import annotations

import pytest

from core import db, memory, nudge

CID = 1


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    c.execute(
        "INSERT INTO campaigns (id, title, status, scene, scenario, created_at,"
        " updated_at) VALUES (?, '测试团', 'active', 'a1.hook', 'opera', 'x', 'x')",
        (CID,),
    )
    c.commit()
    return c


# ---------- 空转计数 ----------


def test_note_offtrack_accumulates(conn):
    assert nudge.note_offtrack(conn, CID, "a1.hook") == 1
    assert nudge.note_offtrack(conn, CID, "a1.hook") == 2
    assert nudge.note_offtrack(conn, CID, "a1.hook") == 3


def test_reset_zeroes(conn):
    nudge.note_offtrack(conn, CID, "a1.hook")
    nudge.reset_offtrack(conn, CID, "a1.hook")
    assert memory.load_progress(conn, CID, "a1.hook")["off_track"] == 0


def test_no_nudge_below_threshold(conn):
    for _ in range(nudge.OFFTRACK_LIMIT - 1):
        nudge.note_offtrack(conn, CID, "a1.hook")
    assert nudge.should_nudge(conn, CID, "a1.hook") == ""


def test_nudge_fires_at_threshold(conn):
    for _ in range(nudge.OFFTRACK_LIMIT):
        nudge.note_offtrack(conn, CID, "a1.hook")
    assert nudge.should_nudge(conn, CID, "a1.hook", has_left=True) == nudge.KIND_CONTENT


def test_content_first_then_time(conn):
    """还有线索没查 → 先内容引导；用过 → 改时间压力。"""
    for _ in range(3):
        nudge.note_offtrack(conn, CID, "a1.hook")
    assert nudge.should_nudge(conn, CID, "a1.hook", has_left=True) == nudge.KIND_CONTENT
    nudge.mark_nudged(conn, CID, "a1.hook", nudge.KIND_CONTENT)

    for _ in range(3):
        nudge.note_offtrack(conn, CID, "a1.hook")
    assert nudge.should_nudge(conn, CID, "a1.hook", has_left=False) == nudge.KIND_TIME


def test_each_kind_only_once_per_scene(conn):
    for _ in range(3):
        nudge.note_offtrack(conn, CID, "a1.hook")
    nudge.mark_nudged(conn, CID, "a1.hook", nudge.KIND_CONTENT)
    for _ in range(3):
        nudge.note_offtrack(conn, CID, "a1.hook")
    nudge.mark_nudged(conn, CID, "a1.hook", nudge.KIND_TIME)
    for _ in range(5):
        nudge.note_offtrack(conn, CID, "a1.hook")
    assert nudge.should_nudge(conn, CID, "a1.hook", has_left=True) == ""


def test_mark_nudged_resets_counter(conn):
    """提醒过后计数清零，避免连环催。"""
    for _ in range(3):
        nudge.note_offtrack(conn, CID, "a1.hook")
    nudge.mark_nudged(conn, CID, "a1.hook", nudge.KIND_CONTENT)
    assert memory.load_progress(conn, CID, "a1.hook")["off_track"] == 0


def test_scene_isolation(conn):
    """一个场景的空转不污染另一个场景。"""
    for _ in range(3):
        nudge.note_offtrack(conn, CID, "a1.hook")
    assert nudge.should_nudge(conn, CID, "a2.noodles") == ""


# ---------- 文案（不剧透） ----------


def test_fallback_texts_exist():
    assert nudge.FALLBACK[nudge.KIND_CONTENT]
    assert nudge.FALLBACK[nudge.KIND_TIME]


def test_fallback_has_no_spoiler_words():
    for text in nudge.FALLBACK.values():
        for word in ("凶手", "真相", "答案", "线索", "剧情", "任务"):
            assert word not in text, f"兜底文案不该出现「{word}」"


def test_nudge_system_forbids_spoilers():
    sys_prompt = nudge.NUDGE_SYSTEM
    assert "不剧透" in sys_prompt
    assert "不" in sys_prompt


def test_attitude_system_forbids_numbers():
    assert "不报数字" in nudge.ATTITUDE_SYSTEM or "数字" in nudge.ATTITUDE_SYSTEM
