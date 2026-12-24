"""LLM 调用封装：OpenAI 兼容协议（DeepSeek / 通义千问 / 任意兼容端点）。

所有入口都接受可选的 ``usage`` 字典（{"prompt_tokens", "completion_tokens"}）：
传入时会把本次调用的 token 用量累加进去，供 Trace Store 记录成本；
不传时行为与旧版完全一致。
"""
import json
import re

from openai import OpenAI

from app import config

_client = None

ALLOWED_MODEL = config.LLM_MODEL_LOCK or config.LLM_MODEL


def resolve_model(model: str | None = None) -> str:
    """模型锁定：只允许使用 ALLOWED_MODEL，传入其他模型名直接拒绝。"""
    if model and config.LLM_MODEL_LOCK and model != config.LLM_MODEL_LOCK:
        raise ValueError(f"模型已锁定为 {config.LLM_MODEL_LOCK}，不允许使用 {model}")
    return config.LLM_MODEL


def get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(api_key=config.LLM_API_KEY, base_url=config.LLM_BASE_URL,
                         timeout=90.0, max_retries=1)
    return _client


def new_usage() -> dict:
    return {"prompt_tokens": 0, "completion_tokens": 0, "estimated": False}


def _estimate_tokens(text: str) -> int:
    """粗略估算：中文约 1.5 字符/token，英文约 4 字符/token，取折中 1.6。"""
    return max(1, int(len(text or "") / 1.6))


def _record_usage(sink: dict | None, usage, prompt: str, completion: str) -> None:
    if sink is None:
        return
    if usage is not None:
        pt = getattr(usage, "prompt_tokens", None)
        ct = getattr(usage, "completion_tokens", None)
        if pt is None and isinstance(usage, dict):
            pt, ct = usage.get("prompt_tokens"), usage.get("completion_tokens")
        if pt is not None:
            sink["prompt_tokens"] = sink.get("prompt_tokens", 0) + int(pt)
            sink["completion_tokens"] = sink.get("completion_tokens", 0) + int(ct or 0)
            return
    sink["prompt_tokens"] = sink.get("prompt_tokens", 0) + _estimate_tokens(prompt)
    sink["completion_tokens"] = sink.get("completion_tokens", 0) + _estimate_tokens(completion)
    sink["estimated"] = True


def chat(prompt: str, model: str | None = None, temperature: float = 0.3,
         usage: dict | None = None) -> str:
    """普通对话调用，返回完整文本。"""
    resp = get_client().chat.completions.create(
        model=resolve_model(model),
        messages=[{"role": "user", "content": prompt}],
        temperature=temperature,
    )
    text = resp.choices[0].message.content or ""
    _record_usage(usage, getattr(resp, "usage", None), prompt, text)
    return text


def chat_stream(prompt: str, model: str | None = None, temperature: float = 0.3,
                usage: dict | None = None):
    """流式对话调用，逐块 yield {"type": "reasoning"|"content", "text": ...}。

    优先向端点请求 stream_options.include_usage 拿到真实 token 用量；
    端点不支持时自动退回无 usage 的普通流式请求，并按字符数估算。
    """
    kwargs = dict(
        model=resolve_model(model),
        messages=[{"role": "user", "content": prompt}],
        temperature=temperature,
        stream=True,
    )
    try:
        stream = get_client().chat.completions.create(
            **kwargs, stream_options={"include_usage": True}
        )
    except Exception:  # noqa: BLE001 —— 部分兼容端点不认 stream_options
        stream = get_client().chat.completions.create(**kwargs)

    got_usage = None
    text_len = 0
    for chunk in stream:
        u = getattr(chunk, "usage", None)
        if u is not None:
            got_usage = u
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta
        # 兼容推理模型的 reasoning_content 字段
        reasoning = getattr(delta, "reasoning_content", None)
        if reasoning:
            text_len += len(reasoning)
            yield {"type": "reasoning", "text": reasoning}
        if delta.content:
            text_len += len(delta.content)
            yield {"type": "content", "text": delta.content}
    if usage is not None:
        if got_usage is not None:
            _record_usage(usage, got_usage, prompt, "")
        else:
            usage["prompt_tokens"] = usage.get("prompt_tokens", 0) + _estimate_tokens(prompt)
            usage["completion_tokens"] = usage.get("completion_tokens", 0) + int(text_len / 1.6)
            usage["estimated"] = True


def extract_json_content(text: str) -> str:
    """从 LLM 返回文本中提取纯 JSON（去除 markdown 代码块、前后废话）。"""
    if not text:
        return ""
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if m:
        return m.group(1).strip()
    m = re.search(r"(\[[\s\S]*\]|\{[\s\S]*\})", text)
    if m:
        return m.group(1).strip()
    return text.strip()


def chat_json(prompt: str, model: str | None = None, usage: dict | None = None):
    """调用 LLM 并把返回解析成 JSON 对象，失败返回 None（旧方案：prompt 层 JSON 约束）。"""
    raw = chat(prompt, model=model, temperature=0.1, usage=usage)
    try:
        return json.loads(extract_json_content(raw))
    except (json.JSONDecodeError, TypeError):
        return None


# ---------------- 原生 function calling ----------------

def chat_tools(prompt: str, tools: list, model: str | None = None, temperature: float = 0.1,
               usage: dict | None = None):
    """原生工具调用：返回 (结构化调用列表, 文本内容)。

    相比"让模型输出 JSON 再正则解析"，原生 tool_calls 由接口层保证结构合法，
    不会因为模型多说一句"好的"就解析失败。调用方仍需对空结果做降级处理。
    """
    resp = get_client().chat.completions.create(
        model=resolve_model(model),
        messages=[{"role": "user", "content": prompt}],
        tools=tools,
        temperature=temperature,
    )
    msg = resp.choices[0].message
    calls = []
    for tc in (msg.tool_calls or []):
        try:
            args = json.loads(tc.function.arguments or "{}")
        except json.JSONDecodeError:
            args = {}
        calls.append({"name": tc.function.name, "args": args})
    text = msg.content or ""
    _record_usage(usage, getattr(resp, "usage", None), prompt, text)
    return calls, text
