"""Platybus plugin: LLM providers for the project assistant.

- ``anthropic`` — the Anthropic Messages API (streaming, tool use, prompt caching).
- ``openai`` — any OpenAI-compatible Chat Completions API (``base_url``): OpenAI,
  OpenRouter, Azure-style gateways, vLLM, LM Studio, Ollama's ``/v1``.
- ``ollama`` — the OpenAI-compatible provider preset for a local Ollama.
"""

from platybus.assistant.base import AssistantProviderSpec
from platybus.plugins import Plugin
from platybus_assistant import anthropic_provider, openai_provider

ANTHROPIC = AssistantProviderSpec(
    key=anthropic_provider.KEY,
    title="Anthropic (Claude)",
    description="Claude models through the Anthropic Messages API.",
    factory=anthropic_provider.factory,
    settings_model=anthropic_provider.AnthropicSettings,
    models=anthropic_provider.MODELS,
    default_model=anthropic_provider.DEFAULT_MODEL,
    requires_key=True,
    key_env="ANTHROPIC_API_KEY",
    help="Create a key at https://platform.claude.com/ (Settings → API keys).",
)

OPENAI = AssistantProviderSpec(
    key=openai_provider.KEY,
    title="OpenAI-compatible",
    description="OpenAI or any OpenAI-compatible Chat Completions API with tool calling "
    "(OpenRouter, vLLM, LM Studio, gateways): set base_url and the model id.",
    factory=openai_provider.openai_factory,
    settings_model=openai_provider.OpenAISettings,
    models=(),
    default_model=None,
    requires_key=False,
    key_env="OPENAI_API_KEY",
    help="Local servers usually need no key; hosted APIs do.",
)

OLLAMA = AssistantProviderSpec(
    key=openai_provider.OLLAMA_KEY,
    title="Ollama (local)",
    description="A model served by a local Ollama (no key; pick a model with tool support).",
    factory=openai_provider.ollama_factory,
    settings_model=openai_provider.OllamaSettings,
    models=("qwen3", "llama3.3", "gpt-oss"),
    default_model="qwen3",
    requires_key=False,
    key_env=None,
    help="Install Ollama, then `ollama pull qwen3`.",
)

plugin = Plugin(
    name="assistant",
    kind="assistant",
    title="Assistant providers",
    description="LLM providers for the project assistant: Anthropic, OpenAI-compatible APIs "
    "and a local Ollama.",
    assistants=(ANTHROPIC, OPENAI, OLLAMA),
)

__all__ = ["ANTHROPIC", "OLLAMA", "OPENAI", "plugin"]
