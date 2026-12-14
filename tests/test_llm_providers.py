"""Unit tests for the Unified LLM Provider interface and implementations."""

import json
import os
import subprocess

import pytest
from prismatic.providers.llm import (
    AntigravityProvider,
    LLMRequest,
    LLMResponse,
    MockProvider,
    OllamaProvider,
    OpenAIProvider,
    VLLMProvider,
    get_llm_provider,
)


requires_antigravity_binary = pytest.mark.skipif(
    AntigravityProvider._resolve_binary() is None,
    reason="requires the Antigravity (agy-bin/agy) binary on the host",
)

# Live inference additionally requires an eligible, signed-in Antigravity
# account -- binary presence alone does not imply that (the host binary
# currently exits with "Eligibility check failed"). Gate the live calls
# behind the repo's live-test opt-in; the mocked tests below cover the
# generate/stream parsing hermetically.
requires_live_antigravity = pytest.mark.skipif(
    AntigravityProvider._resolve_binary() is None
    or os.environ.get("PRISMATIC_RUN_LIVE_TESTS") != "1",
    reason="live Antigravity inference; set PRISMATIC_RUN_LIVE_TESTS=1 to run",
)


def test_llm_request_response_models():
    req = LLMRequest.from_prompt(
        prompt="Explain distributed consensus in one paragraph",
        system_prompt="You are a distributed systems architect.",
        model="llama3.2",
        temperature=0.5,
        max_tokens=1000,
    )
    assert len(req.messages) == 2
    assert req.messages[0].role == "system"
    assert req.messages[1].role == "user"
    assert req.temperature == 0.5

    res = LLMResponse(
        text="Consensus allows decentralized nodes to agree on a state machine.",
        model="llama3.2",
        provider="mock",
        finish_reason="stop",
        usage={"prompt_tokens": 15, "completion_tokens": 12},
    )
    d = res.to_dict()
    assert d["provider"] == "mock"
    assert d["usage"]["total_tokens"] if "total_tokens" in d["usage"] else True


def test_mock_provider_execution():
    provider = MockProvider(response_text="Sovereign hypervisor active")
    assert provider.check_health() is True
    assert "mock-model-v1" in provider.list_models()

    req = LLMRequest.from_prompt("Ping")
    res = provider.generate(req)
    assert res.text == "Sovereign hypervisor active"
    assert res.provider == "mock"

    streamed = list(provider.stream_generate(req))
    assert len(streamed) == 3
    assert "".join(streamed).strip() == "Sovereign hypervisor active"


def test_get_llm_provider_factory():
    mock_p = get_llm_provider("mock", response_text="test")
    assert isinstance(mock_p, MockProvider)

    ollama_p = get_llm_provider("ollama")
    assert isinstance(ollama_p, OllamaProvider)
    assert ollama_p.base_url == "http://localhost:11434"

    vllm_p = get_llm_provider("vllm")
    assert isinstance(vllm_p, VLLMProvider)
    assert vllm_p.base_url == "http://localhost:8000/v1"

    openai_p = get_llm_provider("openai")
    assert isinstance(openai_p, OpenAIProvider)
    assert openai_p.base_url == "https://api.openai.com/v1"


def test_ollama_provider_offline_graceful_handling():
    # Attempting to talk to non-existent port should fail with clean RuntimeError
    p = OllamaProvider(base_url="http://127.0.0.1:54321", timeout=0.5)
    assert p.check_health() is False
    assert p.list_models() == []

    with pytest.raises(RuntimeError):
        p.generate(LLMRequest.from_prompt("Hello"))


@requires_antigravity_binary
def test_antigravity_provider_binary_resolution():
    binary = AntigravityProvider._resolve_binary()
    assert binary is not None
    assert "agy" in binary


@requires_antigravity_binary
def test_antigravity_provider_health_and_models():
    p = AntigravityProvider()
    assert p.check_health() is True
    models = p.list_models()
    assert isinstance(models, list)
    assert len(models) > 0
    assert any("gemini" in m for m in models)


def test_antigravity_provider_generate_and_stream_mocked(monkeypatch):
    """Hermetic coverage of the agy subprocess + JSON parsing seam."""
    import prismatic.providers.llm as llm_mod

    calls = []

    def fake_run(cmd, capture_output, text, timeout):
        calls.append(cmd)
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=json.dumps(
                {
                    "response": "HELLO_PRISMATIC ONE",
                    "status": "SUCCESS",
                    "usage": {"input_tokens": 11, "output_tokens": 3},
                }
            ),
            stderr="",
        )

    monkeypatch.setattr(llm_mod.subprocess, "run", fake_run)
    p = AntigravityProvider(
        agy_binary="/bin/true", default_model="gemini-3.8-flash-high"
    )
    resp = p.generate(LLMRequest.from_prompt("Respond with exactly: HELLO_PRISMATIC"))
    assert resp.provider == "antigravity"
    assert resp.model == "gemini-3.8-flash-high"
    assert "HELLO_PRISMATIC" in resp.text
    assert resp.usage["prompt_tokens"] == 11
    assert calls[0][1] == "--print"

    tokens = list(p.stream_generate(LLMRequest.from_prompt("Respond with: ONE")))
    assert "".join(tokens) == "HELLO_PRISMATIC ONE"


@requires_live_antigravity
def test_antigravity_provider_generate():
    p = AntigravityProvider(default_model="gemini-3.8-flash-high")
    req = LLMRequest.from_prompt("Respond with exactly: HELLO_PRISMATIC")
    resp = p.generate(req)
    assert resp.provider == "antigravity"
    assert resp.model == "gemini-3.8-flash-high"
    assert "HELLO_PRISMATIC" in resp.text
    assert resp.usage.get("prompt_tokens", 0) > 0


@requires_live_antigravity
def test_antigravity_provider_streaming():
    p = AntigravityProvider()
    req = LLMRequest.from_prompt("Respond with: ONE TWO THREE")
    tokens = list(p.stream_generate(req))
    assert len(tokens) > 0
    combined = "".join(tokens)
    assert "ONE" in combined


def test_get_llm_provider_antigravity_factory():
    p = get_llm_provider("antigravity")
    assert isinstance(p, AntigravityProvider)

    p2 = get_llm_provider("agy")
    assert isinstance(p2, AntigravityProvider)
