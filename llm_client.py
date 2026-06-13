"""Groq LLM client wrapper with retries, JSON parsing, and CoT response parsing."""

import json
import re
import time

from groq import Groq, APIConnectionError, APIStatusError

import config


def get_client(api_key):
    return Groq(api_key=api_key)


def chat(client, model, messages, json_mode=False):
    """Call the Groq chat completion API with retries on transient errors.

    Returns the response text, or None if all retries are exhausted.
    """
    kwargs = {"model": model, "messages": messages, "temperature": 0.4}
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}

    last_error = None
    for attempt in range(config.MAX_RETRIES + 1):
        try:
            completion = client.chat.completions.create(**kwargs)
            return completion.choices[0].message.content
        except (APIConnectionError, APIStatusError) as exc:
            last_error = exc
            if attempt < config.MAX_RETRIES:
                time.sleep(config.RETRY_BACKOFF_SECONDS * (attempt + 1))
        except Exception as exc:  # noqa: BLE001 - any other SDK/runtime error
            last_error = exc
            if attempt < config.MAX_RETRIES:
                time.sleep(config.RETRY_BACKOFF_SECONDS * (attempt + 1))

    print(f"[llm_client] LLM call failed after retries: {last_error}")
    return None


def parse_json_response(text):
    """Best-effort parse of a JSON object from an LLM response.

    Returns a dict, or None if parsing fails entirely.
    """
    if text is None:
        return None

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Strip markdown code fences (```json ... ``` or ``` ... ```).
    fence_match = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence_match:
        try:
            return json.loads(fence_match.group(1).strip())
        except json.JSONDecodeError:
            pass

    # Last resort: extract the first {...} block.
    brace_match = re.search(r"\{.*\}", text, re.DOTALL)
    if brace_match:
        try:
            return json.loads(brace_match.group(0))
        except json.JSONDecodeError:
            pass

    return None


def parse_cot_response(text):
    """Split a chain-of-thought response into (reasoning, final_answer).

    If <response> tags are missing, falls back to the raw text (with any
    <thinking> block stripped) as the final answer.
    """
    if text is None:
        return None, None

    thinking_match = re.search(r"<thinking>(.*?)</thinking>", text, re.DOTALL)
    reasoning = thinking_match.group(1).strip() if thinking_match else None

    # Prefer a properly closed <response>...</response> block.
    response_match = re.search(r"<response>(.*?)</response>", text, re.DOTALL)
    if response_match:
        return reasoning, response_match.group(1).strip()

    # Models often open <response> but never close it - take everything after it.
    open_match = re.search(r"<response>(.*)", text, re.DOTALL)
    if open_match:
        return reasoning, open_match.group(1).strip()

    # No <response> tag at all - strip any <thinking> block and use what's left.
    fallback = re.sub(r"<thinking>.*?</thinking>", "", text, flags=re.DOTALL).strip()
    return reasoning, fallback or text.strip()
