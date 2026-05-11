"""Unified LLM client for baselines.

Supports Gemini (primary) with structured JSON output parsing.
All baselines call `llm_query()` which returns parsed text.

Usage:
    from utils.llm_client import llm_query
    response = llm_query("You are an analog circuit designer.", "Size this OTA...")
"""
import os
import json
import re
import time
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

# --- Gemini via google-genai ---
from google import genai
from google.genai import types

# --- OpenRouter via OpenAI-compatible SDK (lazy import to avoid dependency when unused) ---
# Dual-key routing:
#   OPENROUTER_API_KEY         → used for non-Gemini models (GPT-4o-mini, Claude, DeepSeek, …)
#   OPENROUTER_API_KEY_GEMINI  → used exclusively for Gemini-family models (routed through
#                                 OpenRouter with the google/* model path). Lets us burn the
#                                 new key on Gemini while keeping the old key for the other 3.
_openrouter_client = None          # non-Gemini (OPENROUTER_API_KEY)
_openrouter_gemini_client = None   # Gemini only (OPENROUTER_API_KEY_GEMINI)

_client = None
_call_counter = 0  # Global LLM call counter
_token_counter = {"input": 0, "output": 0}  # Token usage tracking


def get_llm_call_count():
    """Return total LLM calls since last reset."""
    return _call_counter


def get_token_usage():
    """Return cumulative token usage since last reset."""
    return dict(_token_counter)


def reset_llm_call_count():
    """Reset counter to 0. Call before running a baseline."""
    global _call_counter, _token_counter
    _call_counter = 0
    _token_counter = {"input": 0, "output": 0}


def _get_client():
    global _client
    if _client is None:
        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            raise ValueError("GEMINI_API_KEY not set in .env")
        _client = genai.Client(api_key=api_key)
    return _client


def _get_openrouter(for_gemini: bool = False):
    """Lazy init OpenRouter client (OpenAI-compatible).
    for_gemini=True selects the dedicated Gemini key (OPENROUTER_API_KEY_GEMINI).
    """
    global _openrouter_client, _openrouter_gemini_client
    from openai import OpenAI
    if for_gemini:
        if _openrouter_gemini_client is None:
            key = os.environ.get("OPENROUTER_API_KEY_GEMINI") \
                  or os.environ.get("OPENROUTER_API_KEY")  # fallback
            if not key:
                raise ValueError("OPENROUTER_API_KEY_GEMINI not set in .env")
            _openrouter_gemini_client = OpenAI(
                base_url="https://openrouter.ai/api/v1",
                api_key=key,
            )
        return _openrouter_gemini_client
    else:
        if _openrouter_client is None:
            key = os.environ.get("OPENROUTER_API_KEY")
            if not key:
                raise ValueError("OPENROUTER_API_KEY not set in .env")
            _openrouter_client = OpenAI(
                base_url="https://openrouter.ai/api/v1",
                api_key=key,
            )
        return _openrouter_client


def _normalize_gemini_model(model: str) -> str:
    """Map a bare Gemini model id ('gemini-2.5-flash') to the OpenRouter
    path ('google/gemini-2.5-flash'). Pass-through if already prefixed."""
    if model.startswith("google/") or model.startswith("gemini-"):
        return model if model.startswith("google/") else f"google/{model}"
    return model


def _is_openrouter(model: str) -> bool:
    """All models now go through OpenRouter. Gemini gets its own key; others
    use the shared key. Pass-through hatch: set SRA_USE_NATIVE_GEMINI=1 env var
    to bypass OpenRouter and fall back to the google-genai SDK for Gemini."""
    if model.startswith("gemini-") or model.startswith("google/"):
        return not os.environ.get("SRA_USE_NATIVE_GEMINI")
    return "/" in model


def _is_gemini_model(model: str) -> bool:
    return model.startswith("gemini-") or model.startswith("google/")


def _llm_query_openrouter(system_prompt, user_prompt, model, temperature, max_tokens, retries):
    """Route query to OpenRouter; matches llm_query's signature/behavior.
    Uses the dedicated Gemini key when model is a Gemini one; normalizes the
    model string to google/* form that OpenRouter expects."""
    global _call_counter
    is_gem = _is_gemini_model(model)
    client = _get_openrouter(for_gemini=is_gem)
    if is_gem:
        model = _normalize_gemini_model(model)
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_prompt})

    for attempt in range(retries):
        try:
            resp = client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            _call_counter += 1
            if resp.usage:
                _token_counter["input"] += getattr(resp.usage, 'prompt_tokens', 0) or 0
                _token_counter["output"] += getattr(resp.usage, 'completion_tokens', 0) or 0
            return resp.choices[0].message.content or ""
        except Exception as e:
            if attempt < retries - 1:
                wait = 2 ** (attempt + 1) + time.monotonic() % 1
                print(f"  OpenRouter call failed (attempt {attempt+1}/{retries}): {e}, retrying in {wait:.1f}s...")
                time.sleep(wait)
            else:
                raise


def llm_query(
    system_prompt: str,
    user_prompt: str,
    model: str = "gemini-2.5-flash",
    temperature: float = 0.4,
    max_tokens: int = 8192,
    retries: int = 3,
) -> str:
    """Send a query to the LLM and return the text response.

    Args:
        system_prompt: System instruction for the model.
        user_prompt: User message content.
        model: Model identifier.
        temperature: Sampling temperature.
        max_tokens: Max output tokens.
        retries: Number of retry attempts on transient errors.

    Returns:
        Raw text response from the model.
    """
    # Route OpenRouter models to the OpenAI-compatible endpoint
    if _is_openrouter(model):
        return _llm_query_openrouter(system_prompt, user_prompt, model,
                                     temperature, max_tokens, retries)

    global _call_counter
    client = _get_client()

    for attempt in range(retries):
        try:
            response = client.models.generate_content(
                model=model,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=temperature,
                    max_output_tokens=max_tokens,
                ),
            )
            _call_counter += 1  # Only count successful calls
            # Track token usage if available
            if hasattr(response, 'usage_metadata') and response.usage_metadata:
                um = response.usage_metadata
                _token_counter["input"] += getattr(um, 'prompt_token_count', 0) or 0
                _token_counter["output"] += getattr(um, 'candidates_token_count', 0) or 0
            return response.text
        except Exception as e:
            if attempt < retries - 1:
                wait = 2 ** (attempt + 1) + time.monotonic() % 1  # exponential + jitter
                print(f"  LLM call failed (attempt {attempt+1}/{retries}): {e}, retrying in {wait:.1f}s...")
                time.sleep(wait)
            else:
                raise


def llm_query_json(
    system_prompt: str,
    user_prompt: str,
    **kwargs,
) -> dict:
    """Query LLM and parse the response as JSON.

    Handles common issues: markdown code fences, trailing commas, etc.
    Returns parsed dict, or {"error": "parse_failed", "raw": text} on failure.
    """
    text = llm_query(system_prompt, user_prompt, **kwargs)
    return parse_json_response(text)


class LLMClient:
    """Generic LLM wrapper. Accepts any supported model:
      - 'gemini-2.5-flash' (Gemini native SDK)
      - 'openai/gpt-4o-mini', 'anthropic/claude-haiku-4.5',
        'deepseek/deepseek-chat', etc. → routed via OpenRouter.
    """

    def __init__(self, model: str = "gemini-2.5-flash", temperature: float = 0.3):
        self.model = model
        self.temperature = temperature

    def generate(self, prompt: str, system: str = "", json_mode: bool = False,
                 temperature: float = None) -> dict | str:
        temp = temperature if temperature is not None else self.temperature
        if json_mode:
            return llm_query_json(system, prompt, model=self.model, temperature=temp)
        else:
            return llm_query(system, prompt, model=self.model, temperature=temp)


# Backward-compatible alias: existing code uses GeminiClient
GeminiClient = LLMClient


def parse_json_response(text: str) -> dict:
    """Extract and parse JSON from LLM response text.

    Handles:
    - ```json ... ``` code fences
    - Leading/trailing whitespace
    - Multiple JSON objects (takes first)
    """
    # Strip markdown code fences
    cleaned = re.sub(r'```(?:json)?\s*', '', text)
    cleaned = re.sub(r'```', '', cleaned)
    cleaned = cleaned.strip()

    # Try direct parse
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    # Try to find JSON object in text
    match = re.search(r'\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}', cleaned)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass

    # Try to find JSON array
    match = re.search(r'\[.*\]', cleaned, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass

    return {"error": "parse_failed", "raw": text}
