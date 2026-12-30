# 升级到 V2.97

## 升级前

保留项目及其完整账本、原安装和备份。停止旧写入者，先核对在途命令、委派、工作区和外部操作，再同步升级所有写入者与复核者。普通项目继续读旧格式。首次使用受管委派、会话推进权、撤回或分类交付时，锁内在 manifest 保留原有能力并增加 `managed_dispatch`。旧读者拒判拒写。即使中断只留下能力标记，也应使用新版复核后继续。回退使用兼容读者或隔离旧快照，不删标记、不清账。

在沙箱试装 Codex 必须显式指定独立的 `--home` 和 `--skills-dir`，并隔离 HOME 和 USERPROFILE。只改 `--home` 时 Codex 的 Skills 仍可能写入用户的 `~/.agents/skills`。升级、验证与回退要用同一组目录。测试新版本使用独立项目，gt 显式指定 `--root`。

## 按需启用委派

问答和普通修复继续沿用原路径。先用 `gt route --mode tracked` 核对规则。只在选型时使用 `gt route --file request.json --json`，预览不发送、不保留名额。下面以已完成、待独审的 A 为例。

```json
{"key":"A-review-1","host":"codex","task":"A","actions":["review"],"member":"goal_reviewer"}
```

- 用 `gt task packet A --for goal_reviewer --phase review --json` 查看范围。入口、角色、模型约束和动作必须相容。普通请求默认继承模型。用 `gt dispatch amend --file change.json` 登记用户更正，如 `{"reason":"暂停推送","deny":["push"]}`。附件不是授权来源。新增禁令和要求默认累加。仅在用户明确撤销时使用同一作用域的 `lift_deny`，或用 `clear_actions` 清除对应动作的旧约束并在同次提交补入新约束。例如 `{"reason":"用户已解除禁推","lift_deny":["push"]}`。
- 用 `gt dispatch start --file request.json --json`。只在首次返回 `granted=true` 时向真实宿主提交该次 payload。重复请求只查状态。集成端应在发送前调用 `dispatch_cli.submit` 复查并消费资格。命令行不会自动联系宿主。未知结果先查原编号，不重复提交。重派用新键并填写 `retry_of`。
- 原实例返回后用 `gt dispatch record D7 --file fact.json`。例如 `{"kind":"returned","instance":"review-01","payload_sha256":"原包摘要"}`。D7 及摘要换成实际值。由 PM 核对独立性与证据，再执行 `gt review A --by goal_reviewer --dispatch D7 --verdict pass --note "实际依据"`。执行成员在受理后按包使用 `--as` 和 `--dispatch`。指定型号或提供方时，需可信适配器调用 `dispatch_cli.submit(ctx, claim, send)`，按提交元数据中的配置转发原包，或提供一致的完整实测凭证。普通登记不能自证宿主身份、型号、全程覆盖或停止。缺少可信回读时，强制实测要求仍阻断签收。
- `gt dispatch status --json` 查原号与争议。单工作区只允许一个受管写者。并行只读需可信适配器提供独立的 `immutable_snapshot` 摘要（64 位小写十六进制），用户 JSON 无法声明隔离。暂停、请求停止、已停、外部确认分开核对。`gt operation withdraw OP --reason "原因"` 仅适用于可证未发送的意图。
- 需要会话交接时，`gt dispatch claim --holder worker1 --host codex --json` 取得 epoch。用 GT_SESSION_HOLDER 和 GT_SESSION_EPOCH 传递这次会话的身份，核清在途后 `gt dispatch release --holder worker1 --epoch 1`。这不启动或认证 Persistent。Persistent 仅属于 Codex 的可选宿主能力。普通续接用 `gt resume`。独立 LOOP 仍受租约、总预算和截止限制。

## 功能、模板与验收

在计划顶层按需设置 `delivery_kind` 为 `template` 或 `feature`。两者同级，均为 `kind=review`、`tdd=false`、显式独审退出、独立 validator，有真实 `criterion:Cn` 引用。父范围等于子范围并集。实现子项需实际文件、执行证据及独审。验证子项与实现同级，使用 `kind=review`、`tdd=false`、相应标准和 `evidence`、`review` 退出，依赖同父实现。模板的 `consumer_refs` 明列 `task:F2.ui`，F2.ui 直接依赖模板 M1。完整可运行计划见 `tests/test_delivery_integration.py` 的 `graph()`。

例如先验证 M1，再接入 F2。执行 `gt run F2.verify --kind business --name criterion:C2 -- python3 tests/refund.py`。从项目根直接启动本项范围内的探针文件。测试实际调用业务并断言，打印唯一一行，取实际加载版本的摘要。模板自身的验证用空 uses 数组。

```text
GT_DELIVERY {"positive":{"input":"2024-02-29","expected":true,"actual":true},"negative":{"input":"2023-12-31","expected":false,"actual":false},"uses":[{"template":"M1","consumer":"F2.ui","file":"src/date.py","sha256":"实际内容的 SHA-256"}]}
```

gt 检查结构、范围、回执、当前证据与依赖，不能证明人为伪造的探针确实执行过所述业务。独审须核对测试源码、可见结果和反例。先验模板可用，再分别核实际采用。通过 `gt graph status --json` 查看 delivery 的三组分母。补跑或变更后沿实际依赖复验，重做过期审核。最终仍须 `gt check` 和 `gt finish`。

独立任务因无关改图需要复核时，验明输入和依赖未变后，在新一轮受管独审的 `gt review` 命令中加 `--rebind R6` 并在 `--note` 写清依据。仅允许有原独审、无前驱、非 TDD 的普通任务重绑原本地 `affected` 通过回执。普通签字不会自动复用。不得用于发布、业务签收和目标验收。外部输入或未声明依赖可能变化时须重跑。

## 反思与离线比较

- 异常值得保留时用 `gt reflect "观察" --task A --source R8 --cause "可证伪原因" --action "改进" --rollback "撤回条件"`。每次 0–3 项。后续可用 `--ref 12 --result refuted` 引用本目标反思序号。重放按事件补齐 `.goal-teams/loop-review.md`，不覆盖手写段。候选无授权效力，不自动进入长期记忆。
- 撤回已加载的项目规则时，先暂停受影响的派发，回退正式载体。用同一路径登记回退版本，例如 `gt context add rule date-v0 --link rules/date.json`。仅修改文件或写交接记忆不能代替登记。核对实际加载，必要时换干净上下文。旧包重新核验，在途结果仍按原编号对账。
- Red 后改令时先核任务规格和测试内容。原失败已不适用时重新取证，禁止沿用旧回执启动实现。
- 真实 RSI 第二阶段提案回执增加 fee 和 source，零费用也需来源。可选 charge_id 与来源联合去重。缺失费用不能获批。离线工具 `tools/outcomes.py` 检查收益反例，合成样例不能证明实际提效或获得自动换型许可。

---

# 升级到 V2.96

## 先保护当前项目

停止旧写入者，保存完整工作区、`.goal-teams/` 和安装器备份。用新版 `gt goal --show`、`gt graph status`、`gt check` 核对目标、图、消费、未结束命令、租约和未明操作。未明外部操作先回读对账，勿重新派发。只读检查不迁移历史。遇到预算或旧图错误，保留错误序号和原链，不清空消费或重置链头。

首次受保护写入前，工具在锁内向 manifest 的 `required_capabilities` 增加 `bound_delivery`。旧客户端会拒绝判定和追加。所有写入者、子会话和复核者应同步升级。中断后即使只留下能力标记，也要用新版复核，禁止删除标记。默认 `prepublish` 与原有阶段依赖保持不变。

## 核对每项标准

新建、追加都按本次参数顺序配对，人工项放最后。以下示例假定原有 C1 且项目已有验证脚本。

```bash
gt goal --add-done "月份" --add-done "年份" --add-done "签字" --check "python3 verify.py month" --check "python3 verify.py year"
gt goal --show
gt goal --edit-done C3 "年份为 2026" --check "python3 verify.py year"
```

自动项即使只改措辞也要重申原命令。旧目标中可疑的重复绑定或改文案沿用命令会阻断自动签收。逐条对照原始要求，合法共用命令可分别重申。命令与业务是否相符仍需独立校验。仅当旧版误绑且原始要求确为人工项时，由有权操作者执行 `gt goal --edit-done C4 "签字" --manual --downgrade --reason "原始要求为人工签字，旧版误绑月份检查"`。重新取得实际确认后再用 `gt goal accept` 引用原话。更新后核对计划并复验，不沿用旧确认。

## 恢复与回退

运行 `python3 tools/install.py --host codex --verify` 核对文件。安装异常时用原主机与目录参数执行 `--rollback` 并再次验证。Claude 使用 `--host claude`。文件回滚不能降级账本。若升级后已有业务写入，停写并保全现场，优先向前修复。只有无新增记录且恢复点完整时才可经授权恢复整套旧环境。

正式发布需同提交完整 CI。手动恢复选择对应提交的工作流引用，填写原运行 ID 与原 `release.json` 的 SHA-256。原件缺失或不符时停止，已有发行只回读，不覆盖。方法退步时撤回限定范围内的改动，核对父版本实际加载。RSI 结果不自动进入项目规则或记忆。

# V2.95.1 阶段化发布迁移

- 旧计划/旧账本缺少 `release_stage` 时仍是 prepublish，默认字段不改变历史任务规格摘要和冻结图。不得直接重标旧任务或取消待验收任务以让检查变绿。
- 新的 release 目标在一次 `gt plan apply` 中声明前置任务，以及 kind=ops 的 `release_readback`、可选的 `install_readback`、kind=review 的 `postpublish_audit`。后置角色必须有独立 validator、显式退出条件（ops: evidence+review；audit: review）与正确依赖；前置不能依赖后置。现有旧目标有分期循环时保留真实历史，由操作者授权另立真实目标，不改写既有账本。
- `gt check --release` 仅在前置任务与所有准备门禁通过且后置未执行时允许发布。按授权和一次性操作流程执行，发布后实际以对应任务运行 `gt run R2 --kind release -- <公开回读命令>`，若需安装则 `gt run I2 --kind install -- <安装校验命令>`，逐项独立复核并最终审计，`gt finish` 必须完整通过。手工/affected 不替代实际阶段回执；不明操作先对账。staged tag/release/install 的 operation dispatch 均在锁内复核；先真实公开回读并独立审查 R2，再登记一次性安装意图派发，I2/V2 仍未完成。不能先启动 I2 或手工跳过检查。
- 新的后置字段进入冻结图规格，旧客户端不理解的新图应拒绝完成判定；不要用旧工具写新阶段账本。不需要将旧账本转换或迁移到新的阶段字段。版本变更不等于发布。

# 升级到 V2.95

V2.95 以提供的 V2.9 源码包为主体，只保留 V2.68 的任务图与细粒度预算约束，并修复完成判定、发行身份、安装预览和检查边界问题。源码版本不等于已经发布；远端发布与真实宿主验收需分别验证。V2.7/V2.9 的提交历史和发布状态不能由源码 ZIP 单独证明。V2.68 及更早的内容保留在 git tag 里（如 `v2.68`），需要时 `git checkout v2.68` 查看。

## 1. 重新安装

### Codex

V2.68 的 README 让你把仓库 clone 到 `~/.codex/skills/goal-teams`，V2.9 不再这样安装。V2.9 的安装器把 skill 装到 `~/.agents/skills/goal-teams`（Codex 当前读取的用户 skill 目录），成员装到 `~/.codex/agents/goal_*.toml`（设置了 `CODEX_HOME` 时为 `$CODEX_HOME/agents`），备份放在 `~/.codex/goal-teams-backups/`。用 `--skills-dir DIR` 可以改装到 `DIR/goal-teams`。

```bash
git clone https://github.com/vibe-coding-era/goal-teams.git ~/src/goal-teams   # 任意目录，但不要放在 skills 目录里
cd ~/src/goal-teams
python3 tools/install.py --host codex --dry-run   # 先看计划
python3 tools/install.py --host codex
```

Windows 上把 `python3` 换成 `py -3`，路径用 `tools\install.py`。

安装器会自动处理旧安装：

- **旧位置**：`~/.codex/skills/goal-teams` 里的内容（V2.68 的 clone 或安装包，或早期的新安装器装的版本）会整个**移入同一份备份**（`~/.codex/goal-teams-backups/<UTC 时间>-codex/`），不删除，避免 Codex 加载两份；`--rollback` 会把它放回原处。V2.68 和 clone 的备份不会被自动清理，确认不需要后自己删除；其他备份只保留最近 3 份。
- **旧成员文件**：V2.68 的 `~/.codex/agents/goal-*.toml`（连字符命名）也移入同一个备份。V2.9 成员文件是 `goal_*.toml`，`name` 与 V2.68 相同，两套同时存在会让 Codex 混淆。
- **V2.68 安装器状态**：`~/.codex/state/goal-teams/` 不会动；确认不需要后可以自己删除。
- **V2.68 的 `--update-team-fallback`**：如果用过它，它改过 `~/.codex/agents/team-{implementer,qa,researcher,reviewer}.toml` 里的 `nickname_candidates`。V2.9 不修改也不恢复这些文件，需要的话自己改回。
- **clone 还在 `~/.codex/skills/goal-teams` 里**：从那里运行安装器会被拒绝（退出码 2，不做任何改动）。先把它移走，例如 `mv ~/.codex/skills/goal-teams ~/src/goal-teams && python3 ~/src/goal-teams/tools/install.py`。

安装后检查、回退与更新：

```bash
python3 tools/install.py --verify --host codex        # 校验已安装文件
python3 tools/install.py --list-backups --host codex  # 查看备份
python3 tools/install.py --rollback --host codex      # 回到最近一份备份
git pull && python3 tools/install.py --host codex     # 以后更新
```

安装或更新后，新开一个 Codex 会话才会加载新版本。

### Claude Code

```text
/plugin marketplace add vibe-coding-era/goal-teams
/plugin install goal-teams@goal-teams
```

不用插件也可以：`python3 tools/install.py --host claude`，会把 skill 装到 `~/.claude/skills/goal-teams`，成员装到 `~/.claude/agents/`。这种方式没有 Stop 钩子。

插件和安装器二选一。两者都装时，Claude Code 会看到两份 skill 和两套成员（`goal-teams:goal_backend` 与 `goal_backend`）；改用插件时先运行 `python3 tools/install.py --uninstall --host claude`。

## 2. V2.95 保留的任务图与预算

- direct 仍无需手写计划；工具自动形成最小任务合同，有限默认预算会明确记录。tracked 使用 `gt plan apply` 编译全部 active 任务。
- 每项任务绑定当前消费者、验收、范围、禁止范围、owner/validator、依赖、退出条件和 work units / attempts / revalidations / context 预算。
- TaskExactSet 与 DAG 按 revision/digest 冻结；编辑使旧绑定失效，重计划不清空已经消耗的预算。实际执行前在账本锁内校验和计费。
- 外部 blocker 只阻断其后继；独立分支继续。审计 finding 只有复现、范围、消费者、授权和剩余预算都满足才可进入修复计划。
- context 上限约束任务包的确定性估算大小，不等于模型实际 token 账单或宿主硬隔离。
- 未结算命令会阻止完成。控制进程中断后，先确认它及后代已停止，再由操作者运行 `gt recover-run <started-seq> --reason "说明" --confirm-stopped`；中断记录保留且不退预算，须真实重跑同任务、类型、名称和命令后再验收。

`gt graph status` 查看冻结 exact-set、DAG 和账本余额；任务可以用 `--budget-json`、`--consumer`、`--requirement`、`--forbid` 配置，或在 plan 中声明：

```json
{
  "id": "T1", "title": "修复计算", "owner": "goal_backend", "validator": "goal_reviewer",
  "scope": ["src/calc.py", "tests/test_calc.py"], "accept": "边界测试通过", "exit": "TDD 和受影响验证通过",
  "requirement_refs": ["criterion:C1"], "consumer_refs": ["criterion:C1"],
  "forbidden_scope": ["credentials/**"],
  "budget": {"work_units": 12, "attempts": 4, "revalidations": 8, "context_tokens": 12000},
  "exit_condition": {"required_receipt_types": ["tdd", "affected"], "on_budget_exhaustion": "replan"}
}
```

将此任务放入 plan 的 `tasks` 数组；当前目标须存在 C1。任务预算计量边界为经 `gt` 接纳且关联任务的命令和任务包；目标完成标准检查与监督器全局预算分别处理，不能拦截操作者在外部 shell 或模型中的活动。审计准入用 `gt graph finding finding.json`，需要真实、当前源码的失败回执和范围事实；自报“已复现”不能替代证据。


## 3. 用法上的变化

### 从 V2.68

| V2.68 | V2.95 |
|---|---|
| 每条回复都调用 output gateway，手工拼 13 字段 JSON | 讨论自由回答；执行结束用 `gt report`（结果、关键证据、未完成事项）；需要六字段时 `--format six` |
| small / medium / large 按规模走不同流程 | 三条路径：discussion、direct（默认，自动最小任务合同）、tracked（计划、分工、跨轮）；质量门由风险、领域、影响、阶段决定 |
| TaskExactSet、状态机和投影的准备步骤较多 | `gt plan apply plan.json` 一次写入整份计划；`gt task add/edit` 走同一校验 |
| 已有 TestCase/Run/Review 与 digest 校验；取证和校验入口分散 | `gt tdd red` / `gt tdd green`；Red 带 `--expect` 即 red_verified，否则收尾前 `gt tdd confirm` |
| 完成验证分布在多个合同与入口 | `gt finish`：补跑过期证据、跑完成标准的 `--check`、唯一判定、记录达成 |
| 已有 GitChangeReceipt 自动采集 baseline、tracked/untracked 差异 | `gt diff`：git 自动采集，对照任务范围 |
| 每轮按 12 个维度写 `loop-review.md` | 发现问题或结束时 `gt reflect`，最多 3 条 |
| 一律 SSH remote、worktree | 沿用仓库现状；项目约定用 `gt config set` 记录 |
| `references/current/ACTIVE.json`、generation、Legacy Replay | 不再存在；历史在 git tag |
| 已有 runtime controller；实际宿主适配需单独接线 | 可选 `gt loop run --host claude|codex`：预算、截止、判停在监督器里 |

### 从 V2.7 候选（只在你试用过 `develop-v2.7` 时相关）

| V2.7 候选 | V2.95 |
|---|---|
| `--size small|medium|large` | `--mode direct|tracked` + `--risk high` / `--domain ui|agent|desktop` / `--impact` / `--release`；`--size` 仍被接受 |
| `gt plan freeze` | `gt plan apply [plan.json]`；`freeze` 仍是同义词 |
| medium 的 Red 必须写 `--expect` | 可以不写（red_observed），收尾前 `gt tdd confirm` |
| `gt task done` 缺证据就拒绝 | 只提醒；硬门禁在 `gt finish` / `gt check` |
| `gt loop decide stop --outcome achieved` | `gt finish`（旧命令仍可用，判定相同） |
| `gt report` 六字段 | 默认简洁三段；`--format six` 或 `gt config set report_format six` |
| `gt task packet --phase` | 删除；成员两步协作（实现者自己 Red/实现/Green，验证人评审） |
| `rules/core.md` 等五个规则文件 | `rules/work.md` + `rules/tracked.md` |

V2.7 候选写下的账本（`goal-teams/event@1`）V2.9 照常读取，不迁移；下一次追加时自动补上 `manifest.json`。

## 4. 项目里的旧状态

V2.95 不读取 V2.68 的 `GoalTeamsWork-*` 目录或 `docs/` 证据，可以保留作为历史，也可以归档。V2.9 的状态保存在项目根目录的 `.goal-teams/`，用 `gt init` 创建。

建议把 `.goal-teams/` 除 `evidence/` 以外的文件都提交到 git：

- `ledger.jsonl` 和 `ledger.head`（链头，要和账本一起提交，否则 `gt verify` 会报缺失）
- `TaskList.md`、`benchmark.md`、`memory.md`、`loop-review.md`
- `manifest.json`、`config.json`、`.gitignore`、`.gitattributes`（`* -text`，防止 Windows 换行转换破坏哈希链）

`journal.json` 只在一次写入进行中存在，不要提交；`evidence/` 下的日志默认被忽略（见 `.goal-teams/.gitignore`）。

## 5. 本仓库维护者

| V2.68 | V2.95 |
|---|---|
| `./scripts/check.sh --phase development` | `python3 tools/check.py && python3 tools/acceptance.py && python3 -m unittest discover -s tests -t .` |
| `scripts/v250/generate_subagents.py` | 编辑 `members/*.md` 后运行 `python3 tools/gen.py` |
| 改版本：同步 VERSION、SKILL、release profile、manifest | 只改 `VERSION`，再运行 `python3 tools/gen.py` |
| `release-gate.yml` + S4 successor | 推送 `v<VERSION>` tag 触发 `release.yml`：构建、发布、回读校验 |

详见 [AGENTS.md](AGENTS.md)。
