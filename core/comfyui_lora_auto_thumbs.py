"""외부 ComfyUI LoRA 의 썸네일을 차례로 그려 붙인다(사용자 지시 2026-12-23 · docs/COMFYUI_LORA_LIBRARY_SPEC_20261223.md 4절).

- 일반 생성 큐 · runner · result_store 를 거치지 않는다 - 히스토리 · 자동 저장 · Auto Gen · Automation 에 섞이지 않는다.
  ComfyUI 서버의 output 에는 남는다(기본 그래프가 SaveImage 다) - 이름 앞에 NAIA_thumb 를 붙여 가른다.
- 한 장에 한 번만 보낸다. call_generation_api 가 아니라 그 안의 ComfyUI 호출을 바로 부른다 - 앞의 것은 세 번까지 다시
  보내고, 프롬프트의 `seed:` · `resolution:` 같은 표기를 읽어 고정한 조건을 바꾼다.
- 사용자의 생성이 먼저다. 큐가 비고 러너가 멈춰 있을 때만 다음 장을 보낸다(이미 보낸 한 장은 끝까지 간다).
- 중단 손잡이는 이 작업의 것이다. 세션의 registry 에 올리지 않는다 - 올리면 일반 생성의 '지금 도는 장' 을 밀어낸다.
"""
from __future__ import annotations

import re
import threading
import uuid
from typing import Any

from core import comfyui_lora_catalog as catalog
from core import comfyui_lora_library as library
from core import comfyui_loras
from core.comfyui_loras import ComfyLoraError

# 화면 값에서 가져오는 것 전부. VAE 는 기본 그래프에 박혀 있어 고를 수 없다.
SCREEN_KEYS = ("model", "clip_model", "sampler", "scheduler", "steps", "cfg_scale", "rescale_cfg")
SIZES = {(832, 832), (832, 1216), (1024, 1024)}
MAX_ITEMS = 300
MAX_PROMPT = 2000
MAX_FAILURES = 3                 # 잇달아 이만큼 실패하면 멈춘다 - 서버가 꺼졌거나 모델이 없다
IDLE_POLL_SECONDS = 0.5
FILENAME_PREFIX = "NAIA_thumb"

_LOCK = threading.Lock()


def trigger_words(record: dict[str, Any], meta: dict[str, Any] | None) -> list[str]:
    """프롬프트 맨 앞에 넣을 말. 사용자가 고친 것이 있으면 그대로, 없으면 메타의 것(괄호는 강도 표기로 읽히지 않게)."""
    if isinstance(record.get("trigger"), str):
        return [word.strip() for word in record["trigger"].split(",") if word.strip()]
    return [re.sub(r"(?<!\\)([()])", r"\\\1", str(row["word"])) for row in (meta or {}).get("triggers") or []]


def build_prompt(words: list[str], text: str) -> str:
    have = {part.strip().casefold() for part in text.split(",")}
    return ", ".join([*(word for word in words if word.casefold() not in have), text])


def _blocked_reason(context: Any) -> str:
    """지금 그릴 수 있는 자리가 아니면 그 까닭."""
    from core.generation_access_policy import access_policy
    if str(context.get_api_mode() or "").upper() != "COMFYUI" or not comfyui_loras.external_server(context):
        return "외부 ComfyUI 를 고른 상태에서만 만들 수 있습니다."
    params = comfyui_loras.screen_params(context)
    if str(params.get("sampling_mode") or "anima").strip().lower() != "anima":
        return "ANIMA 모델을 고른 상태에서만 만들 수 있습니다."
    return access_policy(context).reason()


def _user_is_generating(context: Any) -> bool:
    from core.local_generation_cancel import registry_for
    queue = getattr(context, "generation_queue_manager", None)
    return bool(getattr(context, "is_generating", False) or getattr(context, "headless_generation_runner_active", False)
                or registry_for(context).active() is not None or (queue is not None and not queue.is_empty()))


class _Job:
    def __init__(self, context: Any, names: list[str], options: dict[str, Any]):
        from core.generation_access_policy import access_policy
        from core.local_generation_cancel import CancelHandle
        self.id = uuid.uuid4().hex[:12]
        self.context, self.names, self.options = context, names, options
        self.url = comfyui_loras.external_server(context)
        self.revision = access_policy(context).revision
        self.base = self._base_params()
        self.handle = CancelHandle(self.id, "COMFYUI")
        self.running, self.waiting, self.done, self.current, self.message = True, False, 0, "", ""
        self.saved: dict[str, Any] = {}
        # 누른 때의 PNG - 기다리는 사이든 그리는 사이든 사람이 바꾸면 그쪽을 둔다
        self.before = {name: comfyui_loras.thumb_info(context, name) for name in names}
        self.others: list[str] = []
        self.skipped: list[str] = []
        self.failed: list[dict[str, str]] = []

    def _base_params(self) -> dict[str, Any]:
        screen = comfyui_loras.screen_params(self.context)
        params = {key: screen[key] for key in SCREEN_KEYS if screen.get(key) not in (None, "")}
        if params.get("sampler") == "euler_spd":      # 관리형 엔진만 아는 이름(headless_generation_service 와 같은 규칙)
            params["sampler"] = "euler"
        if not params.get("model"):
            raise ComfyLoraError("THUMB_NOT_READY", "Model 을 먼저 골라 주세요.")
        return {**params, "api_mode": "COMFYUI", "credential": self.url, "workflow_type": "unet", "sampling_mode": "anima",
                "negative_prompt": str(self.context.negative_prompt_text or ""), "filename_prefix": FILENAME_PREFIX,
                **{key: self.options[key] for key in ("width", "height", "seed")}}

    def snapshot(self) -> dict[str, Any]:
        return {"id": self.id, "running": self.running, "waiting": self.waiting, "done": self.done, "total": len(self.names),
                "current": self.current, "message": self.message, "thumbs": dict(self.saved), "skipped": list(self.skipped), "others": list(self.others),
                "failed": list(self.failed)}

    # ---- 작업 스레드 ----

    def run(self) -> None:
        try:
            self._run()
        except Exception as exc:  # noqa: BLE001 - 스레드가 말없이 죽으면 화면이 영영 '만드는 중' 이다
            print(f"[warn] comfyui lora auto thumbs stopped: {ascii(exc)}", flush=True)
            self.message = f"만들기를 멈췄습니다: {exc}"
        finally:
            self.current, self.waiting, self.running = "", False, False

    def _run(self) -> None:
        from core.api_service import APIService
        api = APIService(self.context)               # 이 작업의 것 - 일반 생성의 워크플로 상태와 섞이지 않는다
        in_a_row = 0
        for name in self.names:
            self.current = name
            if not self._ready():
                return
            error = self._one(api, name)
            if self.handle.cancelled:
                self.message = self.message or "중지했습니다."
                return
            if self.message:                          # 준비하는 사이 모드 · 서버가 바뀌었다
                return
            self.done += 1
            in_a_row = in_a_row + 1 if error else 0
            if error:
                self.failed.append({"name": name, "message": error})
            if in_a_row >= MAX_FAILURES:
                self.message = f"잇달아 {MAX_FAILURES}번 실패해 멈췄습니다. {error}"
                return

    def _ready(self) -> bool:
        """사용자의 생성이 끝나기를 기다린다. 멈춰야 하면 False."""
        while True:
            if self.handle.cancelled:
                self.message = "중지했습니다."
                return False
            reason = _blocked_reason(self.context)
            if reason or comfyui_loras.external_server(self.context) != self.url:
                self.message = f"만들기를 멈췄습니다. {reason or 'ComfyUI 서버 주소가 바뀌었습니다.'}"
                return False
            self.waiting = _user_is_generating(self.context)
            if not self.waiting:
                return True
            self.handle.wait(IDLE_POLL_SECONDS)

    def _one(self, api: Any, name: str) -> str:
        """한 장. 돌려주는 것 = 실패한 까닭('' = 됐거나 건너뛰었다)."""
        from core.anima_engine.settings import png_from_image
        from core.generation_access_policy import GenerationBlocked, access_policy
        from core.local_generation_cancel import run_bound
        row = catalog.find_row(self.url, name)
        if row is None:
            return "서버에 파일이 없습니다."
        meta = catalog.read_meta(self.url, [name]).get(name)       # 느릴 수 있다 - 아래에서 자리를 다시 본다
        if self.options["skip_other"] and (meta or {}).get("kind") == "other":
            self.others.append(name)                 # 다른 모델용 - ANIMA 로 그려도 그 LoRA 의 그림이 아니다
            return ""
        words = []
        if self.options["use_trigger"]:
            words = trigger_words(library.item_fields(library.load(self.context), name), meta)
        if not self._ready():
            return ""
        before = self.before[name]
        if comfyui_loras.thumb_info(self.context, name) != before or (
                not self.options["overwrite"] and has_thumb(self.context, self.url, name)):
            self.skipped.append(name)
            return ""
        params = {**self.base, "input": build_prompt(words, self.options["prompt"]),
                  comfyui_loras.PARAM_KEY: [{"name": name, "strength": self.options["strength"], "enabled": True}]}
        try:
            with access_policy(self.context).operation(self.revision):
                result = run_bound(self.handle, api._call_comfyui_api, params) or {}
        except GenerationBlocked as exc:
            return str(exc)
        if self.handle.cancelled:
            if "멈추지 못했습니다" in str(result.get("message") or ""):
                self.message = str(result["message"])       # ComfyUI 의 그 한 장은 계속 돌 수 있다
            return ""
        if result.get("status") != "success" or result.get("image") is None:
            return str(result.get("message") or "그림을 받지 못했습니다.")
        thumb = comfyui_loras.put_thumb(self.context, name, png_from_image(result["image"]), expect=before)
        if thumb is None:
            self.skipped.append(name)                # 그리는 사이 사람이 바꿨다 - 그쪽을 둔다
            return ""
        library.touch(self.context, row, thumb=True)
        self.saved[name] = thumb
        return ""


def has_thumb(context: Any, url: str, name: str) -> bool:
    """카드에 썸네일이 있는가 - 같은 학습의 다른 에폭에 붙어 있어도 있는 것이다."""
    card = library.card_key(name)
    return any(comfyui_loras.thumb_info(context, row["name"]) for row in catalog.cached_list(url)
               if library.card_key(row["name"]) == card)


def _options(data: dict[str, Any]) -> dict[str, Any]:
    prompt = " ".join(str(data.get("prompt") or "").split())
    if not prompt or len(prompt) > MAX_PROMPT:
        raise ComfyLoraError("PARAM_OUT_OF_RANGE", f"그림 내용을 적어 주세요({MAX_PROMPT}자까지).")
    # 여기 쓴 와일드카드 · 예약어는 풀리지 않고 글자 그대로 간다 - 말없이 이상한 그림을 만들지 않는다
    if re.search(r"__[^,]+__|<[^,>]+>|(?:^|[,\s])lora:", prompt, re.IGNORECASE):
        raise ComfyLoraError("PARAM_OUT_OF_RANGE", "그림 내용에는 와일드카드와 lora: 표기를 쓸 수 없습니다.")
    try:
        seed, strength = int(data.get("seed")), float(data.get("strength"))
        size = (int(data.get("width")), int(data.get("height")))
    except (TypeError, ValueError):
        raise ComfyLoraError("PARAM_OUT_OF_RANGE", "강도 · 크기 · 시드를 확인해 주세요.") from None
    if not 0 <= seed < 2 ** 53 or size not in SIZES:
        raise ComfyLoraError("PARAM_OUT_OF_RANGE", "크기 · 시드를 확인해 주세요.")
    strength = comfyui_loras.validate_chain([{"name": "x", "strength": strength}])[0]["strength"]
    return {"prompt": prompt, "seed": seed, "strength": strength, "width": size[0], "height": size[1],
            "use_trigger": data.get("use_trigger") is not False, "overwrite": data.get("overwrite") is True, "skip_other": data.get("skip_other") is True}


def current(context: Any) -> dict[str, Any] | None:
    job = getattr(context, "_comfyui_lora_auto_thumbs", None)
    return job.snapshot() if job is not None else None


def start(context: Any, data: dict[str, Any]) -> dict[str, Any]:
    reason = _blocked_reason(context)
    if reason:
        raise ComfyLoraError("THUMB_NOT_READY", reason)
    options = _options(data)
    names = data.get("names")
    names = list(dict.fromkeys(name for name in names if isinstance(name, str))) if isinstance(names, list) else []
    url = comfyui_loras.external_server(context)
    missing = set(catalog.missing_names(url, names)) if names else set()
    names = [name for name in names if name not in missing]
    if not names or len(names) > MAX_ITEMS:
        raise ComfyLoraError("PARAM_OUT_OF_RANGE", f"만들 LoRA 를 골라 주세요({MAX_ITEMS}개까지).")
    with _LOCK:
        job = getattr(context, "_comfyui_lora_auto_thumbs", None)
        if job is not None and job.running:
            raise ComfyLoraError("THUMB_RUNNING", "이미 썸네일을 만들고 있습니다.")
        job = _Job(context, names, options)
        context._comfyui_lora_auto_thumbs = job
    threading.Thread(target=job.run, name="comfyui-lora-thumbs", daemon=True).start()
    return job.snapshot()


def stop(context: Any, job_id: str) -> dict[str, Any] | None:
    """그 작업만 멈춘다 - 늦게 온 중지가 다음 작업을 멈추지 않는다. 그리는 중이던 장은 ComfyUI 에서 내 것만 정리한다."""
    job = getattr(context, "_comfyui_lora_auto_thumbs", None)
    if job is not None and job.running and job.id == str(job_id or ""):
        job.handle.event.set()
    return current(context)
