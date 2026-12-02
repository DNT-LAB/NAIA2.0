"""Manage Preset 썸네일 일괄 생성 - 결과 보관소 · 요청 조립 · HTML 리포트(사용자 지시 2026-12-01).

- 결과는 프리셋 썸네일(presets/previews)과 **따로** 둔다: ``presets/batch_thumbs/<MODE>/<이름>.webp`` + ``.json``.
  프리셋 썸네일은 건드리지 않는다(사용자 결정 '따로 보관') - 옮기는 것은 [이 결과를 프리셋 썸네일로] 한 길뿐이다.
- 요청은 Preset Bench 의 조립(`generation_commands`)을 그대로 쓴다 - 프리셋의 Prefix + 메인 + Postfix · 프리셋 네거티브 ·
  프리셋 모델 설정을 **요청 하나에만** 싣는다(프리셋을 바꿔 끼우지 않는다). 스텝은 28 상한(사용자 결정 - 무료 범위).
- NAI 전용(사용자 결정) - Bench 조립이 NAI 전용이다.
- json 에는 **보낸 글**을 적는다 - 리포트가 그 뒤에 고친 프리셋 파일을 읽어 거짓을 말하지 않게.
"""
from __future__ import annotations

import base64
import html
import io
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from core.prompt_engineering_settings import (
    PROMPT_ENGINEERING_PRESET_MODES, is_synthetic_preset_name, list_preset_names, preset_preview_file, read_preset_data,
)

BATCH_MODE = "NAI"
MAX_STEPS = 28
STORE_LONG_SIDE = 768        # 보관하는 그림의 긴 변 - 카드 · 리포트 · 프리셋 썸네일로 옮기기에 넉넉하다
REPORT_LONG_SIDE = 384       # 리포트에 싣는 그림의 긴 변(원본 PNG 를 그대로 실으면 수백 MB)
MAX_TEXT = 4000


def _safe_name(name: Any) -> str:
    raw = str(name or "").strip()
    safe = Path(raw).name
    if not safe or safe != raw or is_synthetic_preset_name(raw) or safe.endswith(".hires") or safe in (".", ".."):
        raise ValueError("유효한 프리셋 이름이 필요합니다.")
    return safe


def _mode(mode: Any) -> str:
    value = str(mode or BATCH_MODE).strip().upper()
    if value != BATCH_MODE:
        raise ValueError("썸네일 일괄 생성은 NAI 모드에서만 됩니다.")
    return value


def _read_mode(mode: Any) -> str:
    """읽기(목록 · 리포트)는 모든 모드 - 생성 · 저장만 NAI(_mode)."""
    value = str(mode or BATCH_MODE).strip().upper()
    if value not in PROMPT_ENGINEERING_PRESET_MODES:
        raise ValueError("Invalid preset mode")
    return value


# 이 백엔드가 보낸 일괄 생성 요청 id - 결과 저장은 여기 있는 id 만, 한 번만(꺼내면 지운다).
# 요청 표식이 Enhance · Upscale · [그대로 다시] 로 번져도 보관한 결과 · 보낸 글을 덮지 않게.
def pending_ids(context) -> set:
    pending = getattr(context, "preset_batch_thumb_pending", None)
    if pending is None:
        pending = set()
        context.preset_batch_thumb_pending = pending
    return pending


def _save_root(context) -> Path:
    return context.runtime_paths.save_dir


def mode_preset_names(context, mode: str = BATCH_MODE) -> list[str]:
    return [name for name in list_preset_names(_read_mode(mode), save_root=_save_root(context))
            if not is_synthetic_preset_name(name) and not name.endswith(".hires")]


def store_dir(context, mode: str = BATCH_MODE) -> Path:
    return context._save_path("presets", "batch_thumbs", _mode(mode))


def _paths(context, mode: str, name: str) -> tuple[Path, Path]:
    directory = store_dir(context, mode)
    safe = _safe_name(name)
    return directory / f"{safe}.webp", directory / f"{safe}.json"


def image_url(mode: str, name: str, version: int) -> str:
    from urllib.parse import quote

    return ("/api/prompt-engineering/preset-batch-thumbs/image"
            f"?mode={quote(mode, safe='')}&name={quote(name, safe='')}&v={int(version)}")


def _read_meta(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def list_results(context, mode: str = BATCH_MODE) -> dict[str, dict]:
    """{이름: {url, meta}} - 지금 모드에 있는 프리셋의 결과만(지운 프리셋의 결과는 보이지 않는다)."""
    mode = _read_mode(mode)
    if mode != BATCH_MODE:
        return {}
    names = set(mode_preset_names(context, mode))
    directory = store_dir(context, mode)
    out: dict[str, dict] = {}
    if not directory.is_dir():
        return out
    for image in directory.glob("*.webp"):
        name = image.stem
        if name not in names:
            continue
        try:
            version = int(image.stat().st_mtime)
        except OSError:
            continue
        out[name] = {"url": image_url(mode, name, version), "meta": _read_meta(image.with_suffix(".json"))}
    return out


def image_path(context, mode: str, name: str) -> Path | None:
    if _read_mode(mode) != BATCH_MODE:
        return None
    image, _ = _paths(context, BATCH_MODE, name)
    return image if image.is_file() else None


REMOVE_TARGETS = ("auto", "batch", "preset")


def remove_thumbnail(context, mode: str, name: str, target: str = "auto", trash=None) -> str:
    """카드 우클릭 [썸네일 제거](사용자 지시 2026-12-02) - **카드가 보여 주는 그림**을 휴지통으로 옮긴다.

    target: auto = 일괄 결과가 있으면 그것(그러면 원래 프리셋 썸네일이 다시 보인다), 없으면 프리셋 썸네일 ·
    batch = 일괄 결과만(프리셋 삭제 뒤 정리) · preset = 프리셋 썸네일만.
    trash(path) -> bool = 휴지통으로 옮기기. 실패하면 지우지 않고 OSError - 영구 삭제는 하지 않는다.
    반환: 지운 것('batch' · 'preset') 또는 ''(지울 그림이 없다).
    """
    from core.prompt_engineering_settings import preset_preview_file

    mode = _read_mode(mode)
    safe = _safe_name(name)
    if target not in REMOVE_TARGETS:
        raise ValueError("Invalid remove target")
    if trash is None:
        raise ValueError("trash function is required")
    if target in ("auto", "batch") and mode == BATCH_MODE:
        image, meta = _paths(context, mode, safe)
        if image.is_file():
            if not trash(image):
                raise OSError("휴지통으로 옮기지 못했습니다")
            # 보낸 글 기록도 휴지통으로 - 그림을 휴지통에서 되살리면 리포트의 글도 같이 되살린다(Codex 리뷰 12-02).
            # 기록만 못 옮기면 남겨 둔다 - 그림 없는 기록은 목록 · 리포트에 안 쓰이고 다음 저장이 덮는다.
            if meta.is_file():
                trash(meta)
            return "batch"
    if target in ("auto", "preset"):
        preview = preset_preview_file(context, safe, mode)
        if preview is not None and preview.is_file():
            if not trash(preview):
                raise OSError("휴지통으로 옮기지 못했습니다")
            return "preset"
    return ""


def forget_result(context, mode: str, name: str) -> bool:
    """프리셋을 지웠다 - 그 일괄 결과를 휴지통으로(같은 이름으로 새로 만들면 옛 그림이 되살아난다 · Codex 리뷰 12-02).

    휴지통은 라우트가 등록할 때 context.preset_batch_thumb_trash 로 건넨다(core 는 app 을 부르지 않는다).
    없거나 실패하면 그대로 둔다 - 영구 삭제는 하지 않는다. 지운 것이 있으면 True.
    """
    trash = getattr(context, "preset_batch_thumb_trash", None)
    if trash is None or str(mode or "").strip().upper() != BATCH_MODE:
        return False
    try:
        return remove_thumbnail(context, BATCH_MODE, name, "batch", trash) == "batch"
    except (OSError, ValueError):
        return False


def rename_result(context, mode: str, old: str, new: str) -> bool:
    """프리셋 이름을 바꿨다 - 일괄 결과(그림 + 기록)도 새 이름으로 옮긴다. 새 이름 자리에 남은 옛 결과는 휴지통으로."""
    if str(mode or "").strip().upper() != BATCH_MODE:
        return False
    try:
        src_image, src_meta = _paths(context, BATCH_MODE, old)
        dst_image, dst_meta = _paths(context, BATCH_MODE, new)
    except ValueError:
        return False
    if str(src_image) == str(dst_image):   # 문자열로 - 윈도의 Path 비교는 대소문자를 가리지 않아 other -> Other 를 놓친다
        return False

    def same_file(a: Path, b: Path) -> bool:
        try:
            return a.exists() and b.exists() and a.samefile(b)
        except OSError:
            return False

    # 대소문자만 바꾼 이름(other -> Other) - 대소문자를 가리지 않는 볼륨에선 새 이름 자리가 **원본 그 파일**이다.
    # 그것을 '남은 옛 결과' 로 보고 휴지통에 보내면 안 된다(Codex 재리뷰 12-02) - 그대로 이름만 바꾼다.
    case_only = same_file(src_image, dst_image)
    if not case_only and (dst_image.exists() or dst_meta.exists()):
        # 새 이름 자리에 남은 옛 결과(지울 때 휴지통이 실패했던 것) - 원본이 없어도 치운다. 그러지 않으면 새 이름에 붙는다.
        trash = getattr(context, "preset_batch_thumb_trash", None)
        for stale in (dst_image, dst_meta):
            if stale.exists() and (trash is None or not trash(stale)):
                return False        # 영구 삭제하지 않는다 - 옮기지 않고 둔다
    try:   # 원본이 없으면 replace 가 FileNotFoundError(OSError) - 옮길 것이 없다
        record = _read_meta(src_meta) if src_meta.is_file() else {}
        src_image.replace(dst_image)
        if src_meta.is_file():
            src_meta.replace(dst_meta)      # 먼저 옮기고 그 자리에서 고쳐 쓴다(같은 파일일 때 unlink 가 새것을 지운다)
            if record:
                record["name"] = Path(dst_image).stem
                dst_meta.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        return False
    return True


def _clip(value: Any) -> str:
    return str(value or "").strip()[:MAX_TEXT]


def build_command(context, payload: dict) -> tuple[str, dict, dict]:
    """프리셋 하나 -> (벤치 요청 id, 큐 명령, 보낸 글). 결과 · 오류는 벤치 표식(preset_bench_*)으로도 돌아온다."""
    from core.preset_bench_generation import BENCH_SIZES, generation_commands, preset_bench_base_from_preset

    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")
    mode = _mode(payload.get("mode"))
    name = _safe_name(payload.get("name"))
    names = mode_preset_names(context, mode)
    if name not in names:
        raise KeyError(name)
    main = _clip(payload.get("main"))
    character = _clip(payload.get("character"))
    size = payload.get("size") or "960 x 1088"
    if size not in BENCH_SIZES:
        raise ValueError(f"size must be one of {', '.join(BENCH_SIZES)}")
    request_id = str(payload.get("request_id") or "").strip()[:80] or f"pbt-{int(time.time() * 1000)}"
    item = {"label": name, "main": main, "characters": [{"prompt": character, "uc": ""}] if character else []}
    bench_id, commands = generation_commands(context, {
        "request_id": request_id, "base": {"mode": "preset", "name": name}, "items": [item], "size": size,
    })
    command = commands[0]
    overrides = command["overrides"]
    try:
        steps = int(overrides.get("steps") or MAX_STEPS)
    except (TypeError, ValueError):
        steps = MAX_STEPS
    overrides["steps"] = max(1, min(steps, MAX_STEPS))
    base = preset_bench_base_from_preset(context, name, names=names)
    sent = {
        "prefix": base["prefix"], "postfix": base["postfix"], "main": main, "character": character,
        "negative": base["negative_prompt"], "prompt": overrides.get("input", ""),
        "model": str(overrides.get("model") or ""), "steps": overrides["steps"],
        "sampler": str(overrides.get("sampler") or ""), "size": size,
    }
    overrides.update({
        "preset_batch_thumb_request": True, "preset_batch_thumb_name": name, "preset_batch_thumb_mode": mode,
        "preset_batch_thumb_request_id": bench_id, "preset_batch_thumb_sent": sent,
        "_remote_queue_source": "Preset Thumbs",
    })
    return bench_id, command, sent


def _encode(image_bytes: bytes, long_side: int, fmt: str, quality: int) -> bytes:
    from PIL import Image

    with Image.open(io.BytesIO(image_bytes)) as opened:
        opened.load()
        image = opened.convert("RGB")
    image.thumbnail((long_side, long_side))
    buffer = io.BytesIO()
    image.save(buffer, format=fmt, quality=quality)
    return buffer.getvalue()


def save_result(context, params: dict, image_bytes: bytes) -> dict | None:
    request_id = str(params.get("preset_batch_thumb_request_id") or "")
    pending = pending_ids(context)
    if request_id not in pending:
        return None             # 번진 표식(다시 생성 · Enhance) - 보관함을 건드리지 않는다
    pending.discard(request_id)
    mode = _mode(params.get("preset_batch_thumb_mode"))
    name = _safe_name(params.get("preset_batch_thumb_name"))
    if not image_bytes:
        raise ValueError("Image payload is empty")
    if name not in mode_preset_names(context, mode):
        # 그리는 사이 프리셋이 지워졌다 - 저장하면 같은 이름의 새 프리셋에 옛 그림이 붙는다. 화면은 이 장을 실패로 접는다.
        raise ValueError("그리는 사이 프리셋이 지워졌습니다")
    image, meta = _paths(context, mode, name)
    image.parent.mkdir(parents=True, exist_ok=True)
    data = _encode(image_bytes, STORE_LONG_SIDE, "WEBP", 90)
    sent = params.get("preset_batch_thumb_sent") if isinstance(params.get("preset_batch_thumb_sent"), dict) else {}
    record = {"name": name, "mode": mode, "created_at": datetime.now().isoformat(timespec="seconds"),
              "request_id": str(params.get("preset_batch_thumb_request_id") or ""), "sent": sent}
    # 두 임시 파일을 **다 쓴 뒤에** 바꿔 넣는다 - 기록 쓰기가 실패하면 새 그림에 옛 기록이 붙는다(Codex 리뷰 12-02).
    tmp_image = image.with_suffix(".webp.tmp")
    tmp_meta = meta.with_suffix(".json.tmp")
    try:
        tmp_image.write_bytes(data)
        tmp_meta.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        tmp_image.unlink(missing_ok=True)
        tmp_meta.unlink(missing_ok=True)
        raise
    try:
        tmp_image.replace(image)        # 그림이 먼저 - 화면이 읽는 중이라 잠기는 쪽이다. 실패하면 기록은 옛것 그대로 짝이 맞다.
    except OSError:
        tmp_image.unlink(missing_ok=True)
        tmp_meta.unlink(missing_ok=True)
        raise
    tmp_meta.replace(meta)
    version = int(image.stat().st_mtime)
    return {"name": name, "mode": mode, "url": image_url(mode, name, version), "meta": record,
            "request_id": record["request_id"]}


def _saved_texts(context, mode: str, name: str) -> dict:
    data = read_preset_data(name, mode, save_root=_save_root(context)) or {}
    module = data.get("module_settings") if isinstance(data.get("module_settings"), dict) else {}
    main = data.get("main_settings") if isinstance(data.get("main_settings"), dict) else {}
    return {"prefix": str(module.get("pre_prompt") or ""), "postfix": str(module.get("post_prompt") or ""),
            "negative": str(main.get("negative") or main.get("negative_prompt") or "")}


def _data_uri(path: Path | None) -> str:
    if path is None:
        return ""
    try:
        data = _encode(path.read_bytes(), REPORT_LONG_SIDE, "JPEG", 85)
    except Exception:
        return ""
    return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")


_REPORT_CSS = """
body{margin:0;padding:24px;background:#14131b;color:#e6e4f0;font:13px/1.5 system-ui,'Malgun Gothic',sans-serif}
h1{font-size:18px;font-weight:600;margin:0 0 4px}
.sub{color:#9a97ad;margin:0 0 18px}
.row{display:grid;grid-template-columns:300px minmax(0,1fr);gap:16px;padding:14px 0;border-top:1px solid #2c2a3a}
.img img{width:100%;border-radius:6px;display:block}
.none{aspect-ratio:1/1;border:1px dashed #3a3750;border-radius:6px;display:flex;align-items:center;
justify-content:center;color:#77748a}
.name{font-size:15px;font-weight:600;margin:0 0 2px}
.src{color:#9a97ad;font-size:12px;margin:0 0 8px}
.k{color:#9a97ad;font-size:12px;margin:8px 0 2px}
.v{white-space:pre-wrap;word-break:break-word;font-family:Consolas,monospace;font-size:12px;background:#0f0e16;
border:1px solid #2c2a3a;border-radius:6px;padding:6px 8px;margin:0}
.empty{color:#77748a;font-style:italic}
"""


def report_html(context, mode: str, names: list[str] | None = None) -> str:
    """줄마다 왼쪽 그림 · 오른쪽 Prefix / Postfix / Negative. 일괄 결과가 있으면 그 그림과 **그때 보낸 글**, 없으면
    프리셋 썸네일과 지금 저장된 글(출처를 적는다). 그림이 없는 프리셋은 넣지 않는다(사용자 결정 - 썸네일이 있는 프리셋).
    names = 화면이 보여 준 차례(검색으로 거른 것) - 없으면 모드 전체. 모든 모드(일괄 결과는 NAI 만 있다)."""
    mode = _read_mode(mode)
    all_names = mode_preset_names(context, mode)
    known = set(all_names)
    # names 가 빈 목록이면 빈 리포트 - 검색 결과 0개가 모드 전체로 바뀌지 않게(Codex 리뷰 12-02). None 이면 모드 전체.
    wanted = [n for n in names if n in known] if names is not None else all_names
    results = list_results(context, mode)
    esc = html.escape
    rows = []
    for name in wanted:
        result = results.get(name)
        if result:
            sent = result["meta"].get("sent") or {}
            texts = {"prefix": sent.get("prefix", ""), "postfix": sent.get("postfix", ""),
                     "negative": sent.get("negative", "")}
            picture = _data_uri(image_path(context, mode, name))
            bits = [f"일괄 생성 {esc(str(result['meta'].get('created_at') or ''))}"]
            for key, label in (("model", "모델"), ("steps", "스텝"), ("size", "크기")):
                if sent.get(key):
                    bits.append(f"{label} {esc(str(sent[key]))}")
            source = " · ".join(bits)
            extra = [("메인 프롬프트", sent.get("main", "")), ("캐릭터 프롬프트", sent.get("character", ""))]
        else:
            texts = _saved_texts(context, mode, name)
            picture = _data_uri(preset_preview_file(context, name, mode))
            source = "프리셋 썸네일 · 지금 저장된 글"
            extra = []
        if not picture:
            continue
        image_html = f'<img src="{picture}" alt="">'
        fields = [("Prefix", texts["prefix"]), ("Postfix", texts["postfix"]), ("Negative", texts["negative"])]
        fields += [item for item in extra if item[1]]
        field_html = "".join(
            f'<div class="k">{esc(label)}</div>'
            + (f'<pre class="v">{esc(value)}</pre>' if value else '<pre class="v empty">(비어 있음)</pre>')
            for label, value in fields)
        rows.append(f'<div class="row"><div class="img">{image_html}</div><div><p class="name">{esc(name)}</p>'
                    f'<p class="src">{source}</p>{field_html}</div></div>')
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    return ("<!doctype html><html lang=\"ko\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>NAIA 프리셋 리포트 {esc(stamp)}</title><style>{_REPORT_CSS}</style></head><body>"
            f"<h1>NAIA 프리셋 리포트</h1><p class=\"sub\">{esc(mode)} · 프리셋 {len(rows)}개 · {esc(stamp)}</p>"
            + "".join(rows) + "</body></html>")
