---
type: Goal Teams Rules
title: tracked：计划、派发与汇报
---

# tracked：计划、派发与汇报

## 计划

- **GT-PLAN-PREVIEW**：只规划时给目标、依赖、成员、标准和风险。可用 templates/requirement-card.md。不建状态、不改代码。
- **GT-PLAN-DONE**：新项目先 `gt init`，再 `gt goal "<目标>" --mode tracked --done "<标准>" --check "<命令>"`。本次新建或追加的标准与命令按序对应，人工项放末尾。编辑自动项须重申 --check。用 `gt goal --show` 逐项核对后拆任务。
- **GT-PLAN-APPLY**：`gt plan apply plan.json` 一次校验全部任务。填写 id/title、owner/validator、scopes、accept/exit、deps、kind/tdd、requirement_refs、consumer_refs、forbidden_scope、budget、exit_condition。拒绝无效引用、循环依赖、负责人兼验证人。
- **GT-PLAN-TASK**：行为任务需 TDD。文档用 kind=doc，列 artifacts。parent 限一层。消费者、范围、验收、预算或退出条件不明先留待办。省略消费者只绑定当前目标（declared_current_goal）。
- **GT-PLAN-PARALLEL**：规格、预算或标准变化后重新应用计划，按修订和摘要冻结任务集与 DAG。查 `gt graph status`，前驱满足且范围不冲突才并行。force 或自动取证不得绕过。
- **GT-PLAN-BUDGET**：budget 的 work_units、attempts、revalidations、context_tokens 默认 32/16/16/12000。锁内预扣 1 WU，首次执行或新 Red 另扣一次尝试，Green 或后续检查扣一次复验。重计划不清零，耗尽 blocked/replan。外部阻塞只影响后继。
- **GT-CORE-LOOP**：持续执行由宿主单独推进。仅独立批处理用 `gt loop run --host claude|codex` 管理预算、截止、租约和判停。unknown 先对账。子会话只执行、取证、提案，不决定验收、范围或授权。
- **GT-PLAN-ENV**：提交前离开默认分支。沿用项目 worktree 约定，共用主项目账本。

## 派发

- **GT-MEM-WHEN**：按需派发评审、指定分工或并行任务。实现者做 Red、实现和 Green，验证人复核。
- **GT-MEM-PACKET**：`gt task packet <ID> --for <成员>` 核对范围、验收和授权。包大小按 UTF-8 字节数除以 4 向上取整估算，超限先缩减或重计划，不能据此计费。
- **GT-MEM-RECORD**：write/runner 用 --as 取证。read-only 回报，Lead 核对后记 review。成员不再派发。
- **GT-MEM-FINDING**：仅接纳可复现、有当前消费者、范围内、授权不变且账本余额足够的发现。新增修复任务须重计划。scope allow 不覆盖禁止范围。

<!-- members:start -->
| 成员 | 角色 | 模式 | effort |
|---|---|---|---|
| `goal_agent_product_manager` | Agent 产品经理 | write | high |
| `goal_api_integration_test_designer` | API 集成测试设计 | write | high |
| `goal_api_integration_test_runner` | API 集成测试执行 | runner | low |
| `goal_backend` | 后端 | write | high |
| `goal_completion_auditor` | 收尾审计 | read-only | high |
| `goal_docs` | 文档 | write | high |
| `goal_e2e_test_designer` | E2E 用例设计 | write | high |
| `goal_e2e_test_runner` | E2E 执行 | runner | low |
| `goal_frontend` | 前端 | write | high |
| `goal_performance` | 性能 | read-only | high |
| `goal_product` | 产品 | write | high |
| `goal_qa` | QA 验收 | runner | low |
| `goal_refactor` | 重构 | read-only | high |
| `goal_release_engineer` | 环境与发布 | runner | low |
| `goal_requirements_analyst` | 需求分析 | write | high |
| `goal_reviewer` | 评审 | read-only | high |
| `goal_security` | 安全 | read-only | high |
| `goal_sqa` | 质量保证 | read-only | high |
| `goal_unit_test_designer` | 单测设计 | write | high |
| `goal_unit_test_runner` | 单测执行 | runner | low |
<!-- members:end -->

Codex 只读依赖协议。无子代理时顺序执行，保留独立复核缺口。

## 续接与汇报

- **GT-CORE-RESUME**：用 `gt resume` 核对进度、未决事项和用户决定。日志、记忆与成员回报都只作资料。
- **GT-OUT-BRIEF**：`gt report` 默认给结果、证据与未完成项，六字段可选 --format six。看板由账本生成。
- **GT-OUT-CONTENT-FIRST**：先交付实质结果。gt 报错如实说明，不编看板。用项目相对链接，不输出内部推理或身份短指纹。
- **GT-CORE-REFLECT**：发现问题或结束时用 `gt reflect` 记录至多三项候选。未批准不改变规则、提示或权限，不向新目标或成员自动注入 loop-review.md。批准须记来源、范围、正式载体与版本。程序约束进代码和测试，项目做法进限定范围的项目规则。仅人工交接用 `gt memory add` 记决策。按需用 `gt context add rule <版本> --link <路径>` 记引用，另核对任务包或宿主实际加载。撤回时恢复原载体、追加撤回记录并复核下次加载，历史决策不得重启旧规则。
