"""LLM 后端适配接口（Phase 2 预留）。

Phase 1 全部 Agent 以规则模式运行（可 100% 测试、可审计）。
Phase 2 接入真实模型：实现 Backend 协议并注入 agent.llm 即可，业务逻辑不变。
约定：不在代码中硬编码任何 API Key，凭据从环境变量读取。
"""
from __future__ import annotations

import os
from typing import Protocol


class Backend(Protocol):
    def complete(self, system: str, messages: list[dict], schema: dict | None = None) -> dict:
        """messages: [{"role": "user"|"assistant", "content": str}]
        返回 dict（可按 schema 校验）。"""
        ...


class RuleBackend:
    """占位后端：Phase 1 各 Agent 自带规则实现，不走此通道。"""

    def complete(self, system: str, messages: list[dict], schema: dict | None = None) -> dict:
        raise RuntimeError("RuleBackend is a placeholder; agents run their rule logic directly")


class HTTPBackend:
    """通用 HTTP 后端骨架（Phase 2）。需配置环境变量：
    LLM_API_URL（OpenAI 兼容 endpoint）、LLM_API_KEY。"""

    def __init__(self) -> None:
        self.url = os.environ.get("LLM_API_URL", "")
        self.key = os.environ.get("LLM_API_KEY", "")
        if not (self.url and self.key):
            raise RuntimeError("LLM_API_URL / LLM_API_KEY not configured")

    def complete(self, system: str, messages: list[dict], schema: dict | None = None) -> dict:  # pragma: no cover
        import json
        import urllib.request

        body = json.dumps({
            "model": os.environ.get("LLM_MODEL", "gpt-4o-mini"),
            "messages": [{"role": "system", "content": system}, *messages],
            "response_format": {"type": "json_object"} if schema else None,
        }).encode()
        req = urllib.request.Request(
            self.url, data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
        return json.loads(data["choices"][0]["message"]["content"])
