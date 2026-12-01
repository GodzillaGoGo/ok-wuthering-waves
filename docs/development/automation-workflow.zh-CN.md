# 开发、回归与诊断工作流

本改造落实用户引用对话的方案，目标是当前 `ok-wuthering-waves` 仓库。复用任务、角色、
ONNX/OpenVINO 检测、unittest、TaskTestCase 和 run_test.py。已有本地业务与文档改动保留。

## 已落地能力

- tools/run_regression.py：按改动或测试组选择模块，独立子进程、每模块超时、JSON 报告。
- tools/regression_support.py：捕获真实 unittest 成功、失败、错误、跳过及子测试结果。
- tools/frame_replay.py + TestTaskReplay：连续图片送入同一生产任务实例，验证实际 has_target。
- tools/summarize_failures.py：按异常末行指纹聚类，每组最多输出三个代表性失败。
- .codex/agents：Luna 视觉诊断与 Sol High 复杂诊断；主 Agent 仍独占代码修改。
- ok-ww-vision-test 技能和 AGENTS 规则；PowerShell、PR/发布 CI 共用执行器并上传证据。

## 环境和调用

优先使用仓库 .venv；无本地环境时允许显式指定现有解释器，子进程沿用 sys.executable。
盘点时本地 .venv 不存在，系统 Python 312 缺少 ok/OpenCV。完整依赖见 pyproject.toml。
缺依赖是环境验证失败，不能算图片识别通过。

```powershell
.\.venv\Scripts\python.exe tools/run_regression.py --suite baseline
.\.venv\Scripts\python.exe tools/run_regression.py --changed src/char/Carlotta.py --list
.\.venv\Scripts\python.exe tools/run_regression.py --changed src/char/Carlotta.py
.\.venv\Scripts\python.exe tools/run_regression.py --suite vision
.\.venv\Scripts\python.exe tools/run_regression.py --suite replay
.\.venv\Scripts\python.exe tools/run_regression.py --suite all --timeout 180
.\.venv\Scripts\python.exe tools/summarize_failures.py tests/artifacts/<run-id>
.\run_tests.ps1 -TestFile TestTaskReplay.py
.\run_tests.ps1 -Suite baseline -PythonPath C:\path\to\python.exe
```

无参数时读取 Git 工作区改动（包含未跟踪文件），无改动时用 baseline。映射在
tests/regression.json，覆盖角色、任务、战斗、Labels、检测模块、模板及测试设施。
未知生产 Python 文件保守选择全部模块；映射不是完整依赖分析，跨模块改动应使用 all。
--test 可重复，显式指定文件优先。空选择、零用例、缺失报告、导入失败和超时均不算通过。

## 四层验证

用户明确要求所有队伍按两阶段推进：先把参考启动轴、整条循环及交接完整执行一遍，再优化
识别条件、补救逻辑和效率。首次校准对资源/识别不确定项记录证据，避免反复在同一检测点
提前中断；动作顺序按参考轴。完整发送动作与实际技能验收分别记录，漏技能不能算通过。

| 层级 | 执行方式 | 验收 |
|---|---|---|
| L1 | 相关 unittest/图片/OCR/检测测试 | 类别、坐标、置信度和负样本断言 |
| L2 | TaskTestCase 连续帧及受控输入/时钟 | 原任务处理序列，预期观察和动作匹配 |
| L3 | 已有 MCP/RotationTrialTask 有界冒烟 | 实际技能、资源、演出、交接及结算 |
| L4 | 已授权的有界批量试验 | 固定源码、成功率、异常原因与正式得分 |

L2 首个样本是现有人工图片组成的“目标无→有→无”检测序列，不冒充真实录制的战斗流程。
新流程应采集连续画面、独立标注期望，在适配器中调用生产任务，mock 框架输入与时间，
保留帧间任务状态。manifest 的 timestamp_ms 只表示顺序；超时测试需显式控制生产时钟。
不要在回放层复制生产状态机。

本次改造不发起实机操作。实机范围和停止条件遵守当前用户授权，此前停止请求仍有效。
使用现有 MCP/trial 控制、有限轮数与超时，只有一个控制者，结束确认安全状态再恢复开关。
发送按键、阶段编号和函数返回不能单独证明技能实际打出。

## 结果格式与诊断

tests/artifacts/<UTC时间-随机后缀>/ 包含 summary.json、failures.jsonl、metrics.json、
每模块日志与用例结果。记录 commit、工作区改动列表、解释器、退出码、耗时和失败详情。
回放失败复制当前原图到 screenshots，以内容哈希去重，并保存截至失败帧的期望/实际观察。
产物被 Git 忽略；CI 无论成败上传，保留七天。metrics 统计真实用例数和耗时，不伪造识别率
或推理 p95；需要性能基准时应由对应检测测试输出实际测量。

先读 summary，再读聚类摘要，最后看代表性截图。简单问题主 Agent 直接修复；无法解释的
视觉失败用 vision-triage；复杂状态/时序或同因两次修复失败用 deep-debugger。诊断返回
证据、假设、最小建议和验证命令，再由主 Agent 修改。Python 调度器不调用模型 API。

Agent 配置按[官方文档](https://learn.chatgpt.com/docs/agent-configuration/subagents)核对，
项目 .codex/agents/*.toml 声明名字、说明、指令和模型；仓库不强制更换主模型。只读要求是
行为规则，并非独立沙箱。客户端加载配置、账号支持对应模型后才会影响后续调度；本次不
声称已启动配置中的 Agent。

## OK-WW 实战证据与上下文预算

完整 MCP `result.json`、`axis-events.jsonl`、运行日志和原始截图留在对应运行目录中。不要把
完整 `get_run_status` 响应、整份事件流或全部 PNG 文件名打印进对话。先用本地汇总器生成短摘要：

```powershell
python tools/summarize_kzs_trial.py 'E:\game\ok-ww\data\apps\ok-ww\working\logs\mcp\RUN_ID'
```

摘要包含终态、accepted、启动/循环阶段覆盖、按原因归组的未确认动作、E/R 与资源证据、AutoCombat
和安全停止状态。通常控制在 30 行内；其余证据用运行目录路径引用。

每场默认只查看最多三张代表截图：安全状态和能解释一种未解决问题的代表帧。仅当另一个失败类别仍无法
判断时再追加查看。运行代码也应减少产图：保留任务起止快照和结构化事件；常规切人、普攻结束、重击持按
帧不截图；失败帧按类别去重，每场最多四张，另保留最多两张关键里程碑图。详细采集通过显式 verbose
开关针对单一诊断开启。已有 `deliverables/`、`runtime-investigation/` 和 MCP 运行证据不删除。

## 后续数据扩展

现有 OCR/ONNX 测试继续进入统一入口。带类别/框标注的模型数据、真实连续战斗帧及性能
基准必须来自真实采集和标注；当前仅提供可执行入口与首个真实检测适配。L3/L4 复用既有
工具按任务增加验收器，不新建无人值守游戏服务或自动无限重试。
