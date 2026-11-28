"""Cyberpunk RED 规则引擎。

只用标准库。所有随机性都通过 :class:`cyberpunk.dice.Roller` 注入，
方便用脚本化骰子做确定性单元测试。规则数据源见 ``rules/red_core/data/``。
"""

from .dice import Roller, RandomRoller, ScriptedRoller
from .stats import STAT_ORDER, DerivedStats, derived
from .checks import (
    DV,
    CheckResult,
    Modifier,
    resolve_check,
    opposed_check,
)
from .damage import (
    HitLocation,
    DamageType,
    Armor,
    DamageResult,
    apply_damage,
    death_save,
)
from .characters import Character
from .commands import (
    SKILL_STAT,
    parse_check_args,
    parse_notation,
    roll_verbose,
)

__all__ = [
    "Roller",
    "RandomRoller",
    "ScriptedRoller",
    "STAT_ORDER",
    "DerivedStats",
    "derived",
    "DV",
    "CheckResult",
    "Modifier",
    "resolve_check",
    "opposed_check",
    "HitLocation",
    "DamageType",
    "Armor",
    "DamageResult",
    "apply_damage",
    "death_save",
    "Character",
    "SKILL_STAT",
    "parse_check_args",
    "parse_notation",
    "roll_verbose",
]
