"""真模型 smoke：走一遍「玩家原话 -> DeepSeek 提议 -> 引擎 -> DeepSeek 旁白」。

旧 ``scripts/simulate.py`` 已随 ``core/turn_flow`` 退役（提交 4bba968）。这个脚本
只做一次真实回合，用来在真人测试前确认 DeepSeek 这条链路本身是通的。

用法：
    ./.venv/Scripts/python.exe scripts/smoke_real.py "去公交站"

需要 ``.env`` 里的 ``DEEPSEEK_API_KEY``；没有会直接报错。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

# 直接 `python scripts/smoke_real.py` 时 sys.path[0] 是 scripts/，
# 把项目根（nexus-bot）插进去，才能 import core / engine。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import db, llm, turn_runner

GID = "qq:smoke"


def _seed() -> db:
    conn = db.connect(":memory:")
    conn.execute(
        "INSERT INTO campaigns (id, title, status, scene, scenario, created_at,"
        " updated_at) VALUES (1, '歌剧', 'active', 'a1.hook', 'opera', 'x', 'x')"
    )
    conn.execute(
        "INSERT INTO group_sessions (group_id, campaign_id, mode, updated_at)"
        " VALUES (?, 1, 'active', 'x')", (GID,))
    conn.execute(
        "INSERT INTO characters (group_id, owner_qq, name, template, stats,"
        " skills, gear, perks, state, created_at, updated_at)"
        " VALUES (?, 'u1', '阿飞', '独狼', ?, ?, '[]', '[]', ?, 'x', 'x')",
        (
            GID,
            json.dumps({"BODY": 8, "REF": 7, "DEX": 6, "WILL": 6,
                        "INT": 5, "TECH": 4, "COOL": 6, "LUCK": 5,
                        "MOVE": 7, "EMP": 5}, ensure_ascii=False),
            json.dumps({"觉察": 6, "闪避": 6}, ensure_ascii=False),
            json.dumps({"hp": 40, "max_hp": 40, "sp": 11, "eb": 500},
                       ensure_ascii=False),
        ),
    )
    conn.commit()
    return conn


def main() -> int:
    text = (sys.argv[1] if len(sys.argv) > 1 else "去公交站").strip()
    if not text:
        text = "去公交站"
    conn = _seed()
    try:
        reply = asyncio.run(turn_runner.handle(conn, GID, "u1", text))
    except Exception as exc:  # noqa: BLE001 smoke 只把真实错误亮出来
        print(f"[smoke_real] 失败：{exc}")
        return 1
    print("[smoke_real] 玩家说：", text)
    print("[smoke_real] 回复：")
    print(reply or "（没有回复）")
    print("[smoke_real] 上次模型用量：", llm.LAST_USAGE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
