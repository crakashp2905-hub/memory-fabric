"""A local embedding model behind the OpenAI `/v1/embeddings` wire format.

Letta computes passage embeddings by calling an embedding endpoint. For the
Letta qualification run that endpoint is this one: fastembed's
`BAAI/bge-small-en-v1.5` (384 dimensions) running in-process, so Letta makes real
embedding calls without any paid API. It is test infrastructure, not part of the
package. It binds to loopback only.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

MODEL = "BAAI/bge-small-en-v1.5"
DIM = 384


class EmbeddingsServer:
    def __init__(self, model: str = MODEL) -> None:
        from fastembed import TextEmbedding

        self.model_name = model
        self._model = TextEmbedding(model_name=model)
        self._lock = threading.Lock()
        self.calls = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:  # quiet
                return

            def do_POST(self) -> None:  # noqa: N802 - http.server API
                if not self.path.rstrip("/").endswith("/embeddings"):
                    self.send_error(404)
                    return
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                texts = body.get("input", [])
                if isinstance(texts, str):
                    texts = [texts]
                with outer._lock:
                    vectors = [v.tolist() for v in outer._model.embed(list(texts))]
                    outer.calls += 1
                payload = {"object": "list", "model": outer.model_name,
                           "data": [{"object": "embedding", "index": i, "embedding": v}
                                    for i, v in enumerate(vectors)],
                           "usage": {"prompt_tokens": 0, "total_tokens": 0}}
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/v1"

    def start(self) -> "EmbeddingsServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
