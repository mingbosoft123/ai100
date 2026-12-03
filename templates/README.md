# 模板目录（templates/）

配合 [docs/02 评估集](../docs/02-agent-evaluation-sets.md) 与 [docs/03 合同归因](../docs/03-result-based-contract.md) 使用的即用型 CSV 模板。第一行为表头（字段定义见对应文档），示例行用于说明填法，实际使用时删除。

| 文件 | 用途 | 关联文档章节 |
|---|---|---|
| `triage-annotation-template.csv` | 分诊 Agent 标注（意向等级/项目/转人工） | docs/02 §1 |
| `followup-scene-rubric.csv` | 跟进 Agent 场景集人工评分 rubric | docs/02 §2 |
| `qc-samples-template.csv` | 质检 Agent 违规样本标注（分级 block/warn/log） | docs/02 §7 |
| `attribution-ledger-template.csv` | 月度 AI 归因到店对账台账 | docs/03 附录 A §A6 |

## 使用规则

1. **标注前先写标注手册**（判例从仲裁结果回填），双人独立标注，κ ≥ 0.75 才冻结版本。
2. 四类样本配比：常规 60% / 边界 25% / 对抗 10% / 合规 5%。
3. 每个评估集首版 ≥100 条（质检 ≥500 条）。
4. **评估集绝不进入训练 / few-shot / 话术库**。
5. 版本目录：`evalset/{agent}/v{X.Y}/`，每次变更写 CHANGELOG。

## 归因台账使用规则

1. 系统按月自动生成，禁止人工录入判定结论——判定必须由独立模块按事件表重算（docs/03 附录 A §A3）。
2. 触达字段来自乙方系统日志，核销字段来自甲方核销系统原始记录，双源交叉校验通过才生效。
3. 争议单逐单标注争议编号，未决部分挂账，不影响已确认部分结算。
