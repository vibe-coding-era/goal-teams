---
type: Goal Teams Rules
title: tracked：计划、派发与汇报
---

# tracked：计划、派发与汇报

## 计划

- **GT-PLAN-PREVIEW**：只规划列目标、依赖、成员、标准和风险。不建状态，不改代码。
- **GT-PLAN-DONE**：先 `gt init`，再 `gt goal "<目标>" --mode tracked --done "<标准>" --check "<命令>"`。命令按序对应标准，人工项最后。改自动项重申 --check。`gt goal --show` 核对。
- **GT-PLAN-APPLY**：`gt plan apply plan.json` 一次核 id/title、owner/validator、scopes、accept/exit、deps、kind/tdd、requirement_refs、consumer_refs、forbidden_scope、budget、exit_condition。禁环和自审。
- **GT-PLAN-TASK**：行为变更需 TDD，文档 kind=doc 列 artifacts。parent 限一层。多功能可用 delivery_kind=feature 或 template 聚合，逐页验实际采用。消费者缺省绑定当前目标，标准不清先列待办。
- **GT-PLAN-PARALLEL**：变化须重规划冻结全集、摘要和 DAG。`gt graph status` 核前驱及范围互斥。强制和取证无旁路。
- **GT-PLAN-BUDGET**：work_units、attempts、revalidations、context_tokens 默认 32/16/16/12000。锁内预扣 1 WU 和一次尝试（首跑或新 Red）或复验。改计划不清零。耗尽 blocked/replan。外部阻塞只影响后继。
- **GT-CORE-LOOP**：仅一方推进，Persistent 仅 Codex 可选。独立批处理才用 `gt loop run --host claude|codex`。未知结果先对账。等待不重派。换手不重置额度。子会话只执行、取证和提案。
- **GT-PLAN-ENV**：提交前离开默认分支。按项目 worktree 约定共用主账本。

## 派发

- **GT-MEM-WHEN**：有收益或需独审才委派。测试、实现可按序合包，保留各步证据。硬条件冲突拆分再核预算。
- **GT-MEM-PACKET**：`gt task packet <ID> --for <成员>` 预览。`gt route --file REQUEST` 只选当前入口和角色，默认继承。原生协议已核实不重发，通用代理需权限等价、补一份协议。每包 UTF-8 字节除 4 向上取整，超限减历史再量。
- **GT-MEM-RECORD**：受管委派 `gt dispatch start --file REQUEST --json` 仅首获准提交一次，核实际受理。`gt dispatch record ID --file FACT` 记观察。write/runner 用 --as 取证，读者回报。成员不派生。
- **GT-MEM-FINDING**：发现须可复现、有消费者、合范围授权和预算。新增任务须重规划，scope allow 不覆盖禁止范围。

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

- **GT-CORE-RESUME**：`gt resume` 核工作区、在途、用户更正及余量。日志和成员回报只作资料。
- **GT-OUT-BRIEF**：`gt report` 报结果、证据与未决。六字段用 --format six。看板从账本生成。
- **GT-OUT-CONTENT-FIRST**：对外称 PM，首发、重派每实例一行。请求和实测分列，返回待验。只报变化，保留 gt 错误。用项目相对链接。
- **GT-CORE-REFLECT**：异常用 `gt reflect` 记 0–3 个候选，引用首败并复验。不自动注入。批准须有来源、范围、载体及版本。`gt memory add` 仅人工交接，`gt context add rule <版本> --link <路径>` 后核实际加载。撤回后检查在途和下次加载。
