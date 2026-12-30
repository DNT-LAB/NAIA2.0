"""Assist's request -> interpretation -> execution boundary, with the calling agent as interpreter.

A Draft result can be continued without asking another model to run. Only unresolved
source spans can be translated by a follow-up. Translation never authorizes generation.
"""
from __future__ import annotations

import json
import re
from typing import Any

from core.agent_explore import ExploreError


def pending(read: list[dict]) -> list[str]:
    return list(dict.fromkeys(term for item in read for term in
                              ([item["said"]] if item.get("do") and item.get("no_tag") else item.get("unread", []))))


def describe(service: Any, state: dict, read: list[dict], phrases: list[str], people: int | None) -> dict:
    """Keep semantic obligations separate from the subset that could be counted."""
    idx = service.index()
    required = list(dict.fromkeys([*(chip["text"] for chip in state["include"]),
                                    *(part["tag"] for part in read if part.get("tag"))]))
    by_group = {tag: service.group_of(tid) for tag in required if (tid := idx.resolve(tag)) is not None}
    missing = pending(read)
    return {"task": "scene", "goal": "find", "people": people, "include": required,
            "actions": [tag for tag in required if by_group.get(tag) == "action"],
            "objects": [tag for tag in required if by_group.get(tag) == "object"],
            "exclude": [chip["text"] for chip in state["exclude"]], "phrases": list(phrases), "unresolved": missing,
            "status": "resolve" if missing else "ready"}


def interpret(args: Any, service: Any) -> None:
    """Merge the second turn with Assist v2. An unverified translation cannot resolve an ambiguous request."""
    if not getattr(args, "resolve", None):
        return
    from core import assist_v2
    from core.assist_korean import KoreanAnalysis

    unresolved = getattr(args, "unresolved", ())
    try:
        items = json.loads(args.resolve)
    except (ValueError, TypeError) as exc:
        raise ExploreError("invalid_arguments", "resolve must be a list of ko/en pairs") from exc
    if not isinstance(items, list) or not 1 <= len(items) <= assist_v2.MAX_INCLUDE:
        raise ExploreError("invalid_arguments", "Give 1 to 16 unresolved terms at a time")
    translated: dict[str, str] = {}
    for pair in items:
        if (not isinstance(pair, dict) or set(pair) - {"ko", "en", "literal"} or not isinstance(pair.get("ko"), str)
                or not isinstance(pair.get("literal", False), bool)
                or pair["ko"] not in unresolved or pair["ko"] in translated or not isinstance(pair.get("en"), str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 '()_-]{0,59}", pair["en"].strip())):
            raise ExploreError("invalid_arguments", "Use one short English term per unresolved span, without commas. Ask if unclear.",
                               {"unresolved": unresolved})
        translated[pair["ko"]] = pair["en"].strip()
    idx = service.index()

    def canonical(word: str) -> str | None:
        tid = idx.resolve(word)
        return idx.by_id[tid] if tid is not None else None

    vocab = assist_v2.TagVocab(canonical=canonical, count=lambda word: int(idx.obs_arr[idx.resolve(word)]) if idx.resolve(word) is not None else 0,
                               role=lambda word: idx.role.get(idx.resolve(word)))
    route = assist_v2.parse_route(json.dumps({"task": "scene", "goal": "find",
                                             "include": [{"ko": ko, "en": en} for ko, en in translated.items()]}))
    merged = assist_v2.merge(route, KoreanAnalysis(), vocab, text=" ".join(translated))
    recap = assist_v2.make_recap(merged, partition=args.persons or "", rating=args.ratings)
    if recap["exclude"]:
        raise ExploreError("invalid_arguments", "Use exclude for negative conditions instead of a positive interpretation")
    additions, unverified = [], {}
    literal = {pair["ko"] for pair in items if pair.get("literal")}
    for ko, en in translated.items():
        tag = assist_v2.exact_english(en.lower(), vocab)
        if tag and tag in recap["include"]:
            additions.append(tag)
        elif ko in literal:
            additions.append(en)
        else:
            unverified[ko] = en
    args.query = ", ".join(filter(None, [args.query, *additions]))
    args.unverified = unverified
    args.interpreted = {ko: en for ko, en in translated.items() if ko not in unverified}
    args.unresolved = [term for term in unresolved if term not in args.interpreted]


def require_ready(unresolved: list[str], result: str) -> None:
    if unresolved:
        raise ExploreError("intent_unresolved", "Part of the request was not understood. No prompt or image was submitted.",
                           {"unresolved": unresolved, "from": result,
                            "next": "Use Draft (explore) with from and resolve [{ko: the original span, en: its short English meaning}]. "
                                    "If the meaning is ambiguous, ask the user first. Continue from the new result."})
