from __future__ import annotations

import json
from typing import Any

from langchain_openai import ChatOpenAI
from openai import APIConnectionError, APIStatusError
from pydantic import SecretStr


def chat_model(model: str, base_url: str, api_key: SecretStr) -> ChatOpenAI:
    if not model.strip() or not api_key.get_secret_value().strip():
        raise ValueError("请在设置的 AI 标签页配置模型名称和 API Key")
    return ChatOpenAI(
        model=model,
        base_url=base_url,
        api_key=api_key,
        timeout=60,
        max_retries=1,
        use_responses_api=False,
    )


async def invoke(agent: Any, payload: dict[str, Any], *, recursion_limit: int = 6) -> Any:
    try:
        state = await agent.ainvoke(
            {"messages": [{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]},
            config={"recursion_limit": recursion_limit},
        )
    except APIStatusError as exc:
        raise ValueError(f"AI 模型请求失败（HTTP {exc.status_code}），请检查模型配置") from None
    except APIConnectionError:
        raise ValueError("无法连接 AI 模型服务，请检查地址和网络") from None
    if "structured_response" not in state:
        raise ValueError("AI 未返回结构化结果，请使用支持工具调用的模型")
    return state["structured_response"]
