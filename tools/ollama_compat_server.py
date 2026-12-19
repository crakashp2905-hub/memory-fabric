"""An Ollama-compatible HTTP server over llama.cpp, for hosts that cannot run Ollama.

Every live harness in this repository talks to a model through
`memorygovfabric.adapters.ollama.OllamaClient`, i.e. the Ollama HTTP API. Where
the Ollama binary or its registry is unreachable but GGUF weights are not (a
locked-down CI box, a cloud container that can reach Hugging Face), this serves
the same API from `llama-cpp-python`, so the harnesses run unchanged:

    python tools/ollama_compat_server.py \\
        --model llama3.1:8b=/models/Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf \\
        --model qwen2.5:3b=/models/qwen2.5-3b-instruct-q4_k_m.gguf \\
        --model gemma2:2b=/models/gemma-2-2b-it-Q4_K_M.gguf \\
        --embed nomic-embed-text=/models/nomic-embed-text-v1.5.Q8_0.gguf \\
        --port 11434

Implemented: `GET /api/tags`, `GET /api/version`, `POST /api/chat` (messages,
tools, `format` as "json" or a JSON schema, options temperature / top_p /
seed / num_predict / num_ctx) and `POST /api/embed`. Not implemented:
streaming, `/api/generate`, pulling models. Responses carry the token counts
Ollama reports (`prompt_eval_count`, `eval_count`), so cost accounting in
`OllamaClient` stays a floor and never a guess.

**Tool calls are prompted, not native.** The tool list is written into the
system message with one fixed instruction (reply with a single JSON object
naming the tool) and the reply is parsed back into Ollama's `tool_calls`
shape. Ollama itself relies on each model's own tool template, so a model's
tool-use rate here is not comparable to the same model under Ollama; a result
that depends on it must say which server produced it.

Not a product component: it lives in `tools/` and the package never imports it.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence

MAX_BODY = 8 * 1024 * 1024
# Worded after the tool prompt in Meta's own Llama 3.1 chat template, which is
# what Ollama sends that model: given functions, reply with a call. The plain-text
# escape is kept so a model can still answer a question that needs no tool.
TOOL_INSTRUCTION = (
    "Given the following functions, respond with a JSON for a function call with "
    "its proper arguments that best answers the given prompt. Respond with exactly "
    'one JSON object and nothing else, in the format {"tool": "<name>", '
    '"arguments": {...}}. Do not use variables. Answer in plain text only if none '
    "of the functions is relevant, or once a tool result already answers the "
    "prompt.\n\nFunctions:\n"
)


class Backend(Protocol):
    def chat(self, messages: list[dict[str, str]], *, temperature: float, top_p: float | None,
             seed: int | None, max_tokens: int, response_format: dict[str, Any] | None
             ) -> tuple[str, int, int]: ...

    def embed(self, texts: Sequence[str]) -> tuple[list[list[float]], int]: ...


# --- model-independent request handling (unit-tested without a model) -------

def _tool_lines(tools: Sequence[Mapping[str, Any]]) -> str:
    lines = []
    for tool in tools:
        fn = tool.get("function", tool)
        lines.append(json.dumps({"name": fn.get("name"),
                                 "description": fn.get("description", ""),
                                 "parameters": fn.get("parameters", {})}, sort_keys=True))
    return "\n".join(lines)


def to_backend_messages(messages: Sequence[Mapping[str, Any]],
                        tools: Sequence[Mapping[str, Any]] | None) -> list[dict[str, str]]:
    """Ollama messages -> plain role/content pairs any chat template accepts.

    Tool results become user turns and an assistant's tool calls become the
    JSON it would have produced, so templates without tool roles still work.
    """
    out: list[dict[str, str]] = []
    for m in messages:
        role = str(m.get("role", "user"))
        content = str(m.get("content") or "")
        if role == "assistant" and m.get("tool_calls"):
            calls = [{"tool": c.get("function", {}).get("name"),
                      "arguments": c.get("function", {}).get("arguments", {})}
                     for c in m["tool_calls"]]
            content = json.dumps(calls[0] if len(calls) == 1 else calls)
        elif role == "tool":
            # Templates without a tool role see this as a user turn. Saying what
            # comes next is the job a native template's tool role does; without
            # it, small models read the turn as a new request and call the same
            # tool again until the caller's turn limit.
            role, content = "user", (f"Tool result:\n{content}\n\nThe call is done. "
                                     "Reply in plain text now unless a different "
                                     "tool call is still needed.")
        elif role not in ("system", "user", "assistant"):
            role = "user"
        out.append({"role": role, "content": content})
    if tools:
        block = TOOL_INSTRUCTION + _tool_lines(tools)
        if out and out[0]["role"] == "system":
            out[0] = {"role": "system", "content": out[0]["content"] + "\n\n" + block}
        else:
            out.insert(0, {"role": "system", "content": block})
    return out


def merge_system(messages: list[dict[str, str]]) -> list[dict[str, str]]:
    """For templates that reject a system role (Gemma): fold it into the first user turn."""
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    rest = [dict(m) for m in messages if m["role"] != "system"]
    if not system:
        return rest
    for m in rest:
        if m["role"] == "user":
            m["content"] = system + "\n\n" + m["content"]
            return rest
    return [{"role": "user", "content": system}] + rest


_JSON_OBJECT = re.compile(r"\{.*\}", re.DOTALL)


def parse_tool_calls(text: str, tools: Sequence[Mapping[str, Any]] | None
                     ) -> list[dict[str, Any]]:
    """Tool calls in a reply, in Ollama's shape. Unknown tool names are ignored.

    Accepts the instructed `{"tool", "arguments"}` form and the forms models
    fall back to: `{"name", "arguments" | "parameters"}`, optionally inside
    `<tool_call>` tags or a fenced block.
    """
    if not tools:
        return []
    declared = {t.get("function", t).get("name"):
                set(((t.get("function", t).get("parameters") or {}).get("properties") or {}))
                for t in tools}
    names = set(declared)
    stripped = re.sub(r"</?tool_call>|```(?:json)?", "", text).strip()
    # Decode objects one at a time: a model may emit several calls in one reply,
    # and one regex from the first "{" to the last "}" spans them all, which is
    # not JSON, so every call was lost.
    decoder = json.JSONDecoder()
    items: list[Any] = []
    position = stripped.find("{")
    while position != -1:
        try:
            obj, end = decoder.raw_decode(stripped, position)
        except json.JSONDecodeError:
            position = stripped.find("{", position + 1)
            continue
        items.extend(obj if isinstance(obj, list) else [obj])
        position = stripped.find("{", end)
    calls = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = item.get("tool") or item.get("name")
        args = item.get("arguments", item.get("parameters", {}))
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {}
        # Small models sometimes echo the schema's shape around their values:
        # {"properties": {"action": "x"}, "required": [...]}. Unwrap it when the
        # tool declares no parameter called "properties".
        if (isinstance(args, dict) and isinstance(args.get("properties"), dict)
                and "properties" not in declared.get(name, set())
                and set(args) <= {"properties", "required", "type"}):
            args = args["properties"]
        if name in names and isinstance(args, dict):
            calls.append({"function": {"name": name, "arguments": args}})
    return calls


def response_format_for(fmt: Any) -> dict[str, Any] | None:
    if fmt == "json":
        return {"type": "json_object"}
    if isinstance(fmt, dict) and fmt:
        return {"type": "json_object", "schema": fmt}
    return None


def handle_chat(body: Mapping[str, Any], backend_for: Callable[[str], Backend]) -> dict[str, Any]:
    model = str(body.get("model", ""))
    backend = backend_for(model)
    options = body.get("options") or {}
    tools = body.get("tools") or None
    messages = to_backend_messages(body.get("messages") or [], tools)
    started = time.perf_counter()
    text, prompt_tokens, completion_tokens = backend.chat(
        messages,
        temperature=float(options.get("temperature", 0.8)),
        top_p=options.get("top_p"),
        seed=options.get("seed"),
        max_tokens=int(options.get("num_predict", 256)),
        response_format=None if tools else response_format_for(body.get("format")),
    )
    calls = parse_tool_calls(text, tools)
    message: dict[str, Any] = {"role": "assistant", "content": "" if calls else text}
    if calls:
        message["tool_calls"] = calls
    return {
        "model": model,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "message": message,
        "done": True,
        "done_reason": "length" if completion_tokens >= int(options.get("num_predict", 256))
        else "stop",
        "prompt_eval_count": prompt_tokens,
        "eval_count": completion_tokens,
        "total_duration": int((time.perf_counter() - started) * 1e9),
    }


def handle_embed(body: Mapping[str, Any], backend_for: Callable[[str], Backend]) -> dict[str, Any]:
    model = str(body.get("model", ""))
    raw = body.get("input", [])
    texts = [raw] if isinstance(raw, str) else [str(x) for x in raw]
    vectors, tokens = backend_for(model).embed(texts)
    return {"model": model, "embeddings": vectors, "prompt_eval_count": tokens}


# --- llama.cpp backend ---------------------------------------------------------

class LlamaCppBackend:
    """One GGUF model. llama.cpp contexts are not thread-safe, hence the lock."""

    def __init__(self, path: str, embedding: bool, n_ctx: int, threads: int | None) -> None:
        from llama_cpp import Llama

        self.lock = threading.Lock()
        self.llm = Llama(model_path=path, n_ctx=n_ctx, embedding=embedding,
                         n_threads=threads, verbose=False)
        self._merge_system = False

    def chat(self, messages, *, temperature, top_p, seed, max_tokens, response_format):
        kwargs: dict[str, Any] = {"temperature": temperature, "max_tokens": max_tokens}
        if top_p is not None:
            kwargs["top_p"] = top_p
        if seed is not None:
            kwargs["seed"] = int(seed)
        if response_format is not None:
            kwargs["response_format"] = response_format
        with self.lock:
            msgs = merge_system(messages) if self._merge_system else messages
            try:
                out = self.llm.create_chat_completion(messages=msgs, **kwargs)
            except Exception as exc:  # e.g. Gemma: "System role not supported"
                if self._merge_system or "system" not in str(exc).lower():
                    raise
                self._merge_system = True
                out = self.llm.create_chat_completion(messages=merge_system(messages), **kwargs)
        usage = out.get("usage") or {}
        return (out["choices"][0]["message"].get("content") or "",
                int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0))

    def embed(self, texts):
        # One text per call: llama.cpp refuses a multi-sequence batch for an
        # encoder-only model loaded with one sequence slot ("llama_decode
        # returned -1"), so a list is embedded as a loop.
        vectors, tokens = [], 0
        with self.lock:
            for text in texts:
                out = self.llm.create_embedding(text)
                vectors.append(out["data"][0]["embedding"])
                tokens += int((out.get("usage") or {}).get("prompt_tokens") or 0)
        return vectors, tokens


class Registry:
    """name -> GGUF path, loaded on first use and evicted least-recently-used."""

    def __init__(self, chat: Mapping[str, str], embed: Mapping[str, str], max_loaded: int,
                 n_ctx: int, threads: int | None,
                 factory: Callable[[str, bool], Backend] | None = None) -> None:
        self.paths = {**{k: (v, False) for k, v in chat.items()},
                      **{k: (v, True) for k, v in embed.items()}}
        self.max_loaded = max_loaded
        self.loaded: OrderedDict[str, Backend] = OrderedDict()
        self.lock = threading.Lock()
        self.factory = factory or (lambda path, emb: LlamaCppBackend(path, emb, n_ctx, threads))

    def resolve(self, name: str) -> str:
        if name in self.paths:
            return name
        if name.endswith(":latest") and name[:-7] in self.paths:
            return name[:-7]
        if f"{name}:latest" in self.paths:
            return f"{name}:latest"
        raise KeyError(name)

    def get(self, name: str) -> Backend:
        key = self.resolve(name)
        with self.lock:
            if key in self.loaded:
                self.loaded.move_to_end(key)
                return self.loaded[key]
            while len(self.loaded) >= self.max_loaded:
                self.loaded.popitem(last=False)
            path, emb = self.paths[key]
            backend = self.factory(path, emb)
            self.loaded[key] = backend
            return backend

    def tags(self) -> dict[str, Any]:
        models = []
        for name, (path, _) in sorted(self.paths.items()):
            size = Path(path).stat().st_size if Path(path).exists() else 0
            models.append({"name": name, "model": name, "size": size,
                           "details": {"format": "gguf", "file": Path(path).name}})
        return {"models": models}


def make_handler(registry: Registry) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:  # quiet by default
            pass

        def _reply(self, status: int, payload: Mapping[str, Any]) -> None:
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/api/tags":
                self._reply(HTTPStatus.OK, registry.tags())
            elif self.path == "/api/version":
                self._reply(HTTPStatus.OK, {"version": "0.0.0-llama.cpp-compat"})
            else:
                self._reply(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 < length <= MAX_BODY:
                self.close_connection = True
                self._reply(HTTPStatus.BAD_REQUEST, {"error": "bad Content-Length"})
                return
            try:
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError("body must be an object")
                if self.path == "/api/chat":
                    self._reply(HTTPStatus.OK, handle_chat(body, registry.get))
                elif self.path == "/api/embed":
                    self._reply(HTTPStatus.OK, handle_embed(body, registry.get))
                else:
                    self._reply(HTTPStatus.NOT_FOUND, {"error": "not found"})
            except KeyError as exc:
                self._reply(HTTPStatus.NOT_FOUND, {"error": f"model {exc} not found"})
            except (ValueError, json.JSONDecodeError) as exc:
                self._reply(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001 - report, keep serving
                self._reply(HTTPStatus.INTERNAL_SERVER_ERROR,
                            {"error": f"{type(exc).__name__}: {exc}"})

    return Handler


def _pairs(values: Sequence[str], flag: str) -> dict[str, str]:
    out = {}
    for value in values:
        name, sep, path = value.partition("=")
        if not sep or not name or not path:
            raise SystemExit(f"{flag} expects NAME=PATH, got {value!r}")
        out[name] = path
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--model", action="append", default=[], help="NAME=PATH to a chat GGUF")
    p.add_argument("--embed", action="append", default=[], help="NAME=PATH to an embedding GGUF")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=11434)
    p.add_argument("--ctx", type=int, default=8192, help="context length per model")
    p.add_argument("--threads", type=int, default=None)
    p.add_argument("--max-loaded", type=int, default=4, help="models kept in memory at once")
    args = p.parse_args(argv)
    chat, embed = _pairs(args.model, "--model"), _pairs(args.embed, "--embed")
    if not chat and not embed:
        p.error("give at least one --model or --embed")
    registry = Registry(chat, embed, args.max_loaded, args.ctx, args.threads)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(registry))
    print(f"serving {sorted(registry.paths)} on http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
