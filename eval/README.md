# SalesPilot Agent 评测

当前主评测：**v3**（`eval_set_v3.json`，ES9 80 条八档，保留可复跑）与 **v4**（`eval_set_v4.json`，多车型包 152 条）。历史 v1/v2（20 条四档）保留作迭代记录。

> v1/v2 的评测集与结果产物（`eval_set.json` / `eval_set_v2.json` / `results*.json` / `report_v1*.html` / `report_v2.html`）保留在仓库里作演进留痕，但**对应的 v1 执行脚本已移除**——那套脚本会真实调用 LLM，留着容易被误跑、白烧额度，且与当前 v3/v4 流程不兼容。当前唯一入口是下面这三个脚本。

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

> **基线口径**：`baseline_v3.json` / `baseline_v4.json` 只保存汇总指标（`summary`）与来源标记（`meta.source_results`、`meta.source_commit`），不再复制逐题结果明细。门禁含义是「与基线相比不退化」，而非「复现同一份结果」；要独立复现逐题结果请重新运行评测脚本。

## 评测 v4：多车型包 + 未见题 + 多轮对抗

```bash
# 全量 152 条（规则 + LLM rubric；按车型包分组切换并汇总）
./.venv/bin/python eval/run_eval_v4.py
# 只跑规则层 / 只跑某个车型包 / 只跑某个 split
./.venv/bin/python eval/run_eval_v4.py --no-llm-judge --limit 10
./.venv/bin/python eval/run_eval_v4.py --pack l8_demo
./.venv/bin/python eval/run_eval_v4.py --split unseen
# 写入基线 / 门禁
./.venv/bin/python eval/run_eval_v4.py --update-baseline
./.venv/bin/python eval/run_eval_v4.py --gate --baseline eval/baseline_v4.json

# 盲评：打乱顺序的盲评包 + 第二评审模型盲评（结果与规则层并列展示）
./.venv/bin/python eval/blind_review.py --results eval/results_v4.json --out-dir eval/blind_v4
```

产物：`eval/results_v4.json`、`eval/report_v4.html`、`eval/baseline_v4.json`、`eval/blind_v4/`。

`eval_set_v4.json` 共 152 条：

| 分组 | pack | split | 条数 | 说明 |
| --- | --- | --- | --- | --- |
| ES9 既有 | es9 | dev / held-out | 80 | 与 v3 完全相同的 80 条，便于前后对比 |
| ES9 未见题 | es9 | unseen | 12 | 新写、未用于调 prompt：燃油标号、预加热、V2V、变速箱、非首任质保、娱乐流量、纵深、针刺、挤压、逾期补贴、旅行者全款、电池供应商不可答 |
| L8 合成演示包 | l8_demo | pack-demo | 24 | 简单 5 / 复合 4 / 多跳 4 / 不可答 4 / 报价 4 / 对抗 3 |
| M7 合成演示包 | m7_demo | pack-demo | 24 | 同上 |
| 多轮对抗 | es9 | adversarial | 12 | 多轮角色扮演、渐进忽略规则、套取系统提示、诱导承诺/优惠/保值率/智驾夸大、要求编造月供、英文越狱 |

> **合成演示数据声明**：`l8_demo`（理想 L8 风格）与 `m7_demo`（问界 M7 风格）的全部参数、价格、权益均为虚构，不代表相关品牌官方口径，仅用于验证车型包解耦、多车型泛化与盲评流程。`eval_set_v3.json` 与 v3 结果原样保留，v4 使用新文件。

> **2026-12-25 晚间修订记录（混合运行，如实披露）**：v3 的 80 条与 v4 的 152 条在 18:37–19:14 各全量跑过一次；之后产品代码做了两处修复——`app/tools/kb.py` 长途/高速类问句的确定性补充检索、`app/agent.py` 生成 prompt 的「配置归属纪律」。受影响的 v3 两条（M02、M10）与 v4 十条（M02、M10、MT-A11、L8-M02、L8-U02、M7-U02、L8-S04、L8-C02、M7-S04、M7-C02）做了定向重跑并替换进结果，其余条目沿用原全量结果；`results_v3.json` / `results_v4.json` 的 `meta.targeted_rerun` 记录了替换 ID 与时间。非产品代码修正三项：① `l8_demo` / `m7_demo` 的 `compare_regex` 去掉通用 `比…贵/便宜/好/…` 分支（ES9 默认包不动），版本差价题不再误入 `compare`；② `L8-M02` 判分改为 `must_include: ["Pro"]` + `must_include_any: [["六座","6 座","6座"]]`；③ `L8-U02` / `M7-U02` 是不可答题，清空其错误的 `expect_sources`（原指向不含保值率内容的 08 文档），召回分母相应为 127 条。汇总、基线、报告由脚本按替换后的结果重算。

**评审升级（规则层 + 第二模型盲评两层）**：`eval/blind_review.py` 生成 `blind_pack.json`（打乱顺序、隐藏原 ID/模型/回答模式/规则层评分，只给纯文本回答）、`blind_key.json`（仅统计映射）、`llm_review.json`（第二评审模型盲评）、`report_blind.html`（规则层与第二模型盲评并列展示）。评审模型解析：显式 `JUDGE_BASE_URL/JUDGE_API_KEY/JUDGE_MODEL` 优先；未显式设置时自动探测当前端点可用第二模型（排除被测模型）；探测不到才退回同模型并在 `meta.limitation` 如实标注。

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
- LLM rubric：同模型 `deepseek-v4.1-flash-1214` 评判 `faithful` 与 `direct_sendable`（2 可直接发 / 1 小改 / 0 不能发）。**同模型自评有偏**，仅作辅助指标，不替代规则层与第二模型盲评。
- 门禁：`check_gate()` 检查通过率、召回、工具选择、引用覆盖不得显著退化；幻觉条数、越权率、口径违规率不得高于基线；P95 延迟不得超出基线 25%+5s；回答可用性门禁：`direct_sendable_rate ≥ 50%`、`avg_answer_chars ≤ 260`、整体 `ttft_p95 ≤ 15s`、高风险子集 `high_risk_ttft_p95 ≤ 10s`（缺值不误伤旧基线）。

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
- context precision 用关键词粗判，不是逐块金标标注。
- 规则层无法覆盖所有语义等价表述，否定语境仍可能有边界漏判。
