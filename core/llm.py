"""
LLM 接口 — 抽象层，支持云端 (DeepSeek) 和本地 (Ollama) 无缝切换。
没 API Key 时自动用本地 Ollama 模型，有 Key 时走云端。
"""

import json
import urllib.request
import urllib.error
from typing import Optional

from core import config

# 本地 Ollama 默认地址
OLLAMA_URL = "http://127.0.0.1:11434/v1/chat/completions"


def _deepseek_key() -> str:
    return config.get("DEEPSEEK_API_KEY", "")


def _deepseek_url() -> str:
    return config.get("SURVIVAL_LLM_URL", "https://api.deepseek.com/v1/chat/completions")


def _deepseek_model() -> str:
    return config.get("SURVIVAL_LLM_MODEL", "deepseek-v4-flash")


def _ollama_model() -> str:
    return config.get("OLLAMA_MODEL", "gemma4:e4b")


def _max_tokens() -> int:
    try:
        return int(config.get("SURVIVAL_LLM_MAX_TOKENS", "4096"))
    except ValueError:
        return 4096


# 向后兼容：部分模块/测试引用了 MAX_TOKENS 默认值
MAX_TOKENS = 4096


class LLMError(Exception):
    """LLM 调用异常"""
    pass


def _using_ollama() -> bool:
    """判断是否使用本地 Ollama（没有 API Key 时自动降级）"""
    return not bool(_deepseek_key())


def _get_url() -> str:
    if _using_ollama():
        return config.get("SURVIVAL_LLM_URL", OLLAMA_URL) if config.get("SURVIVAL_LLM_URL") else OLLAMA_URL
    return _deepseek_url()


def _get_model() -> str:
    if _using_ollama():
        return _ollama_model()
    return _deepseek_model()


def chat(
    messages: list[dict],
    system: Optional[str] = None,
    temperature: float = 0.3,
    max_tokens: Optional[int] = None,
    json_mode: bool = False,
) -> str:
    """
    调用 LLM，返回文字回复。
    有 DEEPSEEK_API_KEY 时用 DeepSeek 云端，否则用本地 Ollama。
    """
    url = _get_url()
    model = _get_model()
    using_ollama = _using_ollama()
    if max_tokens is None:
        max_tokens = _max_tokens()

    if not using_ollama and not _deepseek_key():
        raise LLMError("DEEPSEEK_API_KEY 未设置")

    msgs = list(messages)
    if system:
        msgs.insert(0, {"role": "system", "content": system})

    body = {
        "model": model,
        "messages": msgs,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }

    if json_mode:
        body["response_format"] = {"type": "json_object"}

    data = json.dumps(body).encode("utf-8")

    headers = {"Content-Type": "application/json"}
    if not using_ollama:
        headers["Authorization"] = f"Bearer {_deepseek_key()}"

    req = urllib.request.Request(url, data=data, headers=headers)

    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            result = json.loads(resp.read())
            msg = result["choices"][0]["message"]
            content = msg.get("content", "") or ""
            # 思考型模型（如 Qwen3.5）把输出放 reasoning 字段
            if not content.strip() and msg.get("reasoning"):
                content = msg["reasoning"]
                # 去掉 "Thinking Process" 等思考前缀
                import re
                content = re.sub(r'^(Thinking Process|Reasoning|Thought):\s*', '', content, flags=re.IGNORECASE)
            return content
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise LLMError(f"LLM HTTP {e.code}: {err_body}")
    except Exception as e:
        raise LLMError(f"LLM 调用失败: {e}")


def chat_json(
    messages: list[dict],
    system: Optional[str] = None,
    temperature: float = 0.3,
) -> dict:
    """
    调用 LLM 并解析 JSON 回复。
    尝试 json_mode 优先，失败后降级为提示词要求 JSON + 宽容解析。
    """
    text = ""
    # 仅非 Ollama 时尝试 json_mode（本地小模型通常不支持）
    if not _using_ollama():
        try:
            text = chat(
                messages=messages,
                system=system,
                temperature=temperature,
                json_mode=True,
            )
        except Exception:
            text = ""

    if not text:
        text = chat(
            messages=messages,
            system=system,
            temperature=temperature,
            json_mode=False,
        )

    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
        text = text.rsplit("```", 1)[0]
    if text.startswith("json"):
        text = text[4:].strip()
    # 宽容解析：尝试在文本中找 JSON 对象
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        import re
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if match:
            return json.loads(match.group())
        raise
