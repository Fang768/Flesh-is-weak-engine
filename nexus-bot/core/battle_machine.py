"""战斗状态机：把旧 `core.combat` 包成一个有生命周期、能读能控的对象。

规则仍在 `core.combat`，这里只负责状态与工具接口：

* 给 LLM 看：`view()` / `view_text()`
* 给 LLM 控：`player_act()`（玩家行动）
* 生命周期：`enter()` / `over()` / `leave()`；状态在 DB，重启可恢复
* 每步结算后可取 `combat_event()` 快照，喂给触发器运行时

增援的 `join_when / join_round` 目前仍由旧 `core.combat` 内部执行；这里先把
状态机本体和 combat_event 快照立起来，下一步再把增援也迁到触发器数据。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from enum import Enum

from core import combat
from cyberpunk import dice
from engine import save as SV


class BattleState(str, Enum):
    IDLE = "idle"
    IN_COMBAT = "in_combat"
    ENDED = "ended"


@dataclass
class BattleView:
    state: str
    round: int = 0
    turn_index: int = 0
    current: dict | None = None
    combatants: list = field(default_factory=list)
    factions: dict = field(default_factory=dict)
    modifiers: list = field(default_factory=list)
    map_id: str = ""
    net: dict = field(default_factory=dict)
    result: str = ""


class BattleMachine:
    """战斗状态机。不 import engine，不含战斗规则。"""

    def __init__(self, conn: sqlite3.Connection, group_id: str, *,
                 roller=None) -> None:
        self.conn = conn
        self.group_id = str(group_id)
        self.roller = roller

    # -- 内部战斗对象 --------------------------------------------------

    def _fight(self):
        return combat.load(self.conn, self.group_id)

    @property
    def active(self) -> bool:
        fight = self._fight()
        return fight is not None and fight.active

    # -- 生命周期 ------------------------------------------------------

    def enter(self, *, campaign_id: int | None = None, scene: str = "") -> str:
        """按当前场景 encounter 开打。返回开打文本。"""
        return combat.start_text(
            self.conn, self.group_id, "", campaign_id=campaign_id, scene=scene)

    def over(self) -> str:
        """战斗已结束时判定 won / lost / withdraw，并落 battle_result。"""
        fight = self._fight()
        if fight is None or fight.active:
            return ""
        if not fight.enemies:
            outcome = "won"
        elif not fight.pcs:
            outcome = "lost"
        else:
            outcome = "withdraw"
        save = SV.open_save(self.conn, self.group_id)
        if save is not None:
            save.set_battle_result(outcome)
        return outcome

    def leave(self, result: str = "") -> dict:
        """归档清场。返回 {ok, result}；没给结果就先 over()。"""
        outcome = str(result or self.over())
        combat.end(self.conn, self.group_id)
        return {"ok": bool(outcome), "result": outcome}

    # -- 视图 ----------------------------------------------------------

    def view(self) -> BattleView:
        fight = self._fight()
        if fight is None:
            return BattleView(state=BattleState.IDLE.value)
        if not fight.active:
            return BattleView(state=BattleState.ENDED.value,
                              result=self.over())
        cur = fight.current
        return BattleView(
            state=BattleState.IN_COMBAT.value,
            round=int(fight.round),
            turn_index=int(fight.turn_index),
            current=(
                {"owner_qq": cur.owner_qq, "name": cur.name, "side": cur.side}
                if cur is not None else None
            ),
            combatants=[
                {
                    "owner_qq": c.owner_qq, "name": c.name, "side": c.side,
                    "hp": int(c.hp), "max_hp": int(c.max_hp),
                    "sp_eff": int(c.effective_sp),
                    "initiative": int(c.initiative),
                    "dead": bool(c.dead), "escaped": bool(c.escaped),
                    "x": int(c.x), "y": int(c.y),
                }
                for c in fight.order
            ],
            factions={str(k): sorted(v) for k, v in fight.factions.items()},
            modifiers=[dict(m) for m in fight.modifiers],
            map_id=str(fight.map_id or ""),
            net=dict(fight.net or {}),
        )

    def view_text(self) -> str:
        return combat.status_text(self.conn, self.group_id)

    # -- 工具：玩家行动 --------------------------------------------------

    def player_act(self, owner_qq: str, kind: str, *, target: str = "",
                   skill: str | None = None, text: str = "",
                   emit=None) -> dict:
        """执行一个玩家战斗动作，返回 {ok, text, view, over, event}。"""
        kind = str(kind or "").strip().lower()
        if kind == "attack":
            out = combat.attack(self.conn, self.group_id, str(owner_qq),
                                target, skill=skill, roller=self.roller)
        elif kind == "suppress":
            out = combat.suppress(self.conn, self.group_id, str(owner_qq),
                                  roller=self.roller)
        elif kind == "grenade":
            out = combat.throw_grenade(self.conn, self.group_id, str(owner_qq),
                                       text or target, roller=self.roller)
        elif kind == "hack":
            out = combat.hack(self.conn, self.group_id, str(owner_qq),
                              text or target, roller=self.roller) or \
                "这个场景没有可黑入的设备。"
        else:
            out = combat.act(self.conn, self.group_id, str(owner_qq),
                             text or target, roller=self.roller) or \
                "这是战斗中的动作，但我没认出来。"
        event = self.combat_event()
        if emit is not None:
            emit("combat_event", event)
        return {"ok": True, "text": out or "", "view": self.view(),
                "over": self.over(), "event": event}

    def enemy_turn(self, actor: str = "", *, target: str = "",
                   emit=None) -> dict:
        """显式推进一个敌人回合。默认走旧战斗的默认 AI + 剧本脚本。"""
        fight = self._fight()
        if fight is None or not fight.active:
            return {"ok": False, "text": "现在没有战斗。", "over": self.over()}
        if actor:
            enemy = next((c for c in fight.order if c.side != "pc"
                          and (c.name == actor or c.owner_qq == actor)), None)
        else:
            cur = fight.current
            enemy = cur if cur is not None and cur.side != "pc" else None
            if enemy is None:
                enemy = next((c for c in fight.order
                              if c.side != "pc" and c.alive), None)
        if enemy is None:
            return {"ok": False, "text": "没有可行动的敌人。",
                    "over": self.over()}
        lines: list[str] = []
        combat._enemy_turn(self.conn, fight, enemy,  # noqa: SLF001
                           self.roller or dice.RandomRoller(), lines)
        combat._save(self.conn, fight)  # noqa: SLF001
        event = self.combat_event()
        if emit is not None:
            emit("combat_event", event)
        return {"ok": True, "text": "\n".join(lines), "view": self.view(),
                "over": self.over(), "event": event}

    def join(self, actor: str, *, emit=None) -> dict:
        """把一个待命增援拉进场。触发器 `battle join` 的执行点。"""
        done = combat.join_actor(self.conn, self.group_id, actor)
        event = self.combat_event()
        if emit is not None and done:
            emit("combat_event", event)
        return {"ok": done, "actor": actor, "view": self.view(),
                "over": self.over(), "event": event}

    # -- 触发器快照 ----------------------------------------------------

    def combat_event(self) -> dict:
        """一次战斗结算后的载荷，供触发器按 round / alive / dead 匹配。"""
        fight = self._fight()
        if fight is None or not fight.active:
            return {}
        alive = [c.name for c in fight.combatants
                 if c.side != "pc" and c.alive]
        dead = [c.name for c in fight.combatants
                if c.side != "pc" and not c.alive]
        all_sides = {c.side for c in fight.combatants if c.side != "pc"}
        alive_sides = {c.side for c in fight.combatants
                       if c.side != "pc" and c.alive}
        all_dead = sorted(
            str(fight.labels.get(s, s) or s)
            for s in (all_sides - alive_sides)
        )
        cur = fight.current
        save = SV.open_save(self.conn, self.group_id)
        return {
            "round": int(fight.round),
            "turn_index": int(fight.turn_index),
            "current": (cur.name if cur is not None else ""),
            "alive": alive,
            "dead": dead,
            "all_dead": all_dead,
            "flags": sorted(save.flags()) if save is not None else [],
        }


# -- 兼容旧三个胶水函数（turn_runner / 测试仍引用） --------------------


def start_current(conn, group_id, *, campaign_id=None, scene=""):
    return BattleMachine(conn, group_id).enter(campaign_id=campaign_id,
                                                scene=scene)


def result(conn, group_id) -> str:
    return BattleMachine(conn, group_id).over()


def finish(conn, group_id) -> None:
    BattleMachine(conn, group_id).leave()
