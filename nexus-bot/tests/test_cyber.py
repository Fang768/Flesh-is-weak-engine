"""义体条目（RED 赛博组件表）的测试。"""

from __future__ import annotations

from cyberpunk import cyber


def test_all_entries_have_name_and_section():
    entries = cyber.all_entries()
    assert len(entries) >= 80
    assert all(e["zh"] for e in entries)
    assert all(e.get("section") for e in entries)


def test_search_by_name():
    hits = cyber.search("赛博义眼", limit=10)
    assert hits and any("赛博义眼" in e["zh"] for e in hits)


def test_search_by_section():
    hits = cyber.search("赛博光学组件", limit=10)
    assert hits and all("赛博光学组件" in e.get("section", "") for e in hits)


def test_get_is_tolerant():
    assert cyber.get("赛博义眼") is not None
    assert cyber.get("赛博义眼（单颗）")["zh"] == "赛博义眼"
    assert cyber.get("不存在的义体") is None


def test_format_entry_single_line():
    entry = cyber.get("赛博义眼")
    line = cyber.format_entry(entry)
    assert line.startswith("🦾")
    assert "\n" not in line
    assert "人性损失" in line


def test_markdown_table_builds():
    table = cyber.markdown_table()
    assert table.startswith("| 中文名 |")
    assert table.count("\n") >= len(cyber.all_entries())
