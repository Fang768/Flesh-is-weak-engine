"""技能名归一（RED 核心书）的测试。"""

from __future__ import annotations

from cyberpunk import names


def test_stats_zh():
    assert names.stats_en_to_zh()["REF"] == "反应"
    assert names.stats_en_to_zh()["BODY"] == "体格"
    assert names.stats_en_to_zh()["COOL"] == "镇定"


def test_to_zh_canonicalizes_red_skill():
    assert names.to_zh("手枪") == "手枪"
    # Easy 别名折到 RED 正典
    assert names.to_zh("藏匿/搜寻物品") == "藏匿&揭示物体"
    # V3 别名折到 RED 正典
    assert names.to_zh("步枪") == "长枪射击"


def test_resolve_red_skill():
    assert names.resolve_skill("手枪") == "手枪"
    assert names.resolve_skill("潜行") == "潜行"
    assert names.resolve_skill("藏匿/搜寻物品") == "藏匿&揭示物体"


def test_resolve_ambiguous_fragment_rejected():
    assert names.resolve_skill("驾驶") is None


def test_resolve_unknown_rejected():
    assert names.resolve_skill("开飞机") is None
    assert names.resolve_skill("") is None


def test_stat_of_skill():
    assert names.stat_of("手枪") == "REF"
    assert names.stat_of("潜行") == "DEX"
    # 冲突时按 RED（V3 是 COOL）
    assert names.stat_of("察言观色") == "EMP"


def test_stat_code():
    assert names.stat_code("镇定") == "COOL"
    assert names.stat_code("酷") == "COOL"
    assert names.stat_code("身体") == "BODY"
    # V3 独有的 STR/CON 不再识别
    assert names.stat_code("力量") is None
    assert names.stat_code("STR") is None
