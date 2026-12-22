"""Text record inside images saved by the Agent CLI, and reading it back.

Every saved PNG carries one `naia_cli` text chunk with the prompt, seed, model and origin, whatever the provider or the
workflow's save node wrote. It is inserted without re-encoding, so pixels and existing metadata stay as they were.
"""
from __future__ import annotations

import json
from pathlib import Path
import struct
from typing import Any
import zlib

KEY = "naia_cli"
_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def stamp(png: bytes, record: dict[str, Any]) -> bytes:
    """Insert `record` right after the PNG header chunk."""
    if not png.startswith(_SIGNATURE) or png[12:16] != b"IHDR":
        raise ValueError("Not a PNG image")
    body = KEY.encode("latin-1") + b"\0\0\0\0\0" + json.dumps(record, ensure_ascii=False, allow_nan=False).encode("utf-8")
    chunk = struct.pack(">I", len(body)) + b"iTXt" + body + struct.pack(">I", zlib.crc32(b"iTXt" + body))
    end = 8 + 12 + struct.unpack(">I", png[8:12])[0]
    return png[:end] + chunk + png[end:]


def _json(value: Any) -> Any:
    try:
        return json.loads(value) if isinstance(value, str) else None
    except ValueError:
        return None


def inspect(path: str) -> dict[str, Any]:
    """Prompt, seed, model and workflow recorded in an image file. Reads only."""
    from PIL import Image

    from core.agent_workflow import model_loaders
    from utils.image_info import extract_embedded_metadata
    file = Path(path).expanduser().resolve()
    raw = file.read_bytes()
    with Image.open(file) as image:
        info = dict(image.info)
        result: dict[str, Any] = {"path": str(file), "format": image.format, "width": image.width, "height": image.height}
    record = _json(info.get(KEY))
    embedded = extract_embedded_metadata(raw) or {}
    graph = next((value for value in (_json(info.get("prompt")), _json(info.get("workflow_api")),
                                      _json(embedded.get("workflow_api"))) if isinstance(value, dict) and value), None)
    result["record"] = record if isinstance(record, dict) else None
    result["metadata_keys"] = sorted({*map(str, info), *map(str, embedded)} - {"exif", "icc_profile", "background", "loop"})
    result["found"] = bool(result["record"] or graph or embedded)
    if graph:
        nodes = [node for node in graph.values() if isinstance(node, dict)]
        result["workflow"] = {
            "nodes": len(nodes), "models": [row["model"] for row in model_loaders(graph)],
            "seeds": [value for node in nodes for key, value in (node.get("inputs") or {}).items()
                      if "seed" in key.lower() and isinstance(value, int)]}
    if not result["record"]:
        result["embedded"] = {str(key): value for key, value in embedded.items()
                              if key not in {"workflow", "workflow_api"} and len(str(value)) <= 8000}
    return result
