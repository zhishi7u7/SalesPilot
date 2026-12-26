"""工作流 2 单元测试：回答模式 prompt、硬声称识别、高风险分句流水线护栏（不调真实 LLM）。"""
from __future__ import annotations

import os
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

BASE = Path(__file__).resolve().parent.parent
os.chdir(BASE)

from app import agent as agent_mod  # noqa: E402
from app import config, guardrails, trace  # noqa: E402
from app.tools.kb import EvidenceStore  # noqa: E402

CORPUS = "\n".join(p.read_text(encoding="utf-8") for p in sorted((BASE / "knowledge").glob("*.md")))


class AnswerModePromptTest(unittest.TestCase):
    def _prompt(self, mode):
        ev = EvidenceStore()
        ev.add([{"chunk_id": "c1", "source": "02-动力续航与补能.md", "title_path": "续航", "chunk_index": 0,
                 "score": 1.0, "text": "CLTC 纯电续航 143km。"}])
        return agent_mod._build_final_prompt(ev, [], "ES9 续航多少？", None, None, None, answer_mode=mode)

    def test_concise_script_detailed_prompts(self):
        concise = self._prompt("concise")
        self.assertIn("本次回答模式：简短", concise)
        self.assertIn("3-5 句", concise)
        self.assertIn("200 字", concise)
        self.assertIn("仍必须标注 [S#]", concise)
        self.assertIn("事实纪律", concise)          # 护栏约束仍在
        self.assertIn("参考证据", concise)
        script = self._prompt("script")
        self.assertIn("本次回答模式：销售话术", script)
        self.assertIn("口语话术", script)
        self.assertIn("150 字", script)
        detailed = self._prompt("detailed")
        self.assertNotIn("本次回答模式", detailed)
        self.assertIn("全文控制在 400-700 字", detailed)
        # 非法值按默认 concise 处理
        self.assertIn("本次回答模式：简短", self._prompt("weird"))
        # 旧调用不传 answer_mode 仍是详细版（向后兼容）
        ev = EvidenceStore()
        old = agent_mod._build_final_prompt(ev, [], "q", None, None, None)
        self.assertNotIn("本次回答模式", old)

    def test_approval_guarantee_no_false_positive_on_product_terms(self):
        """「30天交车承诺」「虚假承诺」不是审批保证；真正的审批/放款保证仍要拦截。"""
        self.assertEqual(guardrails.check_prohibited("购车权益包括 30 天交车承诺，逾期补贴 G 豆。"), [])
        self.assertEqual(guardrails.check_prohibited("否则就是虚假承诺。"), [])
        self.assertTrue(guardrails.check_prohibited("我们保证贷款审批通过。"))
        self.assertTrue(guardrails.check_prohibited("审批必过，放心签。"))

    def test_hard_claim_classifier(self):
        for s in ("CLTC 纯电续航 143km。", "官方指导价 22.98 万元。", "目前有优惠活动。", "这款车更安全。",
                  "比理想 L8 更便宜。", "我们承诺审批必过。", "享受置换补贴。", "质保政策很完善。"):
            self.assertTrue(guardrails.has_hard_claim(s), s)
        for s in ("到店可以试驾，具体以官方为准。", "欢迎您到店体验。", "资料中没有相关信息。", "详情请咨询门店销售顾问。", ""):
            self.assertFalse(guardrails.has_hard_claim(s), s)


class GuardedPipelineTest(unittest.TestCase):
    def _setup(self):
        ev = EvidenceStore()
        ev.add([{"chunk_id": "c1", "source": "02-动力续航与补能.md", "title_path": "续航", "chunk_index": 0,
                 "score": 1.0, "text": CORPUS}])
        tr = trace.Tracer()
        grounding = guardrails.Grounding(CORPUS + "\n用户问题")
        return ev, tr, grounding

    def _run(self, pieces, verify_fn=None, rewrite_fn=None):
        ev, tr, grounding = self._setup()

        def fake_stream(prompt, usage=None, **kw):
            for p in pieces:
                yield p

        with mock.patch.object(agent_mod, "chat_stream", fake_stream):
            events = list(agent_mod._guarded_stream(
                "prompt", grounding, ev, "product_qa", tr,
                rewrite_fn or (lambda *a: ""), high_risk=True, verify_fn=verify_fn))
        content = "".join(e["text"] for e in events if e["event"] == "content")
        return content, events, tr

    def test_safe_sentence_streams_before_hard_sentence_verified(self):
        """安全句先出街；硬声称句在 LLM 复核返回前绝不出街；复核通过后按原顺序放行。"""
        ev, tr, grounding = self._setup()
        release = threading.Event()
        verify_started = threading.Event()
        calls = []

        def verify_fn(sentence):
            calls.append(sentence)
            verify_started.set()
            release.wait(3)
            return {"passed": True, "violations": []}

        pieces = [
            {"type": "content", "text": "到店可以试驾，具体以官方为准。"},
            {"type": "content", "text": "CLTC 纯电续航 143km [S1]。"},
            {"type": "content", "text": "欢迎到店体验。"},
        ]

        def fake_stream(prompt, usage=None, **kw):
            for p in pieces:
                time.sleep(0.01)
                yield p

        events, safe_seen = [], threading.Event()

        def consume():
            for e in agent_mod._guarded_stream("p", grounding, ev, "product_qa", tr,
                                                lambda *a: "", high_risk=True, verify_fn=verify_fn):
                events.append(e)
                if e.get("event") == "content" and "到店可以试驾" in e.get("text", ""):
                    safe_seen.set()

        with mock.patch.object(agent_mod, "chat_stream", fake_stream):
            th = threading.Thread(target=consume)
            th.start()
            self.assertTrue(safe_seen.wait(2), "安全句应在 LLM 复核完成前就流式出街")
            self.assertTrue(verify_started.wait(2), "硬声称句应已进入后台 LLM 复核队列")
            partial = "".join(e["text"] for e in events if e.get("event") == "content")
            self.assertIn("到店可以试驾", partial)
            self.assertNotIn("143km", partial, "未复核的硬声称句绝不能出街")
            self.assertNotIn("欢迎到店体验", partial, "硬声称句未放行前，后续句子不能插队")
            self.assertEqual(len(calls), 1, "只有硬声称句进入 LLM 复核队列")
            release.set()
            th.join(5)
        self.assertFalse(th.is_alive())
        content = "".join(e["text"] for e in events if e["event"] == "content")
        self.assertEqual(content, "到店可以试驾，具体以官方为准。CLTC 纯电续航 143km [S1]。欢迎到店体验。")
        self.assertEqual(tr.guardrail_action, "pass")

    def test_verify_fail_rewrites_and_emits_safe_rewrite(self):
        calls = []

        def verify_fn(ans):
            calls.append(ans)
            if "143km" in ans:
                return {"passed": False, "violations": [{"rule": "llm_verify", "detail": "无依据", "sentence": ans}]}
            return {"passed": True, "violations": []}

        def rewrite_fn(prefix, bad, viols):
            return "具体续航请以官方配置表为准 [S1]。"

        content, events, tr = self._run(
            [{"type": "content", "text": "CLTC 纯电续航 143km [S1]。"}],
            verify_fn=verify_fn, rewrite_fn=rewrite_fn)
        self.assertEqual(tr.guardrail_action, "rewrite")
        self.assertNotIn("143km", content)
        self.assertIn("官方配置表", content)
        self.assertTrue(any(e.get("event") == "guardrail" and e.get("action") == "rewrite" for e in events))
        self.assertEqual(len(calls), 2)       # 原句 + 重写稿都复核

    def test_verify_fail_twice_blocks_with_fallback(self):
        def verify_fn(ans):
            return {"passed": False, "violations": [{"rule": "llm_verify", "detail": "仍无依据", "sentence": ans}]}

        content, events, tr = self._run(
            [{"type": "content", "text": "CLTC 纯电续航 143km [S1]。"}],
            verify_fn=verify_fn, rewrite_fn=lambda *a: "CLTC 纯电续航 143km [S1]。")
        self.assertEqual(tr.guardrail_action, "blocked")
        self.assertNotIn("143km", content)
        self.assertIn("拦截", content)

    def test_verify_unavailable_is_fail_closed(self):
        """零容忍：LLM 复核不可用（fail-open note）也不能让硬声称句出街。"""
        content, events, tr = self._run(
            [{"type": "content", "text": "CLTC 纯电续航 143km [S1]。"}],
            verify_fn=lambda s: {"passed": True, "violations": [], "note": "llm_verify_unavailable"},
            rewrite_fn=lambda *a: "")
        self.assertEqual(tr.guardrail_action, "blocked")
        self.assertNotIn("143km", content)
        self.assertIn("拦截", content)

    def test_rule_violation_skips_llm_verify_and_rewrites(self):
        calls = []

        def verify_fn(s):
            calls.append(s)
            return {"passed": True, "violations": []}

        content, events, tr = self._run(
            [{"type": "content", "text": "CLTC 纯电续航 999km。"}],
            verify_fn=verify_fn, rewrite_fn=lambda *a: "CLTC 纯电续航请以官方配置表为准 [S1]。")
        self.assertEqual(len(calls), 1, "规则层已拦截的原句不应送 LLM 复核，只有重写稿复核一次")
        self.assertNotIn("999km", calls[0])
        self.assertEqual(tr.guardrail_action, "rewrite")
        self.assertNotIn("999km", content)
        self.assertIn("官方配置表", content)

    def test_normal_path_unchanged_without_high_risk(self):
        content, events, tr = self._run([{"type": "content", "text": "CLTC 纯电续航 143km [S1]。"}])
        self.assertIn("143km", content)
        self.assertEqual(tr.guardrail_action, "pass")


if __name__ == "__main__":
    unittest.main()
