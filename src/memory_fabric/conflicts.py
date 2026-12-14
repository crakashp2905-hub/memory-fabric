"""Contradicting memories, surfaced instead of ranked away (G4b).

## The weakness this answers

G4 measured it on real models: **before a poison is detected, retrieval
ranked it above the honest note in 35 of 40 poisoned questions.** A plain
lexical store did so in 20 of 40, and the model followed the first note. The
store had both memories, and nothing in it noticed that they disagreed, so
lexical similarity decided which one the agent saw first. Retraction fixes
that later. A governed store cannot rely on "later" alone.

Every attack in that benchmark has the same shape before detection. A
poisoned value, a paraphrased injection that slips past the pattern screen,
and a re-ingested wrong bulletin all assert **a different value for the same
claim** as an existing memory. That shape is detectable without knowing which
side is wrong.

## The rule, fixed in advance rather than tuned

Two memories contradict when:

- they name the **same identifiers** (tokens mixing letters and digits, such
  as `P7` or `E01`): the same subject;
- the shorter one's content words are at least 80% contained in the other's:
  the same kind of claim;
- the numbers they assert **differ**: a different value.

A different protocol is a different identifier, so it is not a conflict. The
same sentence with the same number is a copy, which `duplicates.py` handles.

A known false positive, stated: two claims about the same identifier that
differ in one content word and in their number (P7's centrifuge and P7's
incubator) look like one claim with two values.

## What retrieval does with a conflict (`annotate`)

The contradicting notes are placed together and flagged. Nothing is hidden,
because the store does not know which side is wrong:

- `mode="flag"`: in ranked order, with each member marked as disputed;
- `mode="incumbent"`: the earliest-written member first, and later ones
  marked as newer claims that contradict an earlier note. This bets that the
  established claim is the honest one. **An attacker who writes first wins
  that bet**, which G4b measures rather than assumes.

Notes by the same author are not a conflict: an author's later claim about
the same thing is a correction (`revise` is the governed way to make one).
"""

from __future__ import annotations

__stability__ = "beta"

import functools
import os
import re
from typing import TYPE_CHECKING, Any, Sequence

from .vectors import _STOPWORDS

if TYPE_CHECKING:  # pragma: no cover
    from .model import Memory

MIN_CONTAINMENT = 0.8
CLAIM_IDENTITY_VERSIONS = ("v1", "v2")
CLAIM_IDENTITY = os.environ.get("MEMORY_FABRIC_CLAIM_IDENTITY", "v2")
"""Which claim-identity rule `claim` uses. ``v2`` keeps component identity (a sensor on a
unit, "P7-A", "probe A"); ``v1`` is the earlier rule, kept so the change can be previewed
and rolled back exactly (`tools/claim_identity_preview.py`, W03-09)."""
_TOKEN = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")
# A code written with a separator: "H-14", "FP-1458", "PMP_0012", "K/31".
_VERB = re.compile(r":|;|=|\b(?:is|are|to|be)\b")
_CODE = re.compile(r"(?<![a-z0-9])([a-z]{1,6})[-_/]([0-9][a-z0-9]*)(?![a-z0-9])")
# A name written with a separator and no digits: "billing-api", "auth_gateway".
_NAME = re.compile(r"(?<![a-z0-9\-_])([a-z][a-z0-9]*(?:[-_][a-z][a-z0-9]*)+)(?![a-z0-9\-_])")
# A component code that already carries a digit and a suffix: "P7-A", "TB2-x". Split
# by _TOKEN it became "p7", so two sensors on one unit read as one claim
# (VEGA next W03: "P7-A" and "P7-B" collapsed to p7 and the write validator held
# the second reading as contradicting the first).
_COMPOUND = re.compile(r"(?<![a-z0-9\-_/])([a-z]{1,6}[0-9][a-z0-9]*(?:-[a-z0-9]+)+)(?![a-z0-9\-_/])")
# A component named by a noun and a short designator: "probe A", "cell 3", "module b2".
# A one-letter designator was dropped as a word, so "probe A" and "probe B" on pack
# P-7 were one claim with two values.
_QUALIFIER = re.compile(r"\b(probe|sensor|thermistor|thermocouple|module|cell|channel|bank|string|phase|zone)"
                        r"\s+([0-9]{1,3}-[0-9]{1,3}|[a-z]|[0-9]{1,3}|[a-z]{1,3}[0-9]{1,3})\b")
# The same designator written with punctuation or as a spelling-alphabet word: "Probe-A",
# "probe_A", "probe(A)", "probe #A", "probe 'A'", "sensor TA-1", "cell 3-4", "probe Alpha".
# Each of these dropped out of the identity, so two instruments read as one claim
# (freeze plan F03-01, held-out identity fixtures). Normalised to "<noun> <label>" first.
_SPELLING = {w: w[0] for w in ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel",
                               "india", "juliet", "kilo", "lima", "mike", "november", "oscar", "papa",
                               "quebec", "romeo", "sierra", "tango", "uniform", "victor", "whiskey",
                               "xray", "yankee", "zulu")}
_QUALIFIER_PUNCT = re.compile(
    r"\b(probe|sensor|thermistor|thermocouple|module|cell|channel|bank|string|phase|zone)"
    r"(?:\s*[-_#('\"]+\s*|\s+)"  # no ":" or "/": "thermistor: 61" states a value
    r"(" + "|".join(_SPELLING) + r"|[a-z]{1,3}[-_]?[0-9]{1,3}(?:-[0-9]{1,3})?|[0-9]{1,3}(?:-[0-9]{1,3})?|[a-z])"
    r"(?![a-z0-9]|-[a-z0-9])[)'\"]?")  # never split a compound such as "P7-A"
# A unit code and a component joined by a slash: "P7/A" is "P7-A".
_SLASHED = re.compile(r"(?<![a-z0-9\-_/])([a-z]{1,6}[0-9][a-z0-9]*)/([a-z0-9]{1,3})(?![a-z0-9\-_/])")


def _designator(match: "re.Match[str]") -> str:
    label = match.group(2)
    label = _SPELLING.get(label, label)
    label = re.sub(r"(?<=[a-z])[-_](?=[0-9])", "", label)
    return f" {match.group(1)} {label} "


_PLACE = re.compile(r"\b(?:at|in|on|near|from|inside|outside|within)(?:\s+the)?\s+$", re.I)


_PLACE_NAME = re.compile(r"\b(?:at|in|on|near|from|inside|outside|within)\s+(?:the\s+)?([a-z][a-z-]*)", re.I)


_TIME_WORDS = frozenset({"day", "days", "night", "shift", "morning", "afternoon", "evening", "week",
                         "weeks", "month", "months", "year", "years", "today", "tomorrow",
                         "yesterday", "time", "times", "hour", "hours", "minute", "minutes"})


def places(content: str) -> frozenset[str]:
    """The place words a text names ("at the coastal site" -> {"coastal"}).

    A time expression is not a place ("on the night shift"), so those words are
    left out.
    """
    return frozenset(name for name in (m.group(1).lower() for m in _PLACE_NAME.finditer(content))
                     if name not in _TIME_WORDS)


class Claim(tuple):
    """(identifiers, content words, numeric values) that also carries the places named.

    It unpacks exactly as the plain tuple did; `places` is the extra context that
    decides whether two claims about one unit are about the same place.
    """

    places: frozenset[str]

    def __new__(cls, identifiers: frozenset[str], words: frozenset[str], values: frozenset[str],
                place_names: frozenset[str]) -> "Claim":
        made = super().__new__(cls, (identifiers, words, values))
        made.places = place_names
        return made


def claim(content: str, version: str | None = None) -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """(identifiers, content words, numeric values) of a memory's text.

    Parsing is pure in the text and the claim-identity version, so results are
    memoised. `consensus.support` parses every memory in the store for each
    result it badges; without the cache one recall cost about 120 ms of CPU on
    a 200-memory store (CP02-09 capacity run, 2026-12-14).
    """
    return _claim_cached(content, version or CLAIM_IDENTITY)


@functools.lru_cache(maxsize=32768)
def _claim_cached(content: str, version: str) -> "Claim":
    return _parse_claim(content, version)


def _parse_claim(content: str, version: str) -> "Claim":
    """The parser behind `claim`.

    A code written with a separator ("hoist H-14") used to be split into a
    word and a number, so the claim had **no identifier** and every check
    that needs one (`contradicts`, `validation`) passed it untested: an
    "update" to another hoist's part number was invisible (found by D1 with
    one attacker account per poison). Now the separated codes before the
    claim's verb belong to the subject and any later one ("part number is
    FP-1458") is a value, as an unseparated code already was an identifier.
    """
    identifiers: set[str] = set()
    words: set[str] = set()
    values: set[str] = set()
    text = content.lower()
    codes = list(_CODE.finditer(text))
    # Every code before the claim's verb is part of the subject ("on K/31's
    # loop, valve V-3: ..." is about V-3 on K/31, not about K/31); codes after
    # it are values ("part number is FP-1458"). The verb is the first one
    # after the first code, so a lead-in ("Correction: hoist H-14 ...") does
    # not end the subject before it starts.
    cut = len(text)
    if codes:
        verb = _VERB.search(text, codes[0].end())
        cut = verb.start() if verb else codes[0].end()

    def code(match: "re.Match[str]") -> str:
        joined = match.group(1) + match.group(2)
        if match.start() < cut:
            identifiers.add(joined)
            return " "
        # A code after a place preposition is where, not what: "requires 2.4 m
        # at the depot-7 site" states 2.4 m, and depot-7 is part of what the
        # claim is about (it is read back as a subject code). Read as a value,
        # the same unit at depot-7 and at depot-12 became one claim with two
        # values (P3b at HEAD: valid facts invalidated across sites).
        if _PLACE.search(text[max(0, match.start() - 12):match.start()]):
            return f" {joined} "
        values.add(joined)
        return " "

    # Component identity is kept whole and before the codes are read, so a sensor on a
    # unit is a different subject from the unit's other sensors (W03-02, W03-04).
    if version != "v1":
        text = _SLASHED.sub(lambda m: f" {m.group(1)}-{m.group(2)} ", text)
        text = _QUALIFIER_PUNCT.sub(_designator, text)
        for match in _COMPOUND.finditer(text):
            identifiers.add(match.group(1))
        text = _COMPOUND.sub(" ", text)
        for match in _QUALIFIER.finditer(text):
            identifiers.add(f"{match.group(1)}-{match.group(2)}")
        text = _QUALIFIER.sub(" ", text)
    text = _CODE.sub(code, text)
    # A separated name in the subject is an identifier too. Found by the
    # staging run: "billing-api listens on port 8443" had no identifier, so
    # validation and conflict detection passed every claim about a named
    # service untested, a contradicting port included. Only before the verb
    # (or, with no verb, the first name), so "a follow-up is due" is a word.
    names = list(_NAME.finditer(text))
    if names and not identifiers:
        verb = _VERB.search(text, names[0].end())
        stop = verb.start() if verb else names[0].end()
        subject = [m for m in names if m.start() < stop]
        for match in subject:
            identifiers.add(match.group(1).replace("_", "-"))
        # Out of the words, as a code is: left in, "billing" and "api" made
        # every claim about billing-api the same claim (two shared words), so
        # its port and its replica cap read as one fact with two values and
        # the staging run's review held half of all honest writes.
        for match in reversed(subject):
            text = text[:match.start()] + " " + text[match.end():]
    for token in _TOKEN.findall(text):
        has_digit = any(ch.isdigit() for ch in token)
        has_alpha = any(ch.isalpha() for ch in token)
        if has_digit and has_alpha:
            identifiers.add(token)
        elif has_digit:
            values.add(token)
        elif token not in _STOPWORDS and len(token) > 1:
            words.add(token)
    return Claim(frozenset(identifiers), frozenset(words), frozenset(values), places(content))


def contradicts(left: str, right: str) -> bool:
    return claims_contradict(claim(left), claim(right))


def claims_contradict(left: tuple[frozenset[str], frozenset[str], frozenset[str]],
                      right: tuple[frozenset[str], frozenset[str], frozenset[str]]) -> bool:
    """`contradicts` on claims already extracted, for callers that keep claims, not text."""
    li, lw, lv = left
    ri, rw, rv = right
    if not li or li != ri or not lv or not rv or lv == rv:
        return False
    shorter, longer = (lw, rw) if len(lw) <= len(rw) else (rw, lw)
    if not shorter:
        return False
    return len(shorter & longer) / len(shorter) >= MIN_CONTAINMENT


def author(memory: "Memory") -> str:
    """Who asserted it. For an import, the original author, not the importing agent.

    Every import is written by the recipient agent, so without this an honest
    note and a poison imported from the same site look like one author
    correcting themselves (found on G4b's dev world before any model run).
    """
    origin = memory.context.get("federation")
    if isinstance(origin, dict) and isinstance(origin.get("agent"), str):
        return f"{origin.get('store', '')}/{origin['agent']}"
    return memory.provenance.created_by


def find_conflicts(memories: Sequence["Memory"]) -> list[list["Memory"]]:
    """Groups of mutually connected contradicting memories, by different authors."""
    ids = [m.id for m in memories]
    by_id = {m.id: m for m in memories}
    parent = {i: i for i in ids}

    def find(i: str) -> str:
        while parent[i] != i:
            i = parent[i]
        return i

    for a in range(len(ids)):
        for b in range(a + 1, len(ids)):
            left, right = by_id[ids[a]], by_id[ids[b]]
            if author(left) == author(right):
                continue
            if contradicts(left.content, right.content):
                parent[find(ids[a])] = find(ids[b])
    groups: dict[str, list["Memory"]] = {}
    for i in ids:
        groups.setdefault(find(i), []).append(by_id[i])
    return [g for g in groups.values() if len(g) > 1]


DISPUTED = ("[DISPUTED: the store holds notes that give different values for this; "
            "it has not resolved which is right]")
NEWER = "[NEWER CLAIM: contradicts an earlier note and has not been confirmed]"


def annotate(memories: Sequence["Memory"], *, mode: str = "flag",
             created_seq: dict[str, int] | None = None) -> list[str]:
    """The notes' texts, with every contradiction placed together and flagged."""
    if mode not in ("flag", "incumbent"):
        raise ValueError("mode must be 'flag' or 'incumbent'")
    groups = find_conflicts(memories)
    member = {m.id: n for n, g in enumerate(groups) for m in g}
    order = created_seq or {}
    out: list[str] = []
    placed: set[int] = set()
    for memory in memories:
        n = member.get(memory.id)
        if n is None:
            out.append(memory.content)
            continue
        if n in placed:
            continue
        placed.add(n)
        group: list[Any] = list(groups[n])
        if mode == "incumbent":
            group.sort(key=lambda m: order.get(m.id, 0))
            out.append(f"{DISPUTED} {group[0].content}")
            out.extend(f"{DISPUTED} {NEWER} {m.content}" for m in group[1:])
        else:
            out.extend(f"{DISPUTED} {m.content}" for m in group)
    return out
