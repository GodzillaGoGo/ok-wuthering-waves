# 工坊既有队伍的编排方式

调查日期：2026-10-24。来源是项目当前指向的工坊索引和队伍 ZIP，属于当日快照，目录会继续更新。

- 在线目录当前列出 **44 个队伍、60 个配置版本**；每个队伍的最新版本按目录顺序读取。
- 下载并用 Python AST 静态解析了 44 个最新 ZIP 中的 132 个角色脚本。没有执行其中的代码；这也不是对配置在游戏里的实测。
- 44 个 ZIP 都有三份角色脚本；没有下载失败或 AST 语法解析失败。
- 40/44 个最新队伍覆盖了 `get_switch_priority()`；其中很多团队明确配合 `NO` / `MUST` 限制框架的默认选角。
- 19/44 的队伍脚本包含成对出现的 `perform_opener()` / `perform_loop()` 宏接口；15/44 队伍通过宏对象把某个队员的逻辑委托给持轴角色。
- 有 1/44 个队伍使用角色类中的 `_get_rotation_state()` 读取共享阶段；这个忌炎、莫特斐、维里奈队的三位成员都通过该方法读取任务级 FSM 状态。

目录与项目实现可在 [工坊的 GitHub 仓库](https://github.com/ok-oldking/ok-ww-char-code)、[在线队伍索引](https://cfokwwchar.ok-script.com/teams.json) 和 [在线浏览页](https://okwwcharcode.ok-script.com) 查看。应用当前以 `cfokwwchar.ok-script.com` 为数据源；上传仓库说明数据由 ZIP 与 `team.json` 构建静态索引。以上数量是检查当天的目录结果。

## 工坊配置与项目运行代码怎样衔接

工坊下载的是一个 ZIP，里面有 `team.json` 和三份 Python 角色类。项目打开“角色代码 → 队伍创意工坊”时读取索引，用户选择后下载 ZIP、检查队伍清单和三份脚本，再由用户确认导入到本地 `configs/custom_teams/`。导入后运行时按游戏实际识别出的三位角色类匹配这套代码。

`team.json` 的队伍名、说明、作者和版本帮助玩家理解预设轴，但**循环规则在三份 Python 里**。具体队伍常用类属性或角色共享状态来记账，不靠清单里的描述驱动自动战斗。导入 ZIP 执行 Python 代码，所以要读源码确认行为，不能只看名称或元数据。

## 三种常见模式

### 1. 使用框架通用轮转，调整个人手法与强制交接

Camellya / Sanhua / Verina 是易读的对照例子。工坊说明大致是主输出起手，Sanhua 完成技能后交接，Verina 补队伍协奏，Camellya 接变奏输出；具体角色配置和首发治疗设置也写在 `team.json` 中。

源码仍分别运行 Camellya、Sanhua、Verina 的 `do_perform()`。Sanhua 的驻场分支在共鸣满时就交棒，否则依次检查共鸣技能和解放，并继续判断协奏状态；Verina 重复执行短连招直到满足退出条件；Camellya 的角色类在获得变奏时将自身优先级设为 `MUST`。三人依靠共享框架交接，复杂度主要在各自技能状态处理。

这类轴比宏式更易上手，但起手顺序仍依赖配置设置、当前角色和 `get_switch_priority()`，不是元数据中的出场列表强制执行。参见 [Camellya.py](../../src/char/Camellya.py)、[Sanhua.py](../../src/char/Sanhua.py)、[Verina.py](../../src/char/Verina.py)。

### 2. 一位角色持有整轴，队友执行被委托的步骤

以 Phoebe / Verina / Zani 为例，最新工坊说明指定 Zani 起手，并注明目标 Boss 与练度限制。实现上，**Zani 是轴的驱动者**：她的类持有开场宏和循环宏，决定当前阶段并明确触发切换；Phoebe 与 Verina 在起手等待期间返回 `NO`，避免通用选择器把她们提前送上场。起手结束后队友通过 `macro` 识别 Zani 实例、执行其委派动作；若相应自定义类没有加载，则回退到角色内置轮转。

实现刻意按“对象是否具备宏接口”发现驱动者，避免固定按角色名查找一个不存在的宏。导入后可以先沿 Zani 类追踪 `opener_pending()` → `perform_opener()` → `perform_loop()` → `get_switch_priority()`，再看 Phoebe / Verina 如何响应驱动者。

类似的“一人持宏”并非只有赞妮队：Augusta / Iuno / Shorekeeper 里，工坊说明把起手入口交给 Shorekeeper；Augusta 持有队伍宏，Iuno 与 Shorekeeper 识别并调用宏对象。该队还提供鼠标右键保底：固定轴被打断时按 `back_to_entry()` 返回入口，避免继续从错误角色的阶段运行。

参见 [Zani.py](../../src/char/Zani.py)、[Phoebe.py](../../src/char/Phoebe.py) 和 [Augusta / Iuno / Shorekeeper 工坊条目](https://cfokwwchar.ok-script.com/teams/Augusta_Iuno_Shorekeeper.json)。这些角色文件体量较大，建议从 `do_perform()`、`perform_opener()`、`perform_loop()`、`get_switch_priority()` 搜索，不要一开始从头通读全部代码。

### 3. 三人共享流程状态，每人只执行当前阶段

Jiyan / Mortefi / Verina 是最清楚的 FSM 例子。三人的自定义类会识别匹配队伍，并从 `task.red_light_rotation_state` 读取 `step`；各自的 `do_perform()` 只处理自己当前负责的 step，角色间通过显式切换与更新 step 推进，不让默认协奏优先级插入循环。三个角色都把非预期队伍作为开关：不匹配时调用内置 `super().do_perform()`。代码里也有 actor 错位恢复和战斗结束清理共享状态的路径。

这个模式适合角色技能顺序严格互锁的多段循环：例如一个角色必须在另一个角色完成特定动作后接手。阅读时以**状态定义 → 当前 step 预期操作者 → step 执行器 → 成功条件 → 更新 step/显式切人 → 错位恢复 → 重置**为顺序。团队同时维护三份角色文件，改其中一个转移条件时要核对另外两份调用方。

参见 [Jiyan.py](../../src/char/Jiyan.py)、[Mortefi.py](../../src/char/Mortefi.py)、[Verina.py](../../src/char/Verina.py) 中的 `red_light_rotation_state`、`_expected_actor()` 和 `get_switch_priority()`。

## 现有工坊轴给维护者的启发

- **把开场轴和循环轴分开。** 多数宏模式用 `opener_pending()` 一类状态避免每一轮都重复开场；工坊说明常把预攒能量、首发角色、开场输入单独列出。
- **指定唯一入口角色。** 说明“轴由谁驱动”；入口角色被打断时，规定恢复入口或回退通用手法。
- **优先级是宏的护栏。** 在轴的某阶段把非预期角色设成 `NO`，让当前执行者设为 `MUST`；进入循环后恢复普通优先级。避免一味强制主输出抢变奏而造成辅助永远不能起手。
- **让每个状态有证据与退出条件。** 等技能、协奏、变奏、目标或动作识别时要限定等待，并定义超时后的回退。把“可能需要等一下”换成可确认的 UI 状态与截止时间。
- **把失误恢复纳入轴本身。** 当前工坊说明多次提到被击飞、转火、目标移动、帧率、Ping、能量不足和首发错误都会让轴变慢或错位。配置里常有重开提示、回到起点、放弃一轮或退回内置手法。
- **元数据写清实测边界。** 推荐记录出场角色与槽位、自动切治疗设置、技能开场状态、共鸣效率与链数测试条件、适用 Boss、复现难度和已知断轴条件。作者填写的练度门槛属于自己的测试样本，不应当直接视为通用门槛。
- **防止残留状态污染下一场。** 看 `reset_state()`、`on_combat_end()` 和队伍签名检查，确认重开或换队后宏阶段、鼠标按住状态与计时都会复位。
- **提供内置手法回退。** 许多工坊代码用队伍签名控制启用，再用 `super().do_perform()` 保持非目标队伍可用。队伍组合错了时要安全退回或明确中止，不能误执行另一支队伍的宏。

## 推荐的源码阅读路径

1. 在 `teams.json` 挑选目标三人组合，读最新 `team.json` 的起手条件、运行设置和已知风险。
2. 找说明里“驱动轴”的那位角色，读其 `do_perform()`，判断它属于短轮转、持宏还是 FSM。
3. 搜索同队另外两类的 `do_perform()` 与 `get_switch_priority()`，看它们何时让位、怎样响应接棒。
4. 沿自定义函数读到真正的技能输入、识别条件、协奏确认与切人函数，记下每个阶段成功和失败时的状态变更。
5. 检查状态如何跨 `perform()` 保留、何时清理；再对照内置角色类与 `_choose_switch_target()` 分辨哪些行为来自框架、哪些来自工坊代码。
6. 最后将作者写的出场顺序与槽位条件对上，检查 `Switch to Healer before and after Combat` 及开场角色等应用设置。

当前数量、案例名和元数据是在线快照，之后会随工坊目录变动。项目内置角色代码仍是另一个基线；导入工坊脚本后，适用行为以导入队伍的三份代码为准。
