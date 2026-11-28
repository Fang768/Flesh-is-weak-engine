"""检定规格：统一单技能与多技能等价检定。

检定不是被动条件。它表示玩家选定某个方案之后，再用一个技能掷骰结算。
``skills`` 中的技能共享同一个 DV，玩家必须明确选择其中一个。
"""

from __future__ import annotations

from dataclasses import dataclass


class CheckSpecError(ValueError):
    """检定定义不合法。"""


@dataclass(frozen=True)
class CheckSpec:
    skills: tuple[str, ...]
    dv: int

    @property
    def skill(self) -> str:
        return self.skills[0] if self.skills else ""

    def to_dict(self) -> dict:
        out = {"skills": list(self.skills), "dv": self.dv}
        if self.skills:
            out["skill"] = self.skills[0]
        return out

    def roll_args(self) -> dict:
        out = {"dv": self.dv}
        if len(self.skills) == 1:
            out["skill"] = self.skills[0]
        else:
            out["skills"] = list(self.skills)
        return out

    def describe(self) -> str:
        return " / ".join(self.skills) + " DV" + str(self.dv)


def parse_check(spec, *, where: str = "check") -> CheckSpec:
    """解析 ``{skill|skills, dv}``；两种写法归一成同一个对象。"""
    if not isinstance(spec, dict):
        raise CheckSpecError(where + " 必须是对象")
    raw_skills = spec.get("skills")
    if raw_skills is None:
        raw_skills = [spec.get("skill")]
    elif not isinstance(raw_skills, (list, tuple)):
        raise CheckSpecError(where + ".skills 必须是数组")
    skills: list[str] = []
    for raw in raw_skills:
        skill = str(raw or "").strip()
        if skill and skill not in skills:
            skills.append(skill)
    if not skills:
        raise CheckSpecError(where + " 缺少 skill/skills")
    primary = str(spec.get("skill") or "").strip()
    if primary and primary not in skills:
        raise CheckSpecError(where + ".skill 不在 skills 中：" + primary)
    try:
        dv = int(spec.get("dv"))
    except (TypeError, ValueError) as exc:
        raise CheckSpecError(where + ".dv 必须是整数") from exc
    if dv <= 0:
        raise CheckSpecError(where + ".dv 必须大于 0")
    return CheckSpec(skills=tuple(skills), dv=dv)
