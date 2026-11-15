"""EB 与人情账本：结算幂等、组织/个人范围（数据层纯逻辑）。"""

import pytest

from core import growth


def test_ledger_grant_and_scope():
    card = {"name": "测试"}
    growth.grant_eb(card, 120)
    entry = growth.grant_favor(
        card, holder="org:爱乐吸血鬼", holder_name="爱乐吸血鬼",
        scope="org", org="爱乐吸血鬼", note="救了露西",
    )
    assert growth.eb(card) == 120
    assert entry["used"] is False

    usable, mismatched = growth.favors_for(
        card, {"name": "雷菲尔德", "affiliations": ["爱乐吸血鬼"]}
    )
    assert [f["id"] for f in usable] == [entry["id"]]
    assert mismatched == []

    growth.use_favor(card, entry["id"])
    assert growth.favors(card)[0]["used"] is True
    with pytest.raises(growth.GrowthError):
        growth.use_favor(card, entry["id"])


def test_settle_is_idempotent():
    card = {"name": "测试"}
    rewards = {"eb": 500, "ip": 2}
    first = growth.settle(card, "c:scene", rewards)
    assert "+500 EB" in first and "+2 IP" in first
    assert growth.settle(card, "c:scene", rewards) == []
    assert growth.eb(card) == 500 and growth.state(card)["ip"] == 2
