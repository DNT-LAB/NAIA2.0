"""Tag dictionary index for single CLI calls.

Building the English/Korean tag index takes about ten seconds. The app keeps a disk snapshot of it, but only for its own
program folder and code version, and writes it half a minute after start, so a CLI call never leaves one behind. Here the
app's snapshot is used when it fits; otherwise the CLI keeps its own next to it. The app's file is never written.
Both use core.tag_index_disk_cache, which checks every input file and the code before a snapshot is trusted.
"""
from __future__ import annotations

import gc
import gzip
import json
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from typing import Any

FOLDER = "agent_tags"
KEEP = 2   # one snapshot is about 180 MB; two serve a portable and a source checkout that share a profile


_loaded = False


class TermFile:
    """The bundled Korean term file (780,000 terms), read one term at a time instead of parsed as a whole."""

    def __init__(self, text: bytes):
        self._text = text

    @classmethod
    def open(cls, path: Path) -> "TermFile | None":
        from core.tag_search_index import KR_METADATA_FALLBACK_INDEX_SCHEMA_VERSION as version
        try:
            text = gzip.decompress(path.read_bytes())
        except (OSError, EOFError, ValueError):
            return None
        # Exactly the form TagSearchIndex.write_metadata_fallback_index writes; anything else is left to the normal reader.
        head = f'{{"schema_version":{version},"kind":"kr_metadata_fallback_terms",'.encode()
        return cls(text) if text.startswith(head) and b'"term_to_tags":{' in text[:400] else None

    def get(self, term: str, default: Any = None) -> Any:
        key = json.dumps(term, ensure_ascii=False).encode() + b":["
        at = self._text.find(key)
        while at > 0 and self._text[at - 1:at] == b"\\":   # the end of a longer term that holds a quote
            at = self._text.find(key, at + 1)
        if at < 0:
            return default
        start = end = at + len(key) - 1
        while True:
            end = self._text.index(b"]", end) + 1   # a tag may hold "]" itself
            try:
                return json.loads(self._text[start:end])
            except ValueError:
                continue


def prepare(context: Any, source: Any) -> str:
    """Give the session a ready index. Returns where it came from: ready|app|cli|built."""
    global _loaded
    if getattr(context, "tag_search_index", None) is not None:
        return "ready"
    _loaded = True
    collecting = gc.isenabled()
    gc.disable()   # millions of new, long-lived objects: every collection would walk all of them again
    try:
        origin = _load(context, source)
        from core.named_entity_aliases import ensure_named_entity_index
        from core.tag_search_index import KR_METADATA_FALLBACK_INDEX_PATH
        ensure_named_entity_index(context)
        index = context.tag_search_index
        if index._metadata_term_to_tags is None:
            index._metadata_term_to_tags = TermFile.open(KR_METADATA_FALLBACK_INDEX_PATH)
        return origin
    finally:
        if collecting:
            gc.enable()


def exit_after(code: int) -> None:
    """End a finished CLI process that loaded the index at once: freeing it object by object takes over a second.

    Only look-up commands load it, so nothing is left to write; the private session folder is already removed.
    """
    if _loaded:
        sys.stdout.flush()
        os._exit(code)


def _load(context: Any, source: Any) -> str:
    from app.backend.server import autocomplete_commands as tags
    from core import tag_index_disk_cache as disk
    with tags._tag_index_lock(context):
        tags._try_restore_tag_cache_locked(context)
        if getattr(context, "tag_search_index", None) is not None:
            return "app"
        key = getattr(context, "_tag_cache_fingerprint", None)
        folder = source.cache_dir / FOLDER
        restored = disk.read_cache(folder, key) if key is not None else None
        if restored is not None:
            context.kr_tags_raw, context.tag_search_index = restored
            context.autocomplete_state.kr_tags_loaded = True
            return "cli"
        # The app's own cache writer waits for a start-up step that a CLI session never has; it would wait, and hold the
        # session in memory, for as long as this process lives. The cache is written below instead.
        context._tag_cache_write_thread = SimpleNamespace(is_alive=lambda: True)
        index = tags.ensure_tag_search_index(context)
        raw = context.kr_tags_raw
        # The loader marks the raw records only when every source was read without a warning.
        if key is not None and raw and getattr(context, "_tag_cache_raw", None) is raw:
            if disk.write_cache(folder, key, raw, index):
                _prune(folder / "tag_index")
        return "built"


def words(text: str) -> list[str]:
    """`a, b, c` asks for several words in one call, so the index is loaded once."""
    return list(dict.fromkeys(part.strip() for part in text.split(",") if part.strip()))


def lookup(context: Any, word: str, limit: int) -> dict[str, Any]:
    """Resolve a whole idiom first. Keep search results for ordinary words and ambiguous glosses."""
    from app.backend.server.autocomplete_commands import search_kr_tags
    extra = {}
    if re.search("[가-힣]", word):
        from core import agent_korean
        pieces = list(agent_korean.segments(word))
        meanings = pieces[0][1] if len(pieces) == 1 else ()
        if meanings:
            extra["hints"] = {word: ", ".join(meanings)}
        elif hints := agent_korean.hints(word):
            extra["hints"] = hints
            if literal := agent_korean.literal(word, hints):
                meanings = (literal,)
        if meanings:
            exact = [row for tag in meanings for row in search_kr_tags(context, tag, limit=max(20, limit))
                     if row["tag"].replace("_", " ") == tag]
            if exact:
                return {"query": word, "tags": exact[:limit], **extra}
    return {"query": word, "tags": search_kr_tags(context, word, limit=limit), **extra}


def _prune(folder: Path) -> None:
    try:
        files = sorted(folder.glob("autocomplete-*.cache"), key=lambda file: file.stat().st_mtime, reverse=True)
        for file in files[KEEP:]:
            file.unlink()
    except OSError:
        pass   # another process may be reading one; the next write tries again
