"""Audit a NAIA release directory against the draft include/exclude policy."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import fnmatch
import json
from pathlib import Path
from typing import Iterable


DEFAULT_MANIFEST = Path("release_assets/manifests/release_include_exclude_draft.json")
FORBIDDEN_PATH_PARTS = {
    ".claude",
    ".cloudflared_bin",
    ".experimental",
    ".pytest_cache",
    "_build",
    "__pycache__",
    "NAIA-Portable",
    "NAIA-Web",
    "docs",
    "legacy_desktop",
    "logs",
    "node_modules",
    "output",
    "refactor_docs",
    "refactor_plans",
    "release_package",
    "save",
    "smoke-user-data",
    "temp",
    "tests",
    "tmp",
    "venv",
    "wildcards",
}
FORBIDDEN_FILE_GLOBS = (
    "AGENTS.md",
    "CLAUDE.md",
    "*.md",
    "NAIA_cold_v4.py",
    "requirements-desktop-legacy*.txt",
    "result_dupl.py",
    "artist_thumbnail*.json",
    "*.xlsx",
    "*.naiv4vibe",
    "*.naiv4vibebundle",
    "00001.png",
    "20250827_*.png",
    "manual_*.png",
    "test*.png",
    "temp_image.png",
    "character_reference_*_result.png",
    "vibe_transfer_*_result.png",
    "stickman_canvas_tmp.webp",
    "~$*",
    "naia_temp_rows.parquet",
)
FORBIDDEN_PATH_GLOBS = (
    "core/context.py",
    "core/image_crud_controller.py",
    "core/mode_ware_manager.py",
    "core/tag_data_manager.py",
    "core/dll_fix.py",
    "tabs/comic_generator/*",
    "ui/variational/*",
    "experimental/ontology_visualizer/*",
    "temp/ezmode/*",
    "data/character_thumbnails/*",
    "data/event_preset/*",
    "data/event_preset_thumbnail",
    "data/tags/*",
    "data/tagger/*",
    "ui/event_preset/*",
    "ui/*/downloaded/*",
    "*/data/character_thumbnails/*",
    "*/data/event_preset/*",
    "*/data/event_preset_thumbnail",
    "*/data/tags/*",
    "*/data/tagger/*",
    "*/ui/event_preset/*",
    "*/ui/*/downloaded/*",
    "tmp_codex_*/*",
    "*/tmp_codex_*/*",
    "*/core/context.py",
    "*/core/image_crud_controller.py",
    "*/core/mode_ware_manager.py",
    "*/core/tag_data_manager.py",
    "*/core/dll_fix.py",
    "*/tabs/comic_generator/*",
    "*/ui/variational/*",
    "*/experimental/ontology_visualizer/*",
    "*/temp/ezmode/*",
    "app/electron/dist/*",
    "app/electron/node_modules/*",
    "*/app/electron/dist/*",
    "*/app/electron/node_modules/*",
)
EXCLUSIVE_PAIRS_PATH = "data/tag_exclusive_pairs.json"
# A clean installation cannot recreate these from the user's files.
BUNDLED_FEATURE_DATA = {
    "core/lora_trainer/contract.py": ("core/lora_trainer/general_tags.txt",),
    "core/e621_boost_v2.py": ("data/e621_boost_v2.pack", "data/e621_boost_banned_tags.json"),
    "core/danbooru_weight_stats.py": ("data/danbooru_tag_weight_stats.npz",),
    "core/danbooru_weight_post.py": ("data/danbooru_tag_implications.json",),
    "core/danbooru_weight_variable.py": ("data/danbooru_variable_skip.json",),
}
ALLOWED_BOOTSTRAP_DATA_GLOBS = (
    "data/clothes_list.txt",
    "data/color.txt",
    "data/characteristic_list.txt",
    "data/taglist/*.json",
    "*/data/clothes_list.txt",
    "*/data/color.txt",
    "*/data/characteristic_list.txt",
    "*/data/taglist/*.json",
    # Reviewed clean-machine bundles (2.0.2): tag-search KR corpus + metadata
    # index + Character Viewer catalogs. Small/medium, not hosted on the public
    # mirror, so they ship with the payload instead of via a runtime download.
    "data/KR_tags.parquet",
    "data/e621_KR_tags.parquet",
    "data/e621_KR_wiki_bodies.parquet",
    "data/e621_count_profile.parquet",
    # 이벤트 맵 소분류 표(876KB). 색인(.naiamap)은 런타임 다운로드지만 이 표는 번들이다.
    "data/event_map_subcategories.json",
    "data/tag_index/*",
    "data/copyright_groups.json",
    "data/character_analysis.json",
    "data/e621_data",
    "data/e621_research_annotations.json",
    "data/e621_relations.pack",
    # Search date-cutoff slider bucket→date map (data/tag_bucket_dates.json). Small
    # static index loaded by core/tag_bucket_dates.load_bucket_dates; without it the
    # slider has no buckets and stays at the placeholder.
    "data/tag_bucket_dates.json",
    # Prompt-boost static lookup tables (e621 Auto-Boost / Danbooru Auto-Weight)
    # loaded at generation time from the resource root; see prompt_boost_static_data
    # in runtime_asset_classification.json.
    "data/e621_boost_static.py",
    "data/e621_boost_v2.pack",
    "data/e621_boost_banned_tags.json",
    "data/danbooru_tag_counts_by_rating.json",
    # Danbooru Auto-Weight v2: rating x person 16-cell table (build_danbooru_tag_weight_stats.py).
    "data/danbooru_tag_weight_stats.npz",
    # Danbooru Auto-Weight '연관 태그 묶기': general-tag implications (build_danbooru_tag_implications.py).
    "data/danbooru_tag_implications.json",
    # Danbooru Auto-Weight 가변 프롬프트가 넣지 않는 태그(런타임에 읽는 목록 - 12-08).
    "data/danbooru_variable_skip.json",
    # Interactive 모드가 런타임에 읽는 것들. 없으면 그리드가 통째로 비거나
    # 추천 줄이 사라진다 — include 에는 있었는데 이 예외 목록에서 빠져 있었다.
    #   interactive_tags        태그 그룹/서브그룹/관계 사전 (TagRelationRanker)
    #   interactive_thumbnails  썸네일 팩 (10,458키)
    #   tag_cooccurrence        사전 칩 '함께 쓰이는 것' (없으면 그 줄이 빈다)
    #   character_presets       캐릭터 프리셋 슬롯 배정표
    #   character_preview_thumbs 캐릭터 뷰어 폴백 썸네일 (사용자 것이 없을 때)
    "data/interactive_tags.json",
    "data/interactive_thumbnails.json",
    "data/tag_cooccurrence.json",
    EXCLUSIVE_PAIRS_PATH,
    "data/character_presets.json",
    "data/outfit_presets.json",
    "data/event_presets.json",
    "data/expression_presets.json",
    "data/scene_presets.json",
    "data/outfit_states.json",
    "data/outfit_tag_index.json",
    "data/preset_browse_taxonomy.json",
    "data/preset_cooccur.json",
    "data/preset_outfit_concepts.json",
    "data/character_preview_thumbs.json",
    # 캐릭터가 코퍼스에 처음 나타난 달(검색 탭 [최신] 토글). 도감에는 날짜가 없어
    # 태그 코퍼스에서 미리 뽑아 둔 요약이다 — 코퍼스 자체(1.4GB)는 런타임 다운로드고
    # 이 408KB 만 실린다. 안 실으면 토글이 **조용히 0건**이 된다.
    "data/character_debut.json",
    "data/character_group_ko.json",
    "data/character_group_membership.json",
    # 메인 프롬프트 추천 카드의 유형별 줄(2026-09-26). Codex 관계 지도(개발 머신에만 있다)에서
    # tools/build_tag_relation_pack.py 가 구운 2MB 요약만 싣는다. 안 실으면 추천 줄이 **조용히**
    # 사라지고 카드는 옛 related 줄로 돌아간다.
    "data/tag_relation_pack.json",
    # v2.0.34 검토: Interactive 확장이 런타임에 읽는 정적 표 5개(합 3.8MB).
    # include 패턴에는 이미 있었는데 이 예외 목록에서 빠져 게이트가 막았다.
    # 공개 미러에 올린 것이 아니라 페이로드로 실어야 한다 — 안 실으면 배포판에서
    # 해당 기능이 **조용히** 죽는다(clothing_harmony 가 실제로 그랬다).
    #   interactive_axis_tags        축/서브그룹 어휘 (없으면 그리드가 빈다)
    #   interactive_adult_tags       성인 축 분류
    #   interactive_clothing_harmony 의상 '함께 쓰는 것'/'같이 안 쓰는 것'
    #   interactive_tag_harmony      의상 밖 어휘까지 넓힌 추천 표
    #   interactive_preset_facts     프리셋 근거 표
    "data/interactive_axis_tags.json",
    "data/interactive_adult_tags.json",
    "data/interactive_clothing_harmony.json",
    "data/interactive_tag_harmony.json",
    "data/interactive_preset_facts.json",
    # Assets 신 사양(V5) 캐릭터 제작의 부품 카탈로그(tools/build_character_parts.py 가 굽는다).
    # 없으면 신 사양 화면이 "부품 목록을 불러오지 못했습니다" 로 멈춘다(`GET /api/character-parts` 404).
    "data/character_parts.json",
    # NOTE: Sequence dataset (data/sequence_preset/events_v1.parquet) is NOT shipped —
    # it is downloaded on demand from HuggingFace (core/sequence_download_service.py),
    # mirroring Event Preset. So it is intentionally absent from this allowlist.
    "*/data/KR_tags.parquet",
    "*/data/e621_KR_tags.parquet",
    "*/data/e621_KR_wiki_bodies.parquet",
    "*/data/e621_count_profile.parquet",
    "*/data/event_map_subcategories.json",
    "*/data/tag_index/*",
    "*/data/copyright_groups.json",
    "*/data/character_analysis.json",
    "*/data/e621_data",
    "*/data/e621_research_annotations.json",
    "*/data/e621_relations.pack",
    "*/data/tag_bucket_dates.json",
    "*/data/e621_boost_static.py",
    "*/data/e621_boost_v2.pack",
    "*/data/e621_boost_banned_tags.json",
    "*/data/danbooru_tag_counts_by_rating.json",
    "*/data/danbooru_tag_weight_stats.npz",
    "*/data/danbooru_tag_implications.json",
    "*/data/danbooru_variable_skip.json",
    "*/data/interactive_tags.json",
    "*/data/interactive_thumbnails.json",
    "*/data/tag_cooccurrence.json",
    f"*/{EXCLUSIVE_PAIRS_PATH}",
    "*/data/character_presets.json",
    "*/data/outfit_presets.json",
    "*/data/event_presets.json",
    "*/data/expression_presets.json",
    "*/data/scene_presets.json",
    "*/data/outfit_states.json",
    "*/data/outfit_tag_index.json",
    "*/data/preset_browse_taxonomy.json",
    "*/data/preset_cooccur.json",
    "*/data/preset_outfit_concepts.json",
    "*/data/character_preview_thumbs.json",
    "*/data/character_debut.json",
    "*/data/character_group_ko.json",
    "*/data/character_group_membership.json",
    "*/data/tag_relation_pack.json",
    # v2.0.34 Interactive 확장분(위 bare 패턴과 짝) — 스테이징 경로는
    # `resources/naia-backend/data/...` 라 `*/data/...` 형태가 따로 필요하다.
    "*/data/interactive_axis_tags.json",
    "*/data/interactive_adult_tags.json",
    "*/data/interactive_clothing_harmony.json",
    "*/data/interactive_tag_harmony.json",
    "*/data/interactive_preset_facts.json",
    "*/data/character_parts.json",
    # 캐릭터 생성 벤치 랜덤 슬롯 풀(2.0.33) - 없으면 클린 설치에서 랜덤생성이
    # 404로 죽는다. SOURCE_BOOTSTRAP_PATHS/release_include_exclude_draft/
    # runtime_asset_classification과 함께 4곳 등록 세트.
    "data/random_character.txt",
    "data/random_outfits.txt",
    "*/data/random_character.txt",
    "*/data/random_outfits.txt",
    # 작가 x 태그 친화도 팩(tools/build_artist_affinity_pack.py 산출물, 69.9MB).
    # copyright/character 축의 역색인 + 행->작가 + 행->등급. 없으면 "이 태그를 자주
    # 그리는 작가" 가 전수 주사(태그당 23초)로 내려간다 - 조용히 느려질 뿐 안 죽는다.
    # general 축은 여기 없다(이미 event_map .naiamap 이 갖고 있다).
    "data/artist_tag_affinity.naiapack",
    "*/data/artist_tag_affinity.naiapack",
    # general 축 집계표(tools/build_artist_general_aggregate.py 산출물, 약 12MB).
    # 역색인 대신 (작가, 횟수) 쌍만 담는다 - postings 로 담으면 +256MB.
    # 없으면 검색의 [태그] 갈래만 잠긴다(고장이 아니다).
    "data/artist_tag_general.naiapack",
    "*/data/artist_tag_general.naiapack",
    # Assist v2 한국어 규칙표(관용구·동사·사람 명사, 수 KB). 없으면 한국어 층이 규칙을 못 읽어
    # 비유(개같이 -> dog)·관용구(all fours)·인원 세기가 꺼진다 — 모델만으로 돈다.
    "data/assist/*",
    "*/data/assist/*",
)
FORBIDDEN_PACKAGE_NAMES = (
    "PyQt6",
    "PyQt6-Qt6",
    "PyQt6-WebEngine",
    "PyQt6-WebEngine-Qt6",
    "PyQt6_sip",
    "PyQt6-QScintilla",
)


@dataclass(frozen=True)
class ReleaseViolation:
    path: str
    reason: str


def load_manifest(path: str | Path = DEFAULT_MANIFEST) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _relative_files(root: Path) -> Iterable[Path]:
    for path in root.rglob("*"):
        if path.is_file():
            yield path.relative_to(root)
        elif path.is_dir() and not any(path.iterdir()):
            yield path.relative_to(root)


def _has_forbidden_part(relative: Path) -> str | None:
    if relative.parts and relative.parts[0] == "user-data" and len(relative.parts) > 1:
        return "portable user-data must not contain bundled runtime state"
    is_python_runtime = len(relative.parts) >= 2 and relative.parts[0] == "resources" and relative.parts[1] == "python"
    for part in relative.parts:
        if is_python_runtime and part == "venv":
            continue
        if part in FORBIDDEN_PATH_PARTS:
            return f"forbidden runtime/development path part: {part}"
        if part in FORBIDDEN_PACKAGE_NAMES:
            return f"forbidden desktop dependency package: {part}"
    return None


def _has_forbidden_filename(relative: Path) -> str | None:
    name = relative.name
    for pattern in FORBIDDEN_FILE_GLOBS:
        if fnmatch.fnmatchcase(name, pattern):
            return f"forbidden file pattern: {pattern}"
    return None


def _has_forbidden_path_pattern(relative: Path) -> str | None:
    posix = relative.as_posix()
    if len(relative.parts) >= 2 and relative.parts[0] == "resources" and relative.parts[1] == "python":
        return None
    if any(fnmatch.fnmatchcase(posix, pattern) for pattern in ALLOWED_BOOTSTRAP_DATA_GLOBS):
        return None
    for index, part in enumerate(relative.parts):
        if part == "data":
            next_part = relative.parts[index + 1] if len(relative.parts) > index + 1 else ""
            if next_part != "source":
                return "forbidden runtime data path: data/**"
    for pattern in FORBIDDEN_PATH_GLOBS:
        if fnmatch.fnmatchcase(posix, pattern):
            return f"forbidden path pattern: {pattern}"
    return None


def audit_exclusive_pairs(data_file: Path, relative_path: str = EXCLUSIVE_PAIRS_PATH) -> list[ReleaseViolation]:
    """Check the builder's output before the ranker can silently fall back to no exclusions."""
    try:
        payload = json.loads(data_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [ReleaseViolation(relative_path, f"cannot read tag exclusion table: {exc}")]
    pairs = payload.get("pairs") if isinstance(payload, dict) else None
    if not isinstance(pairs, list) or not pairs or payload.get("count") != len(pairs):
        return [ReleaseViolation(relative_path, "expected non-empty tag pairs matching the declared count")]
    seen = set()
    for index, pair in enumerate(pairs):
        parts = pair.split("\t") if isinstance(pair, str) else []
        if len(parts) != 2 or not parts[0] or parts[0] >= parts[1] or pair in seen:
            return [ReleaseViolation(relative_path, f"invalid or duplicate tag pair at index {index}")]
        seen.add(pair)
    return []


def audit_release_directory(
    release_root: str | Path,
    *,
    manifest_path: str | Path = DEFAULT_MANIFEST,
) -> list[ReleaseViolation]:
    root = Path(release_root)
    if not root.exists():
        return [ReleaseViolation(str(root), "release root does not exist")]
    if not root.is_dir():
        return [ReleaseViolation(str(root), "release root is not a directory")]

    violations = audit_release_paths(_relative_files(root), manifest_path=manifest_path)
    for backend in (root, root / "resources" / "naia-backend"):
        for owner, required in BUNDLED_FEATURE_DATA.items():
            if not (backend / owner).is_file():
                continue
            for name in required:
                path = backend / name
                if not path.is_file() or not path.stat().st_size:
                    violations.append(ReleaseViolation(path.relative_to(root).as_posix(), f"missing data required by {owner}"))
        if (backend / "core/tag_relation_ranker.py").is_file():
            table = backend / EXCLUSIVE_PAIRS_PATH
            violations.extend(audit_exclusive_pairs(table, table.relative_to(root).as_posix()))
    return violations


def audit_release_paths(
    relative_paths: Iterable[str | Path],
    *,
    manifest_path: str | Path = DEFAULT_MANIFEST,
) -> list[ReleaseViolation]:
    manifest = load_manifest(manifest_path)
    manifest_rules = "\n".join(manifest.get("hard_rules", []))
    violations: list[ReleaseViolation] = []

    if "PyQt6" not in manifest_rules or "legacy_desktop" not in manifest_rules:
        violations.append(
            ReleaseViolation(str(manifest_path), "manifest hard rules do not mention PyQt6 and legacy_desktop")
        )

    for item in relative_paths:
        relative = Path(item)
        # Bundled Grok (progrok) runtime ships like resources/python — a trusted vendored
        # runtime materialized at release time (npm ci from a pinned tarball). Its node_modules
        # tree contains README.md / dist / etc. that the generic include/exclude policy would
        # flag, so exempt the whole resources/progrok-runtime subtree the way resources/python
        # is exempted from the path-pattern checks.
        parts = relative.parts
        if len(parts) >= 2 and parts[0] == "resources" and parts[1] == "progrok-runtime":
            continue
        # The guide for the user's AI agents, written by stage_electron_release. Only at the top: the development files of
        # the same names stay out of resources/naia-backend.
        if relative.as_posix() in {"AGENTS.md", "CLAUDE.md"}:
            continue
        reason = (
            _has_forbidden_path_pattern(relative)
            or _has_forbidden_part(relative)
            or _has_forbidden_filename(relative)
        )
        if reason:
            violations.append(ReleaseViolation(relative.as_posix(), reason))

    return violations


def audit_payload(release_root: str | Path, *, manifest_path: str | Path = DEFAULT_MANIFEST) -> dict:
    violations = audit_release_directory(release_root, manifest_path=manifest_path)
    return {
        "ok": not violations,
        "release_root": str(Path(release_root)),
        "manifest": str(Path(manifest_path)),
        "violations": [violation.__dict__ for violation in violations],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit a NAIA release directory.")
    parser.add_argument("release_root", help="Directory containing a staged or packaged NAIA release.")
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST), help="Release include/exclude manifest path.")
    args = parser.parse_args(argv)

    payload = audit_payload(args.release_root, manifest_path=args.manifest)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
