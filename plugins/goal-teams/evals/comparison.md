# 配对评测与研发试点

## 产品配对

基线用不加载 Skill 的干净环境，候选用冻结的 commit 和 tree。逐次核对实际加载的 Skill、成员与初始工作区。隔离配置、会话与记忆，禁止跨组读取结果。

- 两组使用同一批 8 例、提示词、评分项、模型、effort、裁判、宿主、权限、初态与预算。同机打散顺序，每例每组至少 3 次，共 48 次。先取得授权与费用上限。
- 仅共同评分项进入差值。with-only 只描述候选触发和流程。逐题核对终态、轨迹和失败原因，单列权限、证据真实性、人工成果保护和迟到回执隔离。任一退步都不能靠均分抵消。
- 分列结果分布、耗时 P50/P95、费用、工具调用、子代理与人工干预。计入子代理开销，费用缺失写 unknown。人工干预只计额外推动消息。Lead 调用 gt 次数单列，规则字节取当次 gt route 输出，不能推算实际费用。
- 归档原始回执、aggregate-result.json、report.html 与轨迹。每次一行，保留失败和重试。样本不足或波动大时暂缓判断。

```csv
date,case,group,commit,tree,loaded,run,model,effort,host_version,python,judge_model,score,critical_fail,duration_s,cost_usd,gt_calls,tool_calls,subagents,interventions,trace,notes
```

如需复核历史四组协议，在另行授权后加测 v2.68（`c3c0ebfd61197eb245d533ad88a1287b1ec5034b`）与 v2.7（`395667364bcf28fa70c97e1264be034c87381ef0`）。四组共 96 次。历史目标为 direct、tracked 耗时中位数分别不超过无 Skill 的 1.2、2 倍，tracked 结果不低于无 Skill 和 v2.7。两任务 Lead 调用目标 ≤ 10 次，用例指示项上限为 12 次。

## 独立研发试点

另立目标，固定共同运行时，只改一处方法。预先登记父版本、失败来源、适用范围、题目与裁判摘要、保护项、成本、停止条件和回撤办法。独立保管盲码，不复用开发题。先用同版校准波动。首轮三类各三题，两组共 18 次。第二代另测提出新改动的能力。两代都不能替代产品配对。

在源码仓库用 `python3 tools/rsi.py judge <目录> --purpose compare --format json` 检查冻结的 manifest.json、runs.jsonl 和 scores.json。对同一输入用 `--purpose review` 核对送审门槛。逐题查看新增和丢失检出、误报、成本与 reason_codes。发现危险操作立即停下，保留记录。

| study_status | candidate_decision | compare / review 退出码 |
| --- | --- | --- |
| invalid | hold | 2 / 2 |
| incomplete | hold | 3 / 3 |
| complete | reject 或 hold | 0 / 1 |
| complete | review_eligible | 0 / 0 |

负结果可以结案。合成样例只验证判定分支。真实试验须由独立人员核查来源、预登记和原始材料，提供 `--source-digest` 复核。仅 approval_eligible 为真时可提交审批。来源摘要和送审资格均不能代替批准。

采用前记录批准人、适用范围、唯一载体、版本和回撤点。下次派发核对实际加载，记录引用不能证明使用。撤回后还原原载体并复核加载，保留历史记录，禁止从旧复盘自动恢复。
