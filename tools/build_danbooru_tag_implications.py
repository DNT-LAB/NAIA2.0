"""Build data/danbooru_tag_implications.json for Danbooru Auto-Weight '연관 태그 묶기' (development only).

Source: the dev-only Danbooru snapshot (data/danbooru_tag_snapshot/tag_implications.parquet, not shipped).
Kept: active implications whose antecedent and consequent are both *general* tags (category 0) that the
Auto-Weight stats table knows - only those can be weighted records, so only those can ever be grouped.
Names are normalized like the stats table (lower case, `_` -> space). Direct edges only; the runtime walks
the chain (hitachi magic wand -> vibrator -> sex toy).

    python tools/build_danbooru_tag_implications.py
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "data" / "danbooru_tag_snapshot"
OUT = ROOT / "data" / "danbooru_tag_implications.json"
SCHEMA = "danbooru_tag_implications/1"


def normalize(name: str) -> str:
    return " ".join(str(name).lower().replace("_", " ").split())


def build(snapshot: Path, known: set[str]) -> dict:
    tags = pq.read_table(snapshot / "tags.parquet", columns=["name", "category"]).to_pydict()
    general = {normalize(n) for n, c in zip(tags["name"], tags["category"]) if c == 0}
    rows = pq.read_table(snapshot / "tag_implications.parquet",
                         columns=["antecedent_name", "consequent_name", "status"]).to_pydict()
    implies: dict[str, set[str]] = {}
    for ante, cons, status in zip(rows["antecedent_name"], rows["consequent_name"], rows["status"]):
        if status != "active":
            continue
        a, c = normalize(ante), normalize(cons)
        if a != c and a in general and c in general and a in known and c in known:
            implies.setdefault(a, set()).add(c)
    meta = json.loads((snapshot / "metadata.json").read_text(encoding="utf-8"))
    return {
        "schema": SCHEMA,
        "source": "data/danbooru_tag_snapshot/tag_implications.parquet (active, general x general, in stats table)",
        "snapshot_built_at": meta.get("snapshot_built_at"),
        "pairs": sum(len(v) for v in implies.values()),
        "implies": {a: sorted(c) for a, c in sorted(implies.items())},
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--snapshot", type=Path, default=SNAPSHOT)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    sys.path.insert(0, str(ROOT))
    from core.danbooru_weight_stats import get_stats

    known = set(get_stats().index)
    if not known:
        print("stats table is empty - build data/danbooru_tag_weight_stats.npz first", file=sys.stderr)
        return 1
    data = build(args.snapshot, known)
    args.out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8",
                        newline="\n")
    print(f"{args.out}: {data['pairs']} pairs, {len(data['implies'])} antecedents, "
          f"{args.out.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
