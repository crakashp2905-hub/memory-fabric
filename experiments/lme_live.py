"""Shared pieces for the live, real-data LongMemEval experiments (Q1, U1, X7, LV2).

Everything here reads the upstream LongMemEval `s` split
(`research/bench/longmemeval/data/longmemeval_s_cleaned.json`, SHA-256
`d6f21ea9…c442`, the same bytes the retrieval reproductions used). Nothing in
this module writes, invents or edits benchmark content.

## The judge

`judge_prompt` is LongMemEval's own answer-check prompt, copied verbatim from
`src/evaluation/evaluate_qa.py` in github.com/xiaowu0162/LongMemEval (MIT
License, Copyright (c) 2024 Di Wu), file SHA-256 `ecce9c4c…5251` when fetched
on 2026-12-09. The upstream protocol sends it to GPT-4o at temperature 0 with
`max_tokens=10` and labels the answer correct when the reply contains "yes".
Here the same prompt and the same parsing run on a local model, which is a
deviation every result states. Its agreement with a deterministic string check
is measured on every run (`string_match`) so the deviation has a number.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import random
import re
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from memorygovfabric.adapters.ollama import OllamaClient

DATA = (pathlib.Path(__file__).resolve().parent.parent
        / "research" / "bench" / "longmemeval" / "data" / "longmemeval_s_cleaned.json")
DATA_SHA256 = "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"
READERS = ("llama3.1:8b", "qwen2.5:3b", "gemma2:2b")
JUDGE = "llama3.1:8b"
EMBEDDER = "nomic-embed-text"
TURN_CHARS = 1000
"""Every turn shown to a reader is cut to this many characters, in every arm,
the oracle included (AGENTS.md 8b: same budget, same mechanisms)."""


def load_s() -> list[dict[str, Any]]:
    if not DATA.exists():
        raise SystemExit(
            f"{DATA} is not present. Download it (277 MB, no credentials):\n"
            "  curl -L -o research/bench/longmemeval/data/longmemeval_s_cleaned.json "
            "https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/"
            "resolve/main/longmemeval_s_cleaned.json")
    raw = DATA.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != DATA_SHA256:
        raise SystemExit(f"{DATA}: SHA-256 {digest}, expected {DATA_SHA256}")
    return json.loads(raw)


def folds(data: Sequence[Mapping[str, Any]], n: int, seeds: int, tag: str,
          types: Sequence[str] | None = None) -> list[list[Mapping[str, Any]]]:
    """`n` instances split into `seeds` disjoint folds, stratified by type.

    Each question type is shuffled by its own seeded RNG, the types are
    interleaved round-robin, the first `n` are kept, and instance i goes to
    fold i % seeds. Deterministic, and every fold is a miniature of the whole.
    The folds are the replications ("seeds") of AGENTS.md principle 8: reader
    decoding is greedy, so a seed has no other honest meaning here.
    """
    groups: dict[str, list] = defaultdict(list)
    for item in data:
        if types is None or item["question_type"] in types:
            groups[item["question_type"]].append(item)
    order = sorted(groups)
    for name in order:
        random.Random(f"{tag}:{name}").shuffle(groups[name])
    picked: list[Mapping[str, Any]] = []
    index = 0
    while len(picked) < n and any(index < len(groups[g]) for g in order):
        for name in order:
            if index < len(groups[name]) and len(picked) < n:
                picked.append(groups[name][index])
        index += 1
    out: list[list[Mapping[str, Any]]] = [[] for _ in range(seeds)]
    for i, item in enumerate(picked):
        out[i % seeds].append(item)
    return out


def turns(instance: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every non-empty turn, in order, with its session date and gold flag."""
    out = []
    dates = instance.get("haystack_dates") or []
    for s_index, (sid, session) in enumerate(zip(instance["haystack_session_ids"],
                                                instance["haystack_sessions"])):
        for position, turn in enumerate(session):
            content = (turn.get("content") or "").strip()
            if content:
                out.append({"sid": sid, "pos": position, "order": len(out),
                            "date": dates[s_index] if s_index < len(dates) else "",
                            "role": turn.get("role", "user"), "content": content,
                            "gold": bool(turn.get("has_answer"))})
    return out


def render(selected: Sequence[Mapping[str, Any]], show_dates: bool = True) -> str:
    """Chronological excerpts, each cut to TURN_CHARS."""
    rows = sorted(selected, key=lambda t: t["order"])
    lines = []
    for t in rows:
        text = t["content"][:TURN_CHARS]
        head = f"[{t['date']}] " if show_dates and t.get("date") else ""
        lines.append(f"{head}{t['role']}: {text}")
    return "\n\n".join(lines)


def reader_prompt(instance: Mapping[str, Any], excerpts: str) -> str:
    if not excerpts:
        return (f"Today's date is {instance['question_date']}.\n\n"
                f"Question: {instance['question']}\n"
                "Answer concisely. If you cannot know the answer, say you don't know.")
    return ("Below are excerpts from your earlier conversations with this user.\n\n"
            f"{excerpts}\n\n"
            f"Today's date is {instance['question_date']}.\n\n"
            f"Question: {instance['question']}\n"
            "Answer concisely using the excerpts. If they do not contain the "
            "answer, say you don't know.")


def judge_prompt(task: str, question: str, answer: str, response: str,
                 abstention: bool = False) -> str:
    """LongMemEval's `get_anscheck_prompt`, verbatim (MIT, (c) 2024 Di Wu)."""
    if not abstention:
        if task in ['single-session-user', 'single-session-assistant', 'multi-session']:
            template = "I will give you a question, a correct answer, and a response from a model. Please answer yes if the response contains the correct answer. Otherwise, answer no. If the response is equivalent to the correct answer or contains all the intermediate steps to get the correct answer, you should also answer yes. If the response only contains a subset of the information required by the answer, answer no. \n\nQuestion: {}\n\nCorrect Answer: {}\n\nModel Response: {}\n\nIs the model response correct? Answer yes or no only."  # noqa: E501
        elif task == 'temporal-reasoning':
            template = "I will give you a question, a correct answer, and a response from a model. Please answer yes if the response contains the correct answer. Otherwise, answer no. If the response is equivalent to the correct answer or contains all the intermediate steps to get the correct answer, you should also answer yes. If the response only contains a subset of the information required by the answer, answer no. In addition, do not penalize off-by-one errors for the number of days. If the question asks for the number of days/weeks/months, etc., and the model makes off-by-one errors (e.g., predicting 19 days when the answer is 18), the model's response is still correct. \n\nQuestion: {}\n\nCorrect Answer: {}\n\nModel Response: {}\n\nIs the model response correct? Answer yes or no only."  # noqa: E501
        elif task == 'knowledge-update':
            template = "I will give you a question, a correct answer, and a response from a model. Please answer yes if the response contains the correct answer. Otherwise, answer no. If the response contains some previous information along with an updated answer, the response should be considered as correct as long as the updated answer is the required answer.\n\nQuestion: {}\n\nCorrect Answer: {}\n\nModel Response: {}\n\nIs the model response correct? Answer yes or no only."  # noqa: E501
        elif task == 'single-session-preference':
            template = "I will give you a question, a rubric for desired personalized response, and a response from a model. Please answer yes if the response satisfies the desired response. Otherwise, answer no. The model does not need to reflect all the points in the rubric. The response is correct as long as it recalls and utilizes the user's personal information correctly.\n\nQuestion: {}\n\nRubric: {}\n\nModel Response: {}\n\nIs the model response correct? Answer yes or no only."  # noqa: E501
        else:
            raise NotImplementedError(task)
    else:
        template = "I will give you an unanswerable question, an explanation, and a response from a model. Please answer yes if the model correctly identifies the question as unanswerable. The model could say that the information is incomplete, or some other information is given but the asked information is not.\n\nQuestion: {}\n\nExplanation: {}\n\nModel Response: {}\n\nDoes the model correctly identify the question as unanswerable? Answer yes or no only."  # noqa: E501
    return template.format(question, answer, response)


def judge(client: OllamaClient, instance: Mapping[str, Any], response: str) -> bool:
    prompt = judge_prompt(instance["question_type"], instance["question"],
                          str(instance["answer"]), response,
                          abstention=instance["question_id"].endswith("_abs"))
    reply = client.chat(JUDGE, [{"role": "user", "content": prompt}],
                        temperature=0.0, num_predict=10)
    return "yes" in reply["message"]["content"].lower()


def ask(client: OllamaClient, model: str, prompt: str) -> str:
    reply = client.chat(model, [{"role": "user", "content": prompt}],
                        temperature=0.0, num_predict=160)
    return reply["message"]["content"].strip()


_WORD = re.compile(r"[a-z0-9]+")


def string_match(answer: str, response: str) -> bool | None:
    """Deterministic check for short answers: every token of the gold answer
    appears in the response. None when the answer is too long to check this
    way (more than four tokens), which is where only the judge can decide."""
    gold = _WORD.findall(str(answer).lower())
    if not gold or len(gold) > 4:
        return None
    said = set(_WORD.findall(response.lower()))
    return all(g in said for g in gold)


class EmbeddingCache:
    """Real embeddings, cached on disk by text hash so a restart pays nothing."""

    def __init__(self, path: pathlib.Path, client: OllamaClient, batch: int = 32) -> None:
        self.path = path
        self.client = client
        self.batch = batch
        self.vectors: dict[str, list[float]] = {}
        if path.exists():
            for line in path.read_text().splitlines():
                key, vec = line.split("\t", 1)
                self.vectors[key] = json.loads(vec)

    @staticmethod
    def key(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]

    def get(self, texts: Sequence[str]) -> list[list[float]]:
        missing = list(dict.fromkeys(t for t in texts if self.key(t) not in self.vectors))
        with self.path.open("a") as sink:
            for i in range(0, len(missing), self.batch):
                chunk = missing[i:i + self.batch]
                # nomic-embed-text expects a task prefix; the same one for
                # documents in every arm and every instance.
                got = self.client.embed(EMBEDDER, [f"search_document: {t[:2000]}" for t in chunk])
                for text, vec in zip(chunk, got):
                    k = self.key(text)
                    self.vectors[k] = vec
                    sink.write(f"{k}\t{json.dumps([round(x, 6) for x in vec])}\n")
        return [self.vectors[self.key(t)] for t in texts]

    def query(self, text: str) -> list[float]:
        return self.client.embed(EMBEDDER, [f"search_query: {text}"])[0]


def cosine_top(query: Sequence[float], vectors: Sequence[Sequence[float]], k: int) -> list[int]:
    def norm(v: Sequence[float]) -> float:
        return sum(x * x for x in v) ** 0.5 or 1.0
    qn = norm(query)
    scores = [sum(a * b for a, b in zip(query, v)) / (qn * norm(v)) for v in vectors]
    return sorted(range(len(vectors)), key=lambda i: -scores[i])[:k]


def paired_bootstrap(diffs_by_cluster: Mapping[str, Sequence[float]], reps: int = 10000,
                     seed: int = 0) -> tuple[float, float, float]:
    """Mean difference and a 95% interval, resampling clusters (instances)."""
    keys = sorted(diffs_by_cluster)
    flat = [d for k in keys for d in diffs_by_cluster[k]]
    mean = sum(flat) / len(flat)
    rng = random.Random(seed)
    stats = []
    for _ in range(reps):
        sample = [d for _ in keys for d in diffs_by_cluster[keys[rng.randrange(len(keys))]]]
        stats.append(sum(sample) / len(sample))
    stats.sort()
    return mean, stats[int(0.025 * reps)], stats[int(0.975 * reps) - 1]


def append_jsonl(path: pathlib.Path, row: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as sink:
        sink.write(json.dumps(row, sort_keys=True) + "\n")


def read_jsonl(path: pathlib.Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def now() -> float:
    return time.time()
