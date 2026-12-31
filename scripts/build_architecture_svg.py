#!/usr/bin/env python3
"""生成 docs/architecture.svg。

分层绘制，四个带：配置与知识层 / 运行层（Agent 主链路）/ 护栏与出街 / 横切能力。
配色与前端「展台精密仪表」风格一致（暖墨底 + 琥珀铜强调 + 冷青次强调）。
改架构时改这里再跑，不要手改 SVG。
"""
from pathlib import Path

W, H = 1400, 920
BG0, BG1 = "#14100C", "#0F1412"
PANEL, PANEL2 = "#1A1712", "#221C15"
LINE = "#3A322A"
FG, FG2, FG3 = "#F2EDE4", "#B9AFA0", "#8A8175"
COPPER, COPPER_D = "#E08A3C", "#B96A24"
TEAL, GREEN, VIOLET = "#6FB3C4", "#4FB268", "#B98CE0"

out: list[str] = []
A = out.append


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def text(x, y, s, size=12, fill=FG, weight="400", anchor="start", opacity=None):
    op = f' opacity="{opacity}"' if opacity is not None else ""
    A(f'<text x="{x}" y="{y}" fill="{fill}" font-size="{size}" font-weight="{weight}" '
      f'text-anchor="{anchor}"{op}>{esc(s)}</text>')


def box(x, y, w, h, title, lines=(), accent=COPPER, fill=PANEL, r=10, tsize=13, center=False):
    A(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}" '
      f'stroke="{accent}" stroke-width="1.3"/>')
    if center:
        # 单行内容：水平垂直都居中
        text(x + w / 2, y + h / 2 + 4.5, lines[0], tsize, accent if not title else FG,
             "500", "middle")
        return
    ty = y + 24
    text(x + 14, ty, title, tsize, accent, "600")
    for i, ln in enumerate(lines):
        text(x + 14, ty + 19 + i * 15, ln, 10.5, FG3)
    return ty


def layer(y, h, tag, tag_color=COPPER):
    """带左侧标签的整层容器。"""
    A(f'<rect x="40" y="{y}" width="1320" height="{h}" rx="14" fill="{PANEL}" '
      f'stroke="{LINE}" stroke-width="1"/>')
    A(f'<rect x="40" y="{y}" width="4" height="{h}" rx="2" fill="{tag_color}"/>')
    text(58, y + 24, tag, 12, tag_color, "700")


def arrow(x1, y1, x2, y2, color=FG3, w=1.5):
    A(f'<path d="M {x1} {y1} L {x2} {y2}" stroke="{color}" stroke-width="{w}" '
      f'fill="none" marker-end="url(#a{color[1:]})"/>')


def down(x, y1, y2, color=FG3):
    arrow(x, y1, x, y2, color, 1.6)


A(f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
  f'font-family="-apple-system, \'PingFang SC\', \'Microsoft YaHei\', sans-serif">')
A('<defs>')
for c in (FG3, COPPER, TEAL, GREEN, VIOLET):
    A(f'<marker id="a{c[1:]}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
      f'markerHeight="7" orient="auto-start-reverse">'
      f'<path d="M 0 0 L 10 5 L 0 10 z" fill="{c}"/></marker>')
A(f'<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">'
  f'<stop offset="0" stop-color="{BG0}"/><stop offset="1" stop-color="{BG1}"/></linearGradient>')
A('<linearGradient id="rule" x1="0" y1="0" x2="1" y2="0">'
  f'<stop offset="0" stop-color="{COPPER}"/><stop offset="1" stop-color="{COPPER_D}"/></linearGradient>')
A('</defs>')
A(f'<rect width="{W}" height="{H}" fill="url(#bg)"/>')

# ---------- 标题 ----------
text(40, 48, "SalesPilot · 可信销售 Agent 架构（v4）", 25, FG, "700")
text(40, 74, "单 Agent 有界循环 · 工具调用 × 模型外护栏 × 可回归评测 · 车型包配置化多车型泛化",
     13, FG3)
A('<rect x="40" y="88" width="118" height="3" rx="1.5" fill="url(#rule)"/>')

# ---------- 层 1：配置与知识 ----------
layer(104, 152, "① 配置与知识层")
box(64, 140, 312, 100, "车型包 packs/<id>",
    ("品牌口径 / 知识目录 / 报价版本 / 权益", "护栏词表 / 路由词表 / prompt 口径", "切换即换车型，评测按包分组"),
    COPPER, PANEL2)
box(392, 140, 312, 100, "内置知识库 knowledge/",
    ("结构化切块：short/qa/markdown/table/prose", "Chroma 向量 + BM25 混合 → RRF 融合", "每块前置标题面包屑"),
    TEAL, PANEL2)
box(720, 140, 312, 100, "团队资料上传（资料模式）",
    ("docx / md / txt / csv 解析入库", "独立集合 + 独立 BM25，严格限域", "每份资料独立 meta.json，原子写"),
    GREEN, PANEL2)
box(1048, 140, 312, 100, "运行配置 .env",
    ("模型端点 / 检索通道 / 护栏开关", "EMBED_PROVIDER、GUARD_LLM_VERIFY", "密钥只从环境变量读取"),
    VIOLET, PANEL2)

# ---------- 层 2：运行层 ----------
layer(288, 292, "② 运行层 · 单 Agent 有界循环（≤2 轮）")
box(66, 372, 132, 76, "用户提问", ("一线销售 / 客户", "多轮 + 客户画像"), FG, PANEL2)
arrow(200, 410, 224, 410)
box(228, 366, 176, 88, "Router 路由", ("规则优先 · 5 类意图", "注入 / 越界检测", "缺参反问"), COPPER, PANEL2)
arrow(406, 410, 428, 410, COPPER)
for i, (t, c) in enumerate([("寒暄 / 范围外 → 直接回复", FG3),
                            ("报价 / 金融 → quote_calc", GREEN),
                            ("产品问答 / 竞品对比 → kb_search", TEAL)]):
    box(432, 320 + i * 52, 196, 44, "", (t,), c, PANEL2, 8, 12, center=True)
arrow(624, 410, 646, 410, COPPER)
for i, (t, s, c) in enumerate([
        ("kb_search", "结构化证据 [S#] · 去重限额", TEAL),
        ("quote_calc", "确定性报价 · 缺参反问", GREEN),
        ("web_search", "可选 · 未配置自动降级", FG3),
        ("customer_note", "槽位笔记 · 冲突留历史", VIOLET)]):
    box(650, 320 + i * 60, 206, 52, t, (s,), c, PANEL2, 8, 12)
arrow(858, 410, 880, 410, COPPER)
box(884, 372, 176, 76, "Reflection", ("关键点覆盖 rubric", "最多一轮 · 高风险无证据强制补检索"), VIOLET, PANEL2)
arrow(1062, 410, 1084, 410, COPPER)
box(1088, 372, 178, 76, "生成", ("带证据 [S#] 出稿", "证据预算 · 客户画像 · 历史"), COPPER, PANEL2)
arrow(1268, 410, 1286, 410, COPPER)
box(1290, 372, 68, 76, "护栏", ("详见 ③",), COPPER, PANEL2, 8, 12)

# ---------- 层 3：护栏与出街 ----------
layer(608, 142, "③ 输出护栏与出街（护栏在模型之外，全部是代码）")
box(66, 640, 300, 92, "规则层护栏", ("数字溯源 · 价格越权 · 工况前缀", "违禁承诺 · 引用覆盖 · 口径越界"), COPPER, PANEL2)
arrow(368, 686, 392, 686, COPPER)
box(396, 640, 322, 92, "分句流水线 + LLM 复核", ("安全句即时出街，硬声称句后台复核", "违规重写一次 → 仍不过安全兜底", "复核不可用时 fail-closed"), COPPER, PANEL2)
arrow(720, 686, 744, 686, COPPER)
box(748, 640, 250, 92, "SSE 流式出街", ("按句缓冲 · 通过即放行", "首字延迟 P95 12.8s"), GREEN, PANEL2)
arrow(1000, 686, 1024, 686, GREEN)
box(1028, 640, 326, 92, "前端工作区", ("路由 / 反思 / 护栏 / 引用全透明", "登录注册 · 会话隔离 · 管理面板"), GREEN, PANEL2)

# ---------- 层 4：横切能力 ----------
layer(778, 106, "④ 横切能力")
box(66, 808, 306, 62, "账号权限与审计", ("admin / sales · 改密 · 吊销 · 限流", "会话 / 画像 / 轨迹按账号隔离"), TEAL, PANEL2, 8, 12)
box(392, 808, 306, 62, "Trace Store", ("router/plan/tool/reflection/gen", "耗时 · token · 护栏判定逐 span 落库"), TEAL, PANEL2, 8, 12)
box(718, 808, 306, 62, "Eval v4 · 152 条", ("ES9 80 + 未见题 12 + 演示包 48", "多轮对抗 12 · 第二模型盲评"), VIOLET, PANEL2, 8, 12)
box(1044, 808, 310, 62, "回归门禁", ("退化容差 3pt · 幻觉/越权零容忍", "基线只存 summary + commit 溯源"), VIOLET, PANEL2, 8, 12)

# ---------- 底注 ----------
text(40, 902, "定位：Grounded（有据）· Actionable（会算 / 会记）· Guarded（守纪律）· Measurable（可度量）",
     11.5, FG3)
A('</svg>')

out_path = Path(__file__).resolve().parent.parent / "docs" / "architecture.svg"
out_path.write_text("\n".join(out), encoding="utf-8")
print(f"written {out_path} ({out_path.stat().st_size} bytes)")
