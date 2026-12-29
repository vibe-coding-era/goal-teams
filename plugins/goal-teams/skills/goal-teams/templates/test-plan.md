---
type: Goal Teams Test Plan Template
title: 测试计划模板
---

何时使用：按风险设计用例。命令和取证要求见 rules/work.md。

# 测试计划：<功能名>

来源：<需求卡片、PRD、页面规格卡路径>

## 1. 风险清单

| RISK | 来源 | 严重度 | 用例 | 覆盖状态 |
| --- | --- | --- | --- | --- |
| RISK-001 | <AC、接口、状态或失败模式> | 高 / 中 / 低 | TC-001 | 已覆盖 / 未覆盖 / 不适用：<理由> |

每条适用风险至少一个用例。blocked、not_run、flaky 都记为未覆盖。

## 2. 用例

### TC-001 <名称>（覆盖 RISK-001、AC-001；层级 unit / api / e2e）

- 输入：<数据、前置状态、角色>
- 步骤：<调用的函数、接口或页面操作，按顺序>
- 预期输出：<返回值、状态变化、DOM 或 URL、副作用>
- 断言：`<assert order.status == "paid">`、`<expect(page.getByTestId('empty')).toBeVisible()>`
- 测试文件：`<tests/test_order.py::test_pay>`

每个用例至少一条业务断言；只看退出码或 HTTP 状态码不算。

## 3. TDD Red / Green

| 任务 | 测试文件 | Red 预期失败原因 | 测试命令 |
| --- | --- | --- | --- |
| T1 | `<tests/test_order.py>` | <功能未实现导致断言失败> | `<pytest tests/test_order.py>` |

## 4. 检查范围

| 时点 | 检查内容 | 命令 | 判据与回执 |
| --- | --- | --- | --- |
| 开发 | <受影响测试、必要的视觉或交互验证> | <命令> | <可观察结果、回执 ID> |
| 冻结后 | <发布时按 rules/release.md 核对回归、安全和构建> | <命令> | <冻结版本和回执 ID> |

## 5. 环境与数据

- <测试库、种子数据、mock 服务、清理方式>
- 使用测试账号和虚构数据，不连生产库。
