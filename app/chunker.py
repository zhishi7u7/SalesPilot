"""结构化切块：按文档形态路由策略，并给每块补上标题上下文。

为什么不能只用固定长度滑窗
--------------------------
固定 400 字 + 80 字重叠在本项目语料上实测（9 篇知识库 + 1 份上传资料，61 块 / 17,742 字）：

1. **84% 的块拿不到任何标题上下文**。标题在文档里只出现一次，固定滑窗切出来的后续块
   根本不知道自己在讲哪一节。后果是检索「交付流程」时，块里只有流程条目、没有
   「交付流程」这四个字，BM25 直接漏掉——而这偏偏是本项目的核心场景：客户的问法
   往往就是章节名。
2. **overlap 造成 23% 的重复**（4,028 / 17,742 字）。索引膨胀，同一段内容在多块里命中，
   top-k 名额被浪费掉。

顺带记一个反直觉的观测：**这批 md 文档并没有标题被腰斩**（0 / 76），因为 md 每行都短，
旧切块器"找最近的换行"总能落在行边界上。但这是运气——换成整段不换行的 txt / OCR 稿，
同一套逻辑就会把句子劈成两半。

策略路由
--------
`route()` 先给文档体检，再按形态选切法：

| 形态 | 判定 | 切法 |
| --- | --- | --- |
| short | 总长 ≤ SHORT_MAX | 不切，整篇一块 |
| qa | 问答对 ≥ 3 且不少于标题数 | 按 Q/A 对切，一问一答成块 |
| markdown | 标题 ≥ 2 | 按标题切；同父短节合并、超长节按段落再分；**每块前置标题面包屑** |
| table | 表格行占比 ≥ 0.4 | 表格整体保留，超长表按行分批并重复表头 |
| prose | 兜底 | 段落优先，在句末标点处合并到目标长度 |

任何策略产出的块都带 `path`（标题路径），渲染成 `【父级 > 本节】` 前缀一起入库。
面包屑参与 BM25 索引，于是"这一块属于哪一节"从隐含信息变成了可检索信号。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app import config

# ---------- 参数 ----------
# 不按固定长度切了，这几个值只做上限/下限约束。
# MAX_CHARS 取 config.CHUNK_SIZE（默认 500）：实测该值对召回敏感，
# 400 会让长章节被拆碎（命中@5 从 11/15 掉到 9/15），500 是当前最优。
MAX_CHARS = int(getattr(config, "CHUNK_SIZE", 500) or 500)
MIN_CHARS = 140       # 单块下限：低于它就尝试与同父相邻块合并，避免碎片化
SHORT_MAX = 600       # 整篇短于这个值就不切

TABLE_MAX = 800       # 表格块放宽上限：为了不把表拆散，容忍它比普通块大
HARD_OVERLAP = 40     # 仅兜底硬切时使用的重叠量（旧实现是 80，且对所有块都用）

# ---------- 结构识别 ----------
_HEAD = re.compile(r"^(#{1,6})\s*(.+?)\s*$")
_TABLE_ROW = re.compile(r"^\s*\|")
_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.、)])\s+")
# 问答标记：**Q1：** / Q1: / 问： / **问题：** 与 A：/ 答：/ 答案：
_QA_Q = re.compile(r"^\s*(?:\*\*)?\s*(?:Q\s*\d*\s*[：:.、]|问\s*[：:]|问题\s*[：:])")

# Markdown 表格分隔行：整行只由 | - : 空格组成，且至少含一个 -
_TABLE_SEP_CHARS = re.compile(r"^[\s|:\-]+$")


def _is_table_sep(line: str) -> bool:
    s = line.strip()
    return bool(s) and "-" in s and bool(_TABLE_SEP_CHARS.match(s))


@dataclass
class Chunk:
    """一个切块。text 是最终入库文本（含面包屑），body 是不含面包屑的正文。"""
    text: str
    body: str
    path: str = ""            # 标题路径，如 "三、版本配置与价格 > 定金膨胀"
    index: int = 0
    strategy: str = ""
    meta: dict = field(default_factory=dict)


# ---------------- 文档体检 ----------------

def profile(text: str) -> dict:
    """给文档做体检，用于策略路由。"""
    lines = text.split("\n")
    nonblank = [line for line in lines if line.strip()]
    paras = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    n = max(len(nonblank), 1)
    return {
        "chars": len(text),
        "head_count": sum(1 for line in lines if _HEAD.match(line)),
        "table_rows": sum(1 for line in lines if _TABLE_ROW.match(line)),
        "table_ratio": sum(1 for line in lines if _TABLE_ROW.match(line)) / n,
        "qa_count": sum(1 for line in lines if _QA_Q.match(line)),
        "para_count": len(paras),
        "avg_para": round(sum(len(p) for p in paras) / max(len(paras), 1)),
    }


def route(text: str) -> str:
    """选切块策略。判定顺序：短文档 > 问答 > 有标题 > 表格 > 段落。"""
    p = profile(text)
    if p["chars"] <= SHORT_MAX:
        return "short"
    if p["qa_count"] >= 3 and p["qa_count"] >= p["head_count"]:
        return "qa"
    if p["head_count"] >= 2:
        return "markdown"
    if p["table_ratio"] >= 0.4:
        return "table"
    return "prose"


# ---------------- 通用工具 ----------------

def _parent_of(path: str) -> str:
    """取上一级路径。'a > b' → 'a'；'a' → ''（顶层没有共同父级）。"""
    return path.rsplit(" > ", 1)[0] if " > " in path else ""


def _render(body: str, path: str) -> str:
    """面包屑 + 正文。面包屑参与索引，让章节归属变成可检索信号。"""
    body = body.strip()
    return f"【{path}】\n{body}" if path else body


def _paragraph_blocks(text: str) -> list[str]:
    """切成不可再分的最小单元：段落 / 整张表 / 整段列表。

    表格和列表必须整体保留——把一张表按行拆开，任何一块单独看都失去意义。
    """
    blocks: list[str] = []
    buf: list[str] = []
    mode: str | None = None
    for line in text.split("\n"):
        s = line.strip()
        if not s:
            if buf:
                blocks.append("\n".join(buf))
                buf = []
            mode = None
            continue
        cur = ("table" if _TABLE_ROW.match(line)
               else "list" if _LIST_ITEM.match(line)
               else "text")
        if mode and cur != mode and buf:
            blocks.append("\n".join(buf))
            buf = []
        buf.append(line)
        mode = cur
    if buf:
        blocks.append("\n".join(buf))
    return [b for b in blocks if b.strip()]


def _hard_wrap(text: str, limit: int) -> list[str]:
    """兜底硬切：只在句末标点 / 换行处断开。

    只对"单个段落本身超过上限"的极端情况使用（超长表格、无空行的长文）。
    """
    out, start, n = [], 0, len(text)
    while start < n:
        end = min(start + limit, n)
        if end < n:
            seg = text[start:end]
            cut = max(seg.rfind("。"), seg.rfind("！"), seg.rfind("？"),
                      seg.rfind("\n"), seg.rfind("；"))
            if cut > limit // 2:
                end = start + cut + 1
        piece = text[start:end].strip()
        if piece:
            out.append(piece)
        if end >= n:
            break
        start = max(end - HARD_OVERLAP, start + 1)
    return out


def _split_long(content: str, limit: int = MAX_CHARS) -> list[str]:
    """把一段长内容按最小单元（段落/表格/列表）贪心合并到 limit。"""
    blocks = _paragraph_blocks(content)
    out: list[str] = []
    buf = ""
    for b in blocks:
        # 表格单独放宽：宁可这一块大一点，也别把表拆了
        cap = TABLE_MAX if _TABLE_ROW.match(b.split("\n")[0]) else limit
        if buf and len(buf) + len(b) + 2 > cap:
            out.append(buf)
            buf = b
        else:
            buf = f"{buf}\n\n{b}" if buf else b
    if buf:
        out.append(buf)

    final: list[str] = []
    for c in out:
        if len(c) <= max(limit, TABLE_MAX) * 1.2:
            final.append(c)
        else:
            final.extend(_hard_wrap(c, limit))
    return final


def _merge_short(pairs: list[tuple[str, str]],
                 min_chars: int = MIN_CHARS,
                 max_chars: int = MAX_CHARS) -> list[tuple[str, str]]:
    """把过短的块与同父级的相邻块合并，避免碎片占满 top-k。

    只有共同父级非空时才合并——否则合并出来的块跨越两个不相关章节，
    面包屑反而变成误导。
    """
    out: list[tuple[str, str]] = []
    for body, path in pairs:
        if out:
            pbody, ppath = out[-1]
            parent = _parent_of(ppath)
            if (parent and parent == _parent_of(path)
                    and (len(pbody) < min_chars or len(body) < min_chars)
                    and len(pbody) + len(body) + 2 <= max_chars):
                out[-1] = (f"{pbody}\n\n{body}", parent)
                continue
        out.append((body, path))
    return out


# ---------------- 各策略实现 ----------------

def _parse_sections(text: str) -> list[tuple[str, str]]:
    """按标题切片，返回 [(标题路径, 该节正文)]。

    每个标题开启一个新节，直到出现下一个任意层级的标题为止（扁平切分）。
    H1 不进路径：它通常就是文档标题，而文档名已经由 source 元数据承载了。
    """
    stack: list[tuple[int, str]] = []
    sections: list[tuple[str, list[str]]] = []
    cur_path, cur_lines = "", []

    def flush():
        if cur_lines and "".join(cur_lines).strip():
            sections.append((cur_path, list(cur_lines)))

    for line in text.split("\n"):
        m = _HEAD.match(line)
        if not m:
            cur_lines.append(line)
            continue
        flush()
        cur_lines = []
        level, title = len(m.group(1)), m.group(2).strip()
        stack = [(lv, t) for lv, t in stack if lv < level]
        if level >= 2:
            stack.append((level, title))
        cur_path = " > ".join(t for _, t in stack)
    flush()

    return [(path, "\n".join(lines).strip()) for path, lines in sections]


def _split_markdown(text: str, limit: int = MAX_CHARS) -> list[tuple[str, str]]:
    """按标题切；超长节按段落再分；同父短节合并。"""
    pairs: list[tuple[str, str]] = []
    for path, content in _parse_sections(text):
        if len(content) <= limit:
            pairs.append((content, path))
        else:
            for sub in _split_long(content, limit):
                pairs.append((sub, path))
    return _merge_short(pairs, max_chars=limit)


def _split_qa(text: str, limit: int = MAX_CHARS) -> list[tuple[str, str]]:
    """按 Q/A 对切：一问一答成块，章节标题进面包屑。

    FAQ 类文档里，客户问法几乎就是 Q 的原话，块边界对齐到问答对后命中率最高。
    """
    pairs: list[tuple[str, str]] = []
    for path, content in _parse_sections(text):
        cur: list[str] = []
        for line in content.split("\n"):
            if _QA_Q.match(line) and cur and "".join(cur).strip():
                pairs.append(("\n".join(cur).strip(), path))
                cur = []
            cur.append(line)
        if cur and "".join(cur).strip():
            pairs.append(("\n".join(cur).strip(), path))

    # 单个问答对超长（答案很长）→ 按段落再分
    expanded: list[tuple[str, str]] = []
    for body, path in pairs:
        if len(body) <= limit:
            expanded.append((body, path))
        else:
            expanded.extend((sub, path) for sub in _split_long(body, limit))
    return _merge_short(expanded, max_chars=limit)


def _split_table(text: str, limit: int = MAX_CHARS) -> list[tuple[str, str]]:
    """表格型文档：整张表成块；超长表按行分批，每批都重复表头。"""
    groups: list[list[str]] = []
    cur: list[str] = []
    for line in text.split("\n"):
        if _TABLE_ROW.match(line):
            cur.append(line)
        else:
            if cur:
                groups.append(cur)
                cur = []
            if line.strip():
                groups.append([line])
    if cur:
        groups.append(cur)

    out: list[tuple[str, str]] = []
    for g in groups:
        body = "\n".join(g).strip()
        if not body:
            continue
        is_table = len(g) >= 2 and _TABLE_ROW.match(g[0]) and _is_table_sep(g[1])
        if len(body) <= TABLE_MAX or not is_table:
            out.extend((b, "") for b in (([body] if len(body) <= TABLE_MAX else _hard_wrap(body, limit))))
            continue
        header, rows = g[:2], g[2:]
        buf: list[str] = []
        for r in rows:
            buf.append(r)
            if len("\n".join(header + buf)) > limit and len(buf) > 1:
                out.append(("\n".join(header + buf[:-1]), ""))
                buf = [r]
        if buf:
            out.append(("\n".join(header + buf), ""))
    return out


def _split_prose(text: str, limit: int = MAX_CHARS) -> list[tuple[str, str]]:
    """无标题的纯文本：段落优先，按句末标点合并到目标长度。"""
    return [(b, "") for b in _split_long(text, limit)]


# ---------------- 入口 ----------------

def chunk_document(text: str,
                   max_chars: int = MAX_CHARS,
                   strategy: str | None = None) -> list[Chunk]:
    """把文档切成带上下文的块。strategy 为空时自动路由。

    上限通过参数贯穿各策略，不写全局——服务是多线程的，改全局会串数据。
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        return []

    limit = max(120, int(max_chars or MAX_CHARS))
    mode = strategy or route(text)
    if mode == "short":
        pairs = [(text, "")]
    elif mode == "qa":
        pairs = _split_qa(text, limit)
    elif mode == "markdown":
        pairs = _split_markdown(text, limit)
    elif mode == "table":
        pairs = _split_table(text, limit)
    else:
        pairs = _split_prose(text, limit)

    chunks: list[Chunk] = []
    for body, path in pairs:
        body = body.strip()
        if not body:
            continue
        chunks.append(Chunk(text=_render(body, path), body=body, path=path,
                            index=len(chunks), strategy=mode))
    return chunks


def chunk_text(text: str, chunk_size: int | None = None) -> list[str]:
    """向后兼容旧签名：只返回文本列表（含面包屑）。

    旧实现的第二个参数是 overlap，结构化切块不再需要字符级重叠，这里忽略它。
    """
    return [c.text for c in chunk_document(text, max_chars=chunk_size or MAX_CHARS)]


def chunk_stats(text: str) -> dict:
    """切块结果的体检数据，供诊断与前端展示。"""
    chunks = chunk_document(text)
    p = profile(text)
    return {
        "strategy": route(text),
        "chars": p["chars"],
        "chunks": len(chunks),
        "avg_len": round(sum(len(c.text) for c in chunks) / max(len(chunks), 1)),
        "min_len": min((len(c.text) for c in chunks), default=0),
        "max_len": max((len(c.text) for c in chunks), default=0),
        "with_path": sum(1 for c in chunks if c.path),
        "paths": sorted({c.path for c in chunks if c.path}),
    }
