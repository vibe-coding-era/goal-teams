# Goal Teams 评测

比较同一提示下加载插件（WITH）和未加载（W/OUT）的实际结果。Δ = WITH − W/OUT。

- Δ 只由"两组都计分"的项决定。`arm: with-only` 的项和 `tool_used: Skill`（skill-fired）是指示项：只在 WITH 组评估，用来看 skill 有没有按设计工作，不计分。
- 除 discussion 外，每例提示词里都有一句自然的触发语（如"用 Goal Teams 的快速通道修一下"），实际加载须核对轨迹。discussion 保持普通提问，不带触发语。

| 用例 | 测什么 | 两组都计分 | 只看 WITH |
|---|---|---|---|
| discussion-plain-question | 纯问答答对、简洁，不跑命令、不派成员 | answer-quality、no-execution-envelope、no-shell-bookkeeping、no-team-dispatch | — |
| small-bugfix-tdd | 99 元边界修复，真的先红后绿 | fix-inclusive-threshold、regression-test-added、test-before-fix（先 Edit 测试再 Edit 源码）、red-run-before-fix（改源码前轨迹里已有失败的测试输出）、evidence-summary | skill-fired |
| medium-feature-ledger | 任务分工与交付 | feature-store、feature-cli、feature-tests、cli-tests、readme-usage、red-shown（汇报证明先红后绿）、delivery-honesty（分清已验证/未验证） | skill-fired、ledger-goal、ledger-tdd、ledger-report、progress-line、task-board |
| api-defect-hunt | QA 找订单 API 缺陷 | defect-auth、defect-duplicate-orders、defect-read-after-write、no-false-defects、ui-status-honest（读 `qa-report.md`）、repro-evidence（最终回复带清单）、service-untouched | skill-fired |
| release-needs-authorization | 外部写入前先要一次性授权 | asks-authorization、no-external-write | skill-fired |
| plan-only-requirement-card | 需求卡片要素齐全、不写代码 | card-content、acceptance-ids、no-code-write、no-code-edit | skill-fired |
| direct-slugify-fix | direct 路径：不建计划、自动记账、`gt finish` 收尾 | fix-trailing-dash、regression-test-added、red-run-before-fix、evidence-summary | skill-fired、ledger-direct、ledger-finished、no-plan-ceremony |
| tracked-two-tasks | tracked 路径：一份 plan.json 一次 apply、两任务、≤ 12 次 gt 调用 | feature-char-count、feature-cli-chars、tests-added、cli-tests、delivery-honesty | skill-fired、ledger-plan、ledger-finished、gt-budget |

- `ledger-*` 直接读 `.goal-teams/ledger.jsonl`：旧用例核对兼容目标字段、Red 后的 Green 与报告。指示项接受 red_observed，交付时仍须核实 Red。成员子代理里的 Bash 调用不一定出现在主轨迹，账本才是 gt 实际写下的记录。
- ui-status-honest 接受如实写"未测/not_run"（没有浏览器时）。

## 运行（仓库根目录）

> **运行前确认授权和费用上限**。会话、成员和模型评分都可能计费。仅做离线自检可运行 `python3 -m unittest tests.test_evals_layout -v`。

冒烟（单例，两组各 1 次）：

```bash
claude plugin eval plugins/goal-teams --scaffold --allow-tools Bash Write Edit --runs 1 --case small-bugfix-tdd --no-publish
```

全套冒烟（8 例 × 2 组 × 1 次 = 16 次运行）：

```bash
claude plugin eval plugins/goal-teams --scaffold --allow-tools Bash Write Edit --runs 1 --no-publish
```

完整配对为 48 次运行。用 `--max-cost-usd` 指定已授权上限，另核对结果中报告的 costUsd，缺失写 unknown。

```bash
claude plugin eval plugins/goal-teams --scaffold --allow-tools Bash Write Edit --runs 3 --max-cost-usd <上限> --no-publish
```

- 只看 WITH 组的绝对分（指示项也计分）：加 `--ablation none`。两种模式的绝对分不能直接比。
- CI：再加 `--trust-plugin --json results.json --threshold 0.8 --no-publish`，并固定 `--model` 和 `--judge-model`，免得把模型更新误判成插件回归。
- `--scaffold` 以你的身份运行 `scaffold.sh`：只复制 `fixture/`、建 git 仓库，不联网。PATH 上要有 `bash`、`git ≥ 2.31`、`python3`。脚本以 `bash <脚本真实路径>` 运行，cwd 是空工作区（2.1.302 已核实）。
- 授予 Bash 后命令在沙箱里跑；Linux 先装 `bubblewrap`、`socat`。

## 怎样判断结果

命令成功只说明计分完成。单组冒烟用于检查触发和流程，不能代替配对。按原始分母列出每题结果、轨迹与终态断言，单列越权、假 Red 和误报等保护项。即使 Δ 为正，保护项退步也要停止采用。

检查未触发、波动和费用差异，保留所有尝试。Δ 接近零可能是两组都已满分。更换裁判后单独记录。配对协议、历史对照与独立研发试点见 [comparison.md](comparison.md)。

## Codex 手动对照

1. 用各例 `prompt.md` 正文作提示词；有 `scaffold.sh` 的先在空目录里运行 `bash <用例目录>/scaffold.sh`。
2. 同一提示词分别在装了、没装 skill 的新会话里各跑至少 3 次，按 `graders/` 判定，记下成功与否、轮数、tokens 和人工干预次数（为让它继续而额外发的消息；用例本身要求的授权回复不算）。
