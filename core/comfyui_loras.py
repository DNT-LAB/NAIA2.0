"""외부 ComfyUI 의 LoRA 이어 걸기(ANIMA - 기본 · 커스텀 워크플로) - docs/COMFYUI_LORA_MERGE_PLAN_20261222.md 1 · 2단계.

    UNETLoader -> LoRA 1 -> LoRA 2 -> … -> RescaleCFG -> KSampler

- 목록은 `remote_params["comfyui_loras"]` 에 산다 - 프리셋에 담기고, 껐다 켜도 남고, 요청 사본이 곧 큐에 넣는 순간의
  목록이다. 히스토리에서 다시 보낸 요청은 그 그림의 목록을 싣고 온다.
- **거는 자리는 외부 ComfyUI 의 ① 기본 워크플로 + ANIMA ② UNETLoader 로 시작하는 커스텀 워크플로 둘이다.** 커스텀은
  `custom_target` 이 그래프를 보고 정한다(화면도 같은 답을 받아 까닭을 적는다). 관리형 엔진 · Bypass · 체크포인트 · 다른
  모드의 요청에서는 이 키를 걷어 낸다 - 그 요청들은 이 기능이 없을 때와 같다.
- 프롬프트의 `<lora:이름:강도>` · `lora:이름:강도` 도 관리형과 같은 규칙(core/anima_engine/prompt_loras.py) - 이름은 예약어나
  서버의 파일 이름이다(12-27). 거는 자리가 아니면(Bypass · 체크포인트) 글을 건드리지 않는다.
- 맞지 않는 LoRA 는 ComfyUI 가 오류 없이 건너뛰므로 여기서 알아낼 수 없다. 서버에 없는 이름만 보내기 전에 멈춘다.
"""
from __future__ import annotations

import hashlib
import math
import re
import threading
from pathlib import Path
from typing import Any

from core.anima_engine.prompt_loras import (STRENGTH_MAX, STRENGTH_MIN, PromptLoraError, extract_prompt_loras,
                                            last_epoch, merge_prompt_loras, place_prompt_loras, token_words, words_of)
from core.comfyui_lora_catalog import fetch_list, forget_list, fresh_list, missing_names, normalize_url, split_epoch

PARAM_KEY = "comfyui_loras"
KEYWORDS_KEY = "_comfyui_lora_keywords"      # 큐에 넣는 순간의 {예약어: 이름}
APPLIED_KEY = "_comfyui_lora_applied"        # 실제로 건 [{name, strength}]
USED_KEY = "_comfyui_lora_used"              # 이 시도에서 프롬프트의 이름이 가리킨 파일 {적힌 이름: 파일}
PINNED_KEY = "_comfyui_lora_pinned"          # 히스토리의 [그대로 다시] - 그 그림의 예약어 표를 쓴다(지금 표가 아니라)
LIVE_KEY = "_comfyui_lora_live"              # 예약어 표가 지금 것이다 - 예약어는 그 학습의 마지막 에폭을 건다([그대로 다시] 는 그때의 파일)
OFF_KEY = "_comfyui_lora_off"                # 체크포인트로 보낸 요청의 자동 전환(EPS -> ANIMA) - 목록 · 예약어를 싣지 않았다
TARGET_KEY = "comfyui_lora_target"           # 화면에 주는 custom_target 의 답(요청에는 남기지 않는다)
REQUEST_KEYS = (PARAM_KEY, KEYWORDS_KEY, APPLIED_KEY, USED_KEY, PINNED_KEY, LIVE_KEY, OFF_KEY, TARGET_KEY)
MAX_CHAIN = 32
STORE_NAME = "comfyui_loras.json"
THUMB_DIR = "comfyui_lora_thumbs"
KEYWORD_RE = re.compile(r"[\w.\-]{1,48}")
NODE_CLASS = "LoraLoaderModelOnly"

_LOCK = threading.RLock()


class ComfyLoraError(ValueError):
    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(message)


# ---- 목록 ----

def normalize_chain(value: Any) -> list[dict[str, Any]]:
    """저장 · 요청에 싣는 모양으로. 읽을 수 없는 항목은 버리고 같은 이름은 앞의 것만 남긴다(프리셋 파일은 사람이 고칠 수 있다)."""
    chain: list[dict[str, Any]] = []
    for item in value if isinstance(value, list) else []:
        name = item.get("name") if isinstance(item, dict) else None
        if not isinstance(name, str) or not name.strip() or any(row["name"] == name for row in chain):
            continue
        raw = item.get("strength", 1.0)
        try:
            strength = float(raw) if not isinstance(raw, bool) else 1.0
        except (TypeError, ValueError):
            strength = 1.0
        if not math.isfinite(strength):
            strength = 1.0
        strength = round(min(STRENGTH_MAX, max(STRENGTH_MIN, strength)), 4)
        chain.append({"name": name, "strength": strength, "enabled": item.get("enabled", True) is not False})
        if len(chain) == MAX_CHAIN:
            break
    return chain


def validate_chain(value: Any) -> list[dict[str, Any]]:
    """화면이 보낸 목록 - 조용히 고치지 않고 까닭을 들어 거절한다."""
    if not isinstance(value, list):
        raise ComfyLoraError("PARAM_OUT_OF_RANGE", "LoRA 목록의 형식을 확인해 주세요.")
    if len(value) > MAX_CHAIN:
        raise ComfyLoraError("PARAM_OUT_OF_RANGE", f"LoRA 는 {MAX_CHAIN}개까지 걸 수 있습니다.")
    names = set()
    for item in value:
        name = item.get("name") if isinstance(item, dict) else None
        if not isinstance(name, str) or not name.strip():
            raise ComfyLoraError("PARAM_OUT_OF_RANGE", "LoRA 이름을 확인해 주세요.")
        if name in names:
            raise ComfyLoraError("PARAM_OUT_OF_RANGE", f"같은 LoRA 를 두 번 걸 수 없습니다: {name}")
        names.add(name)
        strength = item.get("strength", 1.0)
        if (isinstance(strength, bool) or not isinstance(strength, (int, float)) or not math.isfinite(strength)
                or not STRENGTH_MIN <= strength <= STRENGTH_MAX):
            raise ComfyLoraError("PARAM_OUT_OF_RANGE", "강도는 -2 ~ 2 사이로 적어 주세요.")
    return normalize_chain(value)


def _comfy_params(context: Any) -> dict[str, Any]:
    """COMFYUI 판 - 지금 다른 모드여도 그 모드의 값이 아니라 COMFYUI 의 것을 본다."""
    if str(context.get_api_mode() or "").upper() == "COMFYUI":
        return context.remote_params
    planes = getattr(context, "remote_param_planes", None)
    plane = planes.get("COMFYUI") if isinstance(planes, dict) else None
    return plane if isinstance(plane, dict) else {}


def screen_params(context: Any) -> dict[str, Any]:
    """COMFYUI 화면의 값(저장된 적 없는 칸은 기본값) - 자동 썸네일이 필요한 것만 골라 쓴다."""
    return {**context.generation_param_schema_payload(), **_comfy_params(context)}


def external_server(context: Any) -> str:
    """외부 ComfyUI 의 주소. 관리형 엔진을 고른 동안은 빈 글자 - 그때는 관리형 LoRA 창의 몫이다."""
    from core.anima_engine import integration
    if integration.managed_selected(context):
        return ""
    return normalize_url(context.secure_token_manager.get_token("comfyui_url"))


def current_chain(context: Any) -> list[dict[str, Any]]:
    return normalize_chain(_comfy_params(context).get(PARAM_KEY))


def save_chain(context: Any, value: Any, base: Any = None) -> list[dict[str, Any]]:
    """base = 화면이 보고 고친 목록. 그사이 프리셋 · 다른 탭이 목록을 바꿨으면 덮어쓰지 않고 거절한다."""
    from core.anima_engine import integration
    chain = validate_chain(value)
    if str(context.get_api_mode() or "").upper() != "COMFYUI" or integration.managed_selected(context):
        raise ComfyLoraError("MODE_CHANGED", "외부 ComfyUI 를 고른 상태에서 바꿔 주세요.")
    if base is not None and normalize_chain(base) != current_chain(context):
        raise ComfyLoraError("CHAIN_CHANGED", "그사이 LoRA 목록이 바뀌어 다시 읽었습니다. 한 번 더 바꿔 주세요.")
    context.set_param(PARAM_KEY, chain)        # 저장 · 다른 탭 알림까지 한 길(프리셋 적용과 같다)
    return chain


# ---- 예약어 · PNG(이 PC 의 사용자 데이터 - 서버에는 쓰지 않는다) ----

def _save_dir(context: Any) -> Path:
    return Path(context._save_path(STORE_NAME)).parent


def load_keywords(context: Any) -> dict[str, str]:
    from core.safe_json_file import read_json_safely
    try:
        data = read_json_safely(_save_dir(context) / STORE_NAME)
    except Exception as exc:  # noqa: BLE001 - 예약어를 못 읽어도 생성은 돼야 한다
        print(f"[warn] comfyui lora keywords unreadable: {ascii(exc)}", flush=True)
        return {}
    raw = data.get("keywords") if isinstance(data, dict) else None
    return {str(k): str(v) for k, v in raw.items() if v} if isinstance(raw, dict) else {}


def set_keyword(context: Any, name: str, keyword: str, present: set[str]) -> str:
    """예약어를 정한다(빈 값이면 지운다). 목록에서 사라진 LoRA 의 예약어는 다른 LoRA 가 가져갈 수 있다.

    예약어는 카드(학습) 하나에 하나 - 다른 에폭 파일에 붙어 있던 것은 이 파일로 옮긴다."""
    from core.safe_json_file import write_json_safely
    keyword = str(keyword or "").strip()
    if name not in present:
        raise ComfyLoraError("LORA_NOT_FOUND", f"서버에서 LoRA 를 찾지 못했습니다: {name}")
    if keyword and not KEYWORD_RE.fullmatch(keyword):
        raise ComfyLoraError("LORA_KEYWORD_INVALID",
                             "예약어는 글자 · 숫자 · _ . - 로 48자까지 적어 주세요(공백 · 쉼표 · 콜론 · 괄호 없이).")
    with _LOCK:
        keywords = load_keywords(context)
        for other in [row for row in keywords if split_epoch(row)[0] == split_epoch(name)[0]]:
            keywords.pop(other)
        if keyword:
            for other, word in list(keywords.items()):
                if word.casefold() == keyword.casefold():
                    if other in present:
                        raise ComfyLoraError("LORA_KEYWORD_TAKEN", f"'{keyword}' 은(는) 이미 다른 LoRA 의 예약어입니다: {other}")
                    keywords.pop(other)
            keywords[name] = keyword
        write_json_safely(_save_dir(context) / STORE_NAME, {"version": 1, "keywords": keywords})
    return keyword


def move_marks(context: Any, old_card: str, old_thumb: str, members: list[str]) -> str:
    """붙어 있던 파일이 서버에서 사라졌다 - 예약어와 PNG 를 남은 파일(members = 이을 카드의 파일들)로 옮긴다. 이미 있으면
    그쪽을 둔다. 같은 에폭이 있으면 그 파일로, 없으면 화면이 대표로 보이는 마지막 파일로. 돌려주는 것 = PNG 가 붙은 파일."""
    def heir(name: str) -> str:
        epochs = {split_epoch(member)[1]: member for member in members}
        return epochs.get(split_epoch(name)[1]) or epochs.get(None) or epochs[max(epochs)]
    moved = ""
    if old_thumb:
        source, target = thumb_path(context, old_thumb), thumb_path(context, heir(old_thumb))
        moved = next((member for member in members if thumb_info(context, member)), "")
        if not moved:
            moved = heir(old_thumb)
            if source.is_file():
                source.replace(target)
    keywords = load_keywords(context)
    word_on = next((key for key in keywords if split_epoch(key)[0] == old_card and key not in members), "")
    if word_on and not any(member in keywords for member in members):
        set_keyword(context, heir(word_on), keywords[word_on], set(members))       # 옛 파일의 같은 예약어는 여기서 지워진다
    return moved


def thumb_path(context: Any, name: str) -> Path:
    digest = hashlib.sha256(str(name).replace("\\", "/").encode("utf-8")).hexdigest()[:40]
    return _save_dir(context) / THUMB_DIR / f"{digest}.png"


def thumb_info(context: Any, name: str) -> dict[str, Any] | None:
    try:
        return {"kind": "naia", "version": thumb_path(context, name).stat().st_mtime_ns}
    except OSError:
        return None


def put_thumb(context: Any, name: str, data: bytes, *, expect: Any = ...) -> dict[str, Any] | None:
    """expect = 만들기 시작할 때의 thumb_info. 그사이 사람이 PNG 를 넣거나 지웠으면 덮지 않고 None(자동 썸네일)."""
    import os
    import tempfile
    from core.anima_engine.settings import png_thumbnail
    data = png_thumbnail(data)
    path = thumb_path(context, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="thumb-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        with _LOCK:
            if expect is not ... and thumb_info(context, name) != expect:
                return None
            os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return thumb_info(context, name)


# ---- 생성 요청 ----

def _model_links(node: Any) -> list[str]:
    """이 노드가 모델을 받아 오는 노드들(API 형식). 병합 노드는 model1 · model2 로 받는다. model_patch 같은 것은 모델이 아니다."""
    inputs = node.get("inputs") if isinstance(node, dict) else None
    return [str(value[0]) for key, value in (inputs.items() if isinstance(inputs, dict) else ())
            if re.fullmatch(r"model(_?(\d+|[a-d]))?", str(key)) and isinstance(value, list) and len(value) == 2]


def _is_lora_node(node: Any) -> bool:
    return isinstance(node, dict) and "lora" in str(node.get("class_type") or "").lower() and bool(_model_links(node))


def _is_naia_lora(node: Any) -> bool:
    """insert_loras 가 만든 노드 - 우리 PNG 를 커스텀으로 불러오면 그래프에 이미 들어 있다."""
    meta = node.get("_meta") if isinstance(node, dict) else None
    title = str(meta.get("title") or "") if isinstance(meta, dict) else ""
    return _is_lora_node(node) and node["class_type"] == NODE_CLASS and bool(re.fullmatch(r"LoRA \d+", title))


def custom_target(params: dict[str, Any]) -> dict[str, Any] | None:
    """커스텀 워크플로에 끼울 수 있는가 - {reason: 못 끼우는 까닭('' 이면 된다), loras: 이미 든 LoRA 노드 수}. 커스텀이 아니면 None.

    로더의 모델이 **모든** 샘플러에 닿아야 한다 - 일부에만 닿으면 한 그림 안에서 LoRA 가 걸린 곳과 아닌 곳이 갈린다."""
    if not params.get("comfyui_workflow_has_custom"):
        return None

    def no(reason: str, loras: int = 0) -> dict[str, Any]:
        return {"reason": reason, "loras": loras}

    graph, node_map = params.get("comfyui_workflow"), params.get("comfyui_workflow_node_map")
    node_map = node_map if isinstance(node_map, dict) else {}
    kinds = {str(kind or "").strip().lower() for kind in (params.get("comfyui_workflow_type"), node_map.get("workflow_type"))}
    if kinds & {"bypass", "free"}:
        return no("Bypass 워크플로우에는 적용하지 않습니다.")
    if "checkpoint" in kinds:
        return no("체크포인트 워크플로우에는 아직 적용하지 않습니다.")
    loader = str(node_map.get("unet_loader") or "")
    if not isinstance(graph, dict) or not isinstance(graph.get(loader), dict) or graph[loader].get("class_type") != "UNETLoader":
        name = node_map.get("locked_loader_class")
        return no(f"NAIA 가 모르는 모델 로더({name})를 써서 적용하지 않습니다." if name
                  else "워크플로우에서 모델 로더를 찾지 못해 적용하지 않습니다.")
    feeds = {str(node_id): _model_links(node) for node_id, node in graph.items()}
    passed = {source for sources in feeds.values() for source in sources}
    seen: set[str] = set()
    for sink in [node_id for node_id, sources in feeds.items() if sources and node_id not in passed]:
        node_id, path = sink, set()
        while node_id != loader:
            sources = set(feeds.get(node_id) or ())
            if len(sources) > 1:
                return no("모델을 섞는 노드가 있어 적용하지 않습니다.")
            if not sources or node_id in path:
                return no("샘플러마다 다른 모델을 써서 적용하지 않습니다.")
            path.add(node_id)
            node_id = sources.pop()
        seen |= path
    if not seen:
        return no("워크플로우에서 모델을 받는 노드를 찾지 못해 적용하지 않습니다.")
    count = sum(_is_lora_node(graph[node_id]) for node_id in seen)
    ours = sum(_is_naia_lora(graph[node_id]) for node_id in seen)
    if ours:
        return no(f"NAIA 로 건 LoRA {ours}개가 이 워크플로우에 이미 들어 있어, 이 목록은 적용하지 않습니다.", count)
    return no("", count)


def _files_in_graph(graph: dict[str, Any]) -> set[str]:
    """워크플로의 LoRA 노드가 이미 거는 파일(구분자는 / 로)."""
    found = set()
    for node in graph.values():
        if not _is_lora_node(node):
            continue
        for value in node["inputs"].values():
            if isinstance(value, dict):                   # Power Lora Loader: {"on": true, "lora": 이름, "strength": 1}
                value = value.get("lora") if value.get("on", True) else None
            if isinstance(value, str):
                found.add(value.replace("\\", "/"))
    return found


def applies_to(params: dict[str, Any], *, managed: bool = False) -> bool:
    if params.get("comfyui_workflow_has_custom"):
        return (not managed and str(params.get("api_mode") or "").strip().upper() == "COMFYUI"
                and not custom_target(params)["reason"])
    sampling = str(params.get("sampling_mode") or params.get("comfyui_sampling_mode") or "").strip().lower()
    return (not managed
            and sampling in {"", "anima"}
            and str(params.get("api_mode") or "").strip().upper() == "COMFYUI"
            and str(params.get("workflow_type") or "").strip().lower() == "unet")


def snapshot_request(context: Any, params: dict[str, Any], *, managed: bool) -> None:
    """큐에 넣는 순간. 거는 자리가 아니면 이 기능의 흔적을 남기지 않는다."""
    params.pop(APPLIED_KEY, None)
    params.pop(USED_KEY, None)
    params.pop(OFF_KEY, None)
    params.pop(LIVE_KEY, None)
    params.pop(TARGET_KEY, None)               # 요청은 화면용 값(generation_param_schema_payload)에서 만들어진다
    pinned, table = params.pop(PINNED_KEY, None), params.pop(KEYWORDS_KEY, None)
    chain = normalize_chain(params.pop(PARAM_KEY, None))
    if not applies_to(params, managed=managed):
        return
    if chain:
        params[PARAM_KEY] = chain
    if pinned:
        if isinstance(table, dict) and table:
            params[KEYWORDS_KEY] = dict(table)
        return
    # 표 전체를 싣는다 - 입력창의 와일드카드는 실행 직전에 풀려 지금은 어떤 예약어가 나올지 모른다.
    keywords = load_keywords(context) if callable(getattr(context, "_save_path", None)) else {}
    if keywords:
        params[KEYWORDS_KEY] = {word.casefold(): name for name, word in keywords.items()}
        params[LIVE_KEY] = True


def in_use(params: dict[str, Any]) -> bool:
    """이 요청이 LoRA 를 거는가(걸 수도 있는가) - 그러면 마지막 시도의 EPS <-> ANIMA 자동 전환을 하지 않는다."""
    if not isinstance(params, dict) or params.get(OFF_KEY) or not applies_to(params):
        return False
    if any(item["enabled"] for item in normalize_chain(params.get(PARAM_KEY))):
        return True
    try:
        return bool(token_words(params.get("input")))
    except PromptLoraError:
        return True            # 표기를 잘못 적었다 - prepare_request 가 까닭을 들어 멈춘다


def keep_used_keywords(params: dict[str, Any]) -> None:
    """그림이 나왔다 - 표에서 이 그림이 쓴 이름만 남긴다(파일 이름으로 부른 것도). [그대로 다시] 가 그때의 LoRA 를 찾는 데 쓴다."""
    params.pop(KEYWORDS_KEY, None)
    params.pop(LIVE_KEY, None)
    used = params.pop(USED_KEY, None)
    if used:
        params[KEYWORDS_KEY] = used


def _read_prompt(text: Any, keywords: dict[str, str], server_url: str, live: bool = False) -> tuple[str, list, dict[str, str]]:
    """-> (표기를 뺀 글, [(파일, 강도, 표기)], {적힌 이름: 파일}). 방금(1분 안) 받은 목록에서 찾고, 없는 이름이면 한 번 다시 묻는다."""
    if not token_words(text):
        return text, [], {}
    def read(rows: list[dict[str, Any]]) -> tuple[str, list]:
        names = [row["name"] for row in rows]
        # 예약어는 학습에 붙는다 - 붙인 뒤에 더 나온 에폭이 있으면 그것이다(자동완성이 보이는 에폭과 같다)
        return extract_prompt_loras(text, {word: last_epoch(name, names) for word, name in keywords.items()} if live else keywords, names)

    try:
        clean, found = read(fresh_list(server_url))
    except PromptLoraError as exc:
        if exc.code != "LORA_KEYWORD_NOT_FOUND":
            raise
        clean, found = read(fetch_list(server_url))
    return clean, found, words_of(text, found)


def _refuse_unread_tokens(params: dict[str, Any]) -> None:
    """NAIA 의 기본 그래프인데 LoRA 를 걸지 않는 자리(체크포인트 등) - 표기가 글로 새어 들어가지 않게 까닭을 들어 멈춘다.
    커스텀 워크플로는 그대로 보낸다 - `<lora:..>` 를 스스로 읽는 노드가 있을 수 있다."""
    if params.get("comfyui_workflow_has_custom") or applies_to(params):
        return
    try:
        words = token_words(params.get("input"))
    except PromptLoraError as exc:
        words = [exc.token]
    if words:
        raise ComfyLoraError("LORA_NOT_SUPPORTED", "프롬프트의 LoRA 는 ComfyUI 의 ANIMA 워크플로우에서만 적용됩니다. "
                             f"프롬프트에서 LoRA 를 빼거나 ANIMA 로 바꿔 주세요: {', '.join(words)}")


def prepare_request(params: dict[str, Any], server_url: str) -> dict[str, Any] | None:
    """그래프를 짓기 직전 - 이 시도가 쓸 {input, loras}. 걸 것이 없으면 None(요청은 이 기능이 없을 때와 같다)."""
    params.pop(APPLIED_KEY, None)
    params.pop(USED_KEY, None)
    if not in_use(params):
        _refuse_unread_tokens(params)
        return None
    chain = normalize_chain(params.get(PARAM_KEY))
    try:
        text, found, used = _read_prompt(params.get("input"), params.get(KEYWORDS_KEY) or {}, server_url,
                                         live=bool(params.get(LIVE_KEY)))
    except PromptLoraError as exc:
        raise ComfyLoraError(exc.code, exc.message) from None
    if found:
        params[USED_KEY] = used
        chain = merge_prompt_loras(*place_prompt_loras(chain, found))
    loras = [{"name": item["name"], "strength": float(item["strength"])} for item in chain if item["enabled"]]
    if len(loras) > MAX_CHAIN:
        raise ComfyLoraError("PARAM_OUT_OF_RANGE", f"LoRA 는 {MAX_CHAIN}개까지 걸 수 있습니다.")
    if loras and params.get("comfyui_workflow_has_custom"):
        already = _files_in_graph(params["comfyui_workflow"])
        twice = [item["name"] for item in loras if item["name"].replace("\\", "/") in already]
        if twice:
            raise ComfyLoraError("LORA_TWICE", f"워크플로우에 이미 들어 있는 LoRA 입니다: {', '.join(twice)} - LoRA 창에서 끄거나 빼 주세요.")
    missing = missing_names(server_url, [item["name"] for item in loras]) if loras else []
    if missing:
        raise ComfyLoraError("LORA_NOT_FOUND",
                             f"ComfyUI 서버에 없는 LoRA 가 켜져 있습니다: {', '.join(missing)} - LoRA 창에서 끄거나 빼 주세요.")
    params[APPLIED_KEY] = loras
    return {"input": text, "loras": loras}


def on_send_failed(server_url: str) -> None:
    """보낸 요청이 실패했다 - 방금 지워진 파일일 수 있으니 다음 시도가 목록을 새로 받아 확인하게 한다."""
    forget_list(normalize_url(server_url))


# ---- 그래프 ----

def insert_loras(workflow: dict[str, Any], loader_id: str, loras: list[dict[str, Any]],
                 workflow_ui: Any = None) -> list[str]:
    """모델 로더 바로 뒤에 LoRA 를 차례로 끼운다. 로더의 모델을 받던 노드는 모두 마지막 LoRA 에서 받는다.

    workflow_ui 에는 API 그래프에 없는 노드(메모 · 끈 노드)도 있다 - 그 번호를 피한다."""
    loader_id = str(loader_id)
    if loader_id not in workflow:
        raise ComfyLoraError("GRAPH_INVALID", "워크플로에서 모델 로더를 찾지 못했습니다.")
    if not loras:
        return []
    consumers = [(node, key) for node in workflow.values() for key, value in (node.get("inputs") or {}).items()
                 if isinstance(value, list) and len(value) == 2 and str(value[0]) == loader_id and value[1] == 0]
    if not consumers:
        raise ComfyLoraError("GRAPH_INVALID", "워크플로에서 모델을 받는 노드를 찾지 못했습니다.")
    ui = workflow_ui if isinstance(workflow_ui, dict) else {}
    taken = [*workflow, ui.get("last_node_id"), *(node.get("id") for node in ui.get("nodes") or [])]
    next_id = max([100, *(int(node_id) + 1 for node_id in taken if str(node_id).isdigit())])
    source, added = loader_id, []
    for index, item in enumerate(loras):
        node_id = str(next_id + index)
        workflow[node_id] = {
            "inputs": {"model": [source, 0], "lora_name": item["name"], "strength_model": item["strength"]},
            "class_type": NODE_CLASS, "_meta": {"title": f"LoRA {index + 1}"}}
        source = node_id
        added.append(node_id)
    for node, key in consumers:
        node["inputs"][key] = [source, 0]
    return added


def insert_in_ui(workflow_ui: dict[str, Any], workflow: dict[str, Any], loader_id: str, node_ids: list[str]) -> bool:
    """커스텀 워크플로의 화면용 그래프에도 같은 노드를 끼운다(사용자가 놓은 배치는 그대로). 못 하면 False - 손대지 않았다."""
    nodes, links = workflow_ui.get("nodes") or [], workflow_ui.get("links")
    loader = next((node for node in nodes if str(node.get("id")) == str(loader_id)), None)
    outputs = loader.get("outputs") if loader else None
    if not outputs or not isinstance(links, list) or not all(isinstance(link, list) and len(link) >= 6 for link in links):
        return False                                       # 서브그래프 안의 로더 등
    link_id = max([int(workflow_ui.get("last_link_id") or 0), *(int(link[0]) for link in links)])
    old = [link for link in links if str(link[1]) == str(loader_id) and link[2] == 0]
    pos = loader.get("pos")
    x, y = (pos[0], pos[1]) if isinstance(pos, list) and len(pos) >= 2 else (0, 0)
    source = loader
    for index, node_id in enumerate(node_ids):
        inputs = workflow[node_id]["inputs"]
        link_id += 1
        links.append([link_id, source["id"], 0, int(node_id), 0, "MODEL"])
        source["outputs"][0]["links"] = [link_id]
        source = {"id": int(node_id), "type": NODE_CLASS, "title": workflow[node_id]["_meta"]["title"],
                  "pos": [x + 40 * (index + 1), y - 140 * (index + 1)], "size": [320, 82], "flags": {}, "order": len(nodes), "mode": 0,
                  "inputs": [{"name": "model", "type": "MODEL", "link": link_id}],
                  "outputs": [{"name": "MODEL", "type": "MODEL", "links": []}],
                  "properties": {"Node name for S&R": NODE_CLASS},
                  "widgets_values": [inputs["lora_name"], inputs["strength_model"]]}
        nodes.append(source)
    for link in old:
        link[1] = source["id"]
    source["outputs"][0]["links"] = [link[0] for link in old]
    workflow_ui["last_node_id"] = max(int(workflow_ui.get("last_node_id") or 0), int(node_ids[-1]))
    workflow_ui["last_link_id"] = link_id
    return True


def describe_in_ui(workflow_ui: Any, workflow: dict[str, Any], node_ids: list[str]) -> None:
    """PNG 를 ComfyUI 에 끌어 놓았을 때 이름 · 강도가 채워지게 한다(공용 변환표는 이 노드를 모른다)."""
    wanted = set(node_ids)
    for node in (workflow_ui or {}).get("nodes", []):
        node_id = str(node.get("id"))
        if node_id not in wanted:
            continue
        inputs = workflow[node_id]["inputs"]
        node["widgets_values"] = [inputs["lora_name"], inputs["strength_model"]]
        for output in node.get("outputs") or []:
            output.update(name="MODEL", type="MODEL")
