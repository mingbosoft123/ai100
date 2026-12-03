# AI 增长部门（医美/口腔）— AI Factory 落地文档库 + Phase 1 实现

把 [docs/00](docs/00-ai-factory-analysis.md) 的判断变成可执行资产：**编排与评估设计 → 评估集 → 按结果分成合同**，并实现了 **Phase 1 可运行系统**（确定性核心 + 规则版 Agent + 51 项测试）。

## 实现（src/growthops/，纯标准库，零依赖）

| 模块 | 内容 | 对应文档 |
|---|---|---|
| `events.py` | append-only 事件表（SQLite 触发器禁止 UPDATE/DELETE）；核销/成交只允许 `clinic_system` 录入（R-06） | 01 §2.1 |
| `metrics.py` | 指标字典 M01–M12，编排/评估/周报同源计算 | 01 §2.3 |
| `attribution.py` | 归因引擎：C1–C4 判定 + E1–E8 排除 + B6 观察期 + 30 日自然人去重（E5）+ 频控审计（M11） | 03 附录 A |
| `ledger.py` | 月度归因台账 CSV + 档位定价（150/130/110）+ 超额 9 折 | 03 §A6/§3.1/§9.3 |
| `targets.py` | 目标拆解：漏斗预测 + 成本校验 + 杠杆菜单；**成本不过线时如实输出修订选项（不硬凑）** | 01 §3.2 |
| `evaluator.py` | 连环替代法归因（因子顺序固定、总量守恒）+ 证据三件套强制 + pace（星期权重）+ 周报 | 01 §4 |
| `orchestrator.py` | Phase 1 规则版编排：巡检阈值 → WATCH/ADJUST/P0 + 决策表 + 路由表 | 01 §3.3–3.5 |
| `agents/` | 分诊（docs/02 判例逐条实现）、跟进（拒绝即停）、邀约（冲突检测召回 100%）、激活（频控/opt_out 0 容忍）、质检（八类违规 + 变体规避，block 召回 100%）、LLM 适配接口 | 02 各节 |
| `tests/` | 51 项测试：归因边界案例 B1–B18 全表、连环替代算例精确回归、QC 分级、分诊判例、频控硬门槛 | 02/03 |

**技术评估结论**：钱与合规的关键路径（归因、台账、指标）不引入 LangGraph/CrewAI 等框架——它们需要的性质是**确定性、可重算、可审计**，正是框架的相反面。执行 Agent 留了 `agents/llm.py` 适配接口，Phase 2 接真模型时业务逻辑不动。

## 快速开始

```bash
python3 growthops.py init
python3 growthops.py seed-demo --weeks 10        # 确定性合成数据（seed=42）
python3 growthops.py targets                      # 目标拆解 + 成本校验（A/B/C 修订选项）
python3 growthops.py daily 2026-11-29             # 07:00 巡检 → ADJUST/P0
python3 growthops.py weekly 2026-11-29 --month 2026-11 --target 30 \
    --service-start 2026-10-05 --service-end 2026-11-30     # 周报 → demo/output/
python3 growthops.py ledger 2026-11 --service-start 2026-10-05 \
    --service-end 2026-11-30 --now 2026-12-07 --target 30    # 归因台账 → demo/output/
python3 -m unittest discover -s tests             # 51 项测试
```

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
