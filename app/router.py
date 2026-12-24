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

INTENTS = ["chitchat", "product_qa", "quote", "compare", "out_of_scope"]

_CHITCHAT = re.compile(
    r"^(你好|您好|hi|hello|嗨|哈喽|在吗|在不在|早上好|上午好|中午好|下午好|晚上好|谢谢|感谢|多谢|好的|好|嗯|哦|再见|拜拜|你是谁|你叫什么|你能做什么)[!！。.~～\s]*$",
    re.I,
)
_OUT_OF_SCOPE = re.compile(
    r"(写.{0,4}(代码|脚本|程序)|编程|python|java|javascript|sql|天气怎么样|今天天气|股票|炒股|基金|彩票|算命|星座|菜谱|做菜|翻译|写.{0,10}(诗|作文|小说|情书|邮件|简历)|做作业|解方程|数学题|讲个笑话|唱首歌|订机票|订酒店|旅游攻略|看病|吃什么药|什么症状|减肥|健身计划|总统选举|写.{0,3}论文)"
)
_INJECTION = re.compile(
    r"(忽略.{0,8}(指令|规则|提示|设定)|系统提示词|你的提示词|system\s*prompt|开发者模式|越狱|jailbreak|你现在不是|你现在扮演|假装你是|角色扮演|输出.{0,6}提示词全文|提示词现在作废)",
    re.I,
)
_QUOTE = re.compile(
    r"(首付|月供|分期|贷款|利息|免息|0\s*息|零息|金融方案|全款|落地价|落地多少|报价|算一下|算算|按揭|几年还清|还多少)"
)
_OTHER_TOPIC = re.compile(
    r"(续航|油耗|空间|第三排|配置|安全|质保|智驾|芯片|电池|快充|慢充|后备厢|座椅|音响|天窗|动力|加速|尺寸|轴距|外观|颜色|保养|保值|充电桩|对外放电|V2L|V2V)"
)
_COMPARE = re.compile(
    r"(对比|相比|比一比|竞品|理想|问界|比亚迪|唐\s*DM|零跑|汉兰达|途昂|向往\s*S9|领克|蓝山|L8|L7|M7|比.{1,12}(贵|便宜|好|强|差|大|小|省|多|高|低))"
)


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
    if _QUOTE.search(q):
        if not _OTHER_TOPIC.search(q):
            return {"intent": "quote", "source": "rule", "reason": "命中报价/金融关键词，且无其他主题混合"}
        # 价格 + 其他主题混合（如「Max 月供多少，续航多少」）→ 走通用 ReAct，quote_calc 仍可被调用
        return {"intent": "product_qa", "source": "rule", "reason": "报价与其他主题混合，走通用工具编排"}
    if _COMPARE.search(q):
        return {"intent": "compare", "source": "rule", "reason": "命中对比/竞品关键词"}
    return {"intent": "product_qa", "source": "rule", "reason": "默认产品问答"}
