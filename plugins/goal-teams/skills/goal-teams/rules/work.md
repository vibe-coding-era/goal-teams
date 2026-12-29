---
type: Goal Teams Rules
title: 工作规则
---

# 工作规则

## 取证

- **GT-CORE-DIRECT**：direct 无需计划。普通行为修复从下方 Red 开始，首次取证自动建目标、任务图和有限预算。只跑 gt run 不能免除 TDD。纯配置或文档在新项目先 `gt init`，再按实际影响选 `gt goal "调整配置" --impact config_change` 或 `gt goal "修正文档" --impact docs_only`。已有状态先核对 `gt goal --show`。无取证标 evidence_mode=untracked。
- **GT-TEST-RISKS**：先列风险，各给用例或不适用理由，保留未覆盖项。
- **GT-TEST-ORACLE**：按业务预期断言输入对应的可观察结果。退出码和日志只辅助定位。
- **GT-TEST-TDD**：行为变更先 `gt tdd red <T> --test <文件> --expect "<失败特征>" -- <命令>`，测试数据也用 --test 绑定。核对失败后改范围内实现，`gt tdd green <T>` 重跑原命令。
- **GT-TEST-RED-STATES**：仅 red_verified 有效。red_observed 可先开发，收尾前用 `gt tdd confirm <R> --expect "<失败特征>"` 核对原日志。缺命令、超时或通过均无效。
- **GT-TEST-IMMUTABLE**：测试摘要不变，实现摘要须变。改测试须重新 Red，不放宽断言。增补用例另写文件，记 affected。
- **GT-TEST-DEV**：开发期按需 TDD 和 `gt run <T> --kind affected -- <命令>`。代码任务须有最终代码上的通过记录，过期用 `gt rerun`。文档核对内容和引用。仅无人读取的报告可用 --output 或 .gitignore 排除。
- **GT-CORE-FIRST-FAILURE**：保留首败，重试追加。仅命令写错可用 `gt retire <R> --reason "<原因>"`，汇报说明。
- **GT-TEST-FLAKY**：失败只由同命令通过关闭。同一代码先败后过须报告波动。

## 范围与授权

- **GT-CORE-SCOPE**：用 `gt diff` 核对范围。越界发现只汇报。新仓库、系统、动作类别或实质范围变化先停下说明。
- **GT-CORE-AUTH**：外部写入首次取得明确授权，`gt auth grant --actions ... --scope ... --repo <仓库>` 记录。每次执行前 `gt auth check <动作>` 核对动作、有效期和仓库，另核范围文字。范围内不重复询问。
- **GT-CORE-IRREVERSIBLE**：merge、tag、release、deploy、delete、force-push、数据库写入前预览动作、目标和回滚办法。
- **GT-CORE-DATA**：先备份，优先可逆迁移。DROP、TRUNCATE、无 WHERE 的 DELETE/UPDATE、不可逆迁移只执行用户当场批准的那一条。
- **GT-CORE-SECRETS**：不读取、打印或导出凭证和令牌，不写入命令、日志或产物。不绕过平台保护，沿用仓库 remote。

## 评审与验收

- **GT-CORE-EVIDENCE**：gt 记录命令、源码和结果。评审人核对覆盖范围、当前证据与产物，变更后重新核对并复审。
- **GT-CORE-INDEPENDENCE**：`gt review <T> --by <成员> --verdict pass|fail --note "<依据>"`。指定验证人负责复核。高风险、发布或要求独立评审须由另一成员具名核对（correlated_reviewer），姓名仅为声明。自评加 --self，不能充当独立评审。
- **GT-CORE-ACCEPT**：无检查命令的标准，经用户确认后 `gt goal accept --item <C> --result pass|fail --quote "<原话>"`，会话转述标 self_reported。
- **GT-CORE-FINISH**：`gt check` 只读。仅 `gt finish` 通过才记录达成。它补跑可安全重复的检查并核对标准。分别报告工程、标准和达成状态，无标准写“未声明业务验收”。
- **GT-CORE-BLOCKED**：外部依赖、权限或环境缺失时 `gt task block <T> --external --reason "<原因>"`。
- **GT-CORE-TRUTH**：区分观察、推断和结论。not_run、blocked、failed、stale、invalid 如实保留。
