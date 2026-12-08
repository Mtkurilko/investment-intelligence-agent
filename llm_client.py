"""
LLM clients.

Default is a small local model through Ollama (qwen3:4b-instruct, Q4_K_M).
I use Ollama's own /api/chat instead of the OpenAI-style endpoint because it
lets me set num_ctx (context size) per request. The 4B model's default context
in Ollama is too small once tool results come back.

Both clients return the same shape the agent loop expects:
  {"content": str | None, "tool_calls": [ {id, type, function: {name, arguments(json str)}} ], "usage": {...}}
"""
import json
import os
import re
import time
import urllib.request
import uuid


class OllamaModel:
    def __init__(self, model=None, host=None, num_ctx=None, temperature=None):
        self.model = model or os.getenv("OLLAMA_MODEL", "qwen3:4b-instruct")
        self.host = (host or os.getenv("OLLAMA_HOST", "http://localhost:11434")).rstrip("/")
        self.num_ctx = int(num_ctx or os.getenv("OLLAMA_NUM_CTX", "16384"))
        self.temperature = float(temperature if temperature is not None else os.getenv("LLM_TEMPERATURE", "0.2"))

    def _to_ollama(self, messages):
        # internal messages are OpenAI-shaped, Ollama wants arguments as a dict
        # and tool results tagged with tool_name
        out = []
        for m in messages:
            if m["role"] == "assistant" and m.get("tool_calls"):
                calls = [{"function": {"name": c["function"]["name"],
                                       "arguments": json.loads(c["function"]["arguments"] or "{}")}}
                         for c in m["tool_calls"]]
                out.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
            elif m["role"] == "tool":
                out.append({"role": "tool", "content": m["content"], "tool_name": m.get("name", "")})
            else:
                out.append({"role": m["role"], "content": m.get("content") or ""})
        return out

    def complete(self, messages, tools, system=None, json_mode=False):
        payload = {
            "model": self.model,
            "messages": ([{"role": "system", "content": system}] if system else []) + self._to_ollama(messages),
            "stream": False,
            "options": {"num_ctx": self.num_ctx, "temperature": self.temperature},
        }
        if tools:
            payload["tools"] = tools
        if json_mode:
            payload["format"] = "json"
        if os.getenv("OLLAMA_SEED"):
            # fixed seed for the experiments so runs are repeatable
            payload["options"]["seed"] = int(os.getenv("OLLAMA_SEED"))

        req = urllib.request.Request(self.host + "/api/chat", data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=300) as resp:
                data = json.loads(resp.read())
        except Exception as exc:
            raise RuntimeError(f"Ollama call failed ({self.host}, model {self.model}). "
                               f"Is `ollama serve` running and the model pulled? {exc}") from exc

        msg = data.get("message", {})
        content = strip_thinking(msg.get("content") or "")
        calls = []
        for c in msg.get("tool_calls") or []:
            fn = c.get("function", {})
            args = fn.get("arguments", {})
            calls.append({"id": c.get("id") or "call_" + uuid.uuid4().hex[:8], "type": "function",
                          "function": {"name": fn.get("name"),
                                       "arguments": args if isinstance(args, str) else json.dumps(args)}})
        if not calls and "<tool_call>" in content:
            # small models sometimes write the tool call as text instead
            calls = parse_text_tool_calls(content)
            if calls:
                content = ""

        usage = {"prompt_tokens": data.get("prompt_eval_count"), "output_tokens": data.get("eval_count"),
                 "seconds": round(time.perf_counter() - t0, 2)}
        return {"content": content or None, "tool_calls": calls, "usage": usage}


class OpenAICompatibleModel:
    """From the starter, kept so the same agent can run against any OpenAI-style server."""
    def complete(self, messages, tools, system=None, json_mode=False):
        key = os.getenv("OPENAI_API_KEY", "")
        base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        payload = {"model": os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
                   "messages": ([{"role": "system", "content": system}] if system else []) + messages}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        req = urllib.request.Request(base + "/chat/completions", data=json.dumps(payload).encode(),
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                                     method="POST")
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                result = json.loads(resp.read())
        except Exception as exc:
            raise RuntimeError(f"LLM API call failed: {exc}") from exc
        msg = result["choices"][0]["message"]
        u = result.get("usage", {})
        return {"content": msg.get("content"), "tool_calls": msg.get("tool_calls") or [],
                "usage": {"prompt_tokens": u.get("prompt_tokens"), "output_tokens": u.get("completion_tokens"),
                          "seconds": round(time.perf_counter() - t0, 2)}}


def strip_thinking(text):
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


def parse_text_tool_calls(text):
    calls = []
    for blob in re.findall(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", text, flags=re.S):
        try:
            obj = json.loads(blob)
        except json.JSONDecodeError:
            continue
        calls.append({"id": "call_" + uuid.uuid4().hex[:8], "type": "function",
                      "function": {"name": obj.get("name"), "arguments": json.dumps(obj.get("arguments", {}))}})
    return calls


def get_model():
    mode = os.getenv("AGENT_MODE", "ollama").lower()
    if mode == "openai":
        return OpenAICompatibleModel()
    return OllamaModel()


def model_name():
    if os.getenv("AGENT_MODE", "ollama").lower() == "openai":
        return os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    return os.getenv("OLLAMA_MODEL", "qwen3:4b-instruct")
