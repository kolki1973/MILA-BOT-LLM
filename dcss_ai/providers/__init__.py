#!/usr/bin/env python3
"""Provider factory module."""

from typing import Optional
from .base import LLMProvider


def get_provider(name: str, base_url: Optional[str] = None, api_key: Optional[str] = None, *, config: Optional[dict] = None) -> LLMProvider:
    """Get a provider instance by name.
    
    Args:
        name: Provider name ("copilot", "ollama", "mock")
        
    Returns:
        Provider instance
    """
    if name == "copilot":
        from .copilot import CopilotProvider
        return CopilotProvider()
    elif name == "ollama":
        from .ollama import OllamaProvider
        from dcss_ai.config import DEFAULTS
        settings = {
            key: (config or {}).get("ollama_" + key, DEFAULTS["ollama_" + key])
            for key in ("num_ctx", "num_predict", "temperature", "history_turns",
                        "max_tool_calls", "keep_alive")
        }
        return OllamaProvider(base_url, **settings)
    elif name == "mock":
        from .mock import MockProvider
        return MockProvider()
    else:
        raise ValueError(f"Unknown provider '{name}'. Available: copilot, ollama, mock")


def list_providers() -> list[str]:
    """Get list of available provider names."""
    return ["copilot", "ollama"]
