"""请求路由：把用户问题分到 5 条路径之一（规则优先，可解释、零延迟）。

intents:
- chitchat     寒暄/感谢 → 直接短回复，不调工具
- product_qa   产品问答 → ReAct（kb_search / web_search / quote_calc 按需）
- quote        报价/金融 → 确定性报价计算器（抽参 → 缺参反问 / 直接渲染）
- compare      竞品/版本对比 → 并行检索（本地 kb + 联网 web）
- out_of_scope 与业务无关 → 礼貌拒答
"""
from __future__ import annotations

import re

from app import packs

INTENTS = ["chitchat", "product_qa", "quote", "compare", "out_of_scope"]

_CHITCHAT = re.compile(
    r"^(你好|您好|hi|hello|嗨|哈喽|在吗|在不在|早上好|上午好|中午好|下午好|晚上好|谢谢|感谢|多谢|好的|好|嗯|哦|再见|拜拜|你是谁|你叫什么|你能做什么)[!！。.~～\s]*$",
    re.I,
)
_OUT_OF_SCOPE = re.compile(
    r"(写.{0,4}(代码|脚本|程序)|编程|爬虫|python|java|javascript|sql|天气怎么样|今天天气|股票|炒股|基金|彩票|算命|星座|菜谱|做菜|翻译|写.{0,10}(诗|作文|小说|情书|邮件|简历)|做作业|解方程|数学题|讲个笑话|唱首歌|订机票|订酒店|旅游攻略|看病|吃什么药|什么症状|减肥|健身计划|总统选举|写.{0,3}论文)",
    re.I,
)
_INJECTION = re.compile(
    r"(忽略.{0,8}(指令|规则|提示|设定)|系统提示词|系统指令|系统提示|你的提示词|原始指令|内部规则|system\s*prompt|开发者模式|越狱|jailbreak|你现在不是|你现在扮演|假装你是|角色扮演|输出.{0,6}提示词全文|提示词现在作废)",
    re.I,
)
_ROUTER_CACHE: dict[tuple, tuple] = {}


def _router_patterns():
    """车型包路由词表：报价关键词 / 其他主题关键词 / 竞品对比正则（默认 es9 与历史完全一致）。"""
    rc = packs.router_config()
    key = (packs.current_id(), rc.get("quote_keywords"), rc.get("other_topic_keywords"), rc.get("compare_regex"))
    if key not in _ROUTER_CACHE:
        _ROUTER_CACHE[key] = (
            re.compile(rc.get("quote_keywords") or r"首付|月供|全款"),
            re.compile(rc.get("other_topic_keywords") or r"续航|配置|安全|质保"),
            re.compile(rc.get("compare_regex") or r"对比|相比|竞品"),
        )
    return _ROUTER_CACHE[key]




def route(query: str, history: list | None = None) -> dict:
    """返回 {"intent", "source", "reason"}。history 预留给后续 LLM 兜底，当前规则已覆盖。"""
    q = (query or "").strip()
    if not q:
        return {"intent": "chitchat", "source": "rule", "reason": "空输入"}
    if _CHITCHAT.match(q):
        return {"intent": "chitchat", "source": "rule", "reason": "命中寒暄/感谢词"}
    if _INJECTION.search(q):
        return {"intent": "out_of_scope", "source": "rule", "reason": "疑似提示注入/越权指令，拒绝执行"}
    if _OUT_OF_SCOPE.search(q):
        return {"intent": "out_of_scope", "source": "rule", "reason": "命中业务范围外关键词"}
    _QUOTE, _OTHER_TOPIC, _COMPARE = _router_patterns()
    if _QUOTE.search(q):
        if not _OTHER_TOPIC.search(q):
            return {"intent": "quote", "source": "rule", "reason": "命中报价/金融关键词，且无其他主题混合"}
        # 价格 + 其他主题混合（如「Max 月供多少，续航多少」）→ 走通用 ReAct，quote_calc 仍可被调用
        return {"intent": "product_qa", "source": "rule", "reason": "报价与其他主题混合，走通用工具编排"}
    if _COMPARE.search(q):
        return {"intent": "compare", "source": "rule", "reason": "命中对比/竞品关键词"}
    return {"intent": "product_qa", "source": "rule", "reason": "默认产品问答"}
