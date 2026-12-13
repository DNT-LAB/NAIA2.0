"""Reloadable, explicit human-approved Auto-Boost ban list."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import json
from pathlib import Path

from core.e621_boost_pack_format import e_form


@dataclass(frozen=True)
class BannedTags:
    tags: frozenset[str]

    def match(self, tag: str, *, dan_ancestors: Iterable[str] = (),
              e621_ancestors: Iterable[str] = ()) -> str | None:
        name = e_form(tag)
        return "tag:" + name if name in self.tags else None


_CACHE: dict[Path, tuple[tuple[int, int], BannedTags]] = {}


def load_banned_tags(data_dir: Path) -> BannedTags | None:
    path = Path(data_dir).resolve() / "e621_boost_banned_tags.json"
    try:
        stat = path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        cached = _CACHE.get(path)
        if cached is not None and cached[0] == stamp:
            return cached[1]
        # Invalidate before attempting a reload: failures must never reuse old bans.
        _CACHE.pop(path, None)
        data = json.loads(path.read_bytes())
        if not isinstance(data, dict) or data.get("schema") != "naia.e621-boost-banned.v1":
            return None
        tags = data.get("tags")
        if not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags):
            return None
        banned = BannedTags(frozenset(e_form(tag) for tag in tags))
        _CACHE[path] = (stamp, banned)
        return banned
    except (OSError, ValueError, UnicodeError):
        _CACHE.pop(path, None)
        return None
