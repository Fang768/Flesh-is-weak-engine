"""眼：只读查询。给 DM 看世界，不改任何状态。

设计约束（2026-11-15 定）：

* **只读**。这里一个写操作都没有；写是 ops 的事。
* **返回纯 JSON 可序列化的 dict/list**，不返回中文句子——句子是 DM 的事。
* **派生值现算**（血量磨损、重伤线、伤势惩罚、剩余动作），所以存档里
  不需要冗余列；读到的就是算好的值。
* **每个可能引起疑问的数字带 src**（规则书行号 / 数据来源），方便复核。
* **读不到就说读不到**（`{"why": ...}`），绝不猜——与 combat.RANGE_ASK 同口径。

这一层不 import core/。需要 core 侧实时数据的（战斗态势、地图、环境修正），
从这里注入回调进来，保持引擎自洽、可单测。
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable

from .save import Save
from .story import Story

_RED_CORE_DATA = (Path(__file__).resolve().parents[2]
                  / "rules" / "red_core" / "data")


# -- 「没有就是没有」的统一写法 ---------------------------------------


def _none(why: str) -> dict:
    return {"ok": False, "why": why}


def _ok(**fields) -> dict:
    out = {"ok": True}
    out.update(fields)
    return out


@dataclass
class Eyes:
    """世界状态的只读视图。

    必填：
        save    —— 存档句柄（进度 / 旗标 / 角色卡 / NPC 记忆 / 牌面）
        story   —— 编译好的剧本（场景图 / 条件 / 边）

    可选注入（core/ 侧实现，引擎不依赖）：
        live(owner)        -> dict | None   战斗中实时值（血/弹/动作/伤势）
        live_all()         -> list[dict]    所有战斗员
        map_view()         -> dict          当前地图（格/掩体/距离表）
        fight_view()       -> dict          战斗态势（轮次/先攻/修正）
        env_mod(skill)     -> list[dict]    环境修正（encounter.modifiers）
        helper_mod(owner)  -> dict | None   协作 +1 挂账
        actors_view()      -> list[dict]    演员表（跨战斗幸存者）
    """

    save: Save
    story: Story
    live: Callable | None = None
    live_all: Callable | None = None
    map_view: Callable | None = None
    fight_view: Callable | None = None
    env_mod: Callable | None = None
    helper_mod: Callable | None = None
    actors_view: Callable | None = None

    # -- 内部 ----------------------------------------------------------

    def _scene_id(self) -> str:
        return self.save.scene()

    def _scene(self):
        try:
            return self.story.scene(self._scene_id())
        except Exception:  # noqa: BLE001  剧本读不出来不该炸眼
            return None

    # -- A 问人 --------------------------------------------------------

    def self(self, owner_qq: str = "") -> dict:
        """一个角色卡的完整视图：卡面 + 派生值 + 战斗实时值。"""
        cards = self.save.cards()
        if not cards:
            return _none("这个群里还没有角色卡")
        card = self.save.card(owner_qq) if owner_qq else cards[0]
        if card is None:
            return _none("没有这个人的角色卡：" + str(owner_qq))

        sp_eff = int(card.sp or 0)
        try:
            from cyberpunk import cyber_bonus

            sp_eff = max(sp_eff, int(cyber_bonus.armor_sp(card_dict(card)) or 0))
        except Exception:  # noqa: BLE001  义体读不到就退回卡面 SP
            pass

        out: dict = {
            "owner_qq": card.owner_qq,
            "name": card.name,
            "template": card.template,
            "kind": card.kind,
            "hp": card.hp,
            "max_hp": card.max_hp,
            "wound": _wound_of(card),
            "sp": card.sp,
            "sp_eff": sp_eff,
            "eb": card.eb,
            "stats": dict(card.stats or {}),
            "skills": dict(card.skills or {}),
            "gear": [{"name": i.name, "kind": i.kind,
                      "value_eb": int(getattr(i, "value_eb", 0) or 0),
                      "used": bool(getattr(i, "used", False))}
                     for i in (card.gear or []) if i.name],
            "cyber": [dict(c) for c in (card.cyber or []) if isinstance(c, dict)],
            "favors": [{"id": f.get("id", ""),
                        "holder": f.get("holder", ""),
                        "holder_name": f.get("holder_name", ""),
                        "scope": f.get("scope", "person"),
                        "note": f.get("note", ""),
                        "used": bool(f.get("used"))}
                       for f in (card.favors or []) if isinstance(f, dict)],
            "state": {"ip": int((card.state or {}).get("ip") or 0),
                      "hum": int((card.state or {}).get("hum") or 0),
                      "pos": dict((card.state or {}).get("pos") or {})},
        }

        # 伤势惩罚：现算（不落库）
        crits, penalty = _crits_of(card)
        out["crits"] = crits
        out["penalty"] = penalty

        # 战斗中的实时值覆盖卡面（卡面是「非战斗」的值）
        if self.live is not None:
            snap = self.live(card.owner_qq)
            if snap:
                for key in ("hp", "max_hp", "sp", "sp_eff", "wound",
                            "mortal", "crits", "penalty", "range_m",
                            "ammo", "mag", "ammo_type", "dead", "escaped",
                            "initiative", "x", "y", "actions_left"):
                    if key in snap:
                        out[key] = snap[key]
        out["in_combat"] = bool(out.get("initiative") is not None
                                and self.live is not None
                                and self.live(card.owner_qq))
        return _ok(card=out)

    def party(self) -> dict:
        """同群所有有卡的人，一人一行。"""
        rows = []
        for card in self.save.cards():
            row = {"name": card.name, "owner_qq": card.owner_qq,
                   "kind": card.kind, "hp": card.hp, "max_hp": card.max_hp,
                   "down": card.hp <= 0}
            if self.live is not None:
                snap = self.live(card.owner_qq)
                if snap:
                    row["hp"] = snap.get("hp", row["hp"])
                    row["down"] = bool(snap.get("dead") or row["hp"] <= 0)
                    row["pos"] = [snap.get("x"), snap.get("y")]
            rows.append(row)
        return _ok(members=rows)

    def npc(self, key: str = "") -> dict:
        """在场 NPC（不给 key = 全列）：语气 / 态度 / 关系 / 最近对话。"""
        scene = self._scene()
        if scene is None:
            return _none("当前场景不存在：" + str(self._scene_id()))
        keys = list(scene.npc_keys())
        if key:
            keys = [k for k in keys if k == key] or [key]
        ctx = _ctx(self.save)
        out = []
        for k in keys:
            item = scene.interactable(k)
            if (item is not None and item.type == "npc"
                    and item.visible_if is not None
                    and not item.visible_if.matches(ctx)):
                continue
            data = self.story.npc(k, self._scene_id())
            simple = bool(data.get("_interactable")) and data.get("memory") is None
            row = {
                "key": k,
                "name": str(data.get("name") or k),
                "voice": str(data.get("voice") or ""),
                "personality": str(data.get("personality") or ""),
                "knows": list(data.get("knows") or []),
                "secret": list(data.get("secret") or []),
                "affiliations": list(data.get("affiliations") or []),
                "topics": list(data.get("topics") or []),
                "memory_enabled": not simple,
            }
            if simple:
                row["memory"] = None
            else:
                mem = self.save.memory(k)
                row.update({
                    "attitude": mem.get("attitude", 5),
                    "bounds": mem.get("bounds", [0, 10]),
                    "relations": mem.get("relations", []),
                    "recent": [e.get("what") or e.get("text") or e
                               for e in (mem.get("exchanges") or [])][-5:],
                })
            out.append(row)
        return _ok(npcs=out)

    # -- B 问地 --------------------------------------------------------

    def look(self) -> dict:
        """我在哪、能去哪（含为什么不能去）、还剩什么没查。"""
        scene = self._scene()
        if scene is None:
            return _none("当前场景不存在：" + str(self._scene_id()))
        sid = self._scene_id()
        ctx = _ctx(self.save)
        actions = _actions_by_id(self.story, sid)

        exits = []
        for edge in self.story.outgoing(sid):
            if edge.kind not in ("exit", "gate"):
                continue
            if not edge.visible_if.matches(ctx):
                continue
            available = edge.when.matches(ctx)
            exits.append({
                "to": edge.to,
                "label": edge.label or "",
                "ok": available,
                "state": "available" if available else "known",
                "why": "" if available else edge.when.describe(),
                "check": dict(edge.check) if edge.check else None,
            })

        found = set(self.save.clues())
        clues = _clues_view(scene, found, actions, ctx)
        interactables = _interactables_view(self.story, sid, ctx, actions)

        act = self.story.act_of(sid)
        return _ok(
            scene={"id": sid, "name": scene.name, "text": scene.text},
            act={"id": act.id, "goal": act.goal} if act else None,
            exits=exits,
            interactables=interactables,
            clues=clues,
            encounter=_encounter_view(getattr(scene, "encounter", None)),
            ending=scene.ending or "",
        )

    def net_spec(self) -> dict:
        """本场简化网行：接入点 / 控制节点 / 黑冰（静态剧本数据）。"""
        scene = self._scene()
        if scene is None:
            return _none("当前场景不存在：" + str(self._scene_id()))
        enc = getattr(scene, "encounter", None)
        spec = dict(getattr(enc, "net", {}) or {}) if enc is not None else {}
        if not spec:
            return _none("本场没有网行数据")
        return _ok(net=spec, src="story encounter.net")

    def net_state(self, owner_qq: str = "") -> dict:
        """网行运行时状态（来自 combats.net）：接入 / 已控节点 / 旗标。"""
        try:
            row = self.save.conn.execute(
                "SELECT net, active FROM combats WHERE group_id = ?",
                (self.save.group_id,),
            ).fetchone()
        except Exception:  # noqa: BLE001  没有战斗表/没有战斗都不炸眼
            row = None
        if row is None:
            return _none("现在没有战斗（也没有网行状态）")
        from .save import _load_json

        net = _load_json(row["net"], {})
        if not isinstance(net, dict):
            net = {}
        flags = dict(net.get("flags") or {}) if isinstance(net.get("flags"), dict) else {}
        if owner_qq:
            mine = net.get(str(owner_qq)) or {}
            if not isinstance(mine, dict):
                mine = {}
            return _ok(
                active=bool(row["active"]),
                connected=bool(mine.get("connected")),
                controlled=list(mine.get("controlled") or []),
                flags=flags,
                src="combats.net",
            )
        return _ok(active=bool(row["active"]), net=net, src="combats.net")

    def map(self) -> dict:
        """当前地图：格子 / 图例 / 掩体 / 距离 DV 表。没有地图就直说。"""
        if self.map_view is None:
            return _none("没有接入地图读取")
        try:
            data = self.map_view()
        except Exception as exc:  # noqa: BLE001
            return _none("地图读取失败：" + str(exc))
        if not data:
            return _none("本场没有地图数据")
        return _ok(map=data)

    # -- C 问局 --------------------------------------------------------

    def fight(self) -> dict:
        """战斗态势：轮次 / 轮到谁 / 先攻 / 环境修正。"""
        if self.fight_view is None:
            return _none("没有接入战斗读取")
        try:
            data = self.fight_view()
        except Exception as exc:  # noqa: BLE001
            return _none("战斗读取失败：" + str(exc))
        if not data:
            return _ok(active=False)
        data.setdefault("active", True)
        return _ok(fight=data)

    def mods(self, skill: str, owner_qq: str = "") -> dict:
        """这次检定加多少：**四个来源逐条摊开**，不藏着。

        来源：卡面（属性 + 技能）、战斗环境修正、协作 +1、义体、职业能力。
        """
        sk = str(skill or "").strip()
        cards = self.save.cards()
        if not cards:
            return _none("这个群里还没有角色卡")
        card = self.save.card(owner_qq) if owner_qq else cards[0]
        if card is None:
            return _none("没有这个人的角色卡：" + str(owner_qq))

        stat_code, stat_value = _stat_of(sk, card)
        level = card.skill(sk)
        base = {"stat": stat_code, "stat_value": stat_value,
                "level": level, "total": stat_value + level,
                "src": "卡面（属性 + 技能等级）"}

        raw = dict(card.state or {})
        adds: list = []
        if self.env_mod is not None:
            try:
                adds.extend(self.env_mod(sk) or [])
            except Exception:  # noqa: BLE001
                pass
        if self.helper_mod is not None:
            try:
                h = self.helper_mod(card.owner_qq)
            except Exception:  # noqa: BLE001
                h = None
            if h:
                adds.append({"value": int(h.get("bonus") or 1),
                             "why": "补充技能（" + str(h.get("source") or "队友")
                                    + "协助）",
                             "src": "full.txt:11811-11817"})
        adds.extend(_cyber_adds(card, sk))
        adds.extend(_ability_adds(card, sk))

        # 伤势惩罚（RED 书 p220：重伤全检定 −2，致命伤 −4）
        hp_now = int(card.hp or 0)
        if hp_now < 1:
            adds.append({"value": -4, "why": "致命伤（全检定 −4）",
                         "src": "core p220"})
        elif hp_now < _wound_of(card):
            adds.append({"value": -2, "why": "重伤（全检定 −2）",
                         "src": "core p220"})
        # 严重伤势：断腿等「不能闪避」——只标记，不改总数
        if sk == "闪避":
            _crits, crit_total = _crits_of(card)
            if crit_total.get("no_dodge"):
                adds.append({"value": 0, "why": "严重伤势：无法闪避",
                             "blocked": True, "src": "full.txt:15733-15930"})

        total = base["total"] + sum(int(a.get("value") or 0) for a in adds)
        return _ok(skill=sk, base=base, adds=adds, total=total,
                   state_snapshot={
                       "items": sorted(card.item_names()),
                       "flags": sorted(self.save.flags()),
                   })

    def rules(self, what: str, name: str = "") -> dict:
        """规则书只读查询：武器 / 装备 / 护甲 / 弹药 / 义体 / 技能 / 职业 / 伤势 / DV。

        ``what``：
            weapon / gear / armor / ammo / cyberware / skill / role /
            crit / dv / catalog
        ``name``：具体条目名；``dv`` 不需要。
        """
        domain = str(what or "").strip().lower()
        q = str(name or "").strip()
        try:
            if domain in ("weapon", "枪", "武器"):
                return _rule_weapon(q)
            if domain in ("gear", "equipment", "装备"):
                return _rule_gear(q, kind=None)
            if domain in ("armor", "护甲"):
                return _rule_gear(q, kind="护甲")
            if domain in ("ammo", "弹药", "弹种"):
                return _rule_ammo(q)
            if domain in ("cyberware", "义体", "赛博"):
                return _rule_cyberware(q)
            if domain in ("skill", "技能"):
                return _rule_skill(q)
            if domain in ("role", "职业", "template"):
                return _rule_role(q)
            if domain in ("crit", "伤势", "重击"):
                return _rule_crit(q)
            if domain in ("dv", "难度"):
                return _rule_dv()
            if domain in ("catalog", "目录", "list"):
                return _rule_catalog(q)
            return _none("不认识的规则类别：" + (domain or "空"))
        except Exception as exc:  # noqa: BLE001  规则数据坏了不炸眼
            return _none("规则查询失败：" + str(exc))

    # -- D 问团 --------------------------------------------------------

    def campaign(self) -> dict:
        """这个团本身：标题 / 状态 / 当前场景 / 剧本。"""
        row = self.save.conn.execute(
            "SELECT id, title, status, scene, scenario, created_at, updated_at"
            " FROM campaigns WHERE id = ?", (int(self.save.campaign_id),)
        ).fetchone()
        if row is None:
            return _none("找不到这个团")
        return _ok(campaign={
            "id": int(row["id"]), "title": str(row["title"]),
            "status": str(row["status"]), "scene": str(row["scene"]),
            "scenario": str(row["scenario"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        })

    def progress(self) -> dict:
        """这一场走到哪：线索 / 聊过谁 / 过了哪些闸门 / 战斗结果 / 空转计数。"""
        sid = self._scene_id()
        row = self.save.conn.execute(
            "SELECT clues_found, npcs_talked, gates_passed, off_track,"
            " nudged, battle_result FROM scene_progress"
            " WHERE campaign_id = ? AND scene = ?",
            (int(self.save.campaign_id), sid),
        ).fetchone()
        from .save import _load_json  # 同一个包内的读取口径

        if row is None:
            return _ok(scene=sid, clues_found=[], npcs_talked=[],
                       gates_passed=[], off_track=0, nudged=[],
                       battle_result="", src="scene_progress（无记录）")
        return _ok(
            scene=sid,
            clues_found=_load_json(row["clues_found"], []),
            npcs_talked=_load_json(row["npcs_talked"], []),
            gates_passed=_load_json(row["gates_passed"], []),
            off_track=int(row["off_track"] or 0),
            nudged=_load_json(row["nudged"], []),
            battle_result=str(row["battle_result"] or ""),
            src="scene_progress",
        )

    def flags(self) -> dict:
        """剧本旗标全表（flag:X 读的就是它）。"""
        rows = self.save.conn.execute(
            "SELECT name, value FROM campaign_flags WHERE campaign_id = ?"
            " ORDER BY name", (int(self.save.campaign_id),)
        ).fetchall()
        return _ok(flags={str(r["name"]): str(r["value"] or "") for r in rows},
                   src="campaign_flags")

    def actors(self) -> dict:
        """演员表：跨战斗留档的具名角色（打死 / 打跑都在这里）。"""
        if self.actors_view is not None:
            try:
                return _ok(actors=self.actors_view() or [])
            except Exception as exc:  # noqa: BLE001
                return _none("演员表读取失败：" + str(exc))
        rows = self.save.conn.execute(
            "SELECT actor_id, name, kind, status, hp, max_hp, scene, side,"
            " fate, script FROM campaign_actors WHERE campaign_id = ?"
            " ORDER BY actor_id", (int(self.save.campaign_id),)
        ).fetchall()
        return _ok(actors=[{
            "actor_id": str(r["actor_id"]), "name": str(r["name"]),
            "kind": str(r["kind"]), "status": str(r["status"]),
            "hp": int(r["hp"] or 0), "max_hp": int(r["max_hp"] or 0),
            "scene": str(r["scene"] or ""), "side": str(r["side"] or ""),
            "fate": str(r["fate"] or ""),
        } for r in rows])

    # -- E 问史 --------------------------------------------------------

    def memory(self) -> dict:
        """DM 牌面 + 未决项：跨回合的剧情要点。"""
        return _ok(
            board=self.save.board(),
            events=[{"kind": e.get("kind"), "summary": e.get("summary"),
                     "at": e.get("created_at")}
                    for e in (self.save.events(limit=10) or [])],
            src="plot_marks / events",
        )

    def secrets(self) -> dict:
        """DM-only 静态秘密全表。"""
        return _ok(
            secrets=[
                {"id": secret.id, "text": secret.text,
                 "source": secret.source, "tags": list(secret.tags)}
                for secret in self.story.secrets
            ],
            src="story.secrets",
        )

    def eye_packet(self) -> dict:
        """把 DM 需要的全套只读事实拼成一次 LLM 输入。

        与零散方法同一份数据，只是打成一个包：scene / exits / interactables /
        clues / encounter / party / npcs / fight / map / board / events /
        secrets。全部可 JSON 序列化，不夹带任何中文句子。
        """
        look = self.look()
        fight = self.fight()
        mapv = self.map()
        party = self.party()
        return _ok(
            campaign=self.campaign().get("campaign"),
            scene=look.get("scene"),
            act=look.get("act"),
            exits=look.get("exits", []),
            interactables=look.get("interactables", []),
            clues=look.get("clues", []),
            encounter=look.get("encounter"),
            party=party.get("members", []),
            npcs=self.npc().get("npcs", []),
            fight=fight.get("fight"),
            map=mapv.get("map"),
            board=self.save.board(),
            events=[{"kind": e.get("kind"), "summary": e.get("summary"),
                     "at": e.get("created_at")}
                    for e in (self.save.events(limit=10) or [])],
            secrets=[
                {"id": s.id, "text": s.text, "source": s.source,
                 "tags": list(s.tags)}
                for s in self.story.secrets
            ],
        )


# -- 现算派生值的小工具（不落库） -------------------------------------


def _wound_of(card) -> int:
    """重伤线。敌人有显式 wound；PC 按 max_hp // 2（与 combat 同口径）。"""
    try:
        return max(1, -(-int(card.max_hp or 0) // 2))
    except (TypeError, ValueError):
        return 1


def _encounter_view(enc) -> dict | None:
    """遭遇的只读视图（含简化网行数据）。没有遭遇返回 None。"""
    if enc is None:
        return None
    groups = [dict(g) if isinstance(g, dict) else str(g)
              for g in (getattr(enc, "groups", ()) or ())]
    net = dict(getattr(enc, "net", {}) or {})
    return {
        "groups": groups,
        "on_win": str(getattr(enc, "on_win", "") or ""),
        "on_lose": str(getattr(enc, "on_lose", "") or ""),
        "on_withdraw": str(getattr(enc, "on_withdraw", "") or ""),
        "note": str(getattr(enc, "note", "") or ""),
        "range_m": int(getattr(enc, "range_m", 0) or 0),
        "modifiers": [dict(m) for m in (getattr(enc, "modifiers", ()) or ())
                      if isinstance(m, dict)],
        "net": net or None,
        "src": "story encounter",
    }


def _actions_by_id(story: Story, scene_id: str) -> dict:
    try:
        return {a.id: a for a in story.actions_of(scene_id)}
    except Exception:  # noqa: BLE001  眼不能因为一条坏动作整场失明
        return {}


def _clues_view(scene, found: set, actions: dict, ctx) -> list:
    """只展示已发现或已经暴露的线索；话题专用线索在揭示前完全隐藏。"""
    out = []
    for clue in getattr(scene, "clues", ()) or ():
        is_found = clue.id in found
        if not is_found:
            if clue.visible_if is not None and not clue.visible_if.matches(ctx):
                continue
            # 被 NPC 话题揭示的线索没有独立调查 Action；找到前不剧透。
            if "clue:" + clue.id not in actions:
                continue
        usable = (is_found or clue.when is None
                  or clue.when.matches(ctx))
        out.append({
            "id": clue.id,
            "skill": clue.skill,
            "skills": list(clue.skills or ()),
            "dv": clue.dv,
            "hint": "、".join(clue.keywords),
            "found": is_found,
            "state": ("found" if is_found
                      else ("available" if usable else "known")),
            "why": "" if is_found or usable else clue.when.describe(),
            "text": clue.text if is_found else "",
        })
    return out


def _interactables_view(story: Story, scene_id: str, ctx,
                        actions: dict | None = None) -> list:
    """当前可见的 NPC / 静物，以及此刻能做的话题和动作。

    只读：这里只把剧本数据和条件求值结果摊开，不执行任何步骤。
    """
    scene = story.scene(scene_id)
    if scene is None:
        return []
    actions = actions if actions is not None else _actions_by_id(story, scene_id)
    out = []
    for item in getattr(scene, "interactables", ()) or ():
        if item.visible_if is not None and not item.visible_if.matches(ctx):
            continue
        row = {
            "id": item.id,
            "type": item.type,
            "label": item.label,
            "keywords": list(item.keywords),
        }
        if item.type == "npc":
            row.update({
                "voice": item.voice,
                "personality": item.personality,
                "memory_enabled": item.memory is not None,
                "topics": [],
            })
            for topic in item.topics:
                action = actions.get("talk:" + item.id + ":" + topic.id)
                available, why = _action_available(action, ctx)
                row["topics"].append({
                    "id": topic.id,
                    "label": topic.label,
                    "keywords": list(topic.keywords),
                    "check": topic.check.to_dict() if topic.check else None,
                    "available": available,
                    "why": why,
                })
        else:
            row["actions"] = []
            for spec in item.actions:
                action = actions.get(str(spec.get("id") or ""))
                available, why = _action_available(action, ctx)
                row["actions"].append({
                    "id": str(spec.get("id") or ""),
                    "label": str(spec.get("label") or spec.get("id") or ""),
                    "trigger": list(spec.get("trigger") or []),
                    "available": available,
                    "why": why,
                })
        out.append(row)
    return out


def _action_available(action, ctx) -> tuple[bool, str]:
    if action is None:
        return False, "动作没有编译出来"
    if action.when is None or action.when.matches(ctx):
        return True, ""
    return False, action.when.describe()


# -- 规则书查询（只读） ------------------------------------------------


@lru_cache(maxsize=8)
def _red_core(name: str) -> dict:
    """读 rules/red_core/data 下的 JSON；读不到返回空 dict（不炸眼）。"""
    try:
        return json.loads((_RED_CORE_DATA / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _key(text) -> str:
    return re.sub(r"[\s·・,，、/（）()\-—–]", "", str(text or "")).lower()


def _named(items: list, q: str):
    """按名字精确 → 唯一包含匹配。"""
    want = _key(q)
    if not want:
        return None
    for it in items:
        if _key(it.get("name") or it.get("zh")) == want:
            return it
    hits = [it for it in items
            if want in _key(it.get("name") or it.get("zh"))]
    return hits[0] if len(hits) == 1 else None


def _rule_weapon(q: str) -> dict:
    if not q:
        return _none("要查哪把武器？")
    from cyberpunk import weapon_catalog as wc

    item = wc.find(q)
    if item is None:
        hits = wc.search(q, limit=5)
        out = _none("武器目录里没有「" + q + "」")
        if hits:
            out["candidates"] = [it["name"] for it in hits]
        return out
    return _ok(weapon=dict(item), src="red_core/weapons_catalog.json")


def _rule_gear(q: str, *, kind: str | None = None) -> dict:
    items = list(_red_core("gear_catalog.json").get("items") or [])
    if kind:
        items = [it for it in items if str(it.get("kind") or "") == kind]
    if not q:
        return _ok(items=[{"name": it.get("name"), "kind": it.get("kind"),
                           "euro": it.get("euro")} for it in items],
                   src="red_core/gear_catalog.json")
    item = _named(items, q)
    if item is None:
        out = _none("装备目录里没有「" + q + "」")
        hits = [it.get("name") for it in items
                if _key(q) in _key(it.get("name"))]
        if hits:
            out["candidates"] = hits[:8]
        return out
    return _ok(item=dict(item), src="red_core/gear_catalog.json")


def _rule_ammo(q: str) -> dict:
    from cyberpunk import ammo_effect

    types = dict(ammo_effect.items())
    if not q:
        return _ok(types=sorted(types), src="red_core/ammo_effects.json")
    if q not in types:
        hits = [name for name in types if _key(q) in _key(name)]
        out = _none("弹种表里没有「" + q + "」")
        if hits:
            out["candidates"] = hits[:8]
        return out
    data = dict(types[q])
    data["name"] = q
    data["check_ammo"] = bool(data.get("check"))
    data["immunity"] = ammo_effect.immunity_for(q)
    return _ok(ammo=data, src="red_core/ammo_effects.json")


def _rule_cyberware(q: str) -> dict:
    from cyberpunk import cyber, slots

    if not q:
        return _ok(items=[{"name": e["zh"], "section": e.get("section")}
                          for e in cyber.all_entries()],
                   src="red_core/cyberware_hl.json")
    entry = cyber.hl_of(q)
    if entry is None:
        hits = cyber.search(q, limit=6)
        out = _none("赛博组件表里没有「" + q + "」")
        if hits:
            out["candidates"] = [h["zh"] for h in hits]
        return out
    data = dict(entry)
    try:
        rule = slots.item_rule(entry["zh"])
        if rule:
            data["rule"] = rule
    except Exception:  # noqa: BLE001  插槽规则缺失不影响 HL 查询
        pass
    return _ok(cyberware=data, src="red_core/cyberware_hl.json")


def _rule_skill(q: str) -> dict:
    from cyberpunk import skills as sk

    rows = list(_red_core("skills.json").get("skills") or [])
    if not q:
        return _ok(skills=[row.get("zh") for row in rows],
                   src="red_core/skills.json")
    canon = sk.canonical(q)
    row = next((r for r in rows if r.get("zh") == canon), None)
    if row is None:
        hits = [r for r in rows if _key(q) in _key(r.get("zh"))]
        out = _none("RED 技能表里没有「" + q + "」")
        if hits:
            out["candidates"] = [r.get("zh") for r in hits[:8]]
        return out
    return _ok(skill=dict(row), src="red_core/skills.json")


def _rule_role(q: str) -> dict:
    roles = list(_red_core("templates.json") or [])
    if not q:
        return _ok(roles=[{"name": r.get("name"), "zh": r.get("zh")}
                          for r in roles],
                   src="red_core/templates.json")
    role = _named(roles, q)
    if role is None:
        out = _none("职业表里没有「" + q + "」")
        out["candidates"] = [r.get("zh") or r.get("name") for r in roles]
        return out
    return _ok(role=dict(role), src="red_core/templates.json")


def _rule_crit(q: str) -> dict:
    from cyberpunk import crit

    if not q:
        rows = [{"key": inj.key, "zh": inj.zh}
                for inj in crit.BY_KEY.values()]
        return _ok(injuries=rows, src="cyberpunk.crit")
    inj = crit.BY_KEY.get(q)
    if inj is None:
        inj = next((x for x in crit.BY_KEY.values() if x.zh == q), None)
    if inj is None:
        return _none("伤势表里没有「" + q + "」")
    return _ok(injury=asdict(inj), src="cyberpunk.crit")


def _rule_dv() -> dict:
    from cyberpunk.checks import DV, Modifier

    return _ok(
        dv={d.name: int(d) for d in DV},
        modifiers={m.name: int(m) for m in Modifier},
        src="cyberpunk.checks",
    )


def _rule_catalog(kind: str) -> dict:
    key = str(kind or "").strip().lower()
    if key in ("weapon", "武器", "枪"):
        from cyberpunk import weapon_catalog as wc

        return _ok(kind="weapon", names=[it["name"] for it in wc.items()],
                   src="red_core/weapons_catalog.json")
    if key in ("gear", "装备"):
        items = _red_core("gear_catalog.json").get("items") or []
        return _ok(kind="gear", names=[it.get("name") for it in items],
                   src="red_core/gear_catalog.json")
    if key in ("cyberware", "义体", "赛博"):
        from cyberpunk import cyber

        return _ok(kind="cyberware", names=[e["zh"] for e in cyber.all_entries()],
                   src="red_core/cyberware_hl.json")
    if key in ("role", "职业"):
        roles = _red_core("templates.json") or []
        return _ok(kind="role",
                   names=[r.get("zh") or r.get("name") for r in roles],
                   src="red_core/templates.json")
    return _none("目录类别要写 weapon / gear / cyberware / role")


def _crits_of(card) -> tuple[list, dict]:
    """严重伤势 -> (列表, 汇总惩罚)。每项带 src，方便复核。"""
    raw = list((card.state or {}).get("crits") or []) or list(
        (card.state or {}).get("injuries") or [])
    if not raw:
        return [], {"action": 0, "ranged": 0, "melee": 0, "move": 0,
                    "visual": 0, "hearing": 0, "speak": 0,
                    "no_dodge": False, "src": "无伤势"}
    try:
        from cyberpunk.crit import BY_KEY
    except Exception:  # noqa: BLE001  规则层没装也不能炸
        return [{"key": str(k), "src": "cyberpunk.crit 不可用"} for k in raw], {}

    out, total = [], {"action": 0, "ranged": 0, "melee": 0, "move": 0,
                      "visual": 0, "hearing": 0, "speak": 0,
                      "no_dodge": False, "src": "crits 汇总"}
    for key in raw:
        inj = BY_KEY.get(str(key))
        if inj is None:
            out.append({"key": str(key), "zh": "", "why": "不认识的伤势 id"})
            continue
        out.append({
            "key": inj.key, "zh": inj.zh,
            "penalty": {"action": inj.action_penalty, "ranged": inj.ranged_penalty,
                        "melee": inj.melee_penalty, "move": inj.move_penalty,
                        "visual": inj.visual_penalty,
                        "hearing": inj.hearing_penalty,
                        "speak": inj.speak_penalty},
            "no_dodge": bool(inj.no_dodge),
            "src": "full.txt:15733-15930",
        })
        total["action"] += inj.action_penalty
        total["ranged"] += inj.ranged_penalty
        total["melee"] += inj.melee_penalty
        total["move"] += inj.move_penalty
        total["visual"] += inj.visual_penalty
        total["hearing"] += inj.hearing_penalty
        total["speak"] += inj.speak_penalty
        total["no_dodge"] = total["no_dodge"] or bool(inj.no_dodge)
    return out, total


def _stat_of(skill: str, card) -> tuple[str, int]:
    """技能 -> (属性码, 属性值)。规则表在 cyberpunk 层。"""
    try:
        from cyberpunk import skills as skills_mod
        code = skills_mod.stat_of(skill) or ""
    except Exception:  # noqa: BLE001
        code = ""
    return code, (card.stat(code) if code else 0)


def _cyber_adds(card, skill: str) -> list:
    """义体给这次检定的加值。"""
    try:
        from cyberpunk import cyber_bonus
        total, notes = cyber_bonus.check_bonus(card_dict(card), skill=skill)
    except Exception:  # noqa: BLE001
        return []
    if not total:
        return []
    return [{"value": int(total), "why": "、".join(notes) or "义体",
             "src": "cyberware_bonus.json"}]


def _ability_adds(card, skill: str) -> list:
    """Easy 卡职业能力已随 RED 统一退役。"""
    return []


def card_dict(card) -> dict:
    """CardView -> 规则层要的普通 dict（cyberpunk/* 吃的是 dict）。"""
    if isinstance(card, dict):
        return card
    state = dict(getattr(card, "state", None) or {})
    state.setdefault("cyber", list(getattr(card, "cyber", []) or []))
    state.setdefault("favors", list(getattr(card, "favors", []) or []))
    return {
        "owner_qq": getattr(card, "owner_qq", ""),
        "name": getattr(card, "name", ""),
        "kind": getattr(card, "kind", "red"),
        "stats": dict(getattr(card, "stats", {}) or {}),
        "skills": dict(getattr(card, "skills", {}) or {}),
        "gear": [i.to_json() if hasattr(i, "to_json") else i
                 for i in (getattr(card, "gear", []) or [])],
        "cyber": list(getattr(card, "cyber", []) or []),
        "state": state,
    }


def _ctx(save: Save):
    from .conditions import Context
    return Context(world=save.world())
