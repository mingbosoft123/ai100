# AI 增长部门（医美/口腔）— AI Factory 落地文档库

把 [docs/00](docs/00-ai-factory-analysis.md) 的判断变成可执行资产：**编排与评估设计 → 评估集 → 按结果分成合同**，配套即用型标注/对账模板。

## 文档导航（建议按序阅读）

| 文档 | 内容 | 回答的问题 |
|---|---|---|
| [docs/00-ai-factory-analysis.md](docs/00-ai-factory-analysis.md) | 原始分析存档 | AI Factory 是什么、真假判断、为什么落到医美/口腔 |
| [docs/01-orchestration-evaluation-design.md](docs/01-orchestration-evaluation-design.md) | ① 编排 Agent + 评估 Agent 完整设计 | 目标怎么拆（漏斗方程+算例）、怎么归因（连环替代法+算例）、什么时候自动调/找老板、防钻空 |
| [docs/02-agent-evaluation-sets.md](docs/02-agent-evaluation-sets.md) | ② 8+1 个 Agent 的评估集 | 每个 Agent 的标注模板、已标示例、验收门槛（含一票否决项）、回流机制 |
| [docs/03-result-based-contract.md](docs/03-result-based-contract.md) | ③ 按到店结果分成合同草案 | 归因四条件 + 18 个边界案例判例表、对账流程、收费两模式与敏感性测算、谈判要点 |

## 模板（templates/，拷贝即用）

| 模板 | 用途 |
|---|---|
| [triage-annotation-template.csv](templates/triage-annotation-template.csv) | 分诊标注（等级/项目/转人工） |
| [followup-scene-rubric.csv](templates/followup-scene-rubric.csv) | 跟进场景集人工评分 |
| [qc-samples-template.csv](templates/qc-samples-template.csv) | 质检违规样本分级标注 |
| [attribution-ledger-template.csv](templates/attribution-ledger-template.csv) | 月度归因对账台账 |

## 三份文档互相咬合的地方（改一处要同步三处）

1. **归因口径**：01 文档 §2.1 事件模型 → 03 文档附录 A 判定条件 → 02 文档 §6 投放分析归因一致率测试。
2. **指标字典**：01 文档 §2.3（M01–M12）→ 03 文档附录 B KPI 定义表 → 02 文档各 Agent 在线指标。
3. **禁用词/违规类别**：02 文档 §5.2 → 03 文档附录 C。
4. **证据链三件套**：01 文档 §4.3（指标分解+分组对比+≥3 样本）→ 02 文档 §9 评估 Agent 的 100% 验收项。

## 落地节奏（对应 00 文档"四步走"）

1. 第一步先跑**单 Agent 闭环**：只上线跟进 + 质检 + 到店核销事件采集；连环替代用脚本实现。
2. 第二步上**评估 Agent**（01 §4）——老板第一次听到"这周到店少是因为排班没同步"的时刻。
3. 第三步拆**分诊/邀约/激活**为独立 Agent，各过各的评估集门槛。
4. 第四步扩**内容与投放分析**，从"承接"到"获客"。

## 当前状态

- [x] 00 分析存档
- [x] 01 编排 + 评估设计 v1.0（草案）
- [x] 02 评估集 v1.0（草案）
- [x] 03 合同 + 归因规则 v1.0（草案，**需律师审核**）
- [ ] 各机构真实基线数据回填（01 §3.2.2 示例基线替换）
- [ ] 评估集首批标注完成（每 Agent ≥100 条）
