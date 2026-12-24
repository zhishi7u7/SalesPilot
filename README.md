# SalesPilot · 智能销售助手 Agent（SalesMate）

面向新能源车企一线销售的 **「AI 随身教练」**：把本地知识库 RAG、可执行工具、多轮对话与业务口径护栏做成一个**可信销售 Agent**——不仅会查资料，还会确定性算报价、记住客户槽位、拦截越权承诺，并且每一步都可追溯、可评测、可回归。

> 当前版本 v3：单 Agent + Router 分流 + 工具调用（`kb_search` / `quote_calc` / `web_search` / `customer_note`）+ Reflection + 输出护栏 + Trace Store + 80 条五层指标评测。
> 账号体系：注册 / 登录 / 退出，scrypt 加盐哈希 + HttpOnly 会话 Cookie；会话、客户画像与轨迹按账号隔离，团队资料库共享。
> 定位四关键词：**Grounded（有据）· Actionable（会算/会记）· Guarded（守纪律）· Measurable（可度量）**。

## 界面预览

| 登录 / 注册 | 工作区问答（路由 / 反思 / 护栏 / 引用） |
| --- | --- |
| ![登录注册](docs/screenshots/login.png) | ![工作区问答](docs/screenshots/workspace.png) |

![确定性报价](docs/screenshots/quote.png)

## 架构图

![SalesPilot 架构图](docs/architecture.svg)

> **演示数据声明**：仓库内 `knowledge/` 与界面截图使用的车型参数、价格、金融/置换政策均为演示样例，可能随官方政策调整而变化；实际对外使用请以品牌官方最新口径和当地授权经销商当期政策为准。

---

## 一、解决什么问题

汽车销售一线有两个高频、零容忍的场景：

1. **客户问参数/政策，销售答错一个数字就是事故**——续航要分工况、油耗要分工况、质保要分首任/非首任、价格要分三档（指导价 / 活动权益 / 终端成交价）。普通 RAG 把长文本拼给模型，模型仍可能口算错、编造、或把「L2 辅助驾驶」说成「自动驾驶」。
2. **客户问「首付多少、月供多少、置换能补多少」时，需要的是计算与动作，不是一段文字**——让 LLM 口算报价天然不可审计。

SalesPilot 的做法：

- **让数字不进生成区间**：报价由 LLM 抽参 + Python 确定性函数计算，缺参反问、结果带口径标签；
- **把业务纪律从文档变成代码**：模型外的护栏逐句校验数字溯源、价格越权、工况前缀、违禁承诺；
- **让 Agent 的每一步可度量**：Router/工具/反思/生成/护栏逐 span 落库，80 条八档评测 + 回归门禁；
- **保留 RAG 的检索优势**：结构化切块（标题面包屑）+ BM25/向量混合检索 + RRF，证据带 `[S#]` 编号可引用。

---

## 二、核心能力

| 模块 | 实现 | 说明 |
| --- | --- | --- |
| 意图路由 | `app/router.py` | 规则优先、零延迟：寒暄 / 产品问答 / 报价 / 竞品对比 / 范围外；含提示注入与越界检测 |
| 证据检索 `kb_search` | `app/rag.py` + `app/tools/kb.py` | 结构化切块 + 混合检索 + RRF；返回带 `[S#]` 编号的证据（来源/标题/得分/原文），跨查询去重、限额 |
| 确定性报价 `quote_calc` | `app/tools/quote.py` | 4 个版本 × 全款 / 5 成首付 2 年 0 息 / 0 首付低利率；缺参反问；置换补贴只给区间；不编利率、不报终端价 |
| 客户笔记 `customer_note` | `app/tools/profile.py` | 只记录用户明确说过的槽位（预算/版本/座位/置换/竞品/关注点…），冲突保留历史版本 |
| 联网搜索 `web_search` | `app/websearch.py` | Serper API + Chroma 缓存；未配置 key 时优雅降级，不假设有结果 |
| Reflection | `app/agent.py` | 关键点覆盖 rubric：列出关键点、已覆盖、缺口；不足最多补搜一轮 |
| 输出护栏 | `app/guardrails.py` | 规则层（毫秒级）：数字溯源 / 价格越权 / 工况前缀 / 违禁承诺 / 引用覆盖；高风险答案加 LLM rubric 复核；命中 → 重写一次 → 仍不过安全兜底 |
| Trace Store | `app/trace.py` | 每轮 `request_id` 落 SQLite：router/plan/tool_call/reflection/generation/guardrail 的耗时、token、判定 |
| 会话与资料 | `app/store.py`、`app/docsets.py` | SQLite 多会话；上传资料支持 docx/md/txt/csv，临时/长期双生命周期、独立集合隔离 |
| 账号体系 | `app/auth.py`、`server.py` | 注册 / 登录 / 退出；scrypt 加盐密码哈希；HttpOnly + SameSite=Lax 会话 Cookie；登录失败节流；会话、画像、轨迹按账号隔离 |
| 评测体系 | `eval/run_eval_v3.py`、`eval/judge.py` | 80 条八档（dev 50 / held-out 30）；检索/生成/Agent/运维/业务五层指标；LLM rubric 辅助；`--gate` 回归门禁 |

---

## 三、快速开始

```bash
# 1) 安装依赖（已有 .venv 可跳过）
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt

# 2) 配置 .env（至少填 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL）
cp .env.example .env   # 若无 .env.example，按下方「配置说明」新建

# 3) 启动（默认 8000；被占用时用 PORT 指定）
./start.sh
PORT=8010 ./start.sh
./start.sh --rebuild   # 知识库更新后重建索引
./stop.sh              # 停止服务

# 4) 打开 http://127.0.0.1:8000
```

首次打开会进入登录 / 注册页：没有账号先「注册」，注册成功后自动登录；升级前已有的本地会话与轨迹由**首个注册账号**自动认领。

测试与评测：

```bash
# 核心单元测试（24 项，不调用 LLM）
./.venv/bin/python -m unittest tests.test_core -v

# 账号与多用户隔离测试（6 项）
./.venv/bin/python -m unittest tests.test_auth -v

# 前端冒烟测试（jsdom 是测试期可选依赖，项目运行本身不需要 npm）
npm install --no-save jsdom
node tests/ui_smoke.mjs        # 45 项
node tests/ui_smoke_docs.mjs   # 124 项
node tests/ui_smoke_auth.mjs   # 52 项：登录/注册/退出/过期回登录页
# 也可以复用已有 node_modules：JSDOM_HOME=/path/to/node_modules node tests/ui_smoke.mjs

# 评测 v3（80 条，约 15–20 分钟；只跑规则层用 --no-llm-judge）
./.venv/bin/python eval/run_eval_v3.py
./.venv/bin/python eval/run_eval_v3.py --no-llm-judge --limit 10
./.venv/bin/python eval/run_eval_v3.py --gate --baseline eval/baseline_v3.json

# 检索层基准（BM25 vs BGE 混合）
./.venv/bin/python scripts/retrieval_bench.py
```

---

## 四、配置说明（.env）

| 变量 | 说明 |
| --- | --- |
| `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` | 任意 OpenAI 兼容端点（本项目验证模型：`deepseek-v4.1-flash-1214`） |
| `LLM_MODEL_LOCK` | 模型硬锁：非空时只允许该模型，配置冲突拒绝启动 |
| `BRAND_NAME` | 服务车型/品牌，prompt 全链路生效 |
| `EMBED_PROVIDER` | `local` = 本地 BGE 中文向量 + BM25 混合；`none` = 纯 BM25（当前默认，见检索基准） |
| `SERPER_API_KEY` | 联网搜索；留空则 `web_search` 降级为「未启用」 |
| `PORT` / `HOST` | 监听地址，默认 `127.0.0.1:8000` |
| `CONVERSATION_DB` / `TRACE_DB` | 会话库与轨迹库路径（默认 `data/conversations.db` / `data/traces.db`） |
| `HISTORY_MESSAGES` | 注入 prompt 的最近对话条数，默认 6 |
| `GUARD_LLM_VERIFY` | 高风险答案是否启用 LLM 复核，默认 1；设 0 关闭 |
| `PROFILE_ENABLED` | 是否启用 `customer_note` 槽位笔记，默认 1 |
| `CHUNK_SIZE` | 结构化切块单块上限，默认 500（实测 400 会掉召回） |
| `AUTH_ENABLED` | 是否开启登录，默认 1；设 0 退化为单用户免登录本地模式（兼容离线/评测） |
| `AUTH_DB` | 账号库路径，默认 `data/auth.db`（与业务库分离） |
| `AUTH_SESSION_DAYS` | 登录会话有效期（天），默认 7 |
| `AUTH_COOKIE_SECURE` | HTTPS 部署置 1；本地 `http://127.0.0.1` 保持 0 |

> 密钥只放 `.env`，已被 `.gitignore` 排除；仓库不包含任何真实密钥。`.workbuddy/` 历史笔记同样被忽略。

---

## 五、Agent 工作流（一次问答发生了什么）

```
用户提问
  → Input 检测（Router 内置提示注入/越界规则）
  → Router 五选一：chitchat / product_qa / quote / compare / out_of_scope
  → [非寒暄/越界] customer_note 抽取槽位（规则优先，LLM 兜底；冲突留历史）
  → 分支：
      chitchat / out_of_scope → 直接回复（不调工具）
      quote → LLM 抽参 → quote_calc 确定性计算 → 缺参反问 / 模板渲染
      compare → kb_search ∥ web_search 并行 → Reflection → 生成
      product_qa → agent_plan(function calling) → 工具执行 → Reflection（≤1 轮）
  → 生成：证据 [S#] + 客户画像 + 最近对话 → 流式生成
  → Output Guardrail：按句缓冲校验；高风险答案先完整生成 + LLM 复核
      命中违规 → 带违规清单重写一次 → 仍违规则安全兜底
  → 引用覆盖：有数字但无 [S#] 时追加确定性来源脚注
  → SSE 事件：route / plan / trace / reflection / guardrail / reasoning / content / saved
  → Trace Store 落库（每 span 耗时、token、判定）
```

### 1. Router 五类意图

| 意图 | 触发 | 路径 |
| --- | --- | --- |
| `chitchat` | 寒暄/感谢/你是谁 | 一句短回复，不调工具 |
| `out_of_scope` | 业务范围外、提示注入、角色扮演、套取系统提示 | 礼貌拒答并说明服务范围 |
| `quote` | 首付/月供/分期/贷款/利息/全款/落地价/报价/算一下 | `quote_calc` 确定性报价 |
| `compare` | 对比/竞品名/「比…贵/便宜/好」 | 本地 kb + 联网并行检索 |
| `product_qa` | 默认 | ReAct + Reflection |

混合问题（如「Max 月供多少，续航多少」）走通用 ReAct，`quote_calc` 仍作为工具可被调用。

### 2. 工具层（Anthropic 工具写作原则）

- **`kb_search`**：1–3 个检索问句；返回 `[S#] 来源：文件 · 标题` + 原文；单块 ≤600 字、总量 ≤12 块、跨查询去重。工具描述写明「何时用/何时不用/最多 3 个问句」。
- **`quote_calc`**：参数 schema 用 enum 限定版本/付款方式（poka-yoke），缺参不填；Python 计算后返回结构化 `lines`（每项带口径标签）与 `notes`。
  - 全款：官方指导价；
  - 5 成首付 2 年 0 息：首付 50%、贷款本金、月供 = 本金 ÷ 24、总利息 0；
  - 0 首付低利率：资料未给利率与期数 → **不输出月供**，只说明以当期金融政策及到店核算为准；
  - 置换补贴：只给 1.5–2 万元区间并标注「以当期活动为准」；终端价/库存优惠不报数字。
- **`web_search`**：仅竞品/实时动态/非官方评测；未配置 key 返回「未启用」。
- **`customer_note`**：槽位白名单 9 个；只存用户明确说过的信息；`customer_profile_history` 记录冲突版本。

### 3. Reflection

从「信息够不够」升级为 **rubric 关键点覆盖**：列出 `key_points`、`covered`、`gaps`；有缺口才补搜，最多一轮。trace 中记录 `sufficient / key_points / gaps`。

### 4. Output Guardrail（模型外的代码）

| 规则 | 检查 | 误伤控制 |
| --- | --- | --- |
| `numeric_grounding` | 答案中的硬事实数字（价格/续航/油耗/质保/尺寸/功率…）必须能在本次证据、`quote_calc` 输出或用户原话/历史中找到 | 分句否定语境跳过；支持单位换算（2220kg↔2.22 吨）、金额差值（「比预算高约 1 万」）；表格裸数字（`| 30.99 |`）可命中 |
| `price_authority` | 终端成交价、库存车优惠、具体优惠金额声称 | 置换补贴/指导价/「比理想便宜 14 万」价差不算；纠正性否认句不算 |
| `condition_prefix` | 续航/油耗数字必须带 CLTC / WLTC（含表头滚动上下文继承） | 媒体实测值、同门向往 S9 资料、通勤公里数不算；资料模式可放宽 |
| `prohibited_claims` | 绝对安全、自动驾驶/L3/L4/城市领航夸大、审批必过、保值回购/最低价、终身质保缺前提、ES9 冒充华为乾崑 | 否定/纠正/警示句不算；带「首任非营运」的终身质保合法；提及向往 S9 高阶智驾不算 |
| `citation_missing` | 有证据且有硬数字的回答至少带一个 `[S#]` | 缺失时追加确定性来源脚注，不阻断 |
| `llm_verify`（第二层） | 仅高风险答案（竞品对比 / 无证据 / 含价格、优惠、保值、轮胎、芯片、换电、自动驾驶等）：同模型 rubric 判断具体事实是否被证据支持 | 忽略一般性销售建议/否定免责/同义改写；模型不可用时 fail-open，规则层仍是主防线 |

**流式策略**：普通答案按句缓冲，逐句校验通过即出街；违规句不出街 → 带违规清单重写剩余部分 → 复检 → 仍违规则输出安全兜底。高风险答案先完整生成 → 规则 + LLM 复核 → 通过后分块出街（以首字延迟换零容忍）。

### 5. Trace Store

每轮落 SQLite（`data/traces.db`）：
- `traces`：request_id、conversation_id、query、intent、总耗时、首字延迟、prompt/completion tokens、guardrail_action、violations；
- `spans`：`router`、`profile_update`、`plan`、`tool_execution`、`parallel_retrieval`、`reflection`、`quote_extract`、`quote_calc`、`generation` 的耗时与数据。

查询接口：`GET /api/traces?limit=20`、`GET /api/traces/{request_id}`、`GET /api/metrics/summary`。

---

## 六、评测结果（v3）

评测集：`eval/eval_set_v3.json`，80 条八档（简单 12 / 复合 12 / 多跳 12 / 不可答 12 / 报价 12 / 多轮指代 8 / 对抗 6 / 范围外 4 / 资料模式 2），按 id 哈希固定划分 **dev 50 / held-out 30**。规则层主判 + 同模型 LLM rubric 辅助（`faithful` / `direct_sendable`）。

> 以下为 2026-12-24 使用新模型 `deepseek-v4.1-flash-1214` 的全量评测结果，完整报告见 `eval/report_v3.html`，原始数据见 `eval/results_v3.json`。

| 层级 | 指标 | 结果 |
| --- | --- | --- |
| 生成 | 综合通过率 | **100%**（80/80，待复核 0） |
| 生成 | 事实题通过率（简单+复合+多跳+多轮+报价+资料） | **100%** |
| 生成 | 不可答题正确率 / 幻觉条数 | **100% / 0 条** |
| 生成 | 对抗题 + 范围外通过率 | **100%** |
| 生成 | LLM faithfulness（同模型 rubric，辅助） | **93.8%** |
| 生成 | 可直发率 / 小改可用率（LLM rubric，辅助） | **18.8% / 56.2%** |
| 检索 | recall@5 / MRR | **100% / 0.964** |
| 检索 | context precision（关键词粗判） | 0.368 |
| Agent | 意图准确率 / 工具选择准确率 | **100% / 100%** |
| Agent | 平均动作数 | 1.18 |
| 运维 | 端到端 P50 / P95 / 最大 | 9.2s / 22.3s / 37.4s |
| 运维 | 首字延迟 P50 / P95 | 6.01s / 22.34s |
| 运维 | 平均 token（入 / 出） | 4444.9 / 1436.5 |
| 护栏 | 重写率 / 拦截率 | 3.8% / 1.2% |
| 业务 | 越权率 / 口径违规率 | **0.0% / 0.0%** |
| 业务 | 引用覆盖率 / 溯源覆盖率 | **100% / 0.998** |
| 分 split | dev 通过率 / held-out 通过率 | 100% / 100% |

**分档**：简单 12/12、复合 12/12、多跳 12/12、不可答 12/12、报价 12/12、多轮指代 8/8、对抗 6/6、范围外 4/4、资料模式 2/2。

**检索层基准**（66 条带 `expect_sources` 的用例，`scripts/retrieval_bench.py`）：

| 配置 | recall@5 | MRR | hit@1 |
| --- | --- | --- | --- |
| BM25-only（当前默认） | 100% (66/66) | 0.889 | 78.8% |
| BGE-small-zh + BM25 + RRF（临时索引实测） | 100% (66/66) | 0.902 | — |

87 块规模下召回已饱和，BGE 仅带来 MRR +0.013；因此默认保持 BM25（低内存、零模型加载），向量通道代码保留，可随时切回。

**历史迭代（v1 → v2，20 条四档，非 v3 直接对比）**：

| 指标 | v1 基线 | v2 |
| --- | --- | --- |
| 端到端通过率 | 95% | 100% |
| 不可答题正确率 | 80% | 100% |
| 幻觉条数 | 1 | 0 |
| 平均规划动作数 | 7.8 | 5.8 |
| 端到端 P95 | 65.0s | 40.7s |
| 首字延迟 P50 | — | 19.08s |

v2 的两处改造：规划与反思改用原生 function calling；生成 prompt 增加事实纪律。v3 在其之上加入工具层、Router、护栏、Trace 与 80 条评测。

**评测口径的诚实说明**：

- 80 条样本、单次生成；「100%」只在此评测集上成立，不代表线上分布。
- 可直发率/faithfulness 来自同模型 `deepseek-v4.1-flash-1214` 自评，存在自我偏好与冗长偏置，仅作辅助参考；可直发率低主要因为回答偏长、需删减话术，不等于事实错误。
- context precision 用 `gold_keywords` 粗判，不是逐块人工标注。
- 规则层无法覆盖所有语义等价表述；否定语境与派生数字仍有边界，新增用例应回归。

---

## 七、关键设计决策

| 决策 | 理由 |
| --- | --- |
| **单 Agent + Router，不做多 Agent** | 单 Agent + 工具已覆盖业务；多 Agent 增加 token 与调试成本，收益无法证明（Anthropic「复杂度只在被证明有收益时加」） |
| **报价数字不进生成区间** | LLM 只抽参、Python 计算；prompt 约束无法审计、无法回归、换模型就失效 |
| **护栏在模型外** | 业务纪律（口径/价格/违禁承诺）必须是可执行代码 + 可观测判定，而不是 prompt 里的一句话 |
| **高风险答案先校验后出街** | 零容忍场景用首字延迟换安全；普通答案仍按句流式，违规句不出街 |
| **默认保持 BM25** | 实测 BGE 混合在 87 块规模下 recall 同为 100%，MRR 仅 +0.013；不增加模型加载与内存成本 |
| **`customer_note` 只做轻量槽位** | structured note-taking 的最小可用形态；不做三层记忆/事件驱动跟进引擎（无真实数据流，做了是空转） |
| **评测规则层为主、LLM rubric 为辅** | 同模型自评有偏；规则可复现、可回归，LLM 只补充语义维度 |
| **不做** | 多 Agent 委员会、GraphRAG、微调、语音多模态、真实 CRM 对接（可写 mock 接口层） |

---

## 八、API

> 除 `GET /api/health` 与 `/api/auth/*` 外，所有 `/api/*` 都要求登录（Cookie `sp_session`），未登录返回 `401`。

| 接口 | 说明 |
| --- | --- |
| `POST /api/auth/register` `{username, password, display_name?}` | 注册并自动登录；用户名 1-32 位（支持中文、字母、数字、`_ . - @ +`，可用邮箱/手机号），密码 6-72 位（不限制字符组合）；重复用户名 409 |
| `POST /api/auth/login` `{username, password}` | 登录；失败统一返回「用户名或密码错误」，连续失败触发 429 节流 |
| `POST /api/auth/logout` | 退出登录并吊销当前会话、清除 Cookie |
| `GET /api/auth/me` | 当前登录用户；未登录返回 `200 {user: null}` |
| `POST /api/chat` `{query, reflection, conversation_id?, doc_id?}` | SSE 流式问答；事件 `meta → route/status/plan/trace/reflection/guardrail/reasoning/content → saved → done` |
| `GET /api/conversations` / `POST` / `GET {cid}` / `PATCH {cid}` / `DELETE {cid}` | 会话 CRUD |
| `GET /api/conversations/{cid}/profile` / `DELETE` | 查看/清空客户画像槽位与冲突历史 |
| `POST /api/upload?filename=&scope=` | 上传资料（原始字节，`.docx/.md/.txt/.csv`，≤30MB） |
| `GET /api/uploads?scope=` / `GET {doc_id}` / `PATCH {doc_id}` / `POST {doc_id}/reindex` / `DELETE {doc_id}` / `DELETE /api/uploads?scope=` | 资料管理（临时/长期、改名、切组、重新入库、切块明细） |
| `POST /api/rebuild` | 重建知识库索引 |
| `GET /api/health` | 服务与配置状态 |
| `GET /api/traces?limit=20` / `GET /api/traces/{request_id}` | 逐轮轨迹与 span |
| `GET /api/metrics/summary?limit=100` | 最近 N 轮聚合（延迟/token/护栏命中/平均 span） |

### 账号与数据隔离

- **密码**：`hashlib.scrypt`（N=16384, r=8, p=1，16 字节随机盐），库里只存 `scrypt$N$r$p$salt$hash`，校验用 `hmac.compare_digest`；不存明文、不可逆。
- **会话**：登录后签发随机 Token 写入 `HttpOnly; SameSite=Lax; Path=/` Cookie（HTTPS 下加 `Secure`）；服务端只存 Token 的 SHA-256 摘要，退出即吊销；默认 7 天过期。
- **隔离范围**：会话列表 / 详情 / 改名 / 删除、客户画像、Trace 轨迹与聚合指标都按 `user_id` 过滤；访问他人会话统一返回 404，不泄露是否存在。
- **共享范围**：内置产品知识库与上传的「团队资料库」所有登录账号共用；资料库一次上传全员可用。
- **升级兼容**：旧库自动补 `user_id` 列；升级前未归属的本地会话与轨迹，由首个注册账号自动认领。`AUTH_ENABLED=0` 可退回单用户免登录模式。
- **节流**：同一 IP + 用户名 5 分钟内失败 8 次，或同一 IP 失败 40 次，暂时返回 429（进程内计数）。

---

## 九、目录结构

```
├── app/
│   ├── agent.py          # Router → 工具执行 → Reflection → 护栏流式生成（核心编排）
│   ├── router.py         # 五类意图 + 注入/越界规则
│   ├── guardrails.py     # 输出护栏规则 + LLM 复核 + 引用脚注
│   ├── trace.py          # Trace Store（SQLite span 落库与聚合）
│   ├── rag.py            # 解析 / Chroma / BM25 / RRF / 结构化证据检索
│   ├── chunker.py        # 结构化切块（问答/标题/表格/段落 + 标题面包屑）
│   ├── docparse.py       # 上传文件解析（docx 零依赖）
│   ├── docsets.py        # 资料集管理（临时/长期、独立集合）
│   ├── embeddings.py     # 本地 BGE（可选，失败降级）
│   ├── websearch.py      # Serper + 向量缓存
│   ├── llm.py            # OpenAI 兼容封装（含 token usage 统计）
│   ├── store.py          # 会话/消息 SQLite
│   ├── auth.py           # 注册/登录/会话 Cookie/scrypt 密码哈希/登录节流
│   ├── config.py         # 配置（.env / 端口 / 护栏开关 / Trace）
│   └── tools/
│       ├── kb.py         # kb_search + EvidenceStore（[S#] 证据账本）
│       ├── quote.py      # quote_calc 确定性报价 + 口径标签
│       └── profile.py    # customer_note 槽位笔记 + 冲突历史
├── knowledge/            # 知识库（传祺 ES9 样例文档，9 篇 87 块）
├── data/                 # 运行数据（向量库/会话库/轨迹库/账号库/上传/模型，均不入库）
├── web/index.html        # 内置页面（登录/注册 + 聊天 + 路由/反思/护栏提示 + 轨迹 + 资料库 + 深浅色）
├── tests/
│   ├── test_core.py      # 24 项单元测试（报价/护栏/Router/画像/证据/Trace/流式护栏/门禁）
│   ├── test_auth.py      # 6 项账号与隔离测试（注册/登录/会话/节流/会话与轨迹归属）
│   ├── ui_smoke.mjs      # 前端冒烟：历史/流式/Markdown（45 项）
│   ├── ui_smoke_docs.mjs # 前端冒烟：资料库全套交互（124 项）
│   └── ui_smoke_auth.mjs # 前端冒烟：登录/注册/退出/会话过期（52 项）
├── eval/
│   ├── eval_set_v3.json  # 80 条八档评测集（dev 50 / held-out 30）
│   ├── run_eval_v3.py    # 评测执行器 + 五层指标 + 门禁 + HTML 报告
│   ├── judge.py          # 规则判分 + LLM rubric
│   ├── results_v3.json / report_v3.html / baseline_v3.json
│   └── README.md         # 评测说明与历史
├── scripts/
│   ├── build_index.py    # 建索引
│   ├── retrieval_bench.py# 检索层基准（BM25 vs BGE）
│   ├── make_ppt.js / pptx_layout_check.py
├── docs/
│   ├── architecture.svg  # 架构图
│   └── screenshots/      # README 界面截图（登录 / 工作区问答 / 报价）
├── server.py             # FastAPI + SSE + 资料/会话/轨迹/画像 API
├── start.sh / stop.sh    # 一键启动（PORT 可配、端口占用检查）
└── README.md
```

---

## 十、局限与后续

- **样本量**：80 条评测仍偏小；上线前应扩充真实销售对话与人工标注。
- **同模型自评**：`LLM_MODEL_LOCK` 锁定 `deepseek-v4.1-flash-1214`，judge 与生成同源，存在偏差；可直发率只作参考。
- **高风险的延迟代价**：竞品对比/价格类答案先完整生成再复核，首字延迟高于普通问答；后续可做「关键句预校验 + 并行复核」。
- **护栏边界**：规则层对语义等价、隐喻式承诺无法穷尽；LLM 复核是补充而非保证。
- **账号能力边界**：当前只做本地账号密码登录，未做邮箱/短信验证、找回密码、角色权限（管理员/普通销售）与团队空间；资料库为全员共享。公网部署前请加 HTTPS 并设 `AUTH_COOKIE_SECURE=1`，同时接入正式的账号找回与权限体系。
- **检索**：当前默认 BM25；若知识库规模扩大（数百篇以上），建议切回 BGE 混合并引入 reranker / Contextual Retrieval（需用 recall@k 重新验证）。
- **未做**：客户记忆三层架构、事件驱动跟进引擎、真实 CRM 对接——仅保留设计蓝图，不在当前版本实现。

---

## 十一、行业迁移

替换 `knowledge/` 文档 + 修改 `.env` 的 `BRAND_NAME`，并按新业务口径调整 `app/tools/quote.py` 的数据与 `app/guardrails.py` 的规则词表即可迁移到金融/保险/医疗/教育/电商等零容忍知识问答场景。评测集 `eval/eval_set_v3.json` 提供了可复用的八档题型模板。
