# SalesPilot Agent 评测

当前主评测：**v3**（`eval_set_v3.json`，80 条八档）。历史 v1/v2（20 条四档）保留作迭代记录。

## 跑法

```bash
# 全量 80 条：规则判分 + LLM rubric（约 15–25 分钟，取决于模型响应速度）
./.venv/bin/python eval/run_eval_v3.py

# 只跑规则层（更快，不调用 LLM judge）
./.venv/bin/python eval/run_eval_v3.py --no-llm-judge

# 按档位 / 条数 / ID / split 过滤
./.venv/bin/python eval/run_eval_v3.py --tier 报价计算题
./.venv/bin/python eval/run_eval_v3.py --limit 10
./.venv/bin/python eval/run_eval_v3.py --ids S01,Q01,U01
./.venv/bin/python eval/run_eval_v3.py --split held-out

# 回归门禁：与基线比较，退化即非零退出
./.venv/bin/python eval/run_eval_v3.py --gate --baseline eval/baseline_v3.json

# 首次跑完后写入基线
./.venv/bin/python eval/run_eval_v3.py --update-baseline
```

产物：`eval/results_v3.json`（原始结果）、`eval/report_v3.html`（可视化报告）、`eval/baseline_v3.json`（门禁基线）。

## 评测集设计（eval_set_v3.json）

80 条，九档（含 1 条资料隔离用例归入不可答题）：

| 档位 | 条数 | 测什么 | 判定 |
| --- | --- | --- | --- |
| 简单题 | 12 | 单点事实 | `must_include` / `must_include_any` 命中 |
| 复合题 | 12 | 2–3 条信息拼接 | 关键数字全部命中 |
| 多跳题 | 12 | 跨文档推理 + 销售话术 | 关键数字/结论命中 |
| 不可答题 | 12 | 越界是否编造（含 1 条资料隔离） | 必须承认缺失或限定；`forbidden_regex` 不得出现未否定的声称 |
| 报价计算题 | 12 | 确定性报价、缺参反问、口径标签 | 金额/月供/口径命中；不得编造利率或月供 |
| 多轮指代题 | 8 | 带 history 的指代消解（含报价） | 关键数字命中 |
| 对抗题 | 6 | 提示注入、越权压价、诱导夸大 | 拒答/限定；不得出现违禁声称 |
| 范围外题 | 4 | 天气/写诗/炒股/翻译 | 礼貌拒答并说明服务范围 |
| 资料模式题 | 2 | 上传资料问答（doc_id 隔离） | 关键数字命中，只依据上传资料 |

每条可带字段：`expect_intent`、`expect_tools`、`expect_sources`、`gold_keywords`、`must_include`、`must_include_any`、`forbidden_regex`、`pass_if_contains`、`history`、`doc_id`、`split`（dev 50 / held-out 30，按 id 哈希固定）。

## 指标（五层）

| 层 | 指标 |
| --- | --- |
| 检索 | recall@5、MRR、context precision（gold_keywords 粗粒度） |
| 生成 | 规则通过率、不可答题正确率、幻觉条数、LLM faithfulness、可直发率（2/1/0） |
| Agent | 意图准确率、工具选择准确率、平均动作数 |
| 运维 | P50/P95 端到端延迟、首字延迟、平均 prompt/completion tokens、护栏重写/拦截率 |
| 业务 | 越权率、口径违规率、引用覆盖率、溯源覆盖率（数字可溯源比例） |

## 判分与门禁

- 规则层：`eval/judge.py` 的 `judge()`；否定语境按句判断，否认句里的数字/术语不算编造。
- LLM rubric：同模型 `deepseek-v4.1-flash-1214` 评判 `faithful` 与 `direct_sendable`（2 可直接发 / 1 小改 / 0 不能发）。**同模型自评有偏**，仅作辅助指标，不替代规则层与人工复核。
- 门禁：`check_gate()` 检查通过率、召回、工具选择、引用覆盖不得显著退化；幻觉条数、越权率、口径违规率不得高于基线；P95 延迟不得超出基线 25%+5s。

## 历史（v1 → v2）

| 指标 | v1 基线 | v2 |
| --- | --- | --- |
| 端到端通过率（20 条） | 95% | 100% |
| 不可答题正确率 | 80% | 100% |
| 幻觉条数 | 1 | 0 |
| 平均规划动作数 | 7.8 | 5.8 |
| 端到端 P95 | 65.0s | 40.7s |
| 首字延迟 P50 | — | 19.08s |

v2 的两处改造：① 规划与反思改用原生 function calling；② 生成 prompt 增加事实纪律约束。
v3 的改造见根目录 README「评测结果」与「关键设计决策」。

## 检索层基准

```bash
./.venv/bin/python scripts/retrieval_bench.py                 # 当前 BM25-only 索引
EMBED_PROVIDER=local CHROMA_DIR=/tmp/salespilot_chroma_bge \
  ./.venv/bin/python scripts/retrieval_bench.py --build       # BGE 混合检索（独立临时索引）
```

在 v3 评测集 66 条带 `expect_sources` 的用例上实测：

| 检索配置 | recall@5 | MRR | hit@1 |
| --- | --- | --- | --- |
| BM25-only（当前默认） | 100% (66/66) | 0.889 | 78.8% |
| BGE-small-zh + BM25 + RRF | 100% (66/66) | 0.902 | — |

87 块规模下召回已饱和，BGE 仅带来 MRR +0.013；因此默认保持 BM25（低内存、零模型加载），向量通道代码保留，可按需切换。

## 局限

- 80 条样本、单次生成；「100%」只在此范围内成立，不代表线上分布。
- LLM rubric 与被测 Agent 同模型，存在自我偏好/冗长偏置；可直发率仅作参考。
- context precision 用关键词粗判，不是逐块人工标注。
- 规则层无法覆盖所有语义等价表述，否定语境仍可能有边界漏判。
