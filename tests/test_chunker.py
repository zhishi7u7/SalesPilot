"""结构化切块单元测试（不依赖 LLM / Chroma / 工作区运行数据）。

运行：./.venv/bin/python -m unittest tests.test_chunker -v
覆盖：五路策略路由、标题面包屑、超长表格、问答对切块、块长度上限。
"""
from __future__ import annotations

import os
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
os.chdir(BASE)

from app import chunker  # noqa: E402


class ChunkerTest(unittest.TestCase):
    def test_short_document_single_chunk(self):
        text = "这是一段很短的说明文字，不到六百字。"
        self.assertEqual(chunker.route(text), "short")
        chunks = chunker.chunk_text(text)
        self.assertEqual(len(chunks), 1)
        self.assertIn("很短的说明", chunks[0])

    def test_qa_route(self):
        lines = []
        for i in range(1, 6):
            lines.append(f"**Q{i}：这是第{i}个问题？**")
            lines.append(f"A{i}：这是第{i}个答案，内容足够长以便避开短文档分支。" * 4)
        text = "\n".join(lines) + "\n" + ("更多补充说明。" * 40)
        self.assertEqual(chunker.route(text), "qa")
        chunks = chunker.chunk_text(text)
        self.assertGreaterEqual(len(chunks), 3)

    def test_markdown_route_with_breadcrumbs(self):
        text = "\n## 一、动力\n" + ("纯电续航 143 公里，满油满电综合续航 1215 公里。" * 20)
        text += "\n## 二、质保\n" + ("三电系统终身质保需满足首任非营运车主条件。" * 20)
        text += "\n## 三、服务\n" + ("到店可试驾并核算落地费用。" * 20)
        self.assertEqual(chunker.route(text), "markdown")
        chunks = chunker.chunk_text(text)
        self.assertGreaterEqual(len(chunks), 3)
        joined = "\n".join(chunks)
        self.assertIn("一、动力", joined)
        self.assertIn("二、质保", joined)

    def test_table_route(self):
        rows = ["| 项目 | 数值 | 口径 |", "| --- | --- | --- |"]
        rows += [f"| 参数{i} | {i * 10} | CLTC |" for i in range(1, 40)]
        text = "\n".join(rows)
        self.assertEqual(chunker.route(text), "table")
        chunks = chunker.chunk_text(text)
        self.assertGreaterEqual(len(chunks), 1)
        self.assertIn("参数1", "\n".join(chunks))

    def test_prose_route(self):
        text = "这是一段没有标题也没有表格的连续叙述文字，用于测试兜底段落切分策略。" * 60
        self.assertEqual(chunker.route(text), "prose")
        chunks = chunker.chunk_text(text)
        self.assertGreaterEqual(len(chunks), 2)

    def test_profile_metrics(self):
        p = chunker.profile("# 标题\n\n段落一\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n")
        self.assertEqual(p["head_count"], 1)
        self.assertGreaterEqual(p["table_rows"], 2)
        self.assertGreaterEqual(p["para_count"], 2)

    def test_chunks_respect_max_chars(self):
        text = "\n## 章节\n" + ("参数内容详细描述。" * 200)
        chunks = chunker.chunk_text(text)
        for body in chunks:
            self.assertLessEqual(len(body), chunker.MAX_CHARS + chunker.HARD_OVERLAP + 200)


if __name__ == "__main__":
    unittest.main()
