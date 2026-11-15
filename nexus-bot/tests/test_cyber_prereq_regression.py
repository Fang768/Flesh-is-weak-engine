"""存量卡前置/存储的回归测试。

这三个都是**跑现有卡时发现的真 bug**，不是假想：

1. **简易卡的义体在顶层 `cyber`**，而 `_cyber_list` 只读 `state.cyber`
   → 赤尾装了 5 件，`/义体` 面板却显示「还没装过赛博组件」。
2. **赛博义肢配件没有前置校验**：`category_base("赛博义肢")` 返回空，
   导致「工具手」不装赛博手臂也能装。
3. **6 张预设卡的义体不合 RED 前置链**：简易版书只写效果，没写基础组件，
   直接照搬会被新加的插槽校验全部拦住。
"""

from __future__ import annotations

import pytest

from core import cyber_flow, db, roster
from cyberpunk import slots

GID = "qq:prereq"


@pytest.fixture()
def conn():
    return db.connect(":memory:")


def test_remember_writes_state_for_red_card(conn):
    roster.save(conn, GID, "u1", roster.build(template="独狼", name="阿飞"))
    card = roster.get(conn, GID, "u1")
    cyber_flow._remember(conn, GID, "u1", card, "赛博义眼", 40)
    after = roster.get(conn, GID, "u1")
    from cyberpunk import cyber_bonus
    assert "赛博义眼" in cyber_bonus.installed_names(after)


# ---------- bug 2：赛博义肢配件必须有义肢 ----------


def test_cyberlimb_accessory_needs_a_limb():
    msg = slots.check_install([], "工具手")
    assert "赛博手臂" in msg


def test_cyberlimb_accessory_ok_with_arm():
    assert slots.check_install(["赛博手臂"], "工具手") == ""


def test_cyberlimb_accessory_rejects_wrong_limb():
    # 手臂件不能挂到腿上（旧版会误挂，现已按 requires_any 认父级）
    assert "赛博手臂" in slots.check_install(["赛博腿"], "工具手")


@pytest.mark.parametrize("item", ["开膛手", "金刚狼爪", "大指虎", "刮刮乐"])
def test_arm_weapons_need_an_arm(item):
    assert "赛博手臂" in slots.check_install([], item)


def test_razor_feet_need_legs():
    assert "赛博腿" in slots.check_install([], "剃刀足")


def test_cyberlimb_category_has_no_single_base():
    """赛博义肢有两个 base（手臂/腿），不能靠 category_base 取单一值。"""
    assert slots.category_base("赛博义肢") == ""
    assert slots.categories()["赛博义肢"]["bases"] == ["赛博手臂", "赛博腿"]

