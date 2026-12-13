"""Offline, stable legacy/v2 comparison. Does not change product ban enforcement."""
from __future__ import annotations

import argparse
from collections import Counter
import importlib.util
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.e621_boost_banned import BannedTags
from core.e621_boost_pack_format import e_form
from core.e621_boost_v2 import E621BoostV2, select_candidates

DEFAULT_POOL = ROOT / "docs/e621_boost_review/general_pool/general_pool.parquet"


def sample_prompts(pool: Path, n: int = 30, seed: int = 20261019) -> list[dict]:
    import pyarrow.parquet as pq

    column = pq.read_table(pool, columns=["general"]).column("general")
    if not 1 <= n <= len(column):
        raise ValueError("n must be between 1 and pool row count")
    picks = sorted(np.random.default_rng(seed).choice(len(column), n, replace=False).tolist())
    return [{"row": i, "prompt": [t.strip() for t in column[i].as_py().split(",") if t.strip()]} for i in picks]


def read_bans(path: Path | None) -> BannedTags:
    if path is None:
        return BannedTags(frozenset())
    data = json.loads(path.read_bytes())
    if (not isinstance(data, dict) or data.get("schema") != "naia.e621-boost-banned.v1"
            or not isinstance(data.get("tags"), list) or any(not isinstance(t, str) for t in data["tags"])):
        raise ValueError("invalid explicit ban list")
    return BannedTags(frozenset(e_form(t) for t in data["tags"]))


def legacy_recommender():
    spec = importlib.util.spec_from_file_location("e621_boost_eval_legacy", ROOT / "data/e621_boost_static.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.recommend_detailed


def coverage(outputs: list[list[dict]]) -> dict:
    return {
        "prompts_with_additions": sum(bool(items) for items in outputs), "prompts": len(outputs),
        "mean_shared": sum(p["cat"] == "shared" for items in outputs for p in items) / len(outputs),
        "mean_e621": sum(p["cat"] == "e621" for items in outputs for p in items) / len(outputs),
        "mean_total": sum(map(len, outputs)) / len(outputs),
    }


def evaluate(pack: Path, prompts: list[dict], banned: BannedTags, legacy=None, max_shared: int = 0) -> dict:
    """Product settings by default (SRS §18): shared tags are never output (max_shared=0) and each prompt's
    source-row rating (``prompt["rating"]`` when present) feeds the adult gate."""
    engine = E621BoostV2(pack)
    legacy = legacy or legacy_recommender()
    rows, actual, unbanned, counts = [], [], [], Counter()
    for prompt in prompts:
        items = engine.recommend(prompt["prompt"], banned=banned, mode="stable", max_shared=max_shared,
                                 rating=prompt.get("rating"))
        if engine.status != "available":
            raise ValueError("pack is " + engine.status)
        debug = engine.last_debug()
        # Re-run the exact selector on the FULL pool, including banned candidates.
        selected, selection_drops = select_candidates(
            debug["pool"], max_shared=max_shared, max_e621=3, mode="stable", seed=None, pack=engine,
            context=debug["context"])
        unrestricted = [{"tag": p["tag"], "score": p["score"], "cat": p["tier"], "src": p["src"]}
                        for p in selected]
        counts.update(p["banned"] for p in debug["pool"] if p["banned"] is not None)
        old = [{"tag": t, "score": s, "cat": c, "src": src}
               for t, s, c, src in legacy(", ".join(prompt["prompt"]), top_n=15, diversity_cap=3, mode="stable")
               if banned.match(t) is None]
        rows.append({**prompt, "legacy": old, "v2": items, "unbanned": unrestricted,
                     "pool": debug["pool"], "dropped": debug["dropped"], "inputs": debug["inputs"],
                     "context": debug["context"], "adult_gate": debug.get("adult_gate"),
                     "unbanned_selection_dropped": selection_drops})
        actual.append(items)
        unbanned.append(unrestricted)
    return {"coverage": coverage(actual), "coverage_unbanned": coverage(unbanned),
            "legacy_coverage": {"prompts_with_additions": sum(bool(r["legacy"]) for r in rows),
                                "prompts": len(rows)},
            "ban_reason_counts": dict(sorted(counts.items())), "prompts": rows}


def write_comparison(out: Path, result: dict) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "compare.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8", newline="\n")
    lines = ["# E621 Auto-Boost comparison", "", result["ban_note"], "",
             "Stable selection; coverage_unbanned re-runs select_candidates on the full candidate pool.", ""]
    for key in ("coverage", "coverage_unbanned", "legacy_coverage", "ban_reason_counts"):
        lines.extend([f"- {key}: `{json.dumps(result[key], ensure_ascii=False)}`", ""])
    for row in result["prompts"]:
        lines.extend([f"## Row {row['row']}", "", ", ".join(row["prompt"])[:400], ""])
        lines.extend(["Context: " + row["context"], ""])
        for label, values in (("Legacy", row["legacy"]),
                              ("V2 shared", [p for p in row["v2"] if p["cat"] == "shared"]),
                              ("V2 e621", [p for p in row["v2"] if p["cat"] == "e621"])):
            lines.extend([label + ": " + ", ".join(p["tag"] for p in values), ""])
        lines.extend(["Top 10 dropped:", ""])
        for item in sorted(row["dropped"], key=lambda p: (-p["score"], p["tag"]))[:10]:
            lines.append(f"- {item['tag']}: {item['reason']} ({item['score']:.4f})")
        lines.append("")
    (out / "compare.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", type=Path, default=ROOT / "data/e621_boost_v2.pack")
    parser.add_argument("--banned", type=Path)
    parser.add_argument("--pool", type=Path, default=DEFAULT_POOL)
    parser.add_argument("--n", type=int, default=30)
    parser.add_argument("--seed", type=int, default=20261019)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    result = evaluate(args.pack, sample_prompts(args.pool, args.n, args.seed), read_bans(args.banned))
    result.update({"seed": args.seed, "pack": str(args.pack), "pool": str(args.pool),
                   "ban_note": ("Explicit fixture/list: " + str(args.banned)) if args.banned else
                   "No --banned supplied: using an empty valid explicit list (bans nothing)."})
    write_comparison(args.out, result)
    print(json.dumps({k: v for k, v in result.items() if k != "prompts"}, ensure_ascii=True))


if __name__ == "__main__":
    main()
