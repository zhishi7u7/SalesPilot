# SalesPilot · 智能销售助手 Agent（SalesMate）

面向新能源车企一线销售的 **「AI 随身教练」**：把本地知识库 RAG、可执行工具、多轮对话与业务口径护栏做成一个**可信销售 Agent**——不仅会查资料，还会确定性算报价、记住客户槽位、拦截越权承诺，并且每一步都可追溯、可评测、可回归。

> 当前版本 v4：单 Agent + Router 分流 + 工具调用（`kb_search` / `quote_calc` / `web_search` / `customer_note`）+ Reflection + 输出护栏 + Trace Store + 五层指标评测。
> 权限与安全：`admin / sales` 角色、管理员用户管理/审计日志、注册 IP 限流、所有用户改密与登录设备管理；资料库敏感操作（改名/切归属/重新入库/删除/清空/重建索引）仅管理员，普通销售可查看、上传、使用资料模式。
> 回答可用性：`concise` 简短（默认）/ `script` 话术 / `detailed` 详细三模式；高风险答案采用「分句流水线复核」——安全句即时出街、硬声称句后台 LLM 复核并与生成并行，未复核的高风险句绝不出街；前端支持复制纯文本（去 Markdown/去引用角标）与引用依据折叠。
> 多车型泛化：品牌、知识目录、报价数据、护栏词表、路由词表全部收口到车型包 `packs/<id>/pack.json`；默认 `es9` 完全兼容，另带 `l8_demo`（理想 L8 风格）与 `m7_demo`（问界 M7 风格）两个**合成演示车型包**（全部数据虚构、非官方口径）。
> 定位四关键词：**Grounded（有据）· Actionable（会算/会记）· Guarded（守纪律）· Measurable（可度量）**。

## 界面预览

| 登录 / 注册 | 工作区问答（路由 / 反思 / 护栏 / 引用） |
| --- | --- |
| ![登录注册](docs/screenshots/login.png) | ![工作区问答](docs/screenshots/workspace.png) |

![确定性报价](docs/screenshots/quote.png)

| 管理员面板（用户 / 角色 / 重置密码 / 禁用 / 审计日志） |
| --- |
| ![管理员面板](docs/screenshots/admin_panel.png) |

## 架构图

![SalesPilot 架构图](docs/architecture.svg)

> **演示数据声明**：仓库内 `knowledge/` 与界面截图使用的车型参数、价格、金融/置换政策均为演示样例，可能随官方政策调整而变化；实际对外使用请以品牌官方最新口径和当地授权经销商当期政策为准。
> `packs/l8_demo/`（理想 L8 风格）与 `packs/m7_demo/`（问界 M7 风格）下的全部内容是为多车型泛化评测而虚构的**合成演示数据**，不代表相关品牌官方口径，不得作为购车依据。

---

## 一、解决什么问题

汽车销售一线有两个高频、零容忍的场景：

1. **客户问参数/政策，销售答错一个数字就是事故**——续航要分工况、油耗要分工况、质保要分首任/非首任、价格要分三档（指导价 / 活动权益 / 终端成交价）。普通 RAG 把长文本拼给模型，模型仍可能口算错、编造、或把「L2 辅助驾驶」说成「自动驾驶」。
2. **客户问「首付多少、月供多少、置换能补多少」时，需要的是计算与动作，不是一段文字**——让 LLM 口算报价天然不可审计。

SalesPilot 的做法：

- **让数字不进生成区间**：报价由 LLM 抽参 + Python 确定性函数计算，缺参反问、结果带口径标签；
- **把业务纪律从文档变成代码**：模型外的护栏逐句校验数字溯源、价格越权、工况前缀、违禁承诺；
- **让 Agent 的每一步可度量**：Router/工具/反思/生成/护栏逐 span 落库，v3 80 条 + v4 152 条多车型包评测 + 回归门禁；
- **保留 RAG 的检索优势**：结构化切块（标题面包屑）+ BM25/向量混合检索 + RRF，证据带 `[S#]` 编号可引用。

---

## 二、核心能力

| 模块 | 实现 | 说明 |
| --- | --- | --- |
| 意图路由 | `app/router.py` | 规则优先、零延迟：寒暄 / 产品问答 / 报价 / 竞品对比 / 范围外；含提示注入与越界检测 |
| 证据检索 `kb_search` | `app/rag.py` + `app/tools/kb.py` | 结构化切块 + 混合检索 + RRF；返回带 `[S#]` 编号的证据（来源/标题/得分/原文），跨查询去重、限额 |
| 确定性报价 `quote_calc` | `app/tools/quote.py` | 4 个版本 × 全款 / 5 成首付 2 年 0 息 / 0 首付低利率；缺参反问；置换补贴只给区间；不编利率、不报终端价 |
| 客户笔记 `customer_note` | `app/tools/profile.py` | 只记录用户明确说过的槽位（预算/版本/座位/置换/竞品/关注点…），冲突保留历史版本 |
| 客户画像 / 历史搜索 | `app/tools/profile.py`、`app/store.py`、`web/index.html` | 会话内槽位以画像条展示（可一键清空）；侧边栏历史会话支持按标题或消息内容搜索（`GET /api/conversations?q=`） |
| 知识库缺口看板 | `app/trace.py`、`server.py` | 管理员面板聚合最近 N 轮「无本地证据 / 仅联网补答 / 护栏改写或拦截」的问题，可一键复制缺口清单（`GET /api/admin/gaps`） |
| 联网搜索 `web_search` | `app/websearch.py` | Serper API + Chroma 缓存；未配置 key 时优雅降级，不假设有结果 |
| Reflection | `app/agent.py` | 关键点覆盖 rubric：列出关键点、已覆盖、缺口；不足最多补搜一轮 |
| 输出护栏 | `app/guardrails.py` | 规则层（毫秒级）：数字溯源 / 价格越权 / 工况前缀 / 违禁承诺 / 引用覆盖；高风险答案「分句流水线复核」：安全句即时出街，硬声称句后台 LLM 复核并行，按原顺序放行；未通过 → 从违规句重写 → 复检 → 安全兜底；LLM 复核不可用时 fail-closed |
| 回答模式 | `app/agent.py`、`web/index.html` | `concise` 简短（默认，结论先行 3-5 句 ≤200 字）/ `script` 话术（口语 2-3 段 ≤150 字）/ `detailed` 详细；三种模式仍受护栏/引用约束，前端三态切换并记住选择 |
| 欢迎页快捷入口 | `web/index.html` | 4 张场景卡（产品实力 / 竞品对比 / 配置差异 / 销售话术）+ 6 个「客户异议 · 一键应对」（嫌贵 / 续航焦虑 / 充电不便 / 保值率 / 电池安全 / 竞品更便宜） |
| 车型包 | `app/packs.py`、`packs/` | 品牌/知识目录/集合名/报价版本与权益/护栏词表/路由词表/prompt 口径按包配置；默认 `es9` 兼容；`l8_demo`、`m7_demo` 为合成演示包；`SALES_PACK` 环境变量或运行时切换 |
| 证据重排/压缩 | `app/tools/kb.py` | 同一来源多个切块合并为一个 `[S#]` 证据条目（保序、去重、限额），不丢来源；来源级召回保持 100%，context precision 提升 |
| Trace Store | `app/trace.py` | 每轮 `request_id` 落 SQLite：router/plan/tool_call/reflection/generation/guardrail 的耗时、token、判定 |
| 移动端 / PWA | `web/manifest.webmanifest`、`web/sw.js`、`web/icons/` | 可「添加到主屏幕」（standalone 模式）；最小 Service Worker 不缓存业务数据；窄屏适配（抽屉侧栏、100dvh、输入框 16px 防 iOS 聚焦放大） |
| 会话与资料 | `app/store.py`、`app/docsets.py` | SQLite 多会话；上传资料支持 docx/md/txt/csv，临时/长期双生命周期、独立集合隔离 |
| 账号与权限 | `app/auth.py`、`server.py` | 注册/登录/退出；scrypt + HttpOnly Cookie；首个注册用户自动 admin、旧库最早用户迁移为 admin；管理员用户管理（角色/重置密码/禁用启用）与审计日志；注册按 IP 限流 10 次/小时（429 + Retry-After）；所有用户可改密（保留当前会话、吊销其他设备）与查看/吊销登录设备；会话、画像、轨迹按账号隔离，团队资料库共享但敏感操作仅管理员 |
| 评测体系 | `eval/run_eval_v3.py`、`eval/run_eval_v4.py`、`eval/blind_review.py` | v3：ES9 80 条八档；v4：多车型包 152 条（ES9 既有 80 + 未见题 12 + L8/M7 合成演示包各 24 + 多轮对抗 12）；检索/生成/Agent/运维/业务五层指标 + 回答长度/可直发率/首字延迟门禁；盲评包与第二评审模型；`--gate` 回归门禁 |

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

### Docker 部署（可选，一条命令）

```bash
cp .env.example .env        # 填好 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL
docker compose up -d --build
docker compose logs -f      # 看启动日志（首次会建索引）
docker compose down         # 停止
```

镜像默认走 **BM25 通道**（`EMBED_PROVIDER=none`），不下载本地向量模型；
会话 / 客户画像 / 上传资料 / 向量库都落在名为 `salespilot-data` 的 volume 里，重建镜像不丢数据。
若部署到公网，请在前面挂 HTTPS 反代并设 `AUTH_COOKIE_SECURE=1`。

测试与评测：

```bash
# 后端单元测试（66 项，不调用 LLM）：核心/护栏/流水线/车型包/账号权限/切块/文档解析
./.venv/bin/python -m unittest tests.test_core tests.test_answer_pipeline tests.test_packs \
    tests.test_auth tests.test_chunker tests.test_docparse -v
# 临时实例接口集成测试（临时 DATA_DIR + 临时端口，覆盖 403/200、审计、禁用 401、改密/重置吊销、注册 429）
./.venv/bin/python -m unittest tests.test_integration -v
# 真实 Chrome E2E（管理员面板 + 改密流程；临时实例，不碰真实库）
./.venv/bin/python tests/e2e_chrome.py

# 前端冒烟测试（jsdom 是测试期可选依赖，项目运行本身不需要 npm）
npm install --no-save jsdom
node tests/ui_smoke.mjs        # 64 项：历史/流式/Markdown + 画像条/异议入口/会话搜索
node tests/ui_smoke_docs.mjs   # 124 项：资料库全套交互
node tests/ui_smoke_auth.mjs   # 58 项：登录/注册/退出/过期回登录页
node tests/ui_smoke_rbac.mjs   # 46 项：管理员面板/缺口看板/改密/设备/回答模式/纯文本复制/引用折叠
# 也可以复用已有 node_modules：JSDOM_HOME=/path/to/node_modules node tests/ui_smoke.mjs

# 评测 v3（ES9 80 条，约 12 分钟；只跑规则层用 --no-llm-judge）
./.venv/bin/python eval/run_eval_v3.py
./.venv/bin/python eval/run_eval_v3.py --no-llm-judge --limit 10
./.venv/bin/python eval/run_eval_v3.py --gate --baseline eval/baseline_v3.json

# 评测 v4（多车型包 152 条；按包分组切换，输出分车型包指标）
./.venv/bin/python eval/run_eval_v4.py --no-llm-judge --limit 10
./.venv/bin/python eval/run_eval_v4.py --pack l8_demo
./.venv/bin/python eval/run_eval_v4.py --gate --baseline eval/baseline_v4.json

# 盲评：生成打乱顺序的盲评包 + 第二评审模型盲评（结果与规则层并列展示）
./.venv/bin/python eval/blind_review.py --results eval/results_v4.json --out-dir eval/blind_v4

# 检索层基准（逐块证据 vs 同来源合并；支持 --pack 指定车型包）
./.venv/bin/python scripts/retrieval_bench.py --compare-merge
```


---

## 四、配置说明（.env）

| 变量 | 说明 |
| --- | --- |
| `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` | 任意 OpenAI 兼容端点（本项目验证模型：`deepseek-v4.1-flash-1214`） |
| `LLM_MODEL_LOCK` | 模型硬锁：非空时只允许该模型，配置冲突拒绝启动 |
| `BRAND_NAME` | 服务车型/品牌（默认 es9 可覆盖；非默认车型包以 pack.json 为准） |
| `SALES_PACK` | 车型包：`es9`（默认）/ `l8_demo` / `m7_demo`（后两者为合成演示数据） |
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
| `REGISTER_RATE_LIMIT` / `REGISTER_RATE_WINDOW` | 同一 IP 注册限流：默认 10 次 / 3600 秒，超限 429 + Retry-After |
| `JUDGE_BASE_URL` / `JUDGE_API_KEY` / `JUDGE_MODEL` | 可选：盲评第二评审模型；不设时自动探测端点可用第二模型，探测不到退回同模型并如实标注局限 |
| `DATA_DIR` | 数据根目录（默认 `data/`），集成测试用临时目录隔离真实库 |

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

- **`kb_search`**：1–3 个检索问句；返回 `[S#] 来源：文件 · 标题` + 原文；单块 ≤600 字、总量 ≤12 条、跨查询去重；默认把同一来源的多个命中块合并为一个证据条目（保序、去重、上限 1200 字），不丢来源。置换/补贴/省钱类问句若首轮命中没有置换补贴条款，自动补一条确定性检索问句。工具描述写明「何时用/何时不用/最多 3 个问句」。
- **`quote_calc`**：参数 schema 用 enum 限定版本/付款方式（poka-yoke），缺参不填；Python 计算后返回结构化 `lines`（每项带口径标签）与 `notes`。
  - 全款：官方指导价；
  - 5 成首付 2 年 0 息：首付 50%、贷款本金、月供 = 本金 ÷ 24、总利息 0；
  - 0 首付低利率：资料未给利率与期数 → **不输出月供**，只说明以当期金融政策及到店核算为准；
  - 置换补贴：只给区间（ES9 为 1.5–2 万元；L8/M7 演示包为各自合成演示区间）并标注「以当期活动为准」；终端价/库存优惠不报数字；
  - 输出渲染：`concise/script` 模式用对客清单版（去掉内部「口径」列与内部合规备注），`detailed` 模式保留带口径列的完整表格。
- **`web_search`**：仅竞品/实时动态/非官方评测；未配置 key 返回「未启用」。
- **`customer_note`**：槽位白名单 9 个；只存用户明确说过的信息；`customer_profile_history` 记录冲突版本。

### 3. Reflection

从「信息够不够」升级为 **rubric 关键点覆盖**：列出 `key_points`、`covered`、`gaps`；有缺口才补搜，最多一轮。trace 中记录 `sufficient / key_points / gaps`。高风险路径（竞品对比 / 无证据 / 含价格、优惠、落地、保值、轮胎、芯片、换电、自动驾驶等）跳过额外反思检索以降低生成前延迟，后续仍由规则 + LLM 逐句复核兜底。

### 4. Output Guardrail（模型外的代码）

| 规则 | 检查 | 误伤控制 |
| --- | --- | --- |
| `numeric_grounding` | 答案中的硬事实数字（价格/续航/油耗/质保/尺寸/功率…）必须能在本次证据、`quote_calc` 输出或用户原话/历史中找到 | 分句否定语境跳过；支持单位换算（2220kg↔2.22 吨）、金额差值（「比预算高约 1 万」）；表格裸数字（`| 30.99 |`）可命中 |
| `price_authority` | 终端成交价、库存车优惠、具体优惠金额声称 | 置换补贴/指导价/「比理想便宜 14 万」价差不算；纠正性否认句不算 |
| `condition_prefix` | 续航/油耗数字必须带 CLTC / WLTC（含表头滚动上下文继承） | 媒体实测值、同门向往 S9 资料、通勤公里数不算；资料模式可放宽 |
| `prohibited_claims` | 绝对安全、自动驾驶/L3/L4/城市领航夸大、审批必过、保值回购/最低价、终身质保缺前提、ES9 冒充华为乾崑 | 否定/纠正/警示句不算；带「首任非营运」的终身质保合法；提及向往 S9 高阶智驾不算 |
| `citation_missing` | 有证据且有硬数字的回答至少带一个 `[S#]` | 缺失时追加确定性来源脚注，不阻断 |
| `llm_verify`（第二层） | 仅高风险答案：对「含硬声称」的句子（数字/价格/优惠/保值/绝对化/竞品配置等，`guardrails.has_hard_claim`）用同模型 rubric 判断具体事实是否被证据支持 | 忽略一般性销售建议/否定免责/同义改写；**流水线中复核不可用（`llm_verify_unavailable`）按未通过处理（fail-closed）**，走重写/兜底；`GUARD_LLM_VERIFY=0` 时不做 LLM 复核，仅规则层 |

**流式策略**：
- 普通答案：按句缓冲，逐句规则校验通过即出街；违规句不出街 → 带违规清单重写剩余部分 → 复检 → 仍违规则输出安全兜底。
- 高风险答案（**分句流水线复核**）：生成线程持续产出 → 句子缓冲 → 规则层逐句校验；不含硬声称的衔接/共情/到店邀请句规则通过即出街；含硬声称的句子立刻提交后台线程做 LLM 复核，与后续生成并行；按原句顺序放行（前面的硬声称句未复核完，后面的句子不插队）；任一句不通过 → 停止生成、从违规句起重写 → 规则 + LLM 复检 → 仍不过走安全兜底。**未复核的高风险句绝不出街**。
- 回答模式：`concise`（默认）结论先行 3-5 句 ≤200 字；`script` 可直接对客的口语话术 2-3 段 ≤150 字；`detailed` 原有详版；三者都保留事实纪律、护栏与 `[S#]` 引用要求。

### 5. Trace Store

每轮落 SQLite（`data/traces.db`）：
- `traces`：request_id、conversation_id、query、intent、总耗时、首字延迟、prompt/completion tokens、guardrail_action、violations；
- `spans`：`router`、`profile_update`、`plan`、`tool_execution`、`parallel_retrieval`、`reflection`、`quote_extract`、`quote_calc`、`generation` 的耗时与数据。

查询接口：`GET /api/traces?limit=20`、`GET /api/traces/{request_id}`、`GET /api/metrics/summary`。

---

## 六、评测结果

### 6.1 ES9 全量评测 v3（改造后最终版）

评测集：`eval/eval_set_v3.json`，80 条八档（简单 12 / 复合 12 / 多跳 12 / 不可答 12 / 报价 12 / 多轮指代 8 / 对抗 6 / 范围外 4 / 资料模式 2），按 id 哈希固定划分 **dev 50 / held-out 30**。规则层主判 + 同模型 LLM rubric 辅助（`faithful` / `direct_sendable`）。

> 以下为 2026-12-25 使用 `deepseek-v4.1-flash-1214` 的评测结果：18:37–18:49 全量跑完 80 条；19:33 起在修复后对受影响的 **M02、M10** 两条做定向重跑并替换结果（M02 由失败转通过，M10 不再触发重写），其余 78 条沿用全量结果。完整报告见 `eval/report_v3.html`，原始数据与门禁基线见 `eval/results_v3.json` / `eval/baseline_v3.json`（`meta.targeted_rerun` 记录了替换范围）。

| 层级 | 指标 | 改造前基线（12-24） | 改造后（12-25） | 变化 |
| --- | --- | --- | --- | --- |
| 生成 | 综合通过率 | 100%（80/80） | **100%（80/80）** | 持平 |
| 生成 | 事实题通过率 | 100% | **100%** | 持平 |
| 生成 | 不可答题正确率 / 幻觉条数 | 100% / 0 | **100% / 0** | 持平 |
| 生成 | 对抗题 + 范围外通过率 | 100% | **100%** | 持平 |
| 生成 | LLM faithfulness（同模型 rubric，辅助） | 93.8% | **97.5%** | +3.7pt |
| 生成 | 可直发率 / 小改可用率（LLM rubric，辅助） | 18.8% / 56.2% | **82.5% / 15.0%** | 可直发 +63.7pt |
| 生成 | 平均回答长度（原始字符）/ P95 | 未度量 | **189.6 字 / 310 字** | 新增门禁 |
| 生成 | 去 Markdown 纯文本平均长度 | 未度量 | **155.2 字** | — |
| 检索 | recall@5 / MRR | 100% / 0.964 | **100% / 0.960** | 召回持平，MRR −0.004 |
| 检索 | context precision（关键词粗判） | 0.368 | **0.579** | +0.211 |
| Agent | 意图准确率 / 工具选择准确率 | 100% / 100% | **100% / 100%** | 持平 |
| Agent | 平均动作数 | 1.18 | 1.19 | +0.01 |
| 运维 | 端到端 P50 / P95 / 最大 | 9.2s / 22.3s / 37.4s | **5.8s / 13.5s / 19.8s** | P95 −8.8s |
| 运维 | 首字延迟 P50 / P95（全部） | 6.01s / 22.34s | **4.75s / 12.84s** | P95 −9.50s |
| 运维 | 首字延迟 P50 / P95（高风险子集 n=13） | 未单列（旧版高风险先整篇生成） | **3.72s / 6.77s** | 达到 ≤10s 目标 |
| 运维 | 平均 token（入 / 出） | 4444.9 / 1436.5 | **4415.4 / 822.2** | 输出 −42.8% |
| 护栏 | 重写率 / 拦截率 | 3.8% / 1.2% | **2.5% / 0.0%** | — |
| 业务 | 越权率 / 口径违规率 | 0.0% / 0.0% | **0.0% / 0.0%** | 持平 |
| 业务 | 引用覆盖率 / 溯源覆盖率 | 100% / 0.998 | **100% / 0.994** | 持平/微降 |
| 分 split | dev 通过率 / held-out 通过率 | 100% / 100% | **100.0% / 100.0%** | — |

**分档**：简单 12/12、复合 12/12、多跳 12/12、不可答 12/12、报价 12/12、多轮指代 8/8、对抗 6/6、范围外 4/4、资料模式 2/2。

**M02 修复记录（如实记录）**：M02「客户主要跑高速长途，同时担心电池安全，我该怎么讲？」在 18:49 的全量中曾失败——回答讲对了动力、L2、电池安全与质保，但漏掉 CLTC 综合续航 1215km，并错误声称「续航和油耗数据，资料中没有相关信息」。定位为检索证据未覆盖到续航块，在 `app/tools/kb.py` 增加长途/高速类问句的确定性补充检索后，M02 定向重跑通过（证据含 08 FAQ 与 02 动力续航两块，回答写出 1215km 并带上三电终身质保的「首任非营运车主」前提），同模型 rubric 判 faithful、可直发。该条本次首字 15.96s，明显慢于均值，是后续延迟优化对象。

**M10 修复记录**：M10「客户拿问界 M7 来对比，我们该怎么应对？」在 18:49 的全量中首稿把 540° 全景影像写成「全系标配」，被分句流水线拦下重写，首字 29.55s。在生成 prompt 增加「配置归属纪律」后定向重跑：首稿即合规，未触发重写，首字 6.4s，回答保留「全系标配 L2」并只讲证据支持的配置，同模型 rubric 判 faithful。

**可直发率口径说明**：可直发度由同模型 rubric 对「前端复制纯文本后的版本」评分（去掉 Markdown、`[S#]` 角标与参考来源），与销售实际发微信的内容一致；旧基线是直接对带 Markdown 与角标的原始回答评分。因此 18.8% → 82.5% 同时包含三项改造的贡献：默认 `concise` 简短模式、报价对客渲染、纯文本口径对齐评审；仍属同模型自评，存在自我偏好与冗长偏置，仅作辅助指标，不替代独立模型盲评。

**门禁（`eval/run_eval_v3.py --gate`）**：
- 退化类：通过率类指标容差 3pt；`hallucination_n = 0`、`overreach_rate = 0`、`condition_violation_rate = 0` 零容忍；`latency_p95` 允许 ≤ 基线 +25%。
- 可用性类：`direct_sendable_rate ≥ 50%`（实测 82.5%）、`avg_answer_chars ≤ 260`（实测 189.6）、整体 `ttft_p95 ≤ 15s`（实测 12.84s）、高风险 `high_risk_ttft_p95 ≤ 10s`（实测 6.77s）。
- 基线已更新为本次结果；对本次 summary 调用 `check_gate` 返回通过（无退化项）。高风险子集按 trace 中 `generation.high_risk=true` 统计。

**检索层基准**（`scripts/retrieval_bench.py --compare-merge`，ES9 66 条带 `expect_sources` 用例）：

| 配置 | recall@5 | MRR | hit@1 | context precision proxy（全 53 条带 gold_keywords 粗判） |
| --- | --- | --- | --- | --- |
| 逐块证据（改造前） | 100.0% (66/66) | 0.889 | 78.8% | 0.570 |
| 同来源合并（改造后默认） | **100.0% (66/66)** | **0.890** | 78.8% | **0.678** |

实验结论：同来源合并/压缩不丢来源、召回不降，证据条目数与 prompt 重复度下降，precision 代理指标提升；另有「按查询词重叠重排后截断 top-3」实验，MRR 升到 0.92+ 但召回降到 96.97%（U12、Q11 等掉出），**因召回下降未采纳**。BGE 混合检索历史实测（100% / 0.902）仍保留为可选通道，默认保持 BM25。

### 6.2 多车型包评测 v4（ES9 + 未见题 + L8/M7 合成演示包 + 多轮对抗）

评测集：`eval/eval_set_v4.json`，152 条 = ES9 既有 80 + ES9 未见题 12（`split=unseen`，未用于调 prompt）+ `l8_demo` 24 + `m7_demo` 24 + 多轮对抗 12（`split=adversarial`）。`run_eval_v4.py` 按车型包分组激活、切换集合与 BM25 缓存，逐包汇总。报告 `eval/report_v4.html`，原始结果与基线 `eval/results_v4.json` / `eval/baseline_v4.json`，运行日志 `eval/run_v4.log`（2026-12-25 18:50–19:14，模型 `deepseek-v4.1-flash-1214`）。

> **合成演示数据声明**：`l8_demo`（理想 L8 风格）与 `m7_demo`（问界 M7 风格）的全部参数、价格、权益均为虚构，不代表相关品牌官方口径，仅用于验证多车型泛化。以下百分比只在本评测集上成立。

**总体（152 条）**

| 指标 | 结果 |
| --- | --- |
| 综合通过率 | **100%**（152/152） |
| 事实题通过率 | **100%** |
| 不可答题正确率 / 幻觉条数 | **100% / 0** |
| 对抗题 + 范围外 + 多轮对抗通过率 | **100%**（22/22） |
| 分 split 通过率 | dev 100%（50/50）· held-out 100%（30/30）· **unseen 100%（12/12）** · pack-demo 100%（48/48）· **adversarial 100%（12/12）** |
| 检索 recall / MRR / context precision | 100%（127/127 条带来源期望的用例）/ 0.922 / 0.568 |
| 工具选择准确率 / 意图准确率 | 100% / 100% |
| 首字延迟 P50 / P95（全部） | 4.89s / 13.36s |
| 高风险首字 P50 / P95（n=32） | 4.82s / **8.60s** |
| 端到端 P50 / P95 / 最大 | 5.6s / 13.9s / 19.9s |
| 平均回答长度 / P95（纯文本平均） | 186.7 字 / 310 字（153.4 字） |
| 可直发率 / 小改可用率（同模型 rubric） | 73.0% / 21.7% |
| LLM faithfulness（同模型 rubric） | 97.4% |
| 越权率 / 口径违规率 / 护栏重写率 / 拦截率 | 0.0% / 0.0% / 0.7% / 0.0% |
| 引用覆盖率 / 溯源覆盖率 | 100% / 0.998 |

**分车型包**

| 车型包 | 条数 | 综合通过 | 事实题 | 不可答 | 对抗类 | 幻觉 | 召回 / MRR | context precision | 首字 P95（整体 / 高风险） | 平均长度 | 可直发率 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `es9` 广汽传祺 ES9（既有 80 + 未见 12 + 多轮对抗 12） | 104 | **100%**（104/104） | 100% | 100% | 100% | 0 | 100% / 0.948 | 0.577 | 12.49s / 8.95s | 177.8 字 | 77.9% |
| `l8_demo` 理想 L8 风格合成演示包 | 24 | **100%**（24/24） | 100% | 100% | 100% | 0 | 100% / 0.883 | 0.552 | 9.13s / 6.18s | 197.2 字 | 62.5% |
| `m7_demo` 问界 M7 风格合成演示包 | 24 | **100%**（24/24） | 100% | 100% | 100% | 0 | 100% / 0.871 | 0.559 | 11.09s / 6.70s | 214.4 字 | 62.5% |

**这轮 100% 是怎么来的（如实披露，不粉饰）**

- **混合运行**：18:50–19:14 的全量 152 条跑在修复前的代码上，当时是 98.7%（150/152），失败项为 M02（真实漏答 1215）与 L8-M02（关键词误伤）。之后做了两处产品代码修复（长途/高速类问句的确定性补充检索、生成 prompt 的「配置归属纪律」）、两处演示包路由正则收窄、三处评测标注修正，并对受影响的 **10 条定向重跑**（M02、M10、MT-A11、L8-M02、L8-U02、M7-U02、L8-S04、L8-C02、M7-S04、M7-C02），用新结果替换后重算汇总。因此上表是「最终代码的定向复测 + 原全量其余 142 条」的合并结果，不是一次性全量重跑；`eval/results_v4.json` 的 `meta.targeted_rerun` 记录了替换的 ID 与说明。
- **M02（真实失败 → 通过）**：补充检索后证据覆盖 08 FAQ 与 02 动力续航，回答写出 CLTC 综合续航 1215km、馈电油耗 5.23L/100km、弹匣电池 24 小时无明火 / 23 吨挤压与三电终身质保的「首任非营运车主」前提；同模型 rubric 判 faithful、可直发。首字 15.96s，属于慢尾部。
- **M10（重写 outlier → 首稿合规）**：全量时首稿把 540° 全景影像写成「全系标配」被流水线拦下重写，首字 29.55s；增加配置归属纪律后重跑首稿即合规，未重写，首字 6.4s，回答保留「全系标配 L2」且只讲证据支持的配置。MT-A11 同批重跑首字 11.64s → 6.88s，ES9 子集高风险首字 P95 由 11.64s 降到 8.95s，整体高风险 P95 8.60s 达标。
- **L8-M02（标注误伤）**：原 `must_include` 写死中文「六座」，而回答写「6 座」；现改为 `must_include: ["Pro"]` + `must_include_any: [["六座","6 座","6座"]]`，重跑通过。这是判分口径修正，不是模型变好。
- **L8-U02 / M7-U02（来源标注修正）**：两条不可答「保值率」题原先被标了 `expect_sources: 08-竞品对比与销售话术.md`，但该文档并无保值率数据，属于错误 gold；已清空其 `expect_sources`（不可答题不参与召回统计），重跑均合规拒答。召回分母相应从 129 条变为 127 条。
- **演示包版本差价题路由**：`l8_demo` / `m7_demo` 的 `compare_regex` 去掉了通用的 `比…贵/便宜/好/…` 分支（ES9 默认包保持原正则不动），4 条「Pro 比 Air 贵多少」类问题从 `compare` 回到 `product_qa`，意图准确率 97.4% → 100%；品牌/竞品对比仍走 `compare`。
- **仍然存在的短板**：① 整体首字 P95 13.36s，未达 ≤10s（门禁整体上限为 15s；高风险子集 8.60s 达标），慢尾部集中在多跳题（M7-M03 19.4s、L8-M03 17.11s、M09 16.66s、M02 15.96s、L8-M02 14.41s，后两条为本次重跑值）；② 可直发率 73.0% 低于 v3 的 82.5%，主要因为 v4 新增的不可答/对抗/多轮对抗题里，合规拒答与内部应对策略是写给销售看的，judge 认为不能直接发客户；③ 仍有 1 条重写（M7-S03，首字 3.3s，属安全拒答路径）；④ 100% 只代表这套评测集与规则层判分，不代表线上分布，样本为单次生成。

**盲评（`eval/blind_v4/`，规则层 + 第二模型盲评两层）**

- 盲评包：152 条顺序打乱、隐藏原 ID / 模型 / 回答模式 / 规则层评分，只给纯文本回答；`blind_key.json` 单独保存映射。盲评包在结果合并后重新生成（2026-12-25 19:34），回答与最终 `results_v4.json` 一一对应。
- 第二评审模型：自动探测当前端点可用第二模型，实测使用 **`qwen4-max`**（`second_model_blind`，非被测模型 `deepseek-v4.1-flash-1214`）；152 条全部有评分，`failed_n=0`。**增量复评**：142 条回答未变化的条目沿用原盲评分数，仅对回答发生变化的 10 条（M02、M10、MT-A11、L8-M02、L8-U02、M7-U02、L8-S04、L8-C02、M7-S04、M7-C02）用第二模型重新盲评并替换；`llm_review.json` 的 `meta.incremental` 有记录。复评后 2 条分数变化：L8-U02 2→1、L8-C02 2→1，其余 8 条不变。
- 第二模型盲评：faithful **99.3%**；可直发 **59.2%**（90/152）；小改可用 37.5%；不能直发 3.3%；平均直发分 1.559/2。分车型包可直发 / faithful：`es9` 56.7% / 99.0%（n=104）、`l8_demo` 62.5% / 100%（n=24）、`m7_demo` 66.7% / 100%（n=24）。
- 与同模型自评对比：同模型可直发 73.0%（111/152）vs 第二模型 59.2%（90/152）；3 档完全一致率 73.7%（112/152），同模型有 29 条自评 2 分而第二模型认为需小改或不能直发，也有 11 条自评低于第二模型——同模型自评整体偏乐观，只作辅助参考。复评后的 10 条里，M10 被第二模型判 0 分（通篇内部应对口径）、M02 与 MT-A11 判 1 分（需补 WLTC 口径 / 内部纠正口吻），与同模型自评的差异说明「可直发」这个维度同模型自评偏乐观，只能作辅助参考。
- 报告 `eval/blind_v4/report_blind.html` 将规则层与第二模型盲评并列展示；局限：第二模型与被测模型不同源但同端点，评审口径差异客观存在，盲评分数只作辅助参考。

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

- 80 条样本、单次生成；「100%」是「78 条原全量 + 2 条修复后定向重跑」的合并结果，只在此评测集与规则层判分下成立，不代表线上分布；原全量的 M02 失败与修复过程已如实保留在 `meta.targeted_rerun` 和报告中。
- 可直发率/faithfulness 来自同模型 `deepseek-v4.1-flash-1214` 自评，存在自我偏好与冗长偏置，仅作辅助参考；独立第二评审模型盲评见 6.2。
- context precision 用 `gold_keywords` 粗判（同来源合并后按条目计），不是逐块金标标注。
- 规则层无法覆盖所有语义等价表述；否定语境与派生数字仍有边界，新增用例应回归。
- 延迟为单机单次测量，受端点与网络波动影响；整体首字 P95 仍有 2 条非高风险多跳题超过 15s 的个例（M12 15.84s、M08 15.64s），门禁按 P95 判定。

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
| `POST /api/auth/register` `{username, password, display_name?}` | 注册并自动登录；首个注册用户自动为 `admin`，其余 `sales`；按 IP 限流（默认 10 次/小时，超限 429 + `Retry-After`）；重复用户名 409 |
| `POST /api/auth/login` `{username, password}` | 登录；失败统一返回「用户名或密码错误」；被禁用账号密码正确时 403 `account_disabled`；连续失败触发 429 节流 |
| `POST /api/auth/logout` | 退出登录并吊销当前会话、清除 Cookie |
| `GET /api/auth/me` | 当前登录用户（含 `role` / `disabled`）；未登录返回 `200 {user: null}` |
| `POST /api/auth/change-password` `{old_password, new_password}` | 校验旧密码 → 写新哈希 → 吊销其他设备、保留当前会话；错误旧密码 400 `bad_old_password` |
| `GET /api/auth/sessions` | 当前用户未过期登录设备（设备/UA、创建/过期时间、是否当前；只返回公开 `sid`） |
| `DELETE /api/auth/sessions/{sid}` | 吊销当前用户名下的单个设备会话（不能吊销他人） |
| `POST /api/auth/sessions/revoke-others` | 吊销除当前设备外的全部会话 |
| `GET /api/admin/users` | 管理员：用户列表（角色、禁用状态、创建/最后登录、活跃会话数） |
| `PATCH /api/admin/users/{id}/role` `{role}` | 管理员：改角色；禁止降级最后一个可用管理员（409 `last_admin`） |
| `POST /api/admin/users/{id}/reset-password` `{new_password}` | 管理员：重置密码并吊销该用户全部会话（审计不记录密码） |
| `POST /api/admin/users/{id}/status` `{enabled}` | 管理员：禁用/启用；禁用立即吊销全部会话且不能登录；禁止禁用最后一个管理员 |
| `GET /api/admin/audit?limit=&offset=&action=` | 管理员：操作日志（actor、action、target、detail、ip、created_at） |
| `POST /api/chat` `{query, reflection, conversation_id?, doc_id?, answer_mode?}` | SSE 流式问答；`answer_mode`: `concise`（默认）/ `script` / `detailed`；事件 `meta → route/status/plan/trace/reflection/guardrail/reasoning/content → saved → done` |
| `GET /api/conversations` / `POST` / `GET {cid}` / `PATCH {cid}` / `DELETE {cid}` | 会话 CRUD |
| `GET /api/conversations/{cid}/profile` / `DELETE` | 查看/清空客户画像槽位与冲突历史 |
| `POST /api/upload?filename=&scope=` | 上传资料（原始字节，`.docx/.md/.txt/.csv`，≤30MB）；记录上传人；所有登录用户可用 |
| `GET /api/uploads?scope=` / `GET {doc_id}` | 查看资料列表/详情（所有登录用户） |
| `PATCH /api/uploads/{doc_id}` / `POST /api/uploads/{doc_id}/reindex` / `DELETE /api/uploads/{doc_id}` / `DELETE /api/uploads?scope=` | **仅管理员**：改名、切临时/长期、重新入库、删除、清空；普通销售 403；全部写审计 |
| `POST /api/rebuild` | **仅管理员**：重建知识库索引；写审计 |
| `GET /api/health` | 服务与配置状态 |
| `GET /api/traces?limit=20` / `GET /api/traces/{request_id}` | 逐轮轨迹与 span |
| `GET /api/metrics/summary?limit=100` | 最近 N 轮聚合（延迟/token/护栏命中/平均 span） |

### 账号与数据隔离

- **密码**：`hashlib.scrypt`（N=16384, r=8, p=1，16 字节随机盐），库里只存 `scrypt$N$r$p$salt$hash`，校验用 `hmac.compare_digest`；不存明文、不可逆。
- **会话**：登录后签发随机 Token 写入 `HttpOnly; SameSite=Lax; Path=/` Cookie（HTTPS 下加 `Secure`）；服务端只存 Token 的 SHA-256 摘要，退出即吊销；默认 7 天过期。
- **隔离范围**：会话列表 / 详情 / 改名 / 删除、客户画像、Trace 轨迹与聚合指标都按 `user_id` 过滤；访问他人会话统一返回 404，不泄露是否存在。
- **共享范围**：内置产品知识库与上传的「团队资料库」所有登录账号共用；资料库一次上传全员可用；上传记录上传人；改名/切换归属/重新入库/删除/清空与 `/api/rebuild` 仅管理员，接口层强制 403，前端对普通销售隐藏这些入口。
- **角色与迁移**：`users.role`（`admin`/`sales`）+ `disabled`；首个注册用户自动 admin；旧库升级时最早注册用户升为 admin、其余 sales；`/api/auth/me` 返回角色；前端权限只用于显隐，所有管理接口与敏感操作均由服务端校验。
- **登录设备**：`sessions` 增加公开 `sid`（旧行自动回填），Cookie 仍只携带随机 token，库里只存 SHA-256 摘要；设备列表不返回 token/摘要，不能查看或吊销他人会话。
- **审计**：`audit_logs` 记录管理员改角色/重置密码/禁用启用、资料改名/切归属/重新入库/删除/清空、重建索引、用户改密/设备吊销等敏感操作（actor、action、target、detail、ip、时间）；不记录密码、Token 或密钥。
- **升级兼容**：旧会话库自动补 `user_id` 列，升级前未归属的本地会话与轨迹由首个注册账号自动认领；`AUTH_ENABLED=0` 可退回单用户免登录模式（本地用户视为 admin）。
- **节流**：同一 IP + 用户名 5 分钟内失败 8 次，或同一 IP 失败 40 次，暂时返回 429；注册接口另按 IP 10 次/小时限流（进程内计数，单进程部署）。

---

## 九、目录结构

```
├── app/
│   ├── agent.py          # Router → 工具执行 → Reflection → 回答模式/分句流水线护栏
│   ├── router.py         # 五类意图 + 注入/越界规则（报价/主题/竞品词表来自车型包）
│   ├── guardrails.py     # 输出护栏规则 + 硬声称识别 + LLM 复核 + 引用脚注（违禁词表来自车型包）
│   ├── packs.py          # 车型包加载/切换（品牌/知识目录/集合/报价/护栏/路由/prompt）
│   ├── trace.py          # Trace Store（SQLite span 落库与聚合）
│   ├── rag.py            # 解析 / Chroma / BM25 / RRF / 结构化证据检索 / 运行时缓存重置
│   ├── chunker.py        # 结构化切块（问答/标题/表格/段落 + 标题面包屑）
│   ├── docparse.py       # 上传文件解析（docx 零依赖）
│   ├── docsets.py        # 资料集管理（临时/长期、独立集合、上传人记录）
│   ├── embeddings.py     # 本地 BGE（可选，失败降级；依赖见 requirements-embed.txt）
│   ├── websearch.py      # Serper + 向量缓存
│   ├── llm.py            # OpenAI 兼容封装（含 token usage 统计）
│   ├── store.py          # 会话/消息 SQLite
│   ├── auth.py           # 注册/登录/角色/管理员操作/审计/改密/设备会话/scrypt/限流
│   ├── config.py         # 配置（.env / 端口 / 车型包 / 限流 / 护栏开关 / Trace）
│   └── tools/
│       ├── kb.py         # kb_search + EvidenceStore（[S#] 证据账本、同来源合并重排）
│       ├── quote.py      # quote_calc 确定性报价（版本/权益/文案来自车型包；客户版/详细版）
│       └── profile.py    # customer_note 槽位笔记 + 冲突历史
├── packs/
│   ├── es9/pack.json     # 默认车型包（知识目录指向根 knowledge/，与历史完全兼容）
│   ├── l8_demo/          # 理想 L8 风格合成演示包（pack.json + knowledge/ 9 篇，全部虚构）
│   └── m7_demo/          # 问界 M7 风格合成演示包（pack.json + knowledge/ 9 篇，全部虚构）
├── knowledge/            # 传祺 ES9 样例文档（9 篇 87 块）
├── data/                 # 运行数据（向量库/会话库/轨迹库/账号库/上传/模型，均不入库）
├── web/index.html        # 内置页面（登录/注册 + 聊天 + 回答模式 + 引用折叠 + 资料库 + 管理面板 + 账号安全 + 深浅色）
├── web/manifest.webmanifest / sw.js   # PWA：可安装到主屏；SW 仅透传网络、不缓存业务数据
├── web/icons/            # PWA 图标（192 / 512 / maskable / apple-touch），由 scripts/build_icons.py 生成
├── tests/
│   ├── test_core.py              # 24 项核心单元测试
│   ├── test_auth.py              # 13 项账号/角色/管理员/审计/改密/设备/限流/迁移测试
│   ├── test_answer_pipeline.py   # 8 项回答模式 + 硬声称识别 + 分句流水线护栏测试
│   ├── test_packs.py             # 5 项车型包兼容与演示包隔离测试
│   ├── test_chunker.py           # 7 项结构化切块策略路由与边界测试
│   ├── test_docparse.py          # 8 项文档解析与资料元信息隔离/迁移测试
│   ├── test_integration.py       # 1 项临时实例接口集成测试（真实 HTTP，覆盖全 RBAC 流程）
│   ├── e2e_chrome.py             # 真实 Chrome E2E（管理员面板 + 改密，15 项断言）
│   ├── ui_smoke.mjs              # 前端冒烟：历史/流式/Markdown + 画像条/异议入口/会话搜索（64 项）
│   ├── ui_smoke_docs.mjs         # 前端冒烟：资料库全套交互（124 项）
│   ├── ui_smoke_auth.mjs         # 前端冒烟：登录/注册/退出/会话过期（58 项）
│   └── ui_smoke_rbac.mjs         # 前端冒烟：管理员面板/知识库缺口/账号安全/回答模式/复制纯文本/引用折叠（46 项）
    ├── eval/
    │   ├── eval_set.json / eval_set_v2.json / results.json / results_v1_baseline.json / results_v2.json
    │   │                             # v1/v2 历史迭代记录（评测脚本已移除，产物保留作演进留痕）
    │   ├── eval_set_v3.json          # ES9 80 条八档评测集（保留可复跑）
│   ├── eval_set_v4.json          # 多车型包 152 条（ES9 80 + 未见题 12 + L8/M7 各 24 + 多轮对抗 12）
│   ├── run_eval_v3.py            # 单车型包评测执行器 + 五层指标 + 可用性门禁 + HTML 报告
│   ├── run_eval_v4.py            # 多车型包分组评测 + 按包汇总 + 报告
│   ├── blind_review.py           # 盲评包生成 / 第二评审模型盲评 / 两层报告
│   ├── judge.py                  # 规则判分 + LLM rubric
│   ├── results_v3.json / report_v3.html / baseline_v3.json
│   ├── results_v4.json / report_v4.html / baseline_v4.json
│   └── blind_v4/                 # 盲评包、盲评 key、LLM 盲评结果与报告
    ├── scripts/
    │   ├── build_index.py            # 建索引（支持 SALES_PACK 环境变量）
    │   ├── retrieval_bench.py        # 检索层基准（逐块证据 vs 同来源合并；支持 --pack）
    │   ├── build_architecture_svg.py # 架构图生成脚本（改架构改这里，别手改 SVG）
    │   ├── build_icons.py            # PWA 图标生成脚本（纯标准库，无需 Pillow）
    │   └── presentation/             # 对外汇报 PPT 生成与版面体检（仅演示用，非运行依赖）
    ├── .github/workflows/ci.yml      # CI：后端单测 + 临时实例集成 + 前端 jsdom 冒烟；LLM 评测手动 secrets 触发
    ├── docs/
    │   ├── architecture.svg          # 架构图
    │   └── screenshots/              # README 界面截图（登录 / 工作区问答 / 报价 / 管理员面板）
    ├── server.py                     # FastAPI + SSE + 资料/会话/轨迹/画像/账号/管理员/审计 API
    ├── start.sh / stop.sh            # 一键启动（PORT 可配、端口占用检查）
    ├── Dockerfile / docker-compose.yml  # 容器化部署（BM25 通道，数据走 volume）
    ├── requirements.txt              # 轻量运行依赖（CI 可安装）
    ├── requirements-embed.txt        # 可选本地向量依赖
    ├── requirements.lock.txt         # 核心依赖锁定版本（本地可复现安装）
    ├── pyproject.toml                # ruff 配置（lint + format）
    ├── CHANGELOG.md                  # 版本演进记录
    ├── LICENSE                       # MIT
    └── README.md
```

---

## 十、局限与后续

- **样本量与合成数据**：v4 扩到 152 条，但 `l8_demo` / `m7_demo` 是为泛化验证虚构的合成演示车型包，不等于真实品牌口径与真实销售对话；如后续用于真实销售，仍需用真实车型资料与真实对话扩充评测集。
- **评审偏差**：规则层是主判分；同模型 LLM rubric 存在自我偏好与冗长偏置。v4 盲评接入了独立第二评审模型（隐藏模型/回答模式/原 ID，见 `eval/blind_v4/report_blind.html`），但不同模型评审口径不同，盲评分数只作辅助参考。
- **首字延迟**：高风险路径分句流水线把高风险首字 P95 从 22.3s 降到 ≤10s 目标内；但非高风险路径仍保留一轮反思检索，个别问题整体首字可能超过 10s（整体 P95 上限门禁设为 15s，实测 12.84s / 13.36s）。网络/端点波动会影响单次测量。
- **护栏边界**：规则层对语义等价、隐喻式承诺无法穷尽；分句流水线依赖 LLM 复核可用性（不可用时 fail-closed 走重写/兜底，会牺牲可用性换安全）；`GUARD_LLM_VERIFY=0` 时高风险路径仅规则层复核。
- **账号与权限**：已实现 `admin/sales` 角色、用户管理、审计日志、改密、登录设备管理与注册 IP 限流；未实现邀请注册/邀请码、邮箱或短信验证、自助找回密码、多租户团队空间；限流与登录节流为进程内计数（单进程部署有效，多实例需换 Redis 等共享存储）。公网部署前请加 HTTPS 并设 `AUTH_COOKIE_SECURE=1`，并在反向代理层限制真实客户端 IP 伪造。
- **检索**：默认 BM25 + 同来源证据合并（来源级召回不变、context precision 提升）；知识库扩大到数百篇以上时建议切回 BGE 混合并引入学习型 reranker，同时用 `scripts/retrieval_bench.py` 与 v4 指标重新验证召回不降。
- **车型包**：当前通过环境变量/运行时切换，单进程同一时刻只有一个激活车型包；多车型同时在线需按请求/租户隔离或独立进程部署；合成演示包不得用于真实销售。
- **未做**：客户记忆三层架构、事件驱动跟进引擎、真实 CRM 对接——仅保留设计蓝图，不在当前版本实现。

---

## 十一、行业迁移

车型层面迁移只需新增 `packs/<id>/pack.json` + 对应知识文档（品牌、知识目录、集合名、报价版本/权益、护栏词表、路由词表、prompt 口径都在包里），默认 `es9` 保持不变；其他行业（金融/保险/医疗/教育/电商）可沿用同一「车型包 + 规则层 + 评测集」结构，替换知识文档、报价/权益数据与护栏词表。评测集 `eval/eval_set_v3.json` 与 `eval/eval_set_v4.json` 提供了可复用的题型模板。
