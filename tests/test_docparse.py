"""文档解析与资料登记表单元测试（不依赖 LLM / Chroma / 工作区运行数据）。

运行：./.venv/bin/python -m unittest tests.test_docparse -v
覆盖：docx 段落与表格、旧版 .doc 嗅探、CSV 转表、空文件拒绝、资料元信息隔离与旧库迁移。
"""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

BASE = Path(__file__).resolve().parent.parent
os.chdir(BASE)

from app import docparse, docsets  # noqa: E402

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _make_docx(paragraphs: list[str], table_rows: list[list[str]] | None = None) -> bytes:
    """构造最小可用的 .docx（仅 word/document.xml）。"""
    body = []
    for p in paragraphs:
        body.append(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>")
    if table_rows:
        rows = []
        for row in table_rows:
            cells = "".join(f"<w:tc><w:p><w:r><w:t>{c}</w:t></w:r></w:p></w:tc>" for c in row)
            rows.append(f"<w:tr>{cells}</w:tr>")
        body.append(f"<w:tbl>{''.join(rows)}</w:tbl>")
    xml = f'<?xml version="1.0"?><w:document xmlns:w="{W}"><w:body>{"".join(body)}</w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


class DocParseTest(unittest.TestCase):
    def test_docx_paragraphs_and_table(self):
        data = _make_docx(["ES9 产品手册", "CLTC 纯电续航 143 公里"],
                          [["版本", "指导价"], ["Pro", "22.98 万元"], ["Max", "24.98 万元"]])
        text = docparse.parse_bytes("手册.docx", data)
        self.assertIn("ES9 产品手册", text)
        self.assertIn("| 版本 | 指导价 |", text)
        self.assertIn("| Pro | 22.98 万元 |", text)

    def test_old_doc_signature_rejected(self):
        with self.assertRaises(docparse.ParseError) as ctx:
            docparse.parse_bytes("手册.doc", docparse.OLE_SIGNATURE + b"rest")
        self.assertIn(".docx", str(ctx.exception))

    def test_empty_and_tiny_content_rejected(self):
        with self.assertRaises(docparse.ParseError):
            docparse.parse_bytes("empty.txt", b"")
        with self.assertRaises(docparse.ParseError):
            docparse.parse_bytes("tiny.txt", b"abc")

    def test_csv_to_markdown_table(self):
        data = "项目,数值\n续航,143km\n质保,8年".encode("utf-8")
        text = docparse.parse_bytes("参数.csv", data)
        self.assertIn("| 项目 | 数值 |", text)
        self.assertIn("| 续航 | 143km |", text)

    def test_zip_without_word_xml_rejected(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("other.txt", "hello world " * 10)
        with self.assertRaises(docparse.ParseError):
            docparse.parse_bytes("bad.docx", buf.getvalue())


class DocsetsRegistryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.patch_dir = mock.patch.object(docsets, "UPLOAD_DIR", self.root)
        self.patch_mig = mock.patch.object(docsets, "_MIGRATED", False)
        self.patch_dir.start()
        self.patch_mig.start()

    def tearDown(self):
        self.patch_mig.stop()
        self.patch_dir.stop()
        self.tmp.cleanup()

    def test_independent_meta_files_do_not_overwrite_each_other(self):
        """并发场景：写 A 的资料元信息不应抹掉 B 的元信息。"""
        a = {"name": "A 手册", "scope": "persist", "chunks": 3}
        b = {"name": "B 手册", "scope": "temp", "chunks": 5}
        docsets._save_meta("aaa", a)
        docsets._save_meta("bbb", b)
        reg = docsets._load_registry()
        self.assertEqual(reg["aaa"]["name"], "A 手册")
        self.assertEqual(reg["bbb"]["name"], "B 手册")
        self.assertEqual(reg["bbb"]["scope"], "temp")

    def test_update_and_delete_single_meta(self):
        docsets._save_meta("aaa", {"name": "旧名", "scope": "persist"})
        docsets._save_meta("aaa", {"name": "新名", "scope": "temp"})
        self.assertEqual(docsets.get_docset("aaa")["name"], "新名")
        # 目录不存在时 get_docset 返回 None（登记表和目录双重校验）
        (self.root / "aaa").mkdir(exist_ok=True)
        self.assertEqual(docsets.get_docset("aaa")["scope"], "temp")
        docsets._delete_meta("aaa")
        self.assertNotIn("aaa", docsets._load_registry())

    def test_legacy_registry_migrated_automatically(self):
        legacy = {"old1": {"name": "旧资料", "chunks": 7}}
        (self.root / "old1").mkdir(parents=True)
        (self.root / "registry.json").write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
        reg = docsets._load_registry()
        self.assertEqual(reg["old1"]["name"], "旧资料")
        self.assertEqual(reg["old1"]["scope"], "persist")
        self.assertTrue((self.root / "old1" / "meta.json").exists())
        self.assertTrue((self.root / "registry.json.migrated").exists())


if __name__ == "__main__":
    unittest.main()
