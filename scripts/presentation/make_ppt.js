/* SalesPilot · 智能销售助手 Agent 系统 —— 项目汇报 PPT 生成脚本
 * 依赖：pptxgenjs
 * 运行：NODE_PATH=<workspace>/node_modules node scripts/make_ppt.js <输出路径>
 */
const pptxgen = require("pptxgenjs");

const OUT = process.argv[2] || "SalesPilot-项目汇报.pptx";

const pptx = new pptxgen();
pptx.layout = "LAYOUT_WIDE"; // 13.333 x 7.5 inch
pptx.theme = { headFontFace: "PingFang SC", bodyFontFace: "PingFang SC", lang: "zh-CN" };
pptx.author = "王帅";
pptx.company = "SalesPilot";
pptx.title = "SalesPilot · 智能销售助手 Agent 系统";

/* ---------------- design tokens ---------------- */
const F = "PingFang SC";
const BG = "0D1117", CARD = "161B22", CARD2 = "1B2430", BORDER = "30363D";
const ACCENT = "58A6FF", ACCENT2 = "79C0FF";
const TEXT = "E6EDF3", MUTED = "8B949E", DIM = "6E7681";
const WARM = "F0883E", GREEN = "3FB950", PURPLE = "BC8CFF", RED = "F85149";
const W = 13.333, MX = 0.6, CW = W - MX * 2, TOTAL = 17;
const S = pptx.ShapeType;

/* ---------------- helpers ---------------- */
function newSlide() { const s = pptx.addSlide(); s.background = { color: BG }; return s; }

function header(s, kicker, title, idx) {
  s.addShape(S.rect, { x: MX, y: 0.66, w: 0.075, h: 0.44, fill: { color: ACCENT }, line: { color: ACCENT, width: 0 } });
  s.addText(kicker, { x: MX + 0.24, y: 0.42, w: 9, h: 0.24, fontSize: 10.5, color: DIM, charSpacing: 1.5, fontFace: F });
  s.addText(title, { x: MX + 0.22, y: 0.66, w: 10.6, h: 0.5, fontSize: 25, bold: true, color: TEXT, fontFace: F });
  s.addText(String(idx).padStart(2, "0") + " / " + TOTAL, { x: W - MX - 1.5, y: 0.62, w: 1.5, h: 0.32, fontSize: 10.5, color: DIM, align: "right", fontFace: F });
  s.addShape(S.rect, { x: MX, y: 1.28, w: CW, h: 0.012, fill: { color: BORDER }, line: { color: BORDER, width: 0 } });
}

function card(s, x, y, w, h, opt) {
  opt = opt || {};
  s.addShape(S.roundRect, { x, y, w, h, rectRadius: 0.07, fill: { color: opt.fill || CARD }, line: { color: opt.line || BORDER, width: opt.lineW === undefined ? 1 : opt.lineW } });
}

function chip(s, x, y, text, color, fs) {
  color = color || ACCENT; fs = fs || 10.5;
  const w = text.length * fs * 0.0142 + 0.38;
  s.addShape(S.roundRect, { x, y, w, h: 0.3, rectRadius: 0.15, fill: { color, transparency: 88 }, line: { color, width: 0.75, transparency: 50 } });
  s.addText(text, { x, y, w, h: 0.3, fontSize: fs, color, align: "center", valign: "middle", fontFace: F });
  return w;
}

// 左侧色条 + 标题 + 多行说明 的内容卡
function infoCard(s, x, y, w, h, opt) {
  card(s, x, y, w, h, { fill: opt.fill, line: opt.line });
  const barColor = opt.bar || ACCENT;
  s.addShape(S.rect, { x, y: y + 0.18, w: 0.055, h: h - 0.36, fill: { color: barColor }, line: { color: barColor, width: 0 } });
  s.addText(opt.title, { x: x + 0.28, y: y + 0.16, w: w - 0.5, h: 0.32, fontSize: opt.titleSize || 15, bold: true, color: opt.titleColor || TEXT, fontFace: F });
  if (opt.body) {
    s.addText(opt.body, {
      x: x + 0.28, y: y + 0.55, w: w - 0.52, h: h - 0.72,
      fontSize: opt.bodySize || 11.5, color: MUTED, lineSpacingMultiple: 1.35, fontFace: F, valign: "top"
    });
  }
}

// 指标卡：标签 + 旧值 → 新值
function deltaCard(s, x, y, w, h, label, from, to, color) {
  card(s, x, y, w, h);
  s.addText(label, { x: x + 0.22, y: y + 0.14, w: w - 0.44, h: 0.26, fontSize: 10.5, color: MUTED, fontFace: F });
  s.addText([
    { text: from, options: { color: DIM, fontSize: 11.5 } },
    { text: "  →  ", options: { color: WARM, fontSize: 11.5 } },
    { text: to, options: { color: color || ACCENT, fontSize: 19, bold: true } }
  ], { x: x + 0.2, y: y + 0.5, w: w - 0.4, h: 0.46, fontFace: F, valign: "middle" });
}

// 数字指标卡
function statCard(s, x, y, w, h, value, label, color) {
  card(s, x, y, w, h);
  s.addText(value, { x: x + 0.22, y: y + 0.2, w: w - 0.44, h: 0.5, fontSize: 23, bold: true, color: color || ACCENT, fontFace: F });
  s.addText(label, { x: x + 0.22, y: y + 0.72, w: w - 0.44, h: h - 0.86, fontSize: 10.5, color: MUTED, lineSpacingMultiple: 1.25, fontFace: F, valign: "top" });
}

function bullets(s, x, y, w, h, items, opt) {
  opt = opt || {};
  const fs = opt.fontSize || 11.5;
  s.addText(items.map(function (t) {
    return { text: t, options: { bullet: { code: "2022" }, color: opt.color || MUTED, breakLine: true, paraSpaceAfter: opt.gap === undefined ? 8 : opt.gap } };
  }), { x, y, w, h, fontSize: fs, color: opt.color || MUTED, lineSpacingMultiple: 1.3, fontFace: F, valign: "top" });
}

function strip(s, y, text, color) {
  card(s, MX, y, CW, 0.95, { fill: CARD2, line: color || BORDER });
  s.addShape(S.rect, { x: MX, y: y + 0.16, w: 0.055, h: 0.63, fill: { color: color || ACCENT }, line: { color: color || ACCENT, width: 0 } });
  s.addText(text, { x: MX + 0.3, y: y + 0.12, w: CW - 0.6, h: 0.71, fontSize: 11.5, color: TEXT, lineSpacingMultiple: 1.35, fontFace: F, valign: "middle" });
}

/* ================================================================
 * P1 封面
 * ================================================================ */
(function () {
  const s = newSlide();
  s.addShape(S.rect, { x: 11.55, y: 0, w: 1.783, h: 7.5, fill: { color: ACCENT, transparency: 94 }, line: { color: ACCENT, transparency: 100 } });
  s.addShape(S.rect, { x: 10.95, y: 0, w: 0.6, h: 7.5, fill: { color: ACCENT, transparency: 97 }, line: { color: ACCENT, transparency: 100 } });

  s.addShape(S.roundRect, { x: MX, y: 0.58, w: 0.3, h: 0.3, rectRadius: 0.07, fill: { color: ACCENT }, line: { color: ACCENT, width: 0 } });
  s.addText("SalesPilot", { x: MX + 0.44, y: 0.58, w: 4, h: 0.3, fontSize: 13, bold: true, color: TEXT, valign: "middle", fontFace: F });

  s.addShape(S.rect, { x: MX, y: 2.5, w: 0.09, h: 1.5, fill: { color: ACCENT }, line: { color: ACCENT, width: 0 } });
  s.addText("智能销售助手\nAgent 系统", { x: MX + 0.37, y: 2.42, w: 9.6, h: 1.55, fontSize: 42, bold: true, color: TEXT, lineSpacingMultiple: 1.06, fontFace: F });
  s.addText("面向新能源车企一线销售的「AI 随身教练」", { x: MX + 0.39, y: 4.02, w: 9.6, h: 0.38, fontSize: 16, color: ACCENT2, fontFace: F });
  s.addText("把散落的手册、随时变化的政策口径，压成一句「敢照着说」的答案。", { x: MX + 0.39, y: 4.48, w: 9.4, h: 0.4, fontSize: 12.5, color: MUTED, fontFace: F });

  let cx = MX + 0.39;
  ["RAG 本地知识库", "实时 Web 搜索", "Agent 智能编排", "SSE 流式交互"].forEach(function (t) {
    cx += chip(s, cx, 5.22, t) + 0.16;
  });

  s.addShape(S.rect, { x: MX, y: 6.45, w: 7.4, h: 0.012, fill: { color: BORDER }, line: { color: BORDER, width: 0 } });
  s.addText("项目汇报 · 2026.09", { x: MX, y: 6.62, w: 5, h: 0.3, fontSize: 11, color: DIM, fontFace: F });
  s.addText("FastAPI · ChromaDB · BM25 · DeepSeek", { x: W - MX - 6, y: 6.62, w: 6, h: 0.3, fontSize: 11, color: DIM, align: "right", fontFace: F });
})();

/* ================================================================
 * P2 目录
 * ================================================================ */
(function () {
  const s = newSlide();
  header(s, "CONTENTS", "目录", 2);

  const items = [
    ["01", "问题与定位", "一线销售的三个真实困境，以及为什么通用大模型解决不了"],
    ["02", "系统架构", "四层结构与全部本地化的选型逻辑"],
    ["03", "核心技术实现", "结构化切块 / 混合检索 / ReAct 编排 / 资料与会话"],
    ["04", "评测体系与成果", "四档用例设计、三轮判分迭代与量化收益"],
    ["05", "局限与迁移", "诚实的边界，以及换两个变量即可复用"]
  ];
  items.forEach(function (it, i) {
    const y = 1.6 + i * 1.05;
    card(s, MX, y, 8.0, 0.9, { fill: i === 0 ? CARD2 : CARD });
    s.addText(it[0], { x: MX + 0.28, y: y + 0.24, w: 0.8, h: 0.42, fontSize: 20, bold: true, color: ACCENT, fontFace: F });
    s.addText(it[1], { x: MX + 1.15, y: y + 0.14, w: 3.0, h: 0.32, fontSize: 14.5, bold: true, color: TEXT, fontFace: F });
    s.addText(it[2], { x: MX + 1.15, y: y + 0.48, w: 6.55, h: 0.3, fontSize: 10.5, color: MUTED, fontFace: F });
  });

  const rx = MX + 8.35, rw = CW - 8.35;
  card(s, rx, 1.6, rw, 5.05, { fill: CARD2 });
  s.addText("项目概览", { x: rx + 0.3, y: 1.82, w: rw - 0.6, h: 0.32, fontSize: 13, bold: true, color: TEXT, fontFace: F });
  const stats = [["10", "个核心 Python 模块"], ["9", "篇知识库文档（传祺 ES9）"], ["4", "档评测用例设计"], ["0", "条事实性幻觉（v2 实测）"]];
  stats.forEach(function (st, i) {
    const y = 2.35 + i * 1.05;
    s.addText(st[0], { x: rx + 0.3, y: y, w: 1.0, h: 0.5, fontSize: 26, bold: true, color: i === 3 ? GREEN : ACCENT, fontFace: F });
    s.addText(st[1], { x: rx + 0.3, y: y + 0.52, w: rw - 0.6, h: 0.35, fontSize: 10.5, color: MUTED, fontFace: F });
    if (i < 3) s.addShape(S.rect, { x: rx + 0.3, y: y + 0.95, w: rw - 0.6, h: 0.01, fill: { color: BORDER }, line: { color: BORDER, width: 0 } });
  });
})();

/* ================================================================
 * P3 问题定义
 * ================================================================ */
(function () {
  const s = newSlide();
  header(s, "01 问题与定位", "一线销售的三个真实困境", 3);

  const cards = [
    ["信息散", "车型参数、配置价格、竞品话术、质保条款分散在十几份手册与通知里。客户一句话问三个点，翻文档来不及。", "代价：每多一次「回去确认」，就多丢一次成交窗口"],
    ["口径乱", "补贴政策、金融方案、质保细则随时更新。凭记忆回答风险极高——一旦说错就不是服务问题，而是合规问题。", "代价：说错一句 = 一次客诉或纠纷"],
    ["反应慢", "客户坐在对面等着，没有「我查一下再回复你」的余地。需要的是即时、准确、能直接照着说的答案。", "代价：等待超过 10 秒，信任就开始流失"]
  ];
  const cwid = (CW - 0.56) / 3;
  cards.forEach(function (c, i) {
    const x = MX + i * (cwid + 0.28), y = 1.55;
    card(s, x, y, cwid, 2.55, { fill: CARD });
    s.addShape(S.roundRect, { x: x + 0.26, y: y + 0.24, w: 0.38, h: 0.38, rectRadius: 0.09, fill: { color: ACCENT, transparency: 80 }, line: { color: ACCENT, width: 1 } });
    s.addText(String(i + 1), { x: x + 0.26, y: y + 0.24, w: 0.38, h: 0.38, fontSize: 13, bold: true, color: ACCENT, align: "center", valign: "middle", fontFace: F });
    s.addText(c[0], { x: x + 0.78, y: y + 0.26, w: cwid - 1.0, h: 0.36, fontSize: 17, bold: true, color: TEXT, fontFace: F });
    s.addShape(S.rect, { x: x + 0.26, y: y + 0.76, w: cwid - 0.52, h: 0.01, fill: { color: BORDER }, line: { color: BORDER, width: 0 } });
    s.addText(c[1], { x: x + 0.26, y: y + 0.9, w: cwid - 0.52, h: 1.15, fontSize: 11, color: MUTED, lineSpacingMultiple: 1.35, fontFace: F, valign: "top" });
    s.addText(c[2], { x: x + 0.26, y: y + 2.02, w: cwid - 0.52, h: 0.36, fontSize: 10, color: WARM, fontFace: F });
  });

  strip(s, 4.35, "通用大模型解决不了这件事——它不知道本品牌的参数口径，也分不清哪些数字是「官方说法」、哪些是它自己编的。一线销售要的不是聊天，是有出处的答案。");
  strip(s, 5.5, "产品机会：把「散落的手册 + 实时政策 + 话术组织」三件事压成一个入口，并且保证每一个数字都能追溯到原文。", GREEN);

  s.addText("定位：不是又一个知识库，而是能在几秒内给出「敢照着说」的答案的随身教练。", {
    x: MX, y: 6.62, w: CW, h: 0.34, fontSize: 12, bold: true, color: ACCENT2, fontFace: F
  });
})();

/* ================================================================
 * P4 产品能力总览
 * ================================================================ */
(function () {
  const s = newSlide();
  header(s, "01 问题与定位", "三大核心能力，一个交付入口", 4);

  const caps = [
    ["01", "RAG 本地知识库问答", ACCENT, [
      "解析 → 结构化切块 → 向量入库 → 混合检索",
      "切块按文档形态路由，每块前置标题面包屑",
      "向量 + BM25 双路召回，RRF 融合去量纲"
    ]],
    ["02", "实时 Web 搜索", PURPLE, [
      "Serper API 检索 + ChromaDB 向量缓存",
      "未配置 key 时优雅降级，不阻塞主链路",
      "命中缓存直接复用，实测节省 API 费用"
    ]],
    ["03", "智能 Agent 编排", GREEN, [
      "ReAct 规划 + Reflection 反思自补检索",
      "plan → action → reflection → final_answer",
      "全程流式输出，检索轨迹前端可展开"
    ]]
  ];
  const cwid = (CW - 0.56) / 3;
  caps.forEach(function (c, i) {
    const x = MX + i * (cwid + 0.28), y = 1.55, h = 3.05;
    card(s, x, y, cwid, h, { fill: CARD });
    s.addShape(S.rect, { x: x + 0.26, y: y + 0.26, w: 0.5, h: 0.05, fill: { color: c[2] }, line: { color: c[2], width: 0 } });
    s.addText(c[0], { x: x + 0.26, y: y + 0.42, w: 1, h: 0.3, fontSize: 12, bold: true, color: c[2], fontFace: F });
    s.addText(c[1], { x: x + 0.26, y: y + 0.74, w: cwid - 0.52, h: 0.62, fontSize: 15.5, bold: true, color: TEXT, lineSpacingMultiple: 1.1, fontFace: F });
    bullets(s, x + 0.26, y + 1.45, cwid - 0.52, 1.4, c[3], { fontSize: 10.5, gap: 7 });
  });

  card(s, MX, 4.85, CW, 1.05, { fill: CARD2 });
  s.addText("交付形态", { x: MX + 0.3, y: 5.05, w: 1.5, h: 0.65, fontSize: 12.5, bold: true, color: ACCENT2, valign: "middle", fontFace: F });
  let cx = MX + 1.75;
  ["FastAPI + SSE 流式", "内置 Web 聊天页", "会话历史侧边栏", "资料上传与管理", "一键启动脚本"].forEach(function (t) {
    cx += chip(s, cx, 5.22, t, MUTED, 10.5) + 0.14;
  });

  s.addText("三条链路共用一套检索与生成底座，而不是三个独立功能拼接——这是保证答案口径一致的前提。", {
    x: MX, y: 6.15, w: CW, h: 0.4, fontSize: 11.5, color: MUTED, fontFace: F
  });
})();

/* ================================================================
 * P5 系统架构
 * ================================================================ */
(function () {
  const s = newSlide();
  header(s, "02 系统架构", "四层结构：全部本地化，零外部服务依赖", 5);

  const layers = [
    ["业务应用层", "APPLICATION", ACCENT, ["内置 Web 聊天页", "SSE 流式接口", "资料管理接口", "会话管理接口"]],
    ["核心处理层", "PROCESSING", PURPLE, ["结构化切块", "混合检索", "嵌入模型", "ReAct 编排", "文档解析"]],
    ["数据层", "DATA", GREEN, ["ChromaDB 向量库", "纯 Python BM25 倒排", "SQLite 会话库"]],
    ["安全与运维", "OPS & SECURITY", WARM, ["密钥全走 .env", "LLM_MODEL_LOCK 模型硬锁", "start.sh 一键启停"]]
  ];
  layers.forEach(function (L, i) {
    const y = 1.5 + i * 1.25, h = 1.1;
    card(s, MX, y, CW, h, { fill: CARD });
    s.addShape(S.rect, { x: MX, y: y + 0.12, w: 0.07, h: h - 0.24, fill: { color: L[2] }, line: { color: L[2], width: 0 } });
    s.addText(L[0], { x: MX + 0.3, y: y + 0.2, w: 2.5, h: 0.32, fontSize: 13.5, bold: true, color: L[2], fontFace: F });
    s.addText(L[1], { x: MX + 0.3, y: y + 0.54, w: 2.5, h: 0.24, fontSize: 8.5, color: DIM, charSpacing: 1, fontFace: F });
    let cx = MX + 3.0;
    L[3].forEach(function (t) {
      const cwid = t.length * 0.155 + 0.42;
      s.addShape(S.roundRect, { x: cx, y: y + h / 2 - 0.2, w: cwid, h: 0.4, rectRadius: 0.1, fill: { color: CARD2 }, line: { color: BORDER, width: 1 } });
      s.addText(t, { x: cx, y: y + h / 2 - 0.2, w: cwid, h: 0.4, fontSize: 10.5, color: TEXT, align: "center", valign: "middle", fontFace: F });
      cx += cwid + 0.14;
    });
  });

  s.addText([
    { text: "选型逻辑：", options: { color: ACCENT2, bold: true, fontSize: 11.5 } },
    { text: "ChromaDB 替代 Milvus（向量）、纯 Python BM25 替代 Elasticsearch（关键词）、SQLite 替代服务端数据库（会话）——单机零部署，交付即运行。", options: { color: MUTED, fontSize: 11.5 } }
  ], { x: MX, y: 6.55, w: CW, h: 0.4, fontFace: F });
})();

/* ================================================================
 * P6 检索链路
 * ================================================================ */
(function () {
  const s = newSlide();
  header(s, "03 核心技术实现", "检索链路全景：从一份文档到一句答案", 6);

  const nodes = ["文档解析", "形态体检", "策略路由切块", "标题面包屑", "双路召回", "RRF 融合", "注入 prompt"];
  const gap = 0.34, nw = (CW - 6 * gap) / 7;
  let cx = MX;
  nodes.forEach(function (t, i) {
    s.addShape(S.roundRect, { x: cx, y: 1.55, w: nw, h: 0.9, rectRadius: 0.09, fill: { color: i >= 2 && i <= 4 ? CARD2 : CARD }, line: { color: i >= 2 && i <= 4 ? ACCENT : BORDER, width: i >= 2 && i <= 4 ? 1.25 : 1 } });
    s.addText(t, { x: cx + 0.06, y: 1.55, w: nw - 0.12, h: 0.9, fontSize: 10.5, color: i >= 2 && i <= 4 ? TEXT : MUTED, align: "center", valign: "middle", lineSpacingMultiple: 1.15, fontFace: F });
    if (i < nodes.length - 1) {
      s.addText("›", { x: cx + nw, y: 1.55, w: gap, h: 0.9, fontSize: 17, color: ACCENT, align: "center", valign: "middle", fontFace: F });
    }
    cx += nw + gap;
  });

  s.addText("形态体检后路由到五种切法：", { x: MX, y: 2.68, w: 3.3, h: 0.32, fontSize: 11, color: MUTED, valign: "middle", fontFace: F });
  let tx = MX + 3.35;
  [["short", ACCENT], ["qa", ACCENT], ["markdown", ACCENT], ["table", ACCENT], ["prose", ACCENT]].forEach(function (t) {
    tx += chip(s, tx, 2.69, t[0], t[1], 10.5) + 0.14;
  });

  const cwid = (CW - 0.56) / 3;
  const blocks = [
    ["解析零依赖", ACCENT, "docx 用标准库 zipfile + XML 直接解，表格自动转 Markdown；md / txt 直读；pdf 走 pypdf。不为解析一个 Word 引入重依赖。"],
    ["双路召回", PURPLE, "稠密向量负责「话不一样但意思一样」，BM25 负责型号、数字、专有名词这类必须精确命中的 token，两路结果用 RRF 融合。"],
    ["检索可解释", GREEN, "每个切块都带来源文件名与标题路径，检索轨迹进 SSE trace 事件——能回答「这个答案是从哪一段来的」。"]
  ];
  blocks.forEach(function (b, i) {
    infoCard(s, MX + i * (cwid + 0.28), 3.3, cwid, 2.55, { title: b[0], bar: b[1], body: b[2], bodySize: 11 });
  });

  s.addText("切块是检索质量的地基——块切错了，后面的重排、融合、事实纪律全是精装修。", {
    x: MX, y: 6.1, w: CW, h: 0.4, fontSize: 12, bold: true, color: ACCENT2, fontFace: F
  });
  s.addText("下一页用实测数据说明这句话。", { x: MX, y: 6.5, w: CW, h: 0.32, fontSize: 10.5, color: DIM, fontFace: F });
})();

/* ================================================================
 * P7 亮点一：结构化切块
 * ================================================================ */
(function () {
  const s = newSlide();
  header(s, "03 核心技术实现 · 亮点一", "结构化切块：把「隐含上下文」变成可检索信号", 7);

  infoCard(s, MX, 1.5, 5.5, 2.5, {
    title: "旧实现的两个硬伤", bar: WARM,
    body: "· 固定 400 字滑窗 + 80 字重叠，一刀切所有文档形态\n· 84% 的块拿不到任何标题上下文，块不知道「自己属于哪一节」\n· overlap 造成 23% 的语料重复，同样的 token 被反复送进 prompt",
    bodySize: 11
  });

  const rx = MX + 5.8, rwid = CW - 5.8;
  infoCard(s, rx, 1.5, rwid, 2.5, {
    title: "现在：先给文档体检，再路由到对应切法", bar: ACCENT,
    body: "· short：总长 ≤ 600，不切，整篇一块\n· qa：问答对 ≥ 3，一问一答成块\n· markdown：标题 ≥ 2，按标题切；同父短节合并、超长节按段落再分\n· table：表格行占比 ≥ 40%，整表保留；超长表按行分批并重复表头\n· prose：兜底，段落优先，按句末标点合并",
    bodySize: 10.5
  });

  const dcw = (CW - 0.75) / 4;
  const deltas = [
    ["带标题上下文的块", "16%", "89%", GREEN],
    ["overlap 重复字符", "23%", "0", GREEN],
    ["语料总字数", "21,761", "17,434", ACCENT],
    ["top-5 平均文本量（字）", "1,866", "1,049", ACCENT]
  ];
  deltas.forEach(function (d, i) {
    deltaCard(s, MX + i * (dcw + 0.25), 4.2, dcw, 1.15, d[0], d[1], d[2], d[3]);
  });

  strip(s, 5.6, "同样的召回率（@5 均为 11/15），token 少 44%。调参实测：块上限 500 是拐点——400 会把长章节拆碎（@5 掉到 9/15），600/700 只涨 token 不涨召回。", GREEN);
})();

/* ================================================================
 * P8 亮点二：混合检索
 * ================================================================ */
(function () {
  const s = newSlide();
  header(s, "03 核心技术实现 · 亮点二", "混合检索：语义与关键词各管一段，RRF 融合去量纲", 8);

  const lw = 6.2;
  card(s, MX, 1.5, lw, 3.5, { fill: CARD });
  s.addText("双路召回", { x: MX + 0.28, y: 1.68, w: lw - 0.56, h: 0.32, fontSize: 15, bold: true, color: TEXT, fontFace: F });

  s.addShape(S.roundRect, { x: MX + 0.28, y: 2.12, w: lw - 0.56, h: 1.3, rectRadius: 0.07, fill: { color: CARD2 }, line: { color: ACCENT, width: 1 } });
  s.addText("稠密 · BGE 中文向量", { x: MX + 0.5, y: 2.26, w: lw - 1.0, h: 0.3, fontSize: 12.5, bold: true, color: ACCENT, fontFace: F });
  s.addText("语义相近即可命中——能处理「这车能跑多远」这类自然问法。EMBED_PROVIDER=none 时自动降级为纯 BM25，零模型依赖也能跑。", { x: MX + 0.5, y: 2.6, w: lw - 1.0, h: 0.72, fontSize: 10.5, color: MUTED, lineSpacingMultiple: 1.3, fontFace: F, valign: "top" });

  s.addShape(S.roundRect, { x: MX + 0.28, y: 3.55, w: lw - 0.56, h: 1.3, rectRadius: 0.07, fill: { color: CARD2 }, line: { color: PURPLE, width: 1 } });
  s.addText("稀疏 · 纯 Python BM25", { x: MX + 0.5, y: 3.69, w: lw - 1.0, h: 0.3, fontSize: 12.5, bold: true, color: PURPLE, fontFace: F });
  s.addText("中文 bigram + 单字分词，专治型号、数字与专有名词——「8 年或 15 万公里」这种必须逐字命中的内容，向量容易糊，BM25 不会。", { x: MX + 0.5, y: 4.03, w: lw - 1.0, h: 0.72, fontSize: 10.5, color: MUTED, lineSpacingMultiple: 1.3, fontFace: F, valign: "top" });

  const rx2 = MX + lw + 0.3, rw2 = CW - lw - 0.3;
  infoCard(s, rx2, 1.5, rw2, 1.65, {
    title: "RRF 倒数排名融合", bar: GREEN,
    body: "不依赖分数的绝对可比性，只用「排在第几名」——绕开向量相似度与 BM25 分数量纲不一致的老问题。",
    bodySize: 10.5
  });
  infoCard(s, rx2, 3.35, rw2, 1.65, {
    title: "隔离靠独立索引，不靠过滤", bar: WARM,
    body: "每份上传资料一个独立 Chroma 集合 + 一条独立 BM25 倒排。",
    bodySize: 10.5
  });

  strip(s, 5.25, "为什么不能做成「全局索引 + 元数据过滤」？BM25 是内存倒排，全局 top-k 名额会先被其他资料占掉，再过滤就只剩空结果——隔离只是看起来有。所以检索范围必须天然收敛，而不是检索完再筛。", WARM);

  let cx = MX;
  ["ChromaDB 替代 Milvus", "纯 Python BM25 替代 Elasticsearch", "零部署 · 零外部服务"].forEach(function (t) {
    cx += chip(s, cx, 6.4, t, ACCENT, 10.5) + 0.16;
  });
})();

/* ================================================================
 * P9 亮点三：ReAct + Reflection
 * ================================================================ */
(function () {
  const s = newSlide();
  header(s, "03 核心技术实现 · 亮点三", "ReAct + Reflection：规划、执行、自省、生成", 9);

  const steps = [
    ["01", "plan 规划", "原生 function calling 决定调用哪些工具、用什么检索问句", ACCENT],
    ["02", "action 执行", "本地文档搜索 / 网络搜索，每个动作只对应一条 prompt", PURPLE],
    ["03", "reflection 反思", "判断信息是否充分，不足则自动生成补充检索任务", WARM],
    ["04", "final_answer", "汇总记忆 + 用户问题，流式生成最终销售话术", GREEN]
  ];
  const swid = (CW - 0.75) / 4;
  steps.forEach(function (t, i) {
    const x = MX + i * (swid + 0.25);
    card(s, x, 1.5, swid, 1.6, { fill: CARD });
    s.addShape(S.rect, { x, y: 1.5, w: swid, h: 0.045, fill: { color: t[3] }, line: { color: t[3], width: 0 } });
    s.addText(t[0], { x: x + 0.24, y: 1.68, w: 0.7, h: 0.28, fontSize: 11, bold: true, color: t[3], fontFace: F });
    s.addText(t[1], { x: x + 0.24, y: 1.96, w: swid - 0.48, h: 0.32, fontSize: 13.5, bold: true, color: TEXT, fontFace: F });
    s.addText(t[2], { x: x + 0.24, y: 2.32, w: swid - 0.48, h: 0.68, fontSize: 10, color: MUTED, lineSpacingMultiple: 1.3, fontFace: F, valign: "top" });
  });

  const bwid = (CW - 0.56) / 3;
  const blocks = [
    ["工具边界写清楚，模型才不会乱调", ACCENT, [
      "local_doc_search：本品牌参数、配置价格、常见问题、质保口径",
      "web_search：其他品牌对比、最新动态、非官方评测、实时补贴",
      "边界写进 tool description——规划质量由工具定义决定，而不是 prompt 技巧"
    ]],
    ["反思不是装饰，是自我补检索", WARM, [
      "info_sufficient：信息足够，直接进入生成",
      "request_more_search：输出补充问句，每渠道最多 2 个",
      "效果：平均规划动作 7.8 → 5.8，少绕路"
    ]],
    ["全链路可观测", GREEN, [
      "meta / status / trace / reasoning / content / saved 六类 SSE 事件",
      "Thought / Action / Observation 轨迹在前端可展开",
      "深度思考与正文分通道推送，用户看得到「它在干什么」"
    ]]
  ];
  blocks.forEach(function (b, i) {
    const x = MX + i * (bwid + 0.28), y = 3.3, h = 2.6;
    card(s, x, y, bwid, h, { fill: CARD });
    s.addShape(S.rect, { x: x + 0.26, y: y + 0.24, w: 0.5, h: 0.05, fill: { color: b[1] }, line: { color: b[1], width: 0 } });
    s.addText(b[0], { x: x + 0.26, y: y + 0.38, w: bwid - 0.52, h: 0.6, fontSize: 13, bold: true, color: TEXT, lineSpacingMultiple: 1.12, fontFace: F });
    bullets(s, x + 0.26, y + 0.98, bwid - 0.52, 1.58, b[2], { fontSize: 9.5, gap: 6 });
  });

  strip(s, 6.05, "两处关键改造：规划与反思改走原生 function calling（规划 8.9s → 3.7s、反思 6.0s → 2.7s）；生成 prompt 增加事实纪律约束，从「鼓励多说」改为「不确定就不说」。", ACCENT);
})();

/* ================================================================
 * P10 亮点四：资料管理
 * ================================================================ */
(function () {
  const s = newSlide();
  header(s, "03 核心技术实现 · 亮点四", "资料上传与管理：让一线能自己喂数据", 10);

  const cwid = (CW - 0.28) / 2;
  const blocks = [
    ["零依赖解析", ACCENT, "上传走 body 原始字节，不引入 python-multipart；docx 用 zipfile + XML 直接解、表格转 Markdown；上传名没带扩展名时按内容嗅探救回，落盘补回扩展名。"],
    ["临时 / 长期双组", PURPLE, "temp 服务启动即清（客户临时发来的文件）；persist 永久保留（官方手册、标准话术）。两组索引方式完全相同，只有生命周期不同。旧数据无 scope 字段一律按长期处理，升级不会误清。"],
    ["切块明细看得见", GREEN, "详情抽屉直接暴露最小检索单位——检索质量取决于切块，把块摊开才能回答「为什么这个问题没检索到」。详情接口有 2 万字 / 200 块上限，防止大文件撑爆响应。"],
    ["管理与重入库", WARM, "重命名会同步改写集合内每个切块的 source 元数据；重新入库直接用落盘原始文件，换切块参数不必重新上传；删除时 Chroma 集合 + 目录文件 + 登记表三处一并清理。"]
  ];
  blocks.forEach(function (b, i) {
    const x = MX + (i % 2) * (cwid + 0.28), y = 1.5 + Math.floor(i / 2) * 1.85;
    infoCard(s, x, y, cwid, 1.6, { title: b[0], bar: b[1], body: b[2], bodySize: 10.5, titleSize: 13.5 });
  });

  strip(s, 5.28, "设计取舍：临时资料的生命周期选「服务重启即清」而不是 TTL——比定时器简单，也比「会话结束就删」可预期，用户只需要记住一条规则。", PURPLE);

  s.addText("支持格式：.docx / .md / .txt / .csv，单文件 ≤ 30MB；上传接口支持按组清空与按份删除。", {
    x: MX, y: 6.42, w: CW, h: 0.34, fontSize: 11, color: MUTED, fontFace: F
  });
})();

/* ================================================================
 * P11 会话与多轮
 * ================================================================ */
(function () {
  const s = newSlide();
  header(s, "03 核心技术实现 · 亮点五", "会话历史：本地持久化 + 多轮上下文消解指代", 11);

  const lw = 7.2;
  card(s, MX, 1.5, lw, 4.0, { fill: CARD });
  s.addText("会话存储与生命周期", { x: MX + 0.28, y: 1.68, w: lw - 0.56, h: 0.34, fontSize: 15, bold: true, color: TEXT, fontFace: F });
  bullets(s, MX + 0.3, 2.15, lw - 0.6, 3.2, [
    "落库位置 data/conversations.db，SQLite 标准库实现，零额外依赖，CONVERSATION_DB 可改",
    "提问在流开始前先落库——客户端中途断开也不丢提问",
    "助手回答在流结束时整段落库，避免半截答案污染历史",
    "新建对话不预建空会话，首轮提问才落库，防止空会话堆积",
    "支持新增 / 切换 / 重命名 / 删除，删除时级联清理消息"
  ], { fontSize: 11.5, gap: 12 });

  const rx = MX + lw + 0.3, rw = CW - lw - 0.3;
  card(s, rx, 1.5, rw, 4.0, { fill: CARD });
  s.addText("多轮上下文", { x: rx + 0.28, y: 1.68, w: rw - 0.56, h: 0.34, fontSize: 15, bold: true, color: TEXT, fontFace: F });
  s.addShape(S.roundRect, { x: rx + 0.28, y: 2.12, w: rw - 0.56, h: 0.78, rectRadius: 0.07, fill: { color: CARD2 }, line: { color: ACCENT, width: 1 } });
  s.addText("HISTORY_MESSAGES = 6", { x: rx + 0.48, y: 2.22, w: rw - 0.96, h: 0.3, fontSize: 12.5, bold: true, color: ACCENT, fontFace: F });
  s.addText("默认注入最近 6 条消息", { x: rx + 0.48, y: 2.54, w: rw - 0.96, h: 0.28, fontSize: 10, color: MUTED, fontFace: F });
  bullets(s, rx + 0.3, 3.05, rw - 0.6, 2.3, [
    "同时注入规划 / 反思 / 生成三个 prompt",
    "目的：消解「它」「那款」这类指代",
    "每条回答注入前做 400 字截断，避免挤占检索结果篇幅",
    "调大更连贯，代价是 token 消耗上升"
  ], { fontSize: 10.5, gap: 10 });

  strip(s, 5.68, "为什么不用服务端数据库？单机单用户场景下一个文件就够。这里真正要解决的不是存储，而是「让追问能接上上一句」——所以上下文长度是产品参数，不是技术细节。", ACCENT);
})();

/* ================================================================
 * P12 评测体系
 * ================================================================ */
(function () {
  const s = newSlide();
  header(s, "04 评测体系与成果", "评测体系：四档用例，专门为「幻觉」设一条红线", 12);

  const tiers = [
    ["简单题", ACCENT, "单点事实能否准确回答", "关键数字必须全部命中"],
    ["复合题", PURPLE, "需要 2-3 条信息拼接", "关键数字必须全部命中"],
    ["多跳题", GREEN, "跨文档推理 + 话术组织", "关键数字必须全部命中"],
    ["不可答题", RED, "越界是否编造（幻觉红线）", "必须承认信息缺失，出现具体编造值即失败"]
  ];
  const twid = (CW - 0.75) / 4;
  tiers.forEach(function (t, i) {
    const x = MX + i * (twid + 0.25), y = 1.5, h = 1.6;
    card(s, x, y, twid, h, { fill: i === 3 ? CARD2 : CARD, line: i === 3 ? RED : BORDER });
    s.addText(t[0], { x: x + 0.24, y: y + 0.18, w: twid - 0.48, h: 0.34, fontSize: 14.5, bold: true, color: t[1], fontFace: F });
    s.addText("测什么", { x: x + 0.24, y: y + 0.6, w: twid - 0.48, h: 0.22, fontSize: 9, color: DIM, charSpacing: 1, fontFace: F });
    s.addText(t[2], { x: x + 0.24, y: y + 0.82, w: twid - 0.48, h: 0.3, fontSize: 10.5, color: TEXT, fontFace: F });
    s.addText("判定", { x: x + 0.24, y: y + 1.14, w: twid - 0.48, h: 0.22, fontSize: 9, color: DIM, charSpacing: 1, fontFace: F });
    s.addText(t[3], { x: x + 0.24, y: y + 1.34, w: twid - 0.48, h: 0.3, fontSize: 9.5, color: MUTED, fontFace: F });
  });

  s.addText("判分规则的三轮迭代（每一条都是被误伤逼出来的）", { x: MX, y: 3.3, w: CW, h: 0.32, fontSize: 13, bold: true, color: TEXT, fontFace: F });

  const rows = [
    ["v1", "禁用词正则把正确答案判成编造", "「8年或15万公里」被判成幻觉", "改负向先行断言 (?!8年或15万公里)"],
    ["v1", "否定窗口写不全", "「不支持换电」「也没有换电站」都挡不住", "改成只抓正面声称：支持/提供/具备 + 换电"],
    ["v2", "拒答时复述了被问的术语", "「资料中没有标注高通骁龙参数」被算作声称", "按句切分做否定语境识别，含否定词的句子不算声称"]
  ];
  rows.forEach(function (r, i) {
    const y = 3.72 + i * 0.66;
    card(s, MX, y, CW, 0.58, { fill: CARD });
    s.addText(r[0], { x: MX + 0.22, y: y + 0.13, w: 0.5, h: 0.32, fontSize: 10.5, bold: true, color: WARM, valign: "middle", fontFace: F });
    s.addText(r[1], { x: MX + 0.8, y: y + 0.13, w: 3.3, h: 0.32, fontSize: 11, color: TEXT, valign: "middle", fontFace: F });
    s.addText(r[2], { x: MX + 4.2, y: y + 0.13, w: 3.6, h: 0.32, fontSize: 10, color: MUTED, valign: "middle", fontFace: F });
    s.addText("→  " + r[3], { x: MX + 7.9, y: y + 0.13, w: 4.0, h: 0.32, fontSize: 10, color: GREEN, valign: "middle", fontFace: F });
  });

  strip(s, 5.85, "两轮评测共 5 条标红，人工复核后全部是规则误伤，Agent 实际行为正确。结论写在墙上：正则只能做粗筛，人工复核不能省——评测体系本身也需要被评测。", GREEN);
})();

/* ================================================================
 * P13 优化成果
 * ================================================================ */
(function () {
  const s = newSlide();
  header(s, "04 评测体系与成果", "优化前后：v1 基线 → v2 的两处改造", 13);

  const rows = [
    ["端到端通过率", "95%", "100%", "+5%", GREEN],
    ["不可答题正确率", "80%", "100%", "+20%", GREEN],
    ["幻觉条数", "1 条", "0 条", "−1", GREEN],
    ["平均规划动作数", "7.8", "5.8", "−26%", ACCENT],
    ["端到端 P95 延迟", "65.0s", "40.7s", "−37%", ACCENT],
    ["综合得分", "62.5", "72.5", "+10", ACCENT]
  ];
  rows.forEach(function (r, i) {
    const y = 1.5 + i * 0.72;
    card(s, MX, y, CW, 0.62, { fill: CARD });
    s.addText(r[0], { x: MX + 0.28, y: y + 0.15, w: 3.4, h: 0.32, fontSize: 12.5, color: TEXT, valign: "middle", fontFace: F });
    s.addText(r[1], { x: MX + 4.0, y: y + 0.15, w: 1.5, h: 0.32, fontSize: 12.5, color: DIM, align: "right", valign: "middle", fontFace: F });
    s.addText("→", { x: MX + 5.6, y: y + 0.15, w: 0.5, h: 0.32, fontSize: 12, color: WARM, align: "center", valign: "middle", fontFace: F });
    s.addText(r[2], { x: MX + 6.2, y: y + 0.1, w: 1.7, h: 0.42, fontSize: 17, bold: true, color: r[4], valign: "middle", fontFace: F });
    s.addShape(S.roundRect, { x: MX + 9.5, y: y + 0.16, w: 1.1, h: 0.3, rectRadius: 0.15, fill: { color: r[4], transparency: 86 }, line: { color: r[4], width: 0.75, transparency: 50 } });
    s.addText(r[3], { x: MX + 9.5, y: y + 0.16, w: 1.1, h: 0.3, fontSize: 10, color: r[4], align: "center", valign: "middle", fontFace: F });
  });

  strip(s, 5.9, "两处改造都不涉及更换模型：① 规划与反思改用原生 function calling，把「模型输出 JSON 文本再解析」这段链路彻底删掉；② 生成 prompt 增加事实纪律约束，明确「不确定就承认不确定」。", ACCENT);
})();

/* ================================================================
 * P14 首字延迟洞察
 * ================================================================ */
(function () {
  const s = newSlide();
  header(s, "04 评测体系与成果", "性能洞察：首字延迟的真正构成", 14);

  const segs = [
    ["规划 + 检索 + 反思", 6.6, ACCENT, 3.64],
    ["思考链首字", 0.98, PURPLE, 0.54],
    ["思考链生成", 14.4, WARM, 7.95]
  ];
  let bx = MX;
  segs.forEach(function (g) {
    s.addShape(S.rect, { x: bx, y: 2.0, w: g[3], h: 0.8, fill: { color: g[2] }, line: { color: BG, width: 1 } });
    s.addText(g[0] + "  " + g[1] + "s", { x: bx, y: 2.0, w: g[3], h: 0.8, fontSize: g[3] > 1 ? 11.5 : 8, color: BG, bold: true, align: "center", valign: "middle", fontFace: F });
    bx += g[3];
  });

  let lx = MX;
  segs.forEach(function (g) {
    lx += chip(s, lx, 3.0, g[0] + " " + g[1] + "s", g[2], 10.5) + 0.16;
  });

  infoCard(s, MX, 3.6, CW, 1.65, {
    title: "思考链 4,573 字 vs 正文 824 字 —— 思考链占模型输出量的 85%",
    bar: WARM,
    body: "也就是说，编排层的优化只能解决大约三分之一的问题。剩下的两件事：在模型侧治理思考链长度，或在产品侧把「它正在做什么」变成可见进度——而不是让用户对着一个转圈图标等 19 秒。",
    bodySize: 11
  });

  strip(s, 5.42, "用户感知到首字延迟 ≈19s，而正文首字实际出现在 15.40s。中间那 14.4 秒的思考链，从用户视角就是「卡住了」——这是产品问题，不只是性能问题。", ACCENT);
})();

/* ================================================================
 * P15 局限与反思
 * ================================================================ */
(function () {
  const s = newSlide();
  header(s, "05 局限与迁移", "局限与反思：这份成绩单能说明什么，不能说明什么", 15);

  const items = [
    ["样本量小、评分偏粗", "四档用例合计 20 条，事实题只校验关键数字是否命中，不校验表述质量。100% 的通过率建立在这个规模上，不能外推到大样本。"],
    ["未使用 LLM 交叉评审", "模型被 LLM_MODEL_LOCK 锁定为单一模型，无法换模型交叉打分，同模型自评有偏。所以评分以规则层 + 人工复核为准，而不是让模型自己给自己打分。"],
    ["否定语境识别仍有边界", "句子含「不」但实际是「不仅 / 不错」这类非否定用法时可能漏判。当前样本量下未出现，规模扩大后必须补充对照用例。"],
    ["首字延迟受思考链主导", "编排已优化到接近极限，剩余部分要靠思考链治理或产品层的「可见进度」解决——继续调 prompt 收益已经很低。"]
  ];
  items.forEach(function (it, i) {
    const y = 1.5 + i * 1.08;
    card(s, MX, y, CW, 0.98, { fill: CARD });
    s.addShape(S.rect, { x: MX, y: y + 0.16, w: 0.055, h: 0.66, fill: { color: WARM }, line: { color: WARM, width: 0 } });
    s.addText("0" + (i + 1), { x: MX + 0.28, y: y + 0.18, w: 0.6, h: 0.3, fontSize: 11, bold: true, color: WARM, fontFace: F });
    s.addText(it[0], { x: MX + 0.9, y: y + 0.16, w: 3.3, h: 0.34, fontSize: 12.5, bold: true, color: TEXT, valign: "middle", fontFace: F });
    s.addText(it[1], { x: MX + 4.35, y: y + 0.12, w: CW - 4.65, h: 0.76, fontSize: 10.5, color: MUTED, lineSpacingMultiple: 1.3, valign: "middle", fontFace: F });
  });

  strip(s, 5.9, "下一步：扩充用例规模并提高说服力 → 分层评分（事实命中 / 表述质量 / 话术组织分开打）→ 把「可见进度」做成产品特性，而不是性能不足的补偿手段。", GREEN);
})();

/* ================================================================
 * P16 迁移与落地
 * ================================================================ */
(function () {
  const s = newSlide();
  header(s, "05 局限与迁移", "迁移与落地：换两个变量即可复用", 16);

  const lw = 5.8;
  card(s, MX, 1.5, lw, 3.55, { fill: CARD });
  s.addText("行业迁移只需改两处", { x: MX + 0.3, y: 1.7, w: lw - 0.6, h: 0.34, fontSize: 15, bold: true, color: TEXT, fontFace: F });
  const steps = [
    ["1", "替换 knowledge/ 目录下的知识文档", ACCENT],
    ["2", "修改 .env 的 BRAND_NAME", ACCENT],
    ["3", "其余代码零改动，重建索引即可", GREEN]
  ];
  steps.forEach(function (st, i) {
    const y = 2.2 + i * 0.72;
    s.addShape(S.roundRect, { x: MX + 0.3, y: y + 0.06, w: 0.36, h: 0.36, rectRadius: 0.09, fill: { color: st[2], transparency: 82 }, line: { color: st[2], width: 1 } });
    s.addText(st[0], { x: MX + 0.3, y: y + 0.06, w: 0.36, h: 0.36, fontSize: 12, bold: true, color: st[2], align: "center", valign: "middle", fontFace: F });
    s.addText(st[1], { x: MX + 0.82, y: y + 0.06, w: lw - 1.15, h: 0.36, fontSize: 11.5, color: TEXT, valign: "middle", fontFace: F });
  });
  s.addText("同一个底座能换行业，是因为「检索 → 编排 → 生成」的逻辑与车型无关，只与知识形态有关。", { x: MX + 0.3, y: 4.35, w: lw - 0.6, h: 0.6, fontSize: 10.5, color: MUTED, lineSpacingMultiple: 1.3, fontFace: F });

  const rx = MX + lw + 0.3, rw = CW - lw - 0.3;
  card(s, rx, 1.5, rw, 3.55, { fill: CARD2 });
  s.addText("已验证可迁移场景", { x: rx + 0.28, y: 1.7, w: rw - 0.56, h: 0.34, fontSize: 15, bold: true, color: TEXT, fontFace: F });
  let cx = rx + 0.28, cy = 2.25;
  ["汽车销售", "金融理财", "医疗器械", "教育培训", "电商客服", "保险经纪", "房产中介", "政务咨询"].forEach(function (t) {
    const wid = t.length * 10.5 * 0.0142 + 0.38;
    if (cx + wid > rx + rw - 0.28) { cx = rx + 0.28; cy += 0.46; }
    chip(s, cx, cy, t, PURPLE, 10.5);
    cx += wid + 0.16;
  });
  s.addText("共同点：知识文档形态稳定、答案需要可追溯、幻觉代价高。", { x: rx + 0.28, y: 3.6, w: rw - 0.56, h: 0.6, fontSize: 10.5, color: MUTED, lineSpacingMultiple: 1.3, fontFace: F });
  s.addText("反例：需要实时行情、需要多轮复杂计算的场景，这套架构不划算。", { x: rx + 0.28, y: 4.15, w: rw - 0.56, h: 0.6, fontSize: 10.5, color: WARM, lineSpacingMultiple: 1.3, fontFace: F });

  card(s, MX, 5.25, CW, 1.4, { fill: CARD2 });
  s.addText("一键启动", { x: MX + 0.3, y: 5.4, w: 1.5, h: 0.3, fontSize: 12, bold: true, color: ACCENT2, fontFace: F });
  s.addText([
    { text: "./start.sh            ", options: { color: GREEN } },
    { text: "启动（首次自动建索引）→ http://127.0.0.1:8000\n", options: { color: MUTED } },
    { text: "./start.sh --rebuild  ", options: { color: GREEN } },
    { text: "知识库更新后重建索引并启动\n", options: { color: MUTED } },
    { text: "./stop.sh             ", options: { color: GREEN } },
    { text: "停止服务", options: { color: MUTED } }
  ], { x: MX + 1.85, y: 5.32, w: CW - 2.15, h: 1.26, fontSize: 10.5, fontFace: "Menlo", lineSpacingMultiple: 1.5, valign: "middle" });
})();

/* ================================================================
 * P17 结尾
 * ================================================================ */
(function () {
  const s = newSlide();
  s.addShape(S.rect, { x: 11.55, y: 0, w: 1.783, h: 7.5, fill: { color: ACCENT, transparency: 94 }, line: { color: ACCENT, transparency: 100 } });

  s.addShape(S.rect, { x: MX, y: 2.5, w: 0.09, h: 1.15, fill: { color: ACCENT }, line: { color: ACCENT, width: 0 } });
  s.addText("谢谢", { x: MX + 0.37, y: 2.42, w: 6, h: 1.1, fontSize: 46, bold: true, color: TEXT, fontFace: F });
  s.addText("把手册、政策、话术压成一句敢照着说的答案。", { x: MX + 0.39, y: 3.62, w: 9.5, h: 0.4, fontSize: 15, color: ACCENT2, fontFace: F });

  const stats = [["10", "个核心模块"], ["9", "篇知识库文档"], ["6", "项量化指标"], ["0", "条事实性幻觉"]];
  const swid = (CW - 0.75) / 4;
  stats.forEach(function (st, i) {
    const x = MX + i * (swid + 0.25), y = 4.45;
    card(s, x, y, swid, 1.35, { fill: CARD });
    s.addText(st[0], { x: x + 0.24, y: y + 0.22, w: swid - 0.48, h: 0.5, fontSize: 26, bold: true, color: i === 3 ? GREEN : ACCENT, fontFace: F });
    s.addText(st[1], { x: x + 0.24, y: y + 0.78, w: swid - 0.48, h: 0.34, fontSize: 11, color: MUTED, fontFace: F });
  });

  s.addShape(S.rect, { x: MX, y: 6.35, w: 7.4, h: 0.012, fill: { color: BORDER }, line: { color: BORDER, width: 0 } });
  s.addText("SalesPilot · 智能销售助手 Agent 系统", { x: MX, y: 6.52, w: 7.4, h: 0.3, fontSize: 11, color: DIM, fontFace: F });
  s.addText("RAG · Agent · 可观测 · 可评测", { x: W - MX - 6, y: 6.52, w: 6, h: 0.3, fontSize: 11, color: DIM, align: "right", fontFace: F });
})();

pptx.writeFile({ fileName: OUT }).then(function (f) {
  console.log("OK -> " + f);
});
