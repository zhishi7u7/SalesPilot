"""文档解析：把上传的 Word / Markdown / 文本文件转成纯文本。

设计取舍
--------
.docx 本质是一个 zip 包，正文在 word/document.xml 里。这里用标准库 zipfile + XML 解析，
**不引入 python-docx 依赖**——少一个依赖就少一个安装失败的可能，且我们只需要取文本，
不需要读写样式。

支持：.docx / .md / .markdown / .txt / .csv
不支持：.doc（97-2003 二进制 OLE 格式），会给出明确提示要求另存为 .docx
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from pathlib import Path

# Word 命名空间
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # .doc 旧格式文件头

SUPPORTED_EXTS = {".docx", ".md", ".markdown", ".txt", ".csv"}


class ParseError(Exception):
    """解析失败（带用户可读的原因）。"""


def _xml_text(el) -> str:
    """提取一个段落/单元格内的全部文本节点，处理制表符与换行。"""
    parts: list[str] = []
    for node in el.iter():
        tag = node.tag
        if tag == f"{_W}t":
            parts.append(node.text or "")
        elif tag == f"{_W}tab":
            parts.append("\t")
        elif tag in (f"{_W}br", f"{_W}cr"):
            parts.append("\n")
    return "".join(parts)


def _parse_docx(data: bytes) -> str:
    """解析 .docx：段落转行、表格转 Markdown 管道表。"""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ParseError("文件不是有效的 .docx（可能是被改名的 .doc 或其他格式）") from e

    with zf:
        try:
            raw = zf.read("word/document.xml")
        except KeyError as e:
            raise ParseError("这个 .docx 里找不到正文（可能文件损坏）") from e

    from xml.etree import ElementTree as ET  # 延迟导入，保持模块轻量

    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise ParseError(f"正文 XML 解析失败: {e}") from e

    body = root.find(f"{_W}body")
    if body is None:
        raise ParseError("这个 .docx 的正文结构无法识别")

    blocks: list[str] = []

    def walk(parent):
        for child in parent:
            tag = child.tag
            if tag == f"{_W}p":
                # 段落：跳过纯空段
                txt = _xml_text(child).rstrip()
                # Word 里的分页符等会残留，统一清掉
                txt = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", txt)
                if txt.strip():
                    blocks.append(txt.strip())
            elif tag == f"{_W}tbl":
                rows: list[list[str]] = []
                for tr in child.findall(f"{_W}tr"):
                    cells = []
                    for tc in tr.findall(f"{_W}tc"):
                        cell_txt = _xml_text(tc).strip()
                        cell_txt = re.sub(r"\s+", " ", cell_txt)  # 单元格内压平换行
                        cells.append(cell_txt)
                    if any(c for c in cells):
                        rows.append(cells)
                if rows:
                    width = max(len(r) for r in rows)
                    rows = [r + [""] * (width - len(r)) for r in rows]
                    md = ["| " + " | ".join(rows[0]) + " |",
                          "| " + " | ".join(["---"] * width) + " |"]
                    md += ["| " + " | ".join(r) + " |" for r in rows[1:]]
                    blocks.append("\n".join(md))
            elif tag == f"{_W}sdt":          # 内容控件：递归进去
                walk(child)

    walk(body)
    return "\n\n".join(blocks)


def _parse_csv(data: bytes) -> str:
    text = data.decode("utf-8", errors="ignore")
    rows = list(csv.reader(io.StringIO(text)))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    md = ["| " + " | ".join(rows[0]) + " |",
          "| " + " | ".join(["---"] * width) + " |"]
    md += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(md)


def parse_bytes(filename: str, data: bytes) -> str:
    """入口：按扩展名（含内容嗅探兜底）解析为纯文本。"""
    if not data:
        raise ParseError("文件是空的")

    ext = Path(filename).suffix.lower()

    # 内容嗅探：改名文件也能救回来
    if data[:8] == OLE_SIGNATURE:
        raise ParseError(
            "这是旧版 .doc 格式（97-2003）。请用 Word 打开后「另存为」→ 选择 .docx 再上传。"
        )
    if data[:2] == b"PK" and ext != ".docx":
        ext = ".docx"

    if ext == ".docx":
        text = _parse_docx(data)
    elif ext in (".md", ".markdown", ".txt"):
        text = data.decode("utf-8", errors="ignore")
    elif ext == ".csv":
        text = _parse_csv(data)
    else:
        raise ParseError(
            f"不支持的文件类型 {ext or '（无扩展名）'}。当前支持："
            + "、".join(sorted(SUPPORTED_EXTS))
        )

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) < 10:
        raise ParseError("解析后几乎没有文字内容（可能是纯图片扫描件，需要 OCR）")
    return text
