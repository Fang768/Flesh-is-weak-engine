# engine/ — 引擎层（新结构）

2026-11-14 起按三层重写。旧的 `core/` **原地不动**，新代码只进这里，
直到能跑通一局完整剧本再切换。

## 三层

| 层 | 目录 | 职责 | 不做什么 |
|---|---|---|---|
| 1 数据层 | `engine/story.py` `engine/conditions.py` | 把「场景 → 互动点 → 互动内容」编译成**带条件的场景图**；定义世界状态形状 | 不碰数据库、不调 LLM |
| 1 数据层 | `engine/save.py` | 存档：进度/触发/玩家状态/NPC 记忆 | 不做业务判断、不写玩家状态 |
| 2 引擎层 | `engine/ops.py` | **原子动作**：roll / charge / grant / take / move / mark / reveal / record / contact / battle | 每个只做一件事 |
| 2 引擎层 | `engine/action.py` | **复杂动作**：原子按剧本数据组合 + 事务 | 不认识具体动作 |
| 2 引擎层 | `engine/triggers.py` | **触发器运行时**：事件匹配、timing/once、执行 steps | 不产生事件（事件由状态机发出） |
| 2 引擎层 | `engine/drama.py` | **剧情状态机**：DM 提示词 + act / talk / move 三个通用动词 | 不解析玩家原话、不调 LLM、不跑战斗结算 |
| 战斗外壳（core） | `core/battle_machine.py` | 开打 / 判定 won-lost-withdraw / 清场；规则在 `core.combat` | 不含战斗规则 |
| 3 LLM | （不在本包） | DM 的大脑 | 不改状态 |

## 第 1 层的产物

```python
from engine.story import compile_story

story = compile_story("opera")
story.scenes          # scene_id -> Scene（含 clues / npcs / encounter / rewards）
story.edges           # from_id  -> [Edge]（每条边带 when 条件）
story.acts            # 幕，带 goal（DM 需要它才知道这一节要干什么）
story.graph()         # {from: [to, ...]}，整条剧情线
story.available(scene, ctx)   # 当前状态下能走哪些边
story.goal_of(scene)  # 这一节所属幕的目标
```

### 剧本的三层互动结构

```text
Scene
  ├─ interactables[]
  │    ├─ npc    → topics[]    （交流、检定、揭示线索、写状态）
  │    └─ object → actions[]   （桌子/衣柜/冰箱/贩卖机统一用这一种）
  └─ exits[]                   （场景之间的路仍由场景持有）
```

`npc` 和 `object` 是仅有的两种互动点类型。容器、设备等差异不进入类型系统，
而是由 object 的 Action 组合表达。NPC 是否有长期记忆只看 `memory` 字段：
省略是简单 NPC，写了就使用 `npc_memory`。

`encounter` 暂时保持原样，当前不讨论条件触发战斗。`edge` 也不是作者数据，
而是 exits / gates / 战斗退出条件编译后的转移结果。

场景还可以声明静态 `triggers[]`：
`event + match + timing + when + steps + once`。
剧本只描述触发条件和后续内容；事件何时发生、是否已经触发由剧情/战斗状态机
在运行时判断。数据层不包含“歌剧院枪声”之类的专用执行方法。

### 隐藏、已知、可用

互动点、出口和线索都把两件事分开：

- `visible_if`：玩家/DM 是否已经知道它存在；
- `when`：知道以后是否允许使用或调查。

```text
visible_if 不满足              → hidden（眼睛完全不返回）
visible_if 满足 + when 不满足  → known（返回，并给 why）
visible_if 满足 + when 满足    → available
```

因此“调查桌子 → 发现暗门 → 还需要钥匙”可以写成：检查桌子的 Action 成功时
标记 `flag:secret_found`；暗门出口的 `visible_if` 读这个 flag，`when` 再检查
`item:钥匙`。不需要为某个具体机关写专用方法。

## 第 1 层第二件：存档

```python
from engine.save import open_save

save = open_save(conn, "qq:123")
save.scene()                  # 现在在哪一节
save.world()                  # World 快照 → 直接喂给 story.available()
save.mark_clue("office_photo", by="u1")
save.mark_talked("student", "论文")
save.mark_flag("got:ticket")
save.set_battle_result("won")
save.cards()                  # RED 卡 / 简易卡归一化后的只读视图
save.memory("student")        # NPC 记忆
save.board()                  # DM 牌面（只放标记，不含原始流水）
```

**读写对称**：能写的 `mark_clue / mark_talked / mark_flag` 正好就是条件能读的
`Clue / Talked / Flag`；`set_battle_result` 对应 `Battle`。不开放"随便塞个 key"。

**玩家状态这一版只读**（`test_save_never_writes_player_state` 用源码扫描守着）：
战斗结算 / 义体安装 / 商店扣钱仍在写这些字段，此时再开一个写入口就是两个写者。
等 `engine/drama.py` 接管后再收归。

**两张新表/新列**（复用旧 schema，不挪用语义）：

| 名字 | 用途 |
|---|---|
| `campaign_flags`（新表） | 通用旗标，条件 `flag:X` 读它。**不**塞进 `scene_progress.gates_passed` |
| `scene_progress.battle_result`（新列） | 上一场战斗结果，条件 `battle:won` 读它 |

二者都有老库升级路径（`db._ensure_columns`），已验证旧库能原地升级。

## 原子动作 vs 复杂动作

**原子动作**（`engine/ops.py`，10 个，不可再分）：

| 原子 | 作用 | 改状态 |
|---|---|---|
| `roll(skill, dv, card)` | 掷一次骰 | ❌ 纯计算 |
| `charge(owner, eb/hp/sp)` | 加减资源，不够则失败 | ✅ |
| `grant(owner, item)` | 给东西 | ✅ |
| `take(owner, item)` | 收走东西 | ✅ |
| `move(to)` | 校验边 + 换场（**不带代价**） | ✅ |
| `mark(kind, id)` | 线索 / 话题 / 旗标 | ✅ |
| `reveal(ref)` | 取剧情文本 | ❌ 只读 |
| `record(kind, text)` | 写事件 | ✅ |
| `contact(target, via, text)` | 发起电话/短信/中间人等远程联系 | ✅ 写联系事件 |
| `battle(enter/leave)` | 战斗交接 | ✅ |

**复杂动作**（`engine/action.py`）就是数据里的一串原子：

```json
{"id": "buy_ticket", "label": "一口价买票", "steps": [
   {"op": "charge", "eb": 50},
   {"op": "grant",  "item": "演出票"}]}
```

**买票和进场必须分开**。买票只改「我有票了」；进场是另一个 Action：

```json
{"id": "enter_opera", "when": {"item": "演出票"}, "steps": [
   {"op": "take", "item": "演出票"},
   {"op": "move", "to": "a1.opera_intro"}]}
```

于是「先付钱、待会进场」是**数据表达**，不需要 DM 临场拼。

**when 只有六种**（决定这一步要不要执行，不是跳转）：

`always`（默认）/ `success` / `fail` / `first`（整队只有一人做）/
`battle_won` / `battle_lost`

**事务**：整个 `perform` 在一个 SQLite 事务里，`mark / record / move` 的提交也
延后到最外层；任何一步失败全部回滚——不会出现「线索记上了但换场失败」。
编译期还会拦「`move` 出现在 `charge` 之前」
（玩家会先到位、再扣代价，失败时卡在新场景）。

Action 内的 `move` 可以建立新的场景转移，不必额外伪造一条场景 exit。编译期会
校验目标场景存在，`graph()/reachable()` 也会把 Action 换场计入；运行时只允许
执行当前 Action 自己声明的目标。隐藏 Action 不能绕过 `when` 直接被按 id 调用。

**旧剧本自动编译**：`exits` / `gates` / `clues` / `encounter` 各编译成 Action，
所以 `opera.json` 一行不用改就有了可执行能力。

**临场动作**：剧本没写的（买罐汽水、踢翻桌子），DM 直接调原子并自己叙述后果，
不生成临时 Action。判据：剧本写了的走 Action，没写的走原子——买票属于前者。

## 物品：装备 / 剧情道具 / 消耗品

`gear` 不再是字符串列表，而是 `Item`——**剧本给的道具终于有地方放了**：

| kind | 含义 | 例子 |
|---|---|---|
| `gear` | 买来的普通装备 | 中型手枪、皮衣 |
| `quest` | 剧情道具，**用过仍在身上** | 演出票、木桩、人头 |
| `consumable` | 用一次就没 | 弹药、汽水 |

落库兼容旧数据：普通装备仍是裸字符串，只有带类型/来源的才存成 dict。

```python
card.has_item("木桩")
card.find_item("木桩").kind     # "quest"
```

Action 里的 `grant` **默认就是 `quest`**——剧本给的东西和商店买的东西不一样。

## 条件化奖励

原文写「如果…就…」的地方，现在能用数据表达：

```json
"rewards": {"eb": 1500, "ip": 4,
            "favor": {"holder": "org:爱乐吸血鬼",
                      "when": {"any": [{"flag": "done:staked"},
                                       {"flag": "done:beheaded"}]}}}
```

- `rewards.when` —— 整份奖励的条件（不满足一条都不发）
- `favor.when` —— **只**约束人情那份（钱照付，青睐看条件）

对应原文 `:105`：钱无条件付，但「如果记得把木桩钉进鲁思文的心脏…才赢得青睐」。

## 四个概念

**Edge** —— 一条出边。四种来源，**只有这四种，不允许新增动词**：

| kind | 来源 | 例子 |
|---|---|---|
| `exit` | 玩家说去哪 | `a1.students -> a1.opera` |
| `gate` | 技能闸门（可带检定） | `撬锁 DV9 -> a2.office_in` |
| `battle` | 战斗结果（退出条件归剧情层） | `battle:won -> a3.chapel` |
| `ending` | 收尾 | `-> ending:opera_dead` |

**Condition** —— 边的触发条件，只读世界状态。通用谓词就这几个：

```
always / never / skill:X / clue:X / flag:X / talked:npc[/topic]
battle:won|lost|withdraw
member:{gear_tag|cyberware|cyberware_tag|role|state|stat}
environment:X
all([...]) / any([...]) / not(...)
```

`member` 默认判断“队内至少一人同时满足全部约束”；`mode:"all"` 要求每名
有卡玩家都满足。成员状态、装备标签和义体目录都从存档与规则数据现算，
不再为“任意近战武器”“任意远程武器”“任意义体”各写专用谓词。

检定与被动条件分开：`when` 只回答“现在能不能做”，选中方案后的
`check/roll` 才回答“做完是否成功”。单技能和多技能检定统一由
`engine/check_spec.py` 解析；`skills[]` 表示同 DV 的多个等价选择，执行时必须
明确玩家实际使用哪一个。完整条件矩阵见
[`docs/重构-条件设计.md`](../docs/重构-条件设计.md)。

**Gate 跟掷骰不绑定**：`check` 为空就是「直接过去」。
「一口价买票」和「花钱买票 + 交易检定」是同一条边的两种数据写法，不是两个方法。

**校验在编译期做**：悬空引用、死路、不可达、重复 id 一律抛 `StoryError`。
旧 `core.story` 不校验，玩家会静默卡死——这是重写的主要动机之一。

## 红线

**不许为具体动作写方法。** 没有 `buy_ticket()`、没有 `pick_lock()`。
「买票」是数据：`{"to": "a1.opera", "cost": {"eb": 50}}`。
`tests/test_engine_story.py::test_no_verb_specific_api` 守着这条红线。

## 怎么加一种新剧情写法

1. 先问：能不能用现成的 kind + condition 表达？
2. 不能 → 加**一个通用条件谓词**（`conditions.py`），不是加一个动作方法。
3. 加谓词要配：`parse_when` 的写法、`describe()`、单测、本文件的一句话说明。
