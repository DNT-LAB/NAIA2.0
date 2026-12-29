import requests
from core.generation_access_policy import generation_operation
from core.webui_prompt_tokens import protect_webui_tokens
from core.webui_custom_payload import disabled_script_names, normalize_custom_payload
import zipfile
import io, time, re, json
import socket
import ssl
import threading
import contextlib
from contextlib import contextmanager
import base64
import copy
import math
import numpy as np
import ipaddress
from pathlib import Path
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from typing import Dict, Any, List, Optional
from core.comfyui_service import ComfyUIService
from core import comfyui_return_format
from core import local_generation_timeout
from core import nai_inpaint_request_options
from core.wildcard_processor import request_character_overrides
from core.anima_engine.prompt_loras import split_lora_lines
from core import nai_auto_centers_option
from core.nai_newline_option import clean_prompt as clean_prompt_keeping_newlines, keeps_newlines
from core import comfyui_loras
from core.ref_prompt_resolver import RefPromptError
from core.comfyui_workflow_manager import ComfyUIWorkflowManager
from core.resolution_utils import (
    apply_resolution_to_comfyui_workflow,
    normalize_artist_thumbnail_resolution,
    snap_resolution_to_multiple,
)
from core.nai_transparent_background import (
    inject_transparent_background,
    should_inject_transparent_background,
)
from core.reference_inset_service import (
    REFERENCE_INSET_V5_TAGS,
    REFERENCE_INSET_V5_VERTICAL_TAGS,
    inject_reference_inset_into_prompt,
    reference_inset_should_inject_params,
    reference_inset_tags_for,
    strip_nai_weight_for_match,
)
from core.character_settings import (
    character_params_from_settings,
    conditional_character_override_active,
    QUEUED_CHARACTER_CAPTURE_KEY,
    live_snapshot_if_capture_current,
    queued_resolution_lock,
    loaded_character_module_is_active,
    queued_resolve_settings,
    store_roll_if_capture_current,
    read_character_roll_snapshot,
    read_reroll_on_generate,
    store_character_roll_snapshot,
    strip_character_comment_tags,
)
from core.nai_model_contract import (
    BUILTIN_NAI_MODEL_SPECS,
    DEFAULT_NAI_MODEL_SPEC,
    NaiModelSpec,
    apply_nai_fixed_params,
    nai_img2img_fallback_key,
    nai_key_from_exact_name,
    nai_key_from_metadata,
    normalize_nai_model_key,
    resolve_nai_model_for_context,
)
from utils.comfyui_png_metadata import build_comfyui_extra_pnginfo


# 캐릭터 칸의 대사를 메인 프롬프트로 옮길 때 쓰는 표식.
#
# ⚠️ `korean text,` 처럼 **콜론 없는** 낱말에 걸리면 안 되고, `context:` 같이 뒤에
#    붙은 낱말에도 걸리면 안 된다 - 그래서 앞에 낱말 문자가 오면 안 잡는다.
CHARACTER_TEXT_MARKER = re.compile(r"(?<![A-Za-z0-9_])text\s*:\s*", re.IGNORECASE)

# 메인으로 옮기는 것은 **따옴표로 적은 대사뿐**이다(사용자 지정 2026-08-25).
#
# ⚠️ `text:` 는 **옮기지 않는다.** 한때 옮겼다가 되돌렸다 - 캐릭터 칸의 `text:` 는
#    NAI 가 그 캐릭터 자리에 글자를 그리라고 읽는 자기 문법으로 보인다. 그걸 메인으로
#    빼면 같은 글자를 다른 뜻으로 보내는 셈이고, 실제로 공홈과 결과가 갈렸다.
#    따옴표 쪽만 사이트가 메인으로 들어 올려 주는 **줄임 표기**다.
#
# 경계가 쉼표가 아니라 따옴표라, 대사 안에 쉼표가 있어도 끊기지 않는다.
_CHARACTER_SPEECH_RE = re.compile(r'"(?P<quoted>[^"]*)"|“(?P<curly>[^”]*)”')
# 사용자가 화면에서 쓰는 문법 그대로 적는다(사용자 지정). 공식 웹은 `teXt: ` 로 적지만
# 그 대소문자를 흉내 낼 이유가 없다 - NAI 는 어느 쪽이든 같은 글자를 그린다.
CHARACTER_TEXT_PREFIX = "text: "


def extract_character_speech(characters: Any) -> str:
    """캐릭터 프롬프트의 `text:` 조각을 모아 메인 프롬프트 뒤에 얹을 한 덩어리로 만든다.

    공식 웹의 사양이다(사용자 실측 비교 2026-08-25). 캐릭터 칸에 적은 대사를 사이트가
    메인 프롬프트 뒤로 옮겨 주는데 앱은 그걸 안 했다 - 같은 시드·같은 캐릭터 프롬프트
    인데도 글자만 안 나왔다.

    규칙(사용자 지정):
      - `"대사"` **따옴표 안쪽만** 가져온다. 따옴표는 뗀다.
      - 조각이 없는 캐릭터는 건너뛴다.
      - **글에 나온 차례**대로, 캐릭터 순서대로 **진짜 LF 두 개**로 잇는다.
      - 앞머리 `text: ` 는 맨 앞에 한 번만 붙인다(호출부가 붙인다).

    ⚠️ 캐릭터 칸의 `text:` 는 **건드리지 않는다**(사용자 지정 - 되돌린 결정).
       그건 NAI 가 그 캐릭터 자리에 글자를 그리라고 읽는 자기 문법으로 보인다.
    ⚠️ 캐릭터 프롬프트에서 **지우지 않는다.** 공홈 요청도 char_captions 는 원본 그대로
       보냈다(실측: 앱/공홈 3개 전부 바이트 일치). 지우면 그림 자체가 달라진다.
    ⚠️ 리터럴 `\\n`(백슬래시 + n)은 사용자가 친 **두 글자**다 - 진짜 개행으로 풀지
       않는다. 푸는 순간 공홈과 다른 요청이 된다. 잇는 구분자만 진짜 LF 다.
    """
    parts: list[str] = []
    for raw in (characters or []):
        text = str(raw or "")
        for match in _CHARACTER_SPEECH_RE.finditer(text):
            piece = (match.group("quoted") if match.group("quoted") is not None
                     else match.group("curly") or "").strip()
            if piece:
                parts.append(piece)
    return "\n\n".join(parts)


def merge_character_speech(base_caption: Any, speech: str) -> str:
    """캐릭터 대사를 메인 프롬프트의 `text:` 자리에 합친다.

    ⚠️ 메인에 **이미 `text:` 가 있으면 그 뒤에 잇는다.** 앞머리를 새로 붙이면
       `text: ... , text: ...` 가 되어 글자가 두 덩어리로 읽힌다(사용자 라이브
       제보 2026-08-25).
    ⚠️ 잇는 자리는 그 조각의 **끝**(다음 쉼표 앞)이다. 메인 뒤에 통째로 붙이면
       `text:` 가 문장 중간에 있는 경우 나머지 순서가 뒤집힌다.
    ⚠️ 이미 같은 대사가 붙어 있으면 **아무것도 안 한다.** 공홈 메타데이터를 되살려
       다시 만들면 base 에는 이미 합쳐진 대사가, 캐릭터 칸에는 원본 `text:` 가
       그대로 있어 그냥 이으면 같은 말이 두 번 나간다.
    """
    base = str(base_caption or "")
    if not speech:
        return base
    match = CHARACTER_TEXT_MARKER.search(base)
    if not match:
        return (f"{base}, {CHARACTER_TEXT_PREFIX}{speech}" if base.strip()
                else f"{CHARACTER_TEXT_PREFIX}{speech}")
    rest = base[match.end():]
    comma = rest.find(",")
    cut = match.end() + (len(rest) if comma < 0 else comma)
    existing = base[match.end():cut].strip()
    if existing and (existing == speech or existing.endswith(speech)):
        return base
    if not existing:
        return f"{base[:match.end()]}{speech}{base[cut:]}"
    return f"{base[:cut].rstrip()}\n\n{speech}{base[cut:]}"


def _resolve_nai_model_key_loosely(model_value: Any) -> str:
    """키든 wire 이름이든 **아는 모델 키**로 되돌린다.

    화면에서 온 요청은 키(`NAID5F`)를 싣지만, 메타데이터에서 되살린 파라미터
    (Enhance · 리플레이 · 외부 이미지 가져오기)는 실제 API 이름
    (`nai-diffusion-5-full`)을 싣는다. 아는 키가 아니면 `resolve_nai_model_for_context`
    가 말없이 기본값(V4.5 Full)으로 떨어뜨린다 - V5 로 만든 그림을 Enhance 했는데
    4.5 결과가 나오고, 아무도 그걸 알려주지 않는다.

    ⚠️ 사용자 등록 모델은 여기서 판단하지 않는다. 내장 표에 없으면 원본을 그대로
    돌려주고, 레지스트리를 보는 기존 해석에 맡긴다.

    ⚠️ **정확 매칭이어야 한다.** 예전에는 `nai_key_from_metadata`(부분 문자열 탐색)를
    썼는데, 그러면 커스텀 키 `MY-NAI-DIFFUSION-5-FULL` 이 `NAID5F` 로 둔갑한다 -
    그 모델을 지운 뒤 그 그림을 Enhance/Outpaint 하면 **엄격한 판정을 지나쳐 다른
    모델로 돈이 나간다**(Codex 리뷰 BLOCK). 이 함수가 실제로 받는 것은 키 아니면
    wire 이름이라, 정확 매칭으로도 제 할 일을 그대로 한다.
    """
    text = str(model_value or "").strip()
    if not text:
        return text
    if normalize_nai_model_key(text) in BUILTIN_NAI_MODEL_SPECS:
        return text                       # 이미 아는 키다
    recovered = nai_key_from_exact_name(text)
    return recovered or text


# NAI 생성 한 번의 **총** 대기 상한(초). 넘으면 Connection Lost 로 판정한다(사용자 지정 2026-10-07).
# ⚠️ **시도마다가 아니라 생성 한 번에** 건다(사용자 제보 2026-10-09: 299초 동안 Generate 가 안 풀렸다).
#    `call_generation_api` 가 가드를 하나 만들어 재시도까지 같은 시계로 잰다. 시도마다 새로 재면
#    상한 직전에 끝난 실패(아래 524)가 다시 보내질 때마다 상한만큼 더 기다린다.
# ⚠️ `requests` 의 timeout 은 '한 번 읽을 때' 의 상한이지 총 시간이 아니다. 조금씩이라도 바이트가
#    오면(스트리밍 SSE) 영영 안 끝나고, 응답 전체를 기다리는 경로도 읽기마다 상한이 다시 시작된다.
#    그래서 아래 `_nai_deadline_guard` 가 벽시계로 재고, 시간이 다 되면 연결을 끊어 막힌 읽기를 깨운다.
NAI_REQUEST_DEADLINE_S = 135.0
NAI_CONNECT_TIMEOUT_S = 30.0
# Cloudflare 가 '원본 서버가 제때 답하지 않았다' 며 끊는 코드. NAI 는 우리 상한보다 **먼저**(실측 약 125초)
# 이걸로 끊는다 - 그래서 135초 읽기 상한은 실제로는 거의 안 걸리고, 이 응답이 '시간 초과' 의 실제 모습이다.
# Connection Lost 와 같은 실패로 다룬다: 서버는 이미 생성(과금)했을 수 있으니 다시 보내지 않는다.
NAI_ORIGIN_TIMEOUT_STATUS = 524


class NaiConnectionLost(Exception):
    """NAI 요청이 총 대기 상한(NAI_REQUEST_DEADLINE_S) 안에 끝나지 않았다.

    재시도하지 않는다 - 서버는 이미 생성(과금)했을 수 있어 다시 보내면 Anlas 를 두 번 물 수 있고,
    재시도마다 상한만큼 더 기다리게 된다(3회면 6분 남짓).
    """

    def __init__(self, seconds: float = NAI_REQUEST_DEADLINE_S, origin_timeout_status: int | None = None):
        if origin_timeout_status:
            reason = f"NovelAI 서버가 제때 응답하지 않았습니다(HTTP {int(origin_timeout_status)})."
        else:
            reason = f"{int(seconds)}초 동안 응답을 받지 못했습니다."
        super().__init__(
            f"NAI 연결 끊김(Connection Lost): {reason} "
            "NovelAI 서버 상태나 네트워크를 확인한 뒤 다시 생성해 주세요."
        )


class _NaiDeadlineGuard:
    """NAI 요청 하나의 벽시계 상한. 시간이 다 되면 응답 연결을 끊어 막혀 있는 읽기를 깨운다.

    쓰는 법:
        guard = _NaiDeadlineGuard()
        response = session.post(..., timeout=guard.request_timeout(), stream=True)
        with guard.watch(response):
            ... response 를 읽는다 ...
    `watch` 블록 안에서 읽기 오류가 나면 시간 초과 때문인지 보고 NaiConnectionLost 로 바꿔 던진다.
    """

    def __init__(self, deadline_s: float | None = None):
        self.deadline_s = float(deadline_s if deadline_s is not None else NAI_REQUEST_DEADLINE_S)
        self._deadline = time.monotonic() + self.deadline_s
        self._expired = threading.Event()

    def remaining(self) -> float:
        return self._deadline - time.monotonic()

    def request_timeout(self) -> tuple[float, float]:
        """`requests` 의 (연결, 읽기) 상한. 응답 머리를 기다리는 동안은 이 읽기 상한이 지킨다."""
        remaining = max(0.1, self.remaining())
        return (min(NAI_CONNECT_TIMEOUT_S, remaining), remaining)

    def _expire(self, response) -> None:
        self._expired.set()
        _force_close_response(response)

    @contextmanager
    def watch(self, response):
        remaining = self.remaining()
        if remaining <= 0:
            self._expire(response)
            raise NaiConnectionLost(self.deadline_s)
        timer = threading.Timer(remaining, self._expire, args=(response,))
        timer.daemon = True
        timer.start()
        try:
            yield
        except Exception as exc:
            if self._expired.is_set() or isinstance(exc, requests.exceptions.Timeout):
                raise NaiConnectionLost(self.deadline_s) from exc
            raise
        finally:
            timer.cancel()
        if self._expired.is_set():
            # 끊긴 연결에서 읽기가 조용히 끝난 경우(예외 없이 iter 가 멈춤)도 같은 판정이다
            raise NaiConnectionLost(self.deadline_s)


def _force_close_response(response) -> None:
    """다른 스레드에서 막혀 있는 소켓 읽기를 깨운다.

    소켓을 `close()` 만 하면 이미 recv 에서 기다리는 스레드가 깨지 않을 수 있다(Linux).
    `shutdown()` 을 먼저 불러 읽기를 끝낸 뒤 응답을 닫는다.
    """
    try:
        raw = getattr(response, "raw", None)
        sock = None
        connection = getattr(raw, "_connection", None) or getattr(raw, "connection", None)
        sock = getattr(connection, "sock", None)
        if sock is None:
            fp = getattr(raw, "_fp", None)
            sock = getattr(getattr(getattr(fp, "fp", None), "raw", None), "_sock", None)
        if sock is not None:
            sock.shutdown(socket.SHUT_RDWR)
    except Exception:
        pass
    try:
        response.close()
    except Exception:
        pass


def _tls12_ssl_context(*, system_store: bool = False) -> ssl.SSLContext:
    """TLS 1.2 상한 판. 목적지는 requests 처럼 certifi 묶음으로, HTTPS 프록시는 urllib3 기본처럼 시스템 저장소로 검증한다."""
    context = None
    if not system_store:
        try:
            import certifi
            context = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            context = None
    if context is None:
        context = ssl.create_default_context()
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    return context


class _Tls12HttpAdapter(requests.adapters.HTTPAdapter):
    """TLS 1.2 까지만 쓰는 연결. NAI 요청이 TLS 오류로 넘어진 뒤의 재시도에만 쓴다.

    `[SSL: INVALID_SESSION_ID]` 는 TLS 1.3 핸드셰이크에서 서버가 되돌려 준 세션 ID 가 보낸 것과
    다를 때 난다. 서버(Cloudflare)는 그대로 돌려주므로, 사이에 낀 보안 프로그램 · VPN · 프록시가
    응답을 바꾼 것이다(사용자 제보 2026-10-23, 간헐적). TLS 1.2 에는 그 대조가 없어 같은 길로도
    지나간다(image.novelai.net 은 TLS 1.2 로도 잇는다 - 2026-10-23 핸드셰이크 확인).
    시스템 프록시를 타는 연결도 같은 판을 쓰게 프록시 쪽에도 건다 - HTTPS 프록시면 프록시와의 TLS 구간까지
    (그 구간에서 깨지는 경우도 있다, Codex 리뷰 2026-10-23 MEDIUM).
    """

    def init_poolmanager(self, *args, **kwargs):
        kwargs["ssl_context"] = _tls12_ssl_context()
        return super().init_poolmanager(*args, **kwargs)

    def proxy_manager_for(self, proxy, **proxy_kwargs):
        proxy_kwargs.setdefault("ssl_context", _tls12_ssl_context())
        if str(proxy).lower().startswith("https://"):
            proxy_kwargs.setdefault("proxy_ssl_context", _tls12_ssl_context(system_store=True))
        return super().proxy_manager_for(proxy, **proxy_kwargs)


def _nai_failed_before_sending(exc: BaseException) -> tuple[bool, bool]:
    """연결 오류가 **요청을 보내기 전**(소켓 연결 · TLS 핸드셰이크)에 났나, 그중 TLS 핸드셰이크였나.

    보내기 전에 끊긴 것만 마음 놓고 다시 보낼 수 있다 - 응답을 받기 시작한 뒤의 실패는 서버가 이미
    생성(과금)했을 수 있다(Codex 리뷰 2026-10-23 HIGH). requests 는 urllib3 오류를 겹겹이 싸서 넘기고
    프록시 오류는 한 겹 더 싼다 - 원인 사슬(args · reason · __cause__ · __context__)을 따라 내려가 본다.
      - urllib3 NewConnectionError(이름 풀기 실패 포함) = 소켓 연결 단계
      - ssl.SSLError 가 `do_handshake` 안에서 났다 = TLS 핸드셰이크 단계(본문을 읽다 난 TLS 오류는 recv 쪽에서 난다)
    실측(2026-10-23, 로컬 소켓): 핸드셰이크 실패의 ssl.SSLError traceback 끝은 `wrap_socket -> _create -> do_handshake`,
    연결 거부는 `_validate_conn -> connect -> _new_conn` 의 NewConnectionError.
    """
    import urllib3.exceptions

    before_send = tls_handshake = False
    seen: set[int] = set()
    stack: list[Any] = [exc]
    while stack:
        item = stack.pop()
        if not isinstance(item, BaseException) or id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, urllib3.exceptions.NewConnectionError):
            before_send = True
        elif isinstance(item, ssl.SSLError) and _raised_in_tls_handshake(item):
            before_send = tls_handshake = True
        stack.extend(item.args)
        stack.extend(getattr(item, name, None) for name in ("reason", "__cause__", "__context__"))
    return before_send, tls_handshake


def _raised_in_tls_handshake(error: BaseException) -> bool:
    tb = error.__traceback__
    while tb is not None:
        if tb.tb_frame.f_code.co_name == "do_handshake":
            return True
        tb = tb.tb_next
    return False


def _get_loaded_middle_module(app_context, class_name: str):
    controller = getattr(app_context, "middle_section_controller", None)
    if hasattr(controller, "get_loaded_module_instance"):
        return controller.get_loaded_module_instance(class_name)
    for module in getattr(controller, "module_instances", []) or []:
        if module.__class__.__name__ == class_name:
            return module
    return None

def _embed_stealth_pnginfo(image: Image.Image, chunks: Dict[str, str]) -> Image.Image:
    """NAI 의 숨은 생성 정보 사본(알파 LSB · `stealth_pngcomp`)을 ``chunks`` 로 다시 심는다(열 우선 · 254|bit).

    읽는 쪽은 `utils.image_info.ImageMetadataExtractor._read_stealth_pnginfo`. 알파는 255 로 채운 뒤 앞부분에만 비트를 싣는다.
    그림이 담기에 너무 작으면 알파를 떼고(RGB) 돌려준다 - 낡은 사본을 남기지 않는다. 읽는 쪽은 서명을 첫 열에서만 찾으므로
    높이가 120 보다 작아도 못 읽는다(같이 뗀다).
    """
    import gzip

    blob = gzip.compress(json.dumps(chunks, ensure_ascii=False).encode('utf-8'))
    bits = ''.join(f"{byte:08b}" for byte in b"stealth_pngcomp") + f"{len(blob) * 8:032b}"
    bits += ''.join(f"{byte:08b}" for byte in blob)
    rgba = image.convert('RGBA')
    width, height = rgba.size
    if height < 120 or len(bits) > width * height:
        return rgba.convert('RGB')
    alpha = np.full((width, height), 255, dtype=np.uint8)      # [x, y] - 열 우선으로 펴기 위해
    flat = alpha.reshape(-1)
    flat[:len(bits)] = 254 | np.frombuffer(bits.encode('ascii'), dtype=np.uint8) - 48
    rgba.putalpha(Image.fromarray(alpha.T.copy(), mode='L'))
    return rgba


# NAI 오류 본문에 실려 오는 긴 base64(보낸 그림을 통째로 되돌려 준다)를 줄인다.
# 실측 2026-11-19: V5 에 CR 이미지를 JSON 안 base64 로 보냈더니 400 메시지가 그 PNG 전체를 담아
# 1,187,062자였다 - 토스트 · 생성 오류 · 로그가 그대로 받아 잘려 보였다.
_ERROR_BASE64_RUN = re.compile(r"[A-Za-z0-9+/]{200,}={0,2}")


def _shorten_base64_in_error(text: str) -> str:
    return _ERROR_BASE64_RUN.sub(lambda m: f"{m.group(0)[:16]}…(base64 {len(m.group(0)):,}자 생략)", str(text or ""))


V5_CHARACTER_REFERENCE_UNSUPPORTED = "현재 V5 Character Reference 지원 상태가 아닙니다."


def _nai_unsupported_director_reference_message(status_code: int, body: str) -> str:
    """NAI 가 "이 모델은 director reference(Character Reference)를 안 받는다" 고 답했으면 띄울 글. 아니면 "".

    V5 CRef 는 NovelAI 출시 전에 NAIA 에서 미리 켰다(사용자 지시 2026-11-19 · 4.5F 사양). 출시 전 응답(실측):
      400 {"statusCode":400,"message":"Validation error: model nai-diffusion-5-full doesn't support director reference images"}
    재시도 세 번은 같은 답을 세 번 받을 뿐이다 - 호출부가 no_retry 로 바로 돌려준다.
    """
    if int(status_code or 0) != 400:
        return ""
    text = str(body or "")
    if "support director reference" not in text:
        return ""
    if "diffusion-5" in text:
        return V5_CHARACTER_REFERENCE_UNSUPPORTED
    match = re.search(r'"message"\s*:\s*"([^"]+)"', text)
    return f"이 모델은 Character Reference 를 지원하지 않습니다: {match.group(1) if match else text}"


# WEBUI 연결 단계의 한도(초). 생성 한도(Settings)와 따로 둔다 - Off 여도 꺼진 서버에 매달리지 않게.
WEBUI_CONNECT_TIMEOUT_SECONDS = 30


class APIService:
    def _nai_registry_knows(self, model_key: Any) -> bool:
        """레지스트리(빌트인 + 사용자 등록)가 이 키를 아는가. 조회 실패는 False."""
        try:
            return bool(self.app_context._nai_model_registry().has_key(model_key))
        except Exception:
            return normalize_nai_model_key(model_key) in BUILTIN_NAI_MODEL_SPECS


    WEBUI_HIRES_ASSIST_MAX_PIXELS = 1536 * 1536

    # [추가] 생성자에서 AppContext를 받도록 수정
    def __init__(self, app_context: Any):
        self.app_context = app_context
        """
        API 호출을 전담하는 서비스.
        컨트롤러로부터 받은 파라미터를 기반으로 API에 맞는 최종 페이로드를 생성하고,
        네트워크 요청을 보낸 뒤 응답을 처리합니다.
        """
        self.NAI_V3_API_URL = "https://image.novelai.net/ai/generate-image"
        self.comfyui_service = None
        self.workflow_manager = ComfyUIWorkflowManager()

    def _save_file_path(self, filename: str) -> Path:
        runtime_paths = getattr(self.app_context, "runtime_paths", None)
        if runtime_paths is not None:
            return runtime_paths.save_dir / filename
        return Path("save") / filename

    def _cleanup_http_threads(self):
        """HTTP 연결 관련 스레드 정리"""
        try:
            # urllib3 연결 풀 정리
            try:
                from urllib3.util import connection
                from urllib3 import poolmanager
                if hasattr(poolmanager, '_default_pool'):
                    poolmanager._default_pool = None
            except Exception:
                pass

            # requests 세션 정리
            try:
                if hasattr(requests, 'sessions'):
                    if hasattr(requests.sessions, 'Session'):
                        session = requests.Session()
                        session.close()
            except Exception:
                pass

            # ⚠️ 여기서 gc.collect() 를 부르지 않는다(2026-11-02 실측). 전체 GC 한 번이 생성 한 장마다
            #    0.26 -> 0.9초(히스토리가 쌓일수록 늘어남)를 쓰고, 그동안 GIL 을 쥐어 이벤트 루프도 멈췄다.
            #    클릭 -> 표시 중앙값 3.46 -> 2.46초(같은 서버 교대 A/B 20장). PyQt 시절 Dummy 스레드
            #    대책이었고 headless 에는 필요 없다 - 순환 참조는 파이썬 자동 GC 가 치운다.
        except Exception:
            pass

    @staticmethod
    def _image_result_from_bytes(image_bytes: bytes):
        with Image.open(io.BytesIO(image_bytes)) as image:
            image.load()
            return image.copy()

    @staticmethod
    def _coerce_bool_param(value: Any, default: bool = False) -> bool:
        if value is None:
            return default
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"1", "true", "yes", "on"}:
                return True
            if normalized in {"0", "false", "no", "off", ""}:
                return False
        return bool(value)

    @staticmethod
    def _coerce_float_param(value: Any, default: float) -> float:
        try:
            if value is None or value == "":
                return default
            return float(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _coerce_int_param(value: Any, default: int) -> int:
        try:
            if value is None or value == "":
                return default
            return int(float(value))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _normalize_hiresfix_assist_target(value: Any) -> int:
        try:
            target = int(float(value))
        except (TypeError, ValueError):
            return 512
        return 768 if target == 768 else 512

    @staticmethod
    def _normalize_webui_url(value: Any) -> str:
        clean = str(value or "").strip().rstrip("/")
        if not clean:
            return ""
        if clean.startswith(("http://", "https://")):
            return clean

        host_port = clean.split("/", 1)[0].rsplit("@", 1)[-1]
        if host_port.startswith("["):
            host = host_port[1:].split("]", 1)[0]
        else:
            host = host_port.split(":", 1)[0]
        host = host.strip().lower()

        scheme = "https"
        if host == "localhost":
            scheme = "http"
        else:
            try:
                address = ipaddress.ip_address(host)
                if (
                    address.is_loopback
                    or address.is_private
                    or address.is_link_local
                    or address.is_unspecified
                ):
                    scheme = "http"
            except ValueError:
                pass
        return f"{scheme}://{clean}"

    @staticmethod
    def _nearest_hiresfix_assist_resolution(width: Any, height: Any, target: Any) -> tuple[int, int]:
        target_side = APIService._normalize_hiresfix_assist_target(target)
        target_pixels = target_side * target_side
        multiple = 64

        try:
            source_width = int(float(width))
            source_height = int(float(height))
        except (TypeError, ValueError):
            return target_side, target_side
        if source_width <= 0 or source_height <= 0:
            return target_side, target_side

        source_ratio = source_width / source_height
        ideal_width = math.sqrt(target_pixels * source_ratio)
        ideal_height = math.sqrt(target_pixels / source_ratio)

        def nearby_multiples(value: float) -> list[int]:
            base = int(math.floor(value / multiple) * multiple)
            return sorted({
                max(multiple, base + (offset * multiple))
                for offset in range(-3, 5)
            })

        width_candidates = nearby_multiples(ideal_width)
        height_candidates = nearby_multiples(ideal_height)

        def score(candidate: tuple[int, int]) -> tuple[float, int, float, int]:
            cand_width, cand_height = candidate
            cand_ratio = cand_width / cand_height
            ratio_delta = abs(math.log(cand_ratio / source_ratio))
            area_delta = abs(math.log((cand_width * cand_height) / target_pixels))
            orientation_penalty = int((source_width >= source_height) != (cand_width >= cand_height))
            dimension_delta = abs(cand_width - ideal_width) + abs(cand_height - ideal_height)
            return ratio_delta + area_delta, orientation_penalty, area_delta, int(dimension_delta)

        return min(
            ((candidate_width, candidate_height)
             for candidate_width in width_candidates
             for candidate_height in height_candidates),
            key=score,
        )

    def _apply_webui_hiresfix_assist_resolution(self, payload: Dict[str, Any], params: Dict[str, Any]) -> None:
        if not self._coerce_bool_param(params.get("webui_hiresfix_assist"), False):
            return
        target = params.get("webui_hiresfix_assist_target", params.get("hiresfix_assist_target", 512))
        width, height = self._nearest_hiresfix_assist_resolution(
            payload.get("width"),
            payload.get("height"),
            target,
        )
        original = (payload.get("width"), payload.get("height"))
        payload["width"] = width
        payload["height"] = height
        if original != (width, height):
            print(
                f"🧩 [WEBUI Hiresfix Assist] 해상도 보정: "
                f"{original[0]}x{original[1]} → {width}x{height} "
                f"(target={self._normalize_hiresfix_assist_target(target)}^2)"
            )

    @staticmethod
    def _webui_scaled_dimension(value: Any, scale: float) -> int:
        try:
            source = float(value)
        except (TypeError, ValueError):
            source = 1.0
        return max(1, int(math.floor((source * scale) + 0.5)))

    def _fit_webui_hiresfix_assist_scale(self, payload: Dict[str, Any], scale: float) -> float:
        # Policy: use the lower result between the user's selected Assist base
        # resolution multiplied by HR Scale and the fixed 1536^2 final-area cap.
        final_width = self._webui_scaled_dimension(payload.get("width"), scale)
        final_height = self._webui_scaled_dimension(payload.get("height"), scale)
        if final_width * final_height <= self.WEBUI_HIRES_ASSIST_MAX_PIXELS:
            return scale

        scale_tenths = max(10, int(math.floor((scale * 10) + 1e-9)) - 1)
        while scale_tenths > 10:
            candidate = scale_tenths / 10
            final_width = self._webui_scaled_dimension(payload.get("width"), candidate)
            final_height = self._webui_scaled_dimension(payload.get("height"), candidate)
            if final_width * final_height <= self.WEBUI_HIRES_ASSIST_MAX_PIXELS:
                return candidate
            scale_tenths -= 1
        return 1.0

    def _apply_webui_hiresfix_assist_scale_limit(self, payload: Dict[str, Any], params: Dict[str, Any]) -> None:
        if not self._coerce_bool_param(params.get("webui_hiresfix_assist"), False):
            return
        scale = self._coerce_float_param(params.get("hr_scale"), 2.0)
        adjusted = self._fit_webui_hiresfix_assist_scale(payload, scale)
        if adjusted == scale:
            return
        payload["hr_scale"] = adjusted
        final_width = self._webui_scaled_dimension(payload.get("width"), adjusted)
        final_height = self._webui_scaled_dimension(payload.get("height"), adjusted)
        print(
            f"🧩 [WEBUI Hiresfix Assist] HR Scale 제한: "
            f"{scale:.1f} → {adjusted:.1f} "
            f"({payload.get('width')}x{payload.get('height')} → {final_width}x{final_height})"
        )

    def _apply_webui_hires_params(self, payload: Dict[str, Any], params: Dict[str, Any], *, is_img2img: bool) -> None:
        """Apply AUTOMATIC1111 txt2img Hires.fix fields to a payload."""
        if is_img2img:
            return

        enable_hr = self._coerce_bool_param(params.get("enable_hr"), False)
        payload["enable_hr"] = enable_hr
        if not enable_hr:
            return

        self._apply_webui_hiresfix_assist_resolution(payload, params)

        payload.update({
            "denoising_strength": self._coerce_float_param(params.get("denoising_strength"), 0.5),
            "hr_scale": self._coerce_float_param(params.get("hr_scale"), 2.0),
            "hr_upscaler": params.get("hr_upscaler") or "Latent (nearest-exact)",
            "hr_second_pass_steps": self._coerce_int_param(
                params.get("hires_steps", params.get("hr_second_pass_steps")), 10
            ),
            # Keep WebUI's scale-based path unless an explicit resize target exists.
            "hr_resize_x": self._coerce_int_param(params.get("hr_resize_x"), 0),
            "hr_resize_y": self._coerce_int_param(params.get("hr_resize_y"), 0),
            "hr_additional_modules": params.get("hr_additional_modules") or ["Use same choices"],
            "hr_cfg": self._coerce_float_param(params.get("hr_cfg"), 7.0),
        })
        self._apply_webui_hiresfix_assist_scale_limit(payload, params)

        # Hires Preset Swap 결과(메인 스레드에서 사전 계산됨)를 payload에 통과.
        # 비어있으면 키 자체를 보내지 않아 Forge가 메인 프롬프트를 재사용하도록 함.
        hr_prompt = params.get("hr_prompt")
        if isinstance(hr_prompt, str) and hr_prompt.strip():
            payload["hr_prompt"] = hr_prompt
        hr_negative = params.get("hr_negative_prompt")
        if isinstance(hr_negative, str) and hr_negative.strip():
            payload["hr_negative_prompt"] = hr_negative

    @staticmethod
    def _swap_comfyui_sampling_mode(params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """ComfyUI 생성 자동 복구용 EPS↔ANIMA 모드 스왑.

        eps → anima, anima → eps 로 ``sampling_mode``/``workflow_type`` 을 in-place
        변경하고, 다음 ``_call_comfyui_api`` 호출이 새 모드로 워크플로우를 재빌드하도록
        사전 빌드된 ``workflow`` 캐시를 제거한다. 모델 파일명은 바꾸지 않는다(사용자 선택
        모델 유지 — 모드/모델 불일치 복구가 목적). v_prediction 등은 스왑 대상 아님 → None.
        """
        current = str(
            params.get("sampling_mode") or params.get("comfyui_sampling_mode") or ""
        ).strip().lower()
        if current == "anima":
            new_mode, new_wf = "eps", "checkpoint"
        elif current == "eps":
            new_mode, new_wf = "anima", "unet"
            params[comfyui_loras.OFF_KEY] = True     # 원래 LoRA 를 걸지 않는 요청이다 - 자동 전환이 켜지 않는다
        else:
            # v_prediction 등은 스왑 대상 아님(요청 스펙: EPS↔ANIMA만).
            return None
        descriptor = {
            "from": current,
            "to": new_mode,
            "from_workflow_type": params.get("workflow_type"),
            "to_workflow_type": new_wf,
        }
        params["sampling_mode"] = new_mode
        params["comfyui_sampling_mode"] = new_mode
        params["workflow_type"] = new_wf
        params.pop("workflow", None)  # 사전 빌드 워크플로우 무효화 → 새 모드로 재빌드
        return descriptor

    @generation_operation
    def call_generation_api(self, parameters: Dict[str, Any], progress_callback=None, preview_callback=None) -> Dict[str, Any]:
        if isinstance(parameters, dict):
            # 히스토리에서 다시 보낸 요청에는 그 그림의 레퍼런스 기록이 실려 온다 - 이번 장 것만 남게 비운다
            parameters.pop('_executed_reference_slots', None)
            parameters.pop('ref_prompt_picks', None)
            # Inpaint 'NAIA 가 붙임' 표식은 **이 호출 안에서만** 산다 - 지난 호출이 남긴 것으로 붙이지 않는다.
            parameters.pop(nai_inpaint_request_options.LOCAL_BLEND_MARK, None)
        try:
            return self._call_generation_api(parameters, progress_callback=progress_callback,
                                             preview_callback=preview_callback)
        finally:
            self._finish_ref_prompt(parameters)
            if isinstance(parameters, dict):
                # 실패해 목까지 못 간 호출의 표식(보낸 그림 base64)을 생성 정보에 남기지 않는다.
                parameters.pop(nai_inpaint_request_options.LOCAL_BLEND_MARK, None)

    @staticmethod
    def _finish_ref_prompt(parameters: Dict[str, Any]) -> None:
        """`ref:` 호출을 마무리한다 - 해석한 칸(그림 base64)은 생성 정보에 남기지 않고 고른 것만 짧게 남긴다.
        프롬프트에는 호출 글을 되돌려 둔다(히스토리 · 다시 생성 · 파생 요청이 같은 호출을 다시 푼다)."""
        if not isinstance(parameters, dict):
            return
        from core.ref_prompt_resolver import finish_main_prompt, ref_picks

        cache = parameters.pop('_ref_prompt_cache', None)
        tokens = parameters.pop('_ref_prompt_tokens', None)
        parameters.pop('_ref_pins', None)       # 이번 요청에만 - 결과 기록에 남기지 않는다(다시 생성 경로가 기록에서 새로 만든다)
        original = parameters.pop('_ref_prompt_original_input', None)
        if tokens and isinstance(original, list) and parameters.get('input') == original[1]:
            # NAI 아닌 모드: 걷은 글을 아무도 안 고쳤으면 걷기 전 글 그대로(호출 자리가 끝으로 옮겨지지 않게 ·
            # Codex 리뷰 #7). 누가 고쳤으면 예전처럼 끝에 붙인다.
            parameters['input'] = original[0]
            tokens = None
        if cache:
            parameters['ref_prompt_picks'] = ref_picks(cache)
            # NAI: 호출 글은 프롬프트에 제자리 그대로 있다 - 와일드카드 호출만 고른 그림으로 바꿔 둔다(다시 굴리지 않게)
            parameters['input'] = finish_main_prompt(parameters.get('input'), cache)
        if tokens and isinstance(parameters.get('input'), str):
            parameters['input'] = ", ".join(filter(None, [parameters['input'].strip(), *tokens]))

    def _call_generation_api(self, parameters: Dict[str, Any], progress_callback=None, preview_callback=None) -> Dict[str, Any]:
        """
        파라미터의 'api_mode'에 따라 적절한 API 호출 메서드로 분기합니다.
        최대 5회까지 예외 발생 시 재시도합니다.

        Args:
            parameters: 생성 파라미터
            progress_callback: 진행률 콜백 (message, current, total, percent)
                ComfyUI 및 NAI 스트리밍에서 사용. 워커 스레드에서 호출되므로
                스레드 안전한 방식으로 전달해야 함
            preview_callback: NAI 스트리밍 중간 프리뷰 콜백 (image_bytes, step, total)
                전달되면 NAI generate-image-stream(SSE)을 사용해 중간 이미지를 받습니다.
                워커 스레드에서 호출되므로 스레드 안전하게 처리해야 함
        """
        restore_network_tokens = None
        # COMFYUI 도(12-27) - `<lora:이름:강도>` 의 이름에 든 쉼표 · 주석 기호를 정리가 자르지 않게. 읽는 곳은 prompt_loras.py
        if parameters.get('api_mode') in ('WEBUI', 'COMFYUI') and isinstance(parameters.get('input'), str):
            parameters['input'], restore_network_tokens = protect_webui_tokens(parameters['input'])
        # E621 template lines are separators. Keep other ingress cleanup unchanged.
        if parameters.get("_remote_queue_source") == "E621":
            from core.e621_prompt_composer import clean_prompt
            parameters["input"] = clean_prompt(parameters.get("input", ""))

        # 입력 프롬프트에서 주석 및 개행문자 처리
        if 'input' in parameters and isinstance(parameters['input'], str):
            original_prompt = parameters['input']
            keep_newlines = keeps_newlines(parameters, self.app_context)
            cleaned_tags = []
            for tag in ([] if keep_newlines else original_prompt.split(',')):
                # LoRA 예약어(lora:KW:강도)가 한 줄에 따로 있으면 그 조각은 줄마다 나눈다 - 개행을 지우기만 하면 앞뒤
                # 태그에 붙어(1girllora:wc:0.8 · lora:wc:0.8smile) 못 읽거나 생성이 멈췄다(Codex 09-30). 다른 조각은 그대로.
                for piece in split_lora_lines(tag):
                    processed_tag = piece.replace('\n', '').strip()
                    if processed_tag and not processed_tag.startswith('#'):
                        cleaned_tags.append(processed_tag)

            # [줄바꿈시 생성 요청에 \n 포함](NAI 전용) - 줄바꿈을 두고 주석은 줄바꿈으로 바꾼다
            cleaned_prompt = (clean_prompt_keeping_newlines(original_prompt) if keep_newlines
                              else ', '.join(cleaned_tags))
            if original_prompt != cleaned_prompt:
                parameters['input'] = cleaned_prompt
                print(f"[CLEAN] APIService: 주석/개행문자 제거 후 프롬프트: '{cleaned_prompt[:100]}...'")

        # resolution:, seed:, cfg_scale:, cfg_rescale:, sampler:, scheduler: 파라미터 처리
        if 'input' in parameters and isinstance(parameters['input'], str):
            processed_prompt = parameters['input']
            fix_seed_value = str(parameters.get('seed', 0))
            fix_res_value = [parameters.get('width', 1024), parameters.get('height', 1024)]

            fix_check = processed_prompt.split(', ')
            after_check = fix_check.copy()

            for i, v in enumerate(fix_check):
                v = v.strip('\n')          # 줄바꿈을 살린 프롬프트의 `⏎seed:1` 도 알아본다
                if "seed:" in v and v.startswith("seed:"):
                    fix_seed_value = v[5:]  # "seed:" 부분 제거
                    after_check.remove(fix_check[i])
                elif "resolution:" in v and v.startswith("resolution:"):
                    try:
                        fix_res_value = [int(l) for l in v[11:].split('x')]  # "resolution:" 부분 제거
                        # ⚠️ 레퍼런스 인셋은 **캔버스**가 치수다. 여기서 덮으면 그림과 마스크는 1216x832 인데
                        #    요청은 832x1216 으로 나간다(Codex 리뷰 2026-10-09). 태그만 걷는다.
                        # 프리셋 벤치에서 크기를 골랐으면 그 크기가 이긴다(_preset_bench_size_pin · Codex 리뷰 11-20).
                        if (len(fix_res_value) == 2 and not parameters.get('_reference_inset_pin')
                                and not parameters.get('_preset_bench_size_pin')):
                            parameters['width'] = fix_res_value[0]
                            parameters['height'] = fix_res_value[1]
                    except:
                        fix_res_value = [1024, 1024]
                    after_check.remove(fix_check[i])
                elif v.startswith("cfg_scale:"):
                    try:
                        val = float(v[10:])
                        if 1.0 <= val <= 10.0:
                            parameters['cfg_scale'] = val
                    except ValueError:
                        pass
                    after_check.remove(fix_check[i])
                elif v.startswith("cfg_rescale:"):
                    try:
                        val = float(v[12:])
                        if -1.0 <= val <= 1.0:
                            parameters['cfg_rescale'] = val
                    except ValueError:
                        pass
                    after_check.remove(fix_check[i])
                elif v.startswith("sampler:"):
                    val = v[8:]
                    # 목록은 계약이 갖고 있다(UI 목록과 어긋나지 않게).
                    # 예전 하드코딩은 `ddim` 을 빠뜨려 UI 가 낼 수 있는 값을 되레
                    # 거부했다 - 계약의 집합은 UI 전체 + V3 옛 이름(`ddim_v3`)이다.
                    from core.nai_model_contract import NAI_VALID_SAMPLERS

                    if val in NAI_VALID_SAMPLERS:
                        parameters['sampler'] = val
                    after_check.remove(fix_check[i])
                elif v.startswith("scheduler:"):
                    val = v[10:]
                    valid_schedulers = ["native", "karras", "exponential", "polyexponential"]
                    if val in valid_schedulers:
                        parameters['scheduler'] = val
                    after_check.remove(fix_check[i])
                elif v.startswith("steps:"):
                    try:
                        val = int(v[6:])
                        if 1 <= val <= 150:
                            parameters['steps'] = val
                    except ValueError:
                        pass
                    after_check.remove(fix_check[i])

            # seed 값 업데이트
            try:
                parameters['seed'] = int(fix_seed_value)
            except:
                parameters['seed'] = 0

            # 처리된 프롬프트 업데이트 (인라인 파라미터 태그 제거)
            cleaned_tags_prompt = ', '.join(after_check)
            if cleaned_tags_prompt != processed_prompt:
                parameters['input'] = cleaned_tags_prompt
                print(f"[PARAM] APIService: 인라인 파라미터 태그 처리 완료")
                print(f"   - Seed: {parameters.get('seed')}")
                print(f"   - Resolution: {parameters.get('width')}x{parameters.get('height')}")
                print(f"   - CFG Scale: {parameters.get('cfg_scale', 'default')}")
                print(f"   - CFG Rescale: {parameters.get('cfg_rescale', 'default')}")
                print(f"   - Sampler: {parameters.get('sampler', 'default')}")
                print(f"   - Scheduler: {parameters.get('scheduler', 'default')}")
                print(f"   - Steps: {parameters.get('steps', 'default')}")
                print(f"   - 정리된 프롬프트: '{cleaned_tags_prompt[:100]}...'")

        if restore_network_tokens:
            parameters['input'] = restore_network_tokens(parameters['input'])
        api_mode = parameters.get('api_mode', 'NAI') # 기본값은 NAI

        # `ref:폴더:이름` 호출(사용자 지시 2026-11-25 · core/ref_prompt_resolver.py). NAI 는 요청 목(_call_nai_api)에서
        # **부른 자리에서** 풀어 쓴다(호출 프롬프트 · Character Reference 칸). 다른 모드는 글만 걷는다(그림도 글도 안 넣음).
        if (api_mode != "NAI" and isinstance(parameters.get('input'), str)
                and '_ref_prompt_tokens' not in parameters):
            from core.ref_prompt_resolver import split_ref_tokens
            _ref_before = parameters['input']
            parameters['input'], _ref_tokens = split_ref_tokens(parameters['input'])
            parameters['_ref_prompt_tokens'] = _ref_tokens
            if _ref_tokens:
                parameters['_ref_prompt_original_input'] = [_ref_before, parameters['input']]
            if _ref_tokens:
                print(f"[REF] {api_mode} 는 ref: 를 쓰지 않습니다 - 걷기만 했습니다: {_ref_tokens}")

        if (
            parameters.get('artist_thumb_request')
            and not self._coerce_bool_param(parameters.get('artist_thumb_use_active_resolution'), False)
            and parameters.get('image_bytes') is None
        ):
            try:
                changed, original, normalized = normalize_artist_thumbnail_resolution(parameters)
                if changed:
                    print(
                        f"🛡️ [ArtistThumb] API 진입 전 해상도 보정: "
                        f"{original[0]}x{original[1]} -> {normalized[0]}x{normalized[1]}"
                    )
                    workflow = parameters.get("workflow")
                    if api_mode == "COMFYUI" and isinstance(workflow, dict):
                        patched = apply_resolution_to_comfyui_workflow(
                            workflow,
                            normalized[0],
                            normalized[1],
                        )
                        if patched:
                            print(f"🛡️ [ArtistThumb] ComfyUI workflow latent 해상도 {patched}개 갱신")
            except Exception as e:
                print(f"⚠️ [ArtistThumb] API 해상도 보정 실패: {e}")

        # Auto-Outpainting 인터셉트 (API 모드 분기 전에 처리)
        if parameters.get('type') == 'auto_outpainting':
            print(f"[API] Auto-Outpainting 단일 패스 모드로 전환합니다.")
            return self._single_pass_outpainting(parameters)

        print(f"[API] APIService: '{api_mode}' 모드로 API 호출을 시작합니다.")
        print(f"   [파라미터] 주요 파라미터: {parameters.get('width', 'N/A')}x{parameters.get('height', 'N/A')}, "
            f"모델: {parameters.get('model', 'N/A')}, 샘플러: {parameters.get('sampler', 'N/A')}")

        max_retries = 3  # 5회에서 3회로 줄임
        last_exception = None
        # NAI: 총 대기 상한은 **첫 시도부터** 잰다 - 재시도는 남은 시간 안에서만 한다(NAI_REQUEST_DEADLINE_S 설명 참고)
        nai_guard = _NaiDeadlineGuard() if api_mode == "NAI" else None

        # 러너가 실행 중인 로컬 생성(COMFYUI)이면 중단 손잡이가 이 스레드에 묶여 있다 - 재시도 사이에서도 멈춘다.
        # 시도가 돌려준 {'status': 'cancelled'} 는 아래에서 'error' 만 다시 보내므로 그대로 위로 간다(오류 아님).
        from core.local_generation_cancel import CANCELLED_MESSAGE, current_handle
        cancel_handle = current_handle()
        if cancel_handle is not None and not cancel_handle.cancellable:
            cancel_handle = None

        def _retry_wait(seconds: float) -> None:
            if nai_guard is not None:
                seconds = min(seconds, max(0.0, nai_guard.remaining()))
            if seconds > 0:
                if cancel_handle is not None:
                    cancel_handle.wait(seconds)
                else:
                    time.sleep(seconds)

        # ComfyUI 자동 모드 스왑 자격: basic(내장) eps/anima 워크플로우만(스펙: EPS↔ANIMA).
        # custom/bypass/free 워크플로우·artist thumbnail·사전 빌드 workflow dict·v_prediction은 제외.
        # 2회 실패 시 마지막(3회차) 시도에서 EPS↔ANIMA 전환해 모드/모델 불일치를 복구한다.
        # 서버가 워크플로를 거절했으면 같은 것을 또 보내지 않고 바로 전환해 한 번 보낸다.
        from core.anima_engine import integration
        comfyui_swap_eligible = (
            api_mode == "COMFYUI"
            and not integration.is_managed_credential(parameters.get("credential"))
            and not parameters.get("comfyui_workflow_has_custom")
            and not parameters.get("artist_thumb_request")
            and not isinstance(parameters.get("workflow"), dict)
            # LoRA 를 건 요청은 바꾸지 않는다 - 체크포인트 그래프에는 LoRA 가 안 걸려, 빠진 그림이 말없이 나온다.
            and not comfyui_loras.in_use(parameters)
            and str(
                parameters.get("sampling_mode") or parameters.get("comfyui_sampling_mode") or ""
            ).strip().lower() in {"eps", "anima"}
        )
        pending_swap: Optional[Dict[str, Any]] = None
        rejected_message = ""       # 전환하기 전, 사용자가 고른 모드에서 받은 거절 이유
        # NAI 가 TLS 오류로 넘어지면 남은 시도는 TLS 1.2 로 잇는다(_Tls12HttpAdapter 설명 참고).
        force_tls12 = False
        # 모든 시도가 '보내기 전 연결 실패' 였나 - 한 번이라도 다른 실패(받는 중 끊김 등 이미 생성됐을 수 있는 것)가
        # 섞였으면 최종 실패에 transient 를 달지 않는다(Codex 리뷰 2026-10-23 HIGH).
        # ⚠️ 서버 오류(502/503/504/520)는 넣지 않는다 - 모든 사용자에게 똑같이 오는 서버 장애이고 504/520 은
        #    서버가 이미 생성했을 수 있다. 그때 Auto Gen 이 멈추던 예전 동작을 그대로 둔다(사용자 지시 2026-10-23:
        #    드문 경우를 위해 잘 쓰던 사람이 피해를 보면 안 된다).
        all_attempts_transient = True
        # 로컬 생성(ComfyUI · WEBUI)의 시간 초과를 Auto Gen 재시도 체크박스로 다시 보냈나 - 그러면 마지막 시도의
        # EPS<->ANIMA 자동 전환을 하지 않는다(시간 초과는 모드가 틀려서가 아니다).
        timed_out_attempts = 0

        result = None
        for attempt in range(1, max_retries + 1):
            if cancel_handle is not None and cancel_handle.cancelled:
                print(f"[CANCEL] generation stopped before attempt {attempt}/{max_retries}", flush=True)
                return {'status': 'cancelled', 'message': CANCELLED_MESSAGE}
            if attempt > 1:
                print(f"[RETRY] 재시도 {attempt}/{max_retries}...")
            # 2회 실패 후 마지막 시도에서만 EPS↔ANIMA 자동 전환. 성공 시에만 result에
            # 스왑 정보를 실어(호출부가 UI 확정 + 노란 경고 토스트 처리).
            if comfyui_swap_eligible and attempt == max_retries and pending_swap is None and not timed_out_attempts:
                pending_swap = self._swap_comfyui_sampling_mode(parameters)
                if pending_swap:
                    print(
                        f"[COMFYUI-SWAP] {max_retries - 1} fail - swap mode "
                        f"{pending_swap['from']} -> {pending_swap['to']}, retrying",
                        flush=True,
                    )
            try:
                if api_mode == "NAI":
                    if attempt > 1 and nai_guard.remaining() <= 0:
                        # 앞 시도들이 상한을 다 썼다 - 더 보내지 않는다
                        lost = NaiConnectionLost(nai_guard.deadline_s)
                        print(f"❌ {lost}")
                        return {'status': 'error', 'message': str(lost)}
                    result = self._call_nai_api(
                        parameters, progress_callback=progress_callback, preview_callback=preview_callback,
                        deadline_guard=nai_guard, force_tls12=force_tls12,
                    )
                elif api_mode == "WEBUI":
                    result = self._call_webui_api(parameters)
                elif api_mode == "COMFYUI":  # 🆕 새로 추가
                    result = self._call_comfyui_api(parameters, progress_callback=progress_callback)
                else:
                    result = {'status': 'error', 'message': f"지원하지 않는 API 모드: {api_mode}"}

                # 🔧 FIX: API 호출 결과가 error인 경우에도 재시도하도록 수정
                if result and result.get('status') == 'error':
                    error_msg = result.get('message', 'Unknown error')
                    print(f"[WARNING] API 오류 응답 (시도 {attempt}/{max_retries}): {error_msg}")
                    # ComfyUI 가 워크플로를 거절했다(노드 · 이유가 문구에 있다). 같은 요청은 다시 보내지 않는다.
                    if result.get('rejected'):
                        if (comfyui_swap_eligible and pending_swap is None and attempt < max_retries
                                and not timed_out_attempts):
                            pending_swap = self._swap_comfyui_sampling_mode(parameters)
                            if pending_swap:
                                rejected_message = error_msg
                                print(f"[COMFYUI-SWAP] rejected - swap mode {pending_swap['from']} -> "
                                      f"{pending_swap['to']}, sending once", flush=True)
                                continue
                        if pending_swap:
                            # 전환한 모드도 거절됐다 - 사용자가 고르지 않은 모드의 이유 대신 원래 모드의 실패를 알린다.
                            error_msg = rejected_message or str(last_exception or error_msg)
                        return {'status': 'error', 'message': error_msg}
                    # 다시 보내면 안 되는 실패(NAI Connection Lost - 이미 과금됐을 수 있다)는 그대로 돌려준다
                    if result.get('no_retry'):
                        # 로컬 생성의 시간 초과만 예외 - Auto Gen 이 도는 중이고 Settings > 생성의 재시도 체크박스가
                        # 켜져 있으면 같은 장을 다시 보낸다(사용자 지정 2026-11-24). NAI 는 timeout 표식을 달지 않는다.
                        if (result.get('timeout') and api_mode in ("COMFYUI", "WEBUI")
                                and local_generation_timeout.retry_timeout_in_auto_gen(self.app_context)):
                            timed_out_attempts += 1
                            all_attempts_transient = False
                            if attempt < max_retries:
                                print(f"[RETRY] local generation timeout - retry in Auto Gen ({attempt}/{max_retries})", flush=True)
                                _retry_wait(1)
                                continue
                            return {'status': 'error', 'message': f"{error_msg} ({attempt}회 시도)"}
                        return {'status': 'error', 'message': error_msg}

                    # HTTP 520 등 서버 오류는 재시도 가능
                    server_error = (
                        'HTTP 520' in error_msg or 'HTTP 502' in error_msg
                        or 'HTTP 503' in error_msg or 'HTTP 504' in error_msg
                    )
                    # NAI 연결 · TLS 단계 실패도 서버 오류처럼 간격을 두고 보낸다 - 1초 간격 세 번은
                    # 같은 순간에 다 걸려 넘어졌다(사용자 제보 2026-10-23 INVALID_SESSION_ID).
                    connection_error = bool(result.get('transient'))
                    if not connection_error:
                        all_attempts_transient = False
                    if result.get('tls_error') and not force_tls12:
                        force_tls12 = True
                        print("[RETRY] TLS 오류 - 남은 시도는 TLS 1.2 로 잇습니다.")
                    if server_error or connection_error:
                        if attempt < max_retries:
                            kind = "연결" if connection_error else "서버"
                            print(f"[WAIT] {kind} 오류 감지. {2 * attempt}초 후 재시도합니다...")
                            _retry_wait(2 * attempt)  # 점진적으로 대기 시간 증가
                            continue

                    # 재시도할 수 없는 오류는 즉시 반환
                    last_exception = error_msg
                    if attempt < max_retries:
                        _retry_wait(1)  # 1초 대기 후 재시도
                        continue
                    else:
                        # 마지막 시도에서도 실패하면 에러 반환
                        failure = {'status': 'error', 'message': f"API 호출 실패 (최대 재시도 3회 초과): {error_msg}"}
                        # 일시 오류 표식(보내기 전 연결 실패뿐) - Auto Gen 은 이 한 번으로 끝나지 않고 잠시 뒤 이어 간다(generation_runner).
                        if api_mode == "NAI" and all_attempts_transient:
                            failure['transient'] = True
                        return failure

                # Inpaint 'add original image = 공홈': add_original_image 를 끄고 받은 그림을 보낸 원본 위에 붙인다.
                # 자르기(인셋 · cropped) **앞** - 붙이는 것은 보낸 캔버스 전체에 대한 일이다.
                if (result and result.get('status') == 'success'
                        and parameters.get(nai_inpaint_request_options.LOCAL_BLEND_MARK)):
                    result = self._blend_inpaint_result_over_original(result, parameters)

                # 레퍼런스 인셋: 결과에서 인셋 칸을 잘라 내고 그린 부분만 남긴다(사용자 지정 2026-10-09).
                if result and result.get('status') == 'success' and parameters.get('_reference_inset_crop_left'):
                    result = self._crop_reference_inset_result(result, parameters)

                # 레퍼런스 인셋: 넣었던 인셋 태그(split screen 등)를 결과 그림의 메타데이터와 요청 파라미터(히스토리의 생성
                # 정보)에서 걷는다(사용자 지시 2026-10-18 - Outpainting · Enhance 같은 후처리가 그 태그를 이어받아 부작용).
                if parameters.get('_reference_inset_injected_tags'):
                    result = self._strip_reference_inset_tags(result, parameters)

                # Check if cropped_image_request is enabled
                if result and result.get('status') == 'success' and parameters.get('cropped_image_request'):
                    print("✂️ Cropped image request enabled, extracting mask area...")
                    result = self._extract_cropped_image(result, parameters)

                # 자동 스왑한 시도가 성공한 경우에만 스왑 확정 신호를 결과에 싣는다.
                if pending_swap and isinstance(result, dict) and result.get('status') == 'success':
                    result['naia_comfyui_mode_swap'] = pending_swap

                return result

            except Exception as e:
                print(f"[WARNING] API 호출 실패 (시도 {attempt}/{max_retries}): {e}")
                last_exception = e
                all_attempts_transient = False
                if attempt < max_retries:
                    _retry_wait(1)  # 1초 대기 후 재시도 (필요에 따라 시간 조정 가능)
                else:
                    # 마지막 시도에서도 실패하면 에러 반환
                    return {'status': 'error', 'message': f"API 호출 실패 (최대 재시도 3회 초과): {e}"}


    def _get_active_nai_token(self, prefer_anlas: bool = False) -> str:
        """멀티 계정(Multi Token): 이번 생성에 쓸 NAI 토큰 하나.

        `prefer_anlas` 는 **이번 생성이 Anlas 를 무는가**다(사용자 지정 2026-08-30).
        참이면 동적 할당이 V5 무료 사용량 % 대신 **Anlas 잔량**을 균등화한다 -
        유료 모드에서는 그 % 가 안 움직여 선두가 영영 그대로이기 때문이다.


        선택 규칙은 `core.nai_account_balancer` 가 갖고 있다(라운드 로빈 / 라운드
        로빈-10 / 동적 할당 / 동적 할당-10). 여기서는 재료만 모아 넘긴다.

        ⚠️ **이 함수는 네트워크를 타지 않는다.** 동적 할당이 보는 계정별 사용량은
        서버 폴러가 채워 둔 캐시에서만 읽는다. 여기서 조회하면 생성 한 장마다 구독
        API 를 계정 수만큼 때리게 되고(실측 최악 8초), 그만큼 생성이 늦어진다.
        캐시가 비어 있으면 '모른다' 로 넘어가 라운드 로빈처럼 돈다 - 안전한 쪽이다.

        ⚠️⚠️ 회전 번호는 `next_rotation_counter()` 로 센다. 예전에는
        `image_crud_controller.get_counter()` 를 썼는데 **헤드리스 컨텍스트에는 그
        컨트롤러가 없어서** 매번 AttributeError 가 났고, 아래 except 가 그걸 삼켜
        항상 메인 토큰이 나갔다 - 다중 계정이 조용히 죽어 있었다(실측 2026-08-21:
        라운드 로빈으로 4장 생성 -> 4장 전부 메인 계정).

        어떤 이유로든 실패하면 **메인 토큰으로 떨어진다.** 계정 고르기가 생성을
        막는 일은 없어야 한다.
        """
        main_token = ""
        try:
            main_token = self.app_context.secure_token_manager.get_token('nai_token') or ""
        except Exception:
            main_token = ""

        try:
            from core.nai_account_balancer import select_account
            from core.nai_account_service import (
                LAST_GENERATION_ACCOUNT_ATTR,
                NaiAccountService,
                cached_account_usage,
                next_rotation_counter,
                note_account_used,
                rotation_seed,
            )

            service = NaiAccountService(self.app_context)
            active = service.active_accounts()
            if not active:
                return main_token

            tokens_by_id = dict(active)
            if len(active) == 1:
                note_account_used(self.app_context, active[0][0])
                return active[0][1]

            policy = service.policy()
            counter = next_rotation_counter(self.app_context)
            usage_by_id = cached_account_usage(self.app_context)
            # 사용자가 계정을 지목했으면 정책보다 먼저다(사용자 지정 2026-08-27).
            # ⚠️ 화면의 '다음 계정' 예측(anlas_poller)도 **같은 값**을 넣어야 한다 -
            #    한쪽만 고치면 표시와 실제가 갈린다.
            forced = service.forced_account()
            selected_id = select_account(
                [account_id for account_id, _ in active],
                policy=policy,
                counter=counter,
                usage_by_id=usage_by_id,
                seed=rotation_seed(self.app_context),
                forced=forced,
                prefer_anlas=prefer_anlas,
            )
            token = tokens_by_id.get(selected_id, "")
            if not token:
                # 정책이 목록 밖의 id 를 돌려줄 일은 없지만, 그렇게 되면 토큰 없이
                # 생성을 시도하다 인증 오류가 난다. 첫 계정으로 눕힌다.
                selected_id, token = active[0]
            # 생성 직후 재조회가 **이 계정만** 묻도록 남긴다. 이번 생성으로 값이
            # 변할 수 있는 계정은 여기 하나뿐이고, 나머지를 매번 같이 묻는 것은
            # 계정 수만큼 요청이 늘 뿐이다(사용자 지적 2026-08-21).
            setattr(self.app_context, LAST_GENERATION_ACCOUNT_ATTR, selected_id)
            total = note_account_used(self.app_context, selected_id)
            print(f"[multi-token] policy={'forced' if forced else policy} "
                  f"counter={counter} picked={selected_id} of {len(active)} "
                  f"total={total}", flush=True)
            return token

        except Exception as exc:  # noqa: BLE001 - 계정 선택 실패가 생성을 막으면 안 된다
            print(f"[warn] multi-token account select failed: {exc}", flush=True)
            return main_token

    # V5 multipart 에서 **파트로 떼어 보내야 하는** parameters 필드.
    # 값은 base64 문자열이고, 떼어낸 뒤 JSON 에는 파트 이름만 남긴다.
    _NAI_MULTIPART_BLOB_FIELDS = ("image", "mask")
    # 목록으로 오는 이미지 필드 - 장마다 파트 하나(`<필드>_<번호>`), JSON 목록에는 그 이름들이 남는다.
    # Character Reference(director) 이미지가 그렇다. base64 그대로 두면 V5 가 위와 같은 400 을 준다
    # (실측 2026-11-19 · V5FM + CR 1장 - V5 CRef 사전 활성화 시험).
    _NAI_MULTIPART_BLOB_LIST_FIELDS = ("director_reference_images",)

    @staticmethod
    def _nai_request_body_kwargs(payload: Dict[str, Any], multipart: bool) -> Dict[str, Any]:
        """NAI 요청 바디를 프로필에 맞는 `requests` 인자로 만든다.

        V4 이하: `json=payload` 그대로 (이미지는 parameters 안에 base64 문자열).
        V5: `multipart/form-data`. JSON 은 **`request` 파트**에 담는다(파일명 `blob`,
            MIME `application/json`).

        ⚠️ **V5 는 이미지를 JSON 안에 넣지 않는다.** `parameters.image` / `.mask` 는
        base64 가 아니라 **다른 폼 파트의 이름**이어야 하고, 실제 바이트는 그 이름의
        파트로 따로 올라간다. base64 를 그대로 두면 서버가 그 긴 문자열을 파트
        이름으로 읽고 거절한다(실측 400:
        `image field references unknown form part "iVBORw0KGgo..."`).

        이 규약을 몰라서 오랫동안 "V5 는 i2i/인페인트를 지원하지 않는다" 고 판단했고,
        그 액션을 통째로 V4.5 로 대체하고 있었다.
        """
        if not multipart:
            return {"json": payload}
        payload = copy.deepcopy(payload)      # 호출부의 dict 를 건드리지 않는다
        parts: Dict[str, Any] = {}
        parameters = payload.get("parameters")
        if isinstance(parameters, dict):
            for field in APIService._NAI_MULTIPART_BLOB_FIELDS:
                encoded = parameters.get(field)
                if not isinstance(encoded, str) or not encoded:
                    continue
                try:
                    raw = base64.b64decode(encoded)
                except Exception:
                    continue                  # base64 가 아니면 이미 파트 이름일 수 있다
                parameters[field] = field     # JSON 은 파트를 **이름으로** 가리킨다
                parts[field] = (field, raw, "image/png")
            for field in APIService._NAI_MULTIPART_BLOB_LIST_FIELDS:
                values = parameters.get(field)
                if not isinstance(values, list):
                    continue
                names = []
                for index, encoded in enumerate(values):
                    if not isinstance(encoded, str) or not encoded:
                        names.append(encoded)
                        continue
                    try:
                        raw = base64.b64decode(encoded, validate=True)
                    except Exception:
                        names.append(encoded)  # base64 가 아니면 이미 파트 이름일 수 있다
                        continue
                    name = f"{field}_{index}"
                    names.append(name)
                    parts[name] = (name, raw, "image/png")
                parameters[field] = names
        body = json.dumps(payload, ensure_ascii=False)
        files: Dict[str, Any] = {"request": ("blob", body, "application/json")}
        files.update(parts)
        return {"files": files}

    @generation_operation
    def _call_nai_api(self, params: Dict[str, Any], progress_callback=None, preview_callback=None,
                      deadline_guard: "_NaiDeadlineGuard | None" = None,
                      force_tls12: bool = False) -> Dict[str, Any]:
        """NovelAI 이미지 생성 API를 호출합니다.

        preview_callback이 전달되고 기본 txt2img(generate) 액션이면
        generate-image-stream(SSE)을 사용해 중간 프리뷰를 스트리밍합니다.
        """
        try:
            # 🆕 멀티 계정 지원: 라운드 로빈 토큰 선택
            # 모델이 고정하는 값(Medium: 14스텝 등)을 **아래 유료 판정보다 먼저** 맞춘다 -
            # 저장된 steps 40 이 실려 오면 실제로는 14스텝으로 나갈 요청을 유료로 보고
            # 계정을 고른다. 여기서는 키를 아는 경우만 맞고, 정식 판정은 모델을 확정한 뒤 한 번 더 한다.
            apply_nai_fixed_params(self.app_context, params)
            # ⚠️ 이번 생성이 Anlas 를 물면 동적 할당의 잣대를 Anlas 로 바꾼다 -
            #    V5 무료 사용량 % 는 유료 모드에서 안 움직여 균등화가 멎는다.
            #    판정은 `nai_free_usage` 한 곳이 한다(화면·집계와 같은 자).
            try:
                from core.nai_free_usage import costs_anlas_confidently

                # 모르면 False - 잣대를 조용히 바꾸면 엉뚱한 계정의 돈이 빠진다.
                _prefer_anlas = costs_anlas_confidently(self.app_context, params)
            except Exception:   # noqa: BLE001 - 판정 실패가 생성을 막으면 안 된다
                _prefer_anlas = False
            token = self._get_active_nai_token(prefer_anlas=_prefer_anlas)
            if not token:
                raise ValueError("NAI 토큰이 제공되지 않았습니다.")

            # 모델 이름 가져오기 및 매핑
            model_key = params.get('model', 'NAID4.5F')
            # ⚠️ **wire 이름이 실려 올 수 있다.** 화면에서 온 요청은 키(`NAID5F`)를
            #    싣지만, 메타데이터에서 되살린 파라미터(Enhance·리플레이·외부 이미지)는
            #    실제 API 이름(`nai-diffusion-5-full`)을 싣는다. 그러면
            #    `normalize_nai_model_key` 가 대문자화만 해서 아는 키가 아니게 되고,
            #    **말없이 기본값(V4.5 Full)으로 떨어졌다**(실측). V5 로 만든 그림을
            #    Enhance 하면 4.5 결과가 나오는데 아무도 그걸 알려주지 않는다.
            # ⚠️ **등록된 키면 손대지 않는다.** 커스텀 키는 wire 이름과 같은 글자를
            #    쓸 수 있어(`NAI-DIFFUSION-5-FULL`), 아래 번역이 사용자가 고른 자기
            #    모델을 빌트인으로 둔갑시켰다 - 스냅샷도 어긋나 **다른 모델로 돈이
            #    나갔다**(Codex 리뷰 BLOCK, 가짜 POST 로 재현). 사용자가 고른 것이 먼저다.
            if not self._nai_registry_knows(model_key):
                model_key = _resolve_nai_model_key_loosely(model_key)
            generation_request = params.get('_generation_request')
            frozen_model_spec = getattr(generation_request, "nai_model_spec", None)
            if (
                isinstance(frozen_model_spec, NaiModelSpec)
                and frozen_model_spec.key == normalize_nai_model_key(model_key)
            ):
                model_spec = frozen_model_spec
            else:
                model_spec = resolve_nai_model_for_context(self.app_context, model_key)
            selected_model_spec = model_spec
            model_name = model_spec.api_model
            # 서버가 고정하는 생성값을 **나가는 자리에서** 맞춘다(Medium: steps 14 ·
            # k_euler_ancestral · karras · cfg_rescale 0). 다른 값을 보내도 서버가 고쳐
            # 쓰지만(실측 2026-10-09), 맞춰 보내야 진행률 · 히스토리 · 무료 집계가 실제와 같다.
            # ⚠️ **여기가 목이다** - 화면을 거치지 않는 요청(자동 생성 · 프리셋 미리보기 ·
            #    메타데이터 리플레이)도 전부 이 자리를 지난다.
            if selected_model_spec.fixed_params:
                params.update(copy.deepcopy(dict(selected_model_spec.fixed_params)))

            # ✅ Img2Img 분기 처리
            is_img2img = 'image_bytes' in params and params['image_bytes'] is not None
            action_type = "generate"
            if is_img2img:
                action_type = "infill" if params.get('type') == 'inpaint' else "img2img"
                # 이 액션을 못 하는 모델이면 같은 계열의 다른 모델로 대체한다.
                # Enhance 도 image_bytes 를 싣고 오므로 이 분기를 그대로 탄다.
                #
                # ⚠️ 지금 대체 표는 **비어 있다**(nai_model_contract 참조). V5 가
                # 인페인트/i2i 를 못 한다는 전제가 뒤집혀서 걷어냈다 - V5 를 고르면
                # 인페인트/i2i 도 V5 로 나간다.
                fallback_key = nai_img2img_fallback_key(model_spec.key)
                if fallback_key:
                    model_spec = resolve_nai_model_for_context(self.app_context, fallback_key)
                    model_name = model_spec.api_model
                    params["_nai_img2img_fallback_model"] = model_spec.key
                    print(
                        f"↪️ [NAI] {selected_model_spec.key} 는 {action_type} 미지원: "
                        f"{model_spec.key} ({model_name}) 로 대체",
                        flush=True,
                    )
            if params.get('type') == 'inpaint':
                if not model_spec.inpainting_api_model:
                    if model_spec.source != "user":
                        raise ValueError(
                            f"모델 {model_spec.key}에는 inpainting_api_model이 설정되지 않았습니다."
                        )
                    # 사용자 모델은 아직 인페인트 wire 이름이 공개되지 않았거나 별도
                    # 인페인트 모델이 없을 수 있다. 이 경우에만 검증된 4.5 Full
                    # 인페인트 계약으로 전환한다. payload capability 역시 fallback
                    # 모델 기준이어야 V4.5의 v4_prompt/img2img 구조가 빠지지 않는다.
                    model_spec = DEFAULT_NAI_MODEL_SPEC
                    model_name = str(model_spec.inpainting_api_model or "")
                    params["_nai_inpaint_fallback_model"] = model_spec.key
                    print(
                        f"↪️ [NAI] {selected_model_spec.key} 인페인트 모델 미설정: "
                        f"{model_spec.key} ({model_name}) fallback"
                    )
                else:
                    model_name = model_spec.inpainting_api_model

            # NAI 서버는 seed를 uint64로 파싱하므로 음수 방지
            nai_seed = params.get('seed', 0)
            if not isinstance(nai_seed, int) or nai_seed < 0:
                nai_seed = 0

            # NAI는 width/height가 64의 배수가 아니면 HTTP 500을 반환한다. AutoRes·
            # chokepoint 단계에서 이미 정규화하지만, 이 POST 직전이 외부 API로 나가는
            # 마지막 지점이므로 우회 경로(인라인 fix:WxH, 구버전 프리셋 복원 등)가 남긴
            # 비-64 값을 마지막으로 보정해 500을 외부로 던지지 않게 한다.
            _nai_w = params.get('width', 832)
            _nai_h = params.get('height', 1216)
            _snapped_w, _snapped_h = snap_resolution_to_multiple(_nai_w, _nai_h, 64)
            if (_snapped_w, _snapped_h) != (_nai_w, _nai_h):
                print(
                    f"🧩 [NAI] 해상도 64배수 보정: {_nai_w}x{_nai_h} → {_snapped_w}x{_snapped_h}"
                )
                params['width'] = _snapped_w
                params['height'] = _snapped_h

            # API가 요구하는 파라미터 구조 생성
            api_parameters = {
                "width": params.get('width', 832),
                "height": params.get('height', 1216),
                "n_samples": 1,
                "seed": nai_seed,
                "extra_noise_seed": nai_seed,
                "sampler": params.get('sampler', 'k_euler_ancestral'),
                "steps": params.get('steps', 28),
                "scale": params.get('cfg_scale', 5.0),
                "negative_prompt": params.get('negative_prompt', ''),
                "cfg_rescale": params.get('cfg_rescale', 0.4),
                "noise_schedule": params.get('scheduler', 'native'),
                # NAI V3 (Anlas) 전용 파라미터
                "params_version": 3,
                "legacy": False,
                "legacy_v3_extend": False,
            }

            # skip_cfg_above_sigma 처리 (VAR+ 파라미터에 따라)
            if params.get('VAR+', False):
                skip_cfg = model_spec.skip_cfg_above_sigma
                if skip_cfg is not None:
                    api_parameters["skip_cfg_above_sigma"] = skip_cfg
            else:
                # VAR+가 False일 때는 null (Python에서는 None이지만 JSON 전송 시 제외됨)
                api_parameters["skip_cfg_above_sigma"] = None

            # NAID3 전용 SMEA/DYN 복원(사용자 버그 리포트): 2.0 페이로드가 V4.5 기준으로
            # 작성되어 V3 의 sm/sm_dyn 이 한 번도 전송되지 않았다(future01 동일 누락 — 회귀
            # 아님). V4 계열은 autoSmea(자동)를 쓰므로 sm/sm_dyn 을 안 보내는 기존 동작 유지.
            # NAI 웹 미러: DYN 은 SMEA 의 하위 옵션(DYN 체크 시 SMEA 함께 활성), ddim 샘플러와
            # V3 인페인트(inpainting 모델)는 SMEA 미지원이라 강제 False.
            if model_spec.uses_legacy_smea:
                _smea_dyn = bool(params.get('DYN', False))
                _smea = bool(params.get('SMEA', False)) or _smea_dyn
                if 'ddim' in str(api_parameters.get('sampler') or '') or action_type == 'infill':
                    _smea = False
                    _smea_dyn = False
                api_parameters["sm"] = _smea
                api_parameters["sm_dyn"] = _smea_dyn

            if is_img2img:
                api_parameters["image"] = base64.b64encode(params['image_bytes']).decode()

                if action_type == "infill":
                    # 🔥 핵심 수정: 마스크 데이터 처리 개선
                    mask_bytes = params['mask_bytes']

                    # 마스크 데이터 형식 확인 및 변환
                    processed_mask = self._process_mask_data(mask_bytes, is_nai=True)
                    api_parameters["mask"] = processed_mask

                    api_parameters["add_original_image"] = True
                    # NAI 인페인트 강도(strength) 적용 수정: 평면 inpaintImg2ImgStrength 만으론
                    # NAI V4/V4.5 서버가 강도를 무시해 슬라이더가 무반응이었다(사용자 제보·실증).
                    # NAI 웹과 동일하게 parameters.img2img.strength 로도 실어야 실제 블렌딩 강도가
                    # 적용된다. 둘 다 실어 하위호환 유지.
                    _inpaint_strength = params.get('strength', 1.0)
                    api_parameters["inpaintImg2ImgStrength"] = _inpaint_strength
                    # 중첩 img2img.strength 는 NAI 서버가 인페인트 강도로 읽는 값이며 V4/V4.5
                    # 전용이다. V3 인페인트는 디노이징(강도) 개념 자체가 없어(사용자 확인) 강도를
                    # 보내지 않는다 — 프론트도 V3 인페인트에서 강도 슬라이더를 숨긴다.
                    # color_correct 는 img2img 색보정 파라미터.
                    if model_spec.uses_v4_payload:
                        api_parameters["img2img"] = {
                            "strength": _inpaint_strength,
                            "color_correct": True,
                        }
                    api_parameters["noise"] = 0
                    api_parameters["deliberate_euler_ancestral_bug"] = False
                    api_parameters["controlnet_strength"] = 1
                    api_parameters["request_type"] = "NativeInfillingRequest"
                else: # img2img
                    api_parameters["strength"] = params.get('strength', 0.5)
                    api_parameters["noise"] = params.get('noise', 0.05)

            # Reference Inset 자동 삽입 (생성 직전 문자열 매칭 가드).
            # 파이프라인 훅(modules/reference_inset_module.py)은 [랜덤/다음 프롬프트]
            # 시점에만 동작하므로, 사용자가 textbox 의 캐시 프롬프트로 바로 [생성]을
            # 누르면 훅을 우회한다. 여기서 한 번 더 문자열 매칭으로 안전망을 친다.
            try:
                if reference_inset_should_inject_params(params, app_context=self.app_context):
                    _inset_tags = reference_inset_tags_for(params, app_context=self.app_context)
                    # **이 코드가 넣는** 태그를 적어 둔다 - 생성이 끝나면 결과 · 히스토리에서 걷는다(사용자 지시 2026-10-18).
                    # 사용자가 직접 쓴 같은 태그는 넣지 않으므로(이미 있다) 적히지 않고 남는다. 재시도에서는 앞 시도가
                    # 넣은 것이 이미 들어 있으니 모아 둔다.
                    _lowered = str(params.get('input', '') or '').lower()
                    _injected = [tag for tag in _inset_tags if tag not in _lowered]
                    # 랜덤 시점의 훅이 먼저 넣은 것도 '넣은 것' 이다(Codex 리뷰). **이 요청의** 프롬프트 런 기록에서 읽는다 -
                    # 훅이 맥락 metadata 에 적은 것을 런이 이어받는다. 전역의 '지금 맥락' 은 다른 Random 이 바꿔 놓을 수 있다.
                    try:
                        _run_id = str(params.get('prompt_run_id') or '')
                        _registry = getattr(self.app_context, 'pipeline_run_registry', None)
                        _run = _registry.get_prompt_run(_run_id) if (_run_id and _registry is not None) else None
                        _hooked = (getattr(_run, 'metadata', None) or {}).get('reference_inset_injected_tags') or []
                        _injected += [str(tag) for tag in _hooked if str(tag).lower() in _lowered]
                    except Exception:
                        pass
                    if _injected:
                        params['_reference_inset_injected_tags'] = sorted(
                            set(params.get('_reference_inset_injected_tags') or []) | set(_injected))
                    cleaned_input = inject_reference_inset_into_prompt(
                        params.get('input', '') or '',
                        _inset_tags,
                        after_prefix=(_inset_tags is REFERENCE_INSET_V5_TAGS
                                      or _inset_tags is REFERENCE_INSET_V5_VERTICAL_TAGS),
                    )
                    if cleaned_input != params.get('input', ''):
                        params['input'] = cleaned_input
                        print(f"🩹 reference inset 자동 삽입 (생성 시점): {cleaned_input[:80]}...")
            except Exception as exc:
                print(f"⚠️ reference inset 삽입 실패: {exc}")

            # 투명 배경(사용자 지정 2026-08-29). 스위치·V5·t2i 셋이 다 맞을 때만.
            #
            # ⚠️ **여기가 목이다.** 프롬프트 창에 심지 않고 나가는 자리에서만 실으므로,
            #    스위치를 끄면 글에 자국이 안 남는다(프리셋·히스토리가 깨끗하다).
            # ⚠️ `main_prompt = params.get('input')` 보다 **앞**이어야 한다 - 그래야 V4/V5
            #    페이로드의 `base_caption` 과 최상위 `input` 이 같은 문자열로 나간다.
            try:
                if should_inject_transparent_background(
                        params, action_type=action_type, model_spec=model_spec):
                    _tb_before = params.get('input', '') or ''
                    _tb_after = inject_transparent_background(_tb_before)
                    if _tb_after != _tb_before:
                        params['input'] = _tb_after
                        print("[TransparentBG] tag appended (V5 t2i)")
            except Exception as exc:
                print(f"[TransparentBG] injection failed: {exc}")

            # 캐릭터 대사를 합친 프롬프트. 아래 payload 의 `input` 도 이걸 써야 한다 -
            # NAI 는 이 값을 그대로 이미지 메타데이터의 `prompt` 로 남기므로, base_caption
            # 에만 넣으면 두 자리가 어긋난다(사용자 실측 2026-08-25).
            nai_input_override: str | None = None

            # `ref:` 호출 - 부른 자리에서 풀어 쓴다(메인 = 호출 프롬프트 · 네거티브는 메인 네거티브 끝에).
            # params['input'] 은 고치지 않는다(호출 글이 남아야 기록 · 재시도가 같은 호출을 안다) - 나가는 글만.
            from core.nai_character_reference_spec import cr_profile as _ref_cr_profile
            from core.ref_prompt_resolver import RefCallSession

            def _ref_library():
                from core.ref_vibe_library import get_ref_vibe_library
                return get_ref_vibe_library(self.app_context)

            _ref_session = RefCallSession(
                _ref_library, params.get('_ref_prompt_cache') or {},
                profile=_ref_cr_profile(model_spec), inpainting=(action_type == "infill"), model_name=model_name,
                pins=params.get('_ref_pins'))        # [그대로 다시] · Enhance · Outpaint = 그때 고른 캐릭터 칸 그림
            _ref_input, _ref_negative = _ref_session.render(params.get('input', ''), "main")
            _nai_negative = params.get('negative_prompt', '')
            if _ref_negative:
                _nai_negative = ", ".join(filter(None, [str(_nai_negative or '').strip(), _ref_negative]))
                api_parameters["negative_prompt"] = _nai_negative
            # 해석을 params 에 둔다 - 재시도가 같은 그림을 쓰고, 끝나면 기록으로 바뀐다(_finish_ref_prompt)
            if _ref_session.cache:
                params['_ref_prompt_cache'] = _ref_session.cache

            # V4 특화 설정 (기존과 동일)
            if model_spec.uses_v4_payload:
                main_prompt = _ref_input
                negative_prompt = _nai_negative

                api_parameters.update({
                    'params_version': 3,
                    'add_original_image': True,
                    'legacy': False,
                    'legacy_uc': False,
                    'autoSmea': True,
                    'prefer_brownian': True,
                    'ucPreset': 0,
                    'use_coords': False,
                    'v4_negative_prompt': {
                        'caption': {
                            'base_caption': negative_prompt,
                            'char_captions': []
                        },
                        'legacy_uc': False
                    },
                    'v4_prompt': {
                        'caption': {
                            'base_caption': main_prompt,
                            'char_captions': []
                        },
                        'use_coords': False,
                        'use_order': True
                    }
                })

                # 캐릭터 모듈 처리 — 소스별 정규화 후 공통 적용
                # 정규화 형식: characters=[str], ucs=[str], positions=[{'x','y'}]
                char_source = None
                characters, ucs, character_positions, character_ids = [], [], [], []
                _resolve_settings = None        # 누른 순간의 캐릭터 설정 사본(아래 5-1) - 좌표도 여기서 읽는다

                if (isinstance(params.get("_session_pool_characters"), dict)
                        and not params.get("_inpaint_session_characters")):
                    # Request-local pool selection outranks the live roll/freeze, but
                    # never becomes either. Preserve UUIDs for session-roll/images.
                    char_source = "SessionPoolRequest"
                    selected = params["_session_pool_characters"]
                    characters = list(selected["characters"])
                    ucs = list(selected["uc"])
                    character_ids = list(selected["character_ids"])
                    character_positions = list(selected["character_positions"])
                elif params.get('_inpaint_session_characters') or params.get('sketchbook_character_prompts'):
                    # An inpaint session owns even an absent/empty list: no main fallback.
                    # 1) Sketchbook / Img2ImgWindow 오버라이드
                    #
                    # ⚠️ **좌표를 함께 읽는다.** 예전엔 여기서 위치를 통째로 버려
                    #    (주석: "Sketchbook은 위치 미지원") 인페인트에서는 캐릭터를
                    #    어디에 둘지 말할 방법이 아예 없었다 - 전원 0.5/0.5 였다.
                    #    V5 가상 캔버스가 캔버스 좌표를 실어 보내므로 그대로 받는다
                    #    (사용자 지정 2026-08-26). 튜플로 오던 옛 호출부는 그대로 둔다.
                    #
                    #    아래 `coords_given` 은 **전원분 좌표가 있을 때만** 켜지므로,
                    #    좌표 없는 캐릭터가 섞이면 예전과 같이 use_order 로 떨어진다.
                    char_source = "Sketchbook"
                    for item in params.get('sketchbook_character_prompts') or []:
                        if isinstance(item, tuple):
                            characters.append(item[0])
                            ucs.append(item[1] or "")
                            character_positions.append(None)
                        elif isinstance(item, dict):
                            characters.append(item.get('prompt', ''))
                            ucs.append(item.get('uc', ''))
                            character_positions.append(item.get('position'))

                else:
                    generation_request = params.get('_generation_request')

                    if generation_request and generation_request.nai_characters:
                        # 2) Early Binding — GenerationRequest (큐)
                        char_source = "EarlyBinding"
                        nai_char_data = generation_request.nai_characters
                        characters = list(nai_char_data.characters)
                        ucs = list(nai_char_data.uc)
                        character_ids = list(params.get("character_ids") or [str(index + 1) for index in range(len(characters))])
                        character_positions = [pos.to_dict() for pos in nai_char_data.character_positions]

                    elif params.get('character_asset_request') and params.get('characters'):
                        char_source = "CharacterAsset"
                        characters = params['characters']
                        ucs = params.get('uc', [])
                        character_positions = params.get('character_positions', [])
                        character_ids = list(params.get('_executed_character_ids') or params.get('character_ids') or [])

                    elif self.app_context.temp_window_mode and self.app_context.temp_window_character_tab:
                        # 3) Temporary Window — VirtualCharacterTab
                        char_module = self.app_context.temp_window_character_tab
                        if loaded_character_module_is_active(char_module):
                            char_params = char_module.get_parameters()
                            if char_params and char_params.get("characters"):
                                char_source = "TempWindow"
                                characters = char_params["characters"]
                                ucs = char_params["uc"]
                                character_positions = char_params.get("character_positions", [])
                                character_ids = list(char_params.get("character_ids") or [])

                    elif params.get('characters'):
                        # 4) Saved Params — Enhance 등 저장된 generation_params 재사용
                        char_source = "SavedParams"
                        characters = params['characters']
                        ucs = params.get('uc', [])
                        character_positions = params.get('character_positions', [])
                        character_ids = list(params.get('_executed_character_ids') or params.get('character_ids') or [])

                    elif params.get('_skip_character_late_binding') or params.get('_reference_inset_skip_characters'):
                        # (인셋의 가상 캐릭터가 비어 있을 때도 여기다 - 우회 모드는 메인 슬롯을 쓰지 않는다. 2026-10-18)
                        # 4-1) 캐릭터 소유자가 요청자 자신인 경우(Interactive 모드) — 모듈/스냅샷/
                        # 스트림 freeze 에서 캐릭터를 끌어오지 않는다. 캐릭터가 있으면 위의
                        # EarlyBinding/SavedParams 로 이미 실렸고, 없으면 '없는 것'이 정답이다.
                        # (이 가드가 없으면 Interactive 를 켠 뒤에도 직전에 활성화해 둔 캐릭터
                        #  모듈 프레임이 그대로 새어 들어온다.)
                        char_source = "SkipLateBinding"

                    else:
                        # 5-0) 이벤트 스트림(스토리/수동 진행) freeze — 시퀀스가 도는 동안
                        # 캐릭터(와일드카드 롤 포함)는 스냅샷의 전개-리터럴로 고정된다.
                        # 여기(실제 페이로드 빌드)가 단일 소비 지점: 아래 LateBind/
                        # HeadlessSettings는 매 호출 재전개라 페이지마다 재롤된다.
                        event_stream = getattr(self.app_context, "event_stream_runtime", None)
                        if event_stream is not None:
                            frozen_getter = getattr(event_stream, "get_frozen_character_params", None)
                            if callable(frozen_getter):
                                try:
                                    frozen_chars = frozen_getter()
                                except Exception:
                                    frozen_chars = None
                                if frozen_chars and frozen_chars.get("characters"):
                                    char_source = "EventStreamFreeze"
                                    characters = frozen_chars["characters"]
                                    ucs = frozen_chars.get("uc", [])
                                    # ⚠️ 좌표는 **얼리지 않는다.** 얼리는 것은 캐릭터
                                    #    (와일드카드 전개 리터럴)이고, 좌표는 굴림의
                                    #    일부가 아니라 슬롯에 붙은 정적 속성이다 -
                                    #    아래 HeadlessSettings 분기와 같은 함수로 지금
                                    #    설정에서 읽는다.
                                    #
                                    #    예전에는 여기서 빈 목록을 넣었다(2026-06 스토리
                                    #    텔러 도입분). 그때는 `use_coords` 가 하드코딩
                                    #    false 라 아무 차이가 없었지만, 지금은 이 경로로
                                    #    나가는 생성만 **좌표가 통째로 사라진다** -
                                    #    AUTO·CUSTOM 은 배치를 잃고 RAND 는 "요청마다
                                    #    새로 굽는다" 는 규약 자체를 못 지킨다
                                    #    (Codex 지적, 코드로 확인).
                                    #    ⚠️ `_char_mode` 는 아래에서야 정해진다 - 여기서
                                    #    쓰면 NameError 다. 같은 값을 직접 읽는다.
                                    from core.character_settings import character_positions_for_mode

                                    #    ⚠️ 조건부 슬롯 마스크는 **쓰지 않는다.**
                                    #    여기서 나갈 캐릭터는 얼린 리터럴로 이미
                                    #    확정됐고 조건부의 슬롯 선택과 무관하다.
                                    #    그대로 씌우면 남의 슬롯 좌표가 붙는다 -
                                    #    개수가 같으면 아무도 못 알아챈다(Codex
                                    #    지적, 실측: 얼린 C1,C2,C3 에 C1,C3,C4 의
                                    #    좌표가 붙었다).
                                    character_positions = character_positions_for_mode(
                                        self.app_context,
                                        params.get("api_mode", "NAI"),
                                        count=len(characters),
                                        use_conditional_mask=False,
                                    )
                                    character_ids = list(frozen_chars.get("character_ids") or [])
                        # 5) Late Binding — 메인 UI CharacterModule (직접 생성).
                        # Desktop archive only; absent in headless. The live desktop
                        # roll outranks the headless snapshot when a module is loaded.
                        if not characters:
                            char_module = _get_loaded_middle_module(self.app_context, "CharacterModule")
                            if loaded_character_module_is_active(char_module):
                                char_params = char_module.get_parameters()
                                if char_params and char_params.get("characters"):
                                    char_source = "LateBind"
                                    characters = char_params["characters"]
                                    ucs = char_params["uc"]
                                    character_positions = char_params.get("character_positions", [])
                                    character_ids = list(char_params.get("character_ids") or [])
                        # 5-1) SSOT character roll — Generate's single consume/refresh
                        # point for headless (the EventStreamFreeze above wins when a
                        # storyteller/manual sequence is active). character_params_from_
                        # settings enforces the precedence centrally: an active conditional
                        # override wins, a disabled module / no active frames yields NO
                        # characters (a stale snapshot is NOT consumed while inactive), and
                        # only then does the reroll_on_generate gate apply:
                        #   - reroll OFF (default) → prefer_snapshot=True: reuse the
                        #     roll Random/Refresh produced so preview == random == generate.
                        #   - reroll ON (or no snapshot yet) → prefer_snapshot=False: FRESH
                        #     expansion, then stored below so the preview reflects what was
                        #     generated. (Auto Boost 는 캐릭터 프롬프트를 접지하지 않아 롤을 고정하지 않는다 —
                        #     옛 Ollama Boost 의 고정은 2026-09-26 회수.)
                        if not characters:
                            # Auto Gen 이 다음 컷을 미리 만드는 동안(`pipeline_swap_lock`) 공용 current_prompt_context 가
                            # 그 컷의 것으로 잠깐 바뀐다 - 조건부 결과 · 굴림 기록이 남의 맥락을 읽고 쓰지 않게 이 컷의
                            # 캐릭터 풀기 전체를 같은 잠금 안에서 한다(Codex 리뷰 · 사용자 지시 2026-11-02). 네트워크는 없다.
                            from core.headless_random_prompt_service import pipeline_swap_lock

                            with pipeline_swap_lock(self.app_context):
                                _char_mode = params.get("api_mode", "NAI")
                                _had_override = conditional_character_override_active(self.app_context)
                                # 큐에 넣는 순간 떠 둔 캐릭터 설정(사용자 제보 2026-11-02 - 생성 중에 고친 캐릭터가
                                # 이미 쌓인 장에 들어갔다). 조건부 결과가 이기는 런은 예전처럼 지금 값을 쓴다 -
                                # 조건부는 그 런의 프롬프트 맥락을 따라가고, 사본에는 그것이 없다.
                                _capture = params.get(QUEUED_CHARACTER_CAPTURE_KEY)
                                if (not isinstance(_capture, dict) or _had_override
                                        or not isinstance(_capture.get("settings"), dict)
                                        or str(_capture.get("mode") or "") != str(_char_mode or "NAI").upper()):
                                    _capture = None
                                if _capture is not None:
                                    _reroll_on_generate = bool(_capture["settings"].get("reroll_on_generate"))
                                else:
                                    _reroll_on_generate = read_reroll_on_generate(self.app_context, _char_mode)
                                _prefer_snapshot = not _reroll_on_generate
                                _resolve_kwargs = {}
                                # 사본으로 풀 때는 풀 확인부터 전개까지 풀 · 편집이 끼지 못한다(`queued_resolution_lock`).
                                with (queued_resolution_lock(self.app_context) if _capture is not None
                                      else contextlib.nullcontext()):
                                    if _capture is not None:
                                        _snapshot = _capture.get("snapshot")
                                        if isinstance(_capture.get("shared_roll"), dict):
                                            # 시퀀스의 뒤 컷 - 첫 컷이 굴린 캐릭터를 그대로 쓴다(사용자 지정 2026-09-13:
                                            # 전 컷이 첫 컷의 캐릭터를 공유). 재굴림 켬이어도 컷마다 다시 굴리지 않는다.
                                            _snapshot = _capture["shared_roll"]
                                            _prefer_snapshot = True
                                        elif _snapshot is None and _prefer_snapshot:
                                            # 누를 때는 굴린 값이 없었지만 앞 장이 그사이 굴려 두었다 - 설정이 그대로면
                                            # 예전처럼 그 값을 이어 쓴다(재굴림 끔 = 한 번 굴린 값 유지). 비교와 읽기는 한 잠금 안에서.
                                            _snapshot = live_snapshot_if_capture_current(self.app_context, _capture, _char_mode)
                                        # 풀이 사라진 세션 슬롯은 누를 때의 굴림으로(재굴림 켬이면 그 값을 고정 슬롯으로).
                                        _resolve_settings, _pool_pinned = queued_resolve_settings(
                                            _capture, _snapshot if _prefer_snapshot else _capture.get("snapshot"))
                                        # 누를 때 풀 📌 고정이 덮던 슬롯은 풀이 사라져도 일반 Freeze 가 아니라 그때의 풀 값이다
                                        # (Codex 리뷰 3차: Freeze=A · 풀 고정=B · 풀 비우기 -> A 가 나갔다).
                                        _frozen = {sid: value for sid, value in (_capture.get("frozen") or {}).items()
                                                   if not (sid in _pool_pinned and sid in (_capture.get("pool_pinned") or ()))}
                                        _resolve_kwargs = {
                                            "settings": _resolve_settings,
                                            "snapshot_override": _snapshot,
                                            "frozen_override": _frozen,
                                            "pinned": _pool_pinned or None,
                                        }
                                    # Capture whether a reusable snapshot existed BEFORE resolving,
                                    # so we know if the result is a reuse (don't re-store) or a fresh
                                    # expansion (store, unless it's a per-run conditional override).
                                    _had_snapshot = _prefer_snapshot and (
                                        _resolve_kwargs["snapshot_override"] is not None if _capture is not None
                                        else read_character_roll_snapshot(self.app_context, _char_mode) is not None
                                    )
                                    # 📌 Freeze 의 와일드카드 구성요소도 누를 때의 것 - 공용 저장소를 바꾸지 않고 이 요청의
                                    # 전개에만 준다(Codex 리뷰 4차: 누른 뒤 Freeze 한 구성요소가 쌓인 장에 들어갔다).
                                    with (request_character_overrides(_capture.get("components")) if _capture is not None
                                          else contextlib.nullcontext()):
                                        char_params = character_params_from_settings(
                                            self.app_context,
                                            mode=_char_mode,
                                            prefer_snapshot=_prefer_snapshot,
                                            **_resolve_kwargs,
                                        )
                                    if char_params and char_params.get("characters"):
                                        char_source = "Snapshot" if _had_snapshot else "HeadlessSettings"
                                        characters = char_params["characters"]
                                        ucs = char_params.get("uc", [])
                                        # POS: AUTO 든 CUSTOM 이든 채워진다.
                                        #   CUSTOM - 슬롯이 기억하는 사용자 좌표
                                        #   AUTO   - 여기서 굽는 하드코딩 배치(사용자 지정)
                                        # 좌표는 굴림의 일부가 아니라 슬롯에 붙은 정적 속성이라
                                        # 스냅샷을 거치지 않고 설정에서 곧장 읽는다.
                                        #
                                        # ⚠️ `count` 를 **실제로 나갈 캐릭터 수**로 준다. 조건부
                                        #    규칙이 캐릭터를 더하거나 빼면 설정의 활성 슬롯 수와
                                        #    갈리는데, 그때 좌표 개수가 어긋나면 아래 coords_given
                                        #    이 꺼져 배치가 통째로 조용히 사라진다.
                                        from core.character_settings import character_positions_for_mode

                                        character_positions = (
                                            char_params["character_positions"] if "character_positions" in char_params
                                            else character_positions_for_mode(
                                                self.app_context, _char_mode, count=len(characters),
                                                settings=_resolve_settings)
                                        )
                                        character_ids = list(char_params.get("character_ids") or [])
                                        # Persist a genuine fresh roll (reroll ON, or snapshot was
                                        # empty) so the preview reflects what was generated. Never
                                        # persist a reused snapshot or a per-run conditional override.
                                        # 사본으로 굴렸으면 그사이 설정이 그대로일 때만 남긴다 - 고친 슬롯에 옛 글의 굴림이
                                        # 붙는다. 비교와 저장은 편집과 같은 잠금 안에서(`store_roll_if_capture_current`).
                                        _rolled = {
                                            "characters": characters,
                                            "uc": ucs,
                                            "character_ids": character_ids,
                                            "wildcard_rolls": char_params.get("wildcard_rolls"),
                                            "session_generation": char_params.get("session_generation"),
                                            # ⚠️ 페이로드를 **손으로 조립**하는 자리라, 굴림에
                                            #    새 항목이 생기면 여기도 같이 늘려야 한다.
                                            #    `shares`(슬롯이 아래로 물려주는 전개값)를
                                            #    빠뜨려 V5 Scene 의 배역 이월이 Generate 경로
                                            #    에서만 조용히 죽어 있었다 - Random 경로는
                                            #    params 를 통째로 넘겨서 멀쩡했다(사용자 제보).
                                            "shares": char_params.get("shares"),
                                        }
                                        if not _had_snapshot and not _had_override:
                                            if _capture is None:
                                                store_character_roll_snapshot(self.app_context, _rolled, _char_mode)
                                            else:
                                                store_roll_if_capture_current(self.app_context, _capture, _rolled, _char_mode)
                                        if (_capture is not None and _capture.get("share_roll")
                                                and not isinstance(_capture.get("shared_roll"), dict)):
                                            # 같은 사본을 든 시퀀스의 뒤 컷이 첫 컷의 이 캐릭터를 그대로 쓴다(위 `shared_roll`).
                                            _capture["shared_roll"] = _rolled

                # `#주석` 은 캐릭터 프롬프트 · 네거티브에서도 걷는다(사용자 지정 2026-10-11 - 메인 프롬프트와 같은 규칙).
                # 슬롯 전개가 이미 걷지만 그 길을 안 타는 소스(인페인트 세션 · Interactive · 즉시 생성 · 저장된 요청)가
                # 있어, 조립하는 이 목에서 한 번 더 건다. 주석이 없으면 아무것도 바꾸지 않는다.
                if characters:
                    characters, ucs, character_positions, character_ids = strip_character_comment_tags(
                        characters, ucs, character_positions, character_ids)
                    # 캐릭터 프롬프트 안의 `ref:` 호출 - 그 슬롯에서 풀어 쓴다(사용자 지시 2026-11-25).
                    # 의상 · 스타일 = 부른 자리에 · 캐릭터 그림 = 슬롯 대치 · 네거티브 = 그 캐릭터 네거티브 끝에.
                    # 새 목록으로(params · 굴림 사본의 목록을 그대로 가리킬 수 있다).
                    characters, ucs = list(characters), list(ucs)
                    if any(_ref_session.has_call(_prompt) for _prompt in characters):
                        # 풀기 **전** 캐릭터 글 - 세션 풀 그림을 다시 생성하면 실행본 대신 이것을 쓴다(풀린 글엔 `ref:` 가
                        # 없어 캐릭터 레퍼런스 그림이 빠졌다 · 2026-11-30). 기록 전용 키(리플레이는 restore 가 읽는다).
                        params['_executed_characters_source'] = [str(c) for c in characters]
                        params['_executed_characters_uc_source'] = [str(u) for u in ucs]
                    for _slot, _prompt in enumerate(characters):
                        _rendered, _slot_negative = _ref_session.render(_prompt, "char", _slot)
                        characters[_slot] = _rendered
                        if _slot_negative:
                            while len(ucs) <= _slot:
                                ucs.append("")
                            ucs[_slot] = ", ".join(filter(None, [str(ucs[_slot] or '').strip(), _slot_negative]))
                    if _ref_session.cache:
                        params['_ref_prompt_cache'] = _ref_session.cache
                    # 눈 구도 동기화(사용자 지정 12-07) - 캐릭터는 [생성] 때 스냅샷 · 와일드카드 · `ref:` 로 정해진다.
                    # 그 Random 이 내린 결정(프롬프트 런)을 따라 여기서 눈 색 · 눈동자를 숨긴다(직접 쓴 메인의 런엔 결정이 없다).
                    try:
                        from core.eye_composition_sync import request_decision, strip_caption
                        if request_decision(self.app_context, params):
                            _eye_removed = []
                            for _slot, _prompt in enumerate(characters):
                                characters[_slot], _gone = strip_caption(_prompt)
                                _eye_removed.extend(_gone)
                            if _eye_removed:
                                params['_eye_sync_removed'] = _eye_removed
                    except Exception as _eye_exc:
                        print(f"Eye composition sync skipped: {ascii(str(_eye_exc))}", flush=True)

                # 공통 적용: 정규화된 캐릭터 데이터를 v4_prompt에 추가
                if characters:
                    # AI's Choice 에서도 보낼 저장 좌표(옵션 · 기본 꺼짐 -> 빈 목록). id 를 번호로 채우기 전에 찾는다.
                    auto_centers = nai_auto_centers_option.request_centers(
                        self.app_context, params, char_source, len(characters), character_ids, _resolve_settings)
                    character_ids = [str(value) for value in character_ids if str(value).strip()]
                    if len(character_ids) < len(characters):
                        character_ids.extend(str(index + 1) for index in range(len(character_ids), len(characters)))
                    default_center = {"x": 0.5, "y": 0.5}

                    def _normalized_center(value):
                        """{'x','y'} 를 0.0~1.0 소수 3자리로. 좌표가 아니면 None.

                        3자리는 NAI 웹이 보내는 형식이다(실측 2026-08-22:
                        x 0.186 / y 0.654). 부동소수 그대로면 생성 정보에
                        0.30000000000000004 같은 값이 찍힌다.
                        """
                        if not isinstance(value, dict):
                            return None
                        try:
                            x = float(value.get("x"))
                            y = float(value.get("y"))
                        except (TypeError, ValueError):
                            return None
                        return {"x": round(min(1.0, max(0.0, x)), 3),
                                "y": round(min(1.0, max(0.0, y)), 3)}

                    given_centers = [_normalized_center(p) for p in character_positions]
                    # ⚠️ centers 는 `use_coords` 가 켜져야 반영된다. 예전에는 위(856/869)에서
                    #    False 로 못박혀 있어, 좌표를 정성껏 실어 보내고 같은 요청에서
                    #    "무시하라" 고 말하고 있었다 - A1~E5 위치가 한 번도 먹지 않았다.
                    #
                    #    그렇다고 무조건 켜면 안 된다: 좌표를 아예 안 준 요청은
                    #    `default_center` 때문에 **전원 0.5/0.5** 가 실려 중앙에 겹친다.
                    #    그런 요청은 use_order(등장 순서 자동 배치)를 받아야 맞다.
                    #    그래서 **전원분 좌표를 실제로 받았을 때만** 켠다.
                    #
                    #    캐릭터 모듈 경로는 AUTO 에서도 좌표를 준다(하드코딩 배치,
                    #    character_settings.auto_character_positions) - 그래서 여기서는
                    #    늘 켜진다. 좌표가 없는 쪽은 다른 소스(Interactive/스케치북 등)다.
                    #    캐릭터가 1명이어도 좌표를 받았으면 그대로 켠다 - 공홈이 1명 Custom 을
                    #    `use_coords:true` + 그 좌표로 보낸다(사용자 대조 2026-11-02 · 공홈 동기화).
                    coords_given = bool(characters) and all(
                        i < len(given_centers) and given_centers[i] is not None
                        for i in range(len(characters))
                    )
                    auto_centers = [] if coords_given else [_normalized_center(p) for p in auto_centers]
                    api_parameters['use_coords'] = coords_given
                    api_parameters['v4_prompt']['use_coords'] = coords_given
                    for i, prompt in enumerate(characters):
                        centers = [given_centers[i] if coords_given
                                   else (auto_centers[i] if auto_centers else None) or default_center]
                        api_parameters['v4_prompt']['caption']['char_captions'].append({
                            'char_caption': prompt,
                            'centers': centers
                        })
                        api_parameters['v4_negative_prompt']['caption']['char_captions'].append({
                            'char_caption': ucs[i] if i < len(ucs) else "",
                            'centers': centers
                        })
                    print(f"[{char_source}] {len(characters)} character(s) added"
                          f" (use_coords={coords_given}"
                          f"{', positions: ' + str([c for c in given_centers if c]) if coords_given else ''})")
                    # 실행본 기록(메타데이터 뷰어용): 캐릭터는 페이로드 빌드 시점에 늦은
                    # 바인딩으로 결정되므로 요청 params에는 없다. 뷰어가 "이 이미지가
                    # 실제로 생성된 캐릭터"를 보여줄 수 있도록 언더스코어 키로 기록한다
                    # (분기 판정은 'characters' 키만 보므로 리플레이 의미 불변).
                    params['_executed_characters'] = [str(c) for c in characters]
                    params['_executed_character_ids'] = [str(c) for c in character_ids[:len(characters)]]
                    params['_executed_characters_uc'] = [
                        str(ucs[i]) if i < len(ucs) else "" for i in range(len(characters))
                    ]
                    # ⚠️ 좌표도 남긴다. POS: RAND 는 요청마다 새로 굽는 값이라, 기록해
                    #    두지 않으면 **이 이미지가 어디에 배치됐는지 알 방법이 없다** -
                    #    NAI PNG 의 Comment 안에는 있지만 메타 추출기가 `char_caption`
                    #    텍스트만 꺼내고 `centers` 를 버린다(utils/image_info.py).
                    #    다른 `_executed_*` 와 같이 리플레이 때 벗겨지므로(late binding)
                    #    재생 의미는 그대로다 - 기록 전용이다.
                    if any(auto_centers):       # AUTO 로 보낸 좌표 - CUSTOM 과 섞이지 않게 다른 이름으로 남긴다
                        params[nai_auto_centers_option.EXECUTED_KEY] = [
                            dict(center or default_center) for center in auto_centers]
                    if coords_given:
                        params['_executed_character_positions'] = [
                            dict(center) for center in given_centers[:len(characters)]
                            if isinstance(center, dict)
                        ]

                # 따옴표로 적은 대사를 프롬프트 맨 뒤에 `text: ` 로 얹는다(공식 웹 사양).
                #
                # ⚠️ **메인 프롬프트도 훑는다.** 캐릭터가 하나도 없어도 올라간다 -
                #    공홈 예제가 그렇다(사용자 제보 2026-08-25):
                #      입력  ... english text, text. The text "Tags are concise." is written ...
                #      출력  ... 같은 문장 그대로 ..., no text, teXt: Tags are concise.
                #    그래서 `if characters:` 안이 아니라 **밖**에 둔다. 안에 뒀을 때는
                #    캐릭터가 없으면 통째로 건너뛰었다.
                # ⚠️ 훑는 차례는 메인 -> 캐릭터 순이다. 둘 다에 따옴표가 있는 표본이
                #    아직 없어 확실치 않다 - 어긋나면 여기 순서를 뒤집으면 된다.
                _speech = extract_character_speech([main_prompt, *characters])
                if _speech:
                    _before = str(api_parameters['v4_prompt']['caption']['base_caption'] or "")
                    _merged = merge_character_speech(_before, _speech)
                    api_parameters['v4_prompt']['caption']['base_caption'] = _merged
                    nai_input_override = _merged
                    if _merged != _before:
                        print(f"[NAI] merged {_speech.count(chr(10) * 2) + 1}"
                              f" quoted text segment(s) into prompt")

            # ✅ Phase 3: Early Binding - GenerationRequest에서 NAI Vibe Transfer 데이터 가져오기
            generation_request = params.get('_generation_request')
            # NAID3(V3)는 Vibe Transfer 가 V4 계열과 다른 사양이라 사용자 요청으로 일시 차단한다.
            # V4/V4.5 에서만 reference(vibe) 를 적용한다(Character Reference 는 아래 4.5 게이트에서
            # 이미 차단됨). 되돌리려면 이 게이트(_apply_vibe)만 제거하면 된다.
            _apply_vibe = model_spec.supports_vibe
            if _apply_vibe and generation_request and generation_request.nai_vibe_transfer:
                print("✅ [EarlyBinding] Vibe Transfer Data from GenerationRequest")
                nai_vibe_data = generation_request.nai_vibe_transfer

                # Update api_parameters with vibe transfer data
                api_parameters['normalize_reference_strength_multiple'] = nai_vibe_data.normalize
                api_parameters['reference_image_multiple'] = nai_vibe_data.reference_image_multiple
                api_parameters['reference_strength_multiple'] = nai_vibe_data.reference_strength_multiple

                # Add NAID3-specific parameter if present
                if nai_vibe_data.reference_information_extracted_multiple:
                    api_parameters['reference_information_extracted_multiple'] = nai_vibe_data.reference_information_extracted_multiple
                    print(f"  - NAID3 IE values: {nai_vibe_data.reference_information_extracted_multiple}")

                print(f"  - {len(nai_vibe_data.reference_image_multiple)} vibe(s) added")
                print(f"  - Normalization: {nai_vibe_data.normalize}")
                print(f"  - Strengths: {nai_vibe_data.reference_strength_multiple}")
            elif _apply_vibe and params.get('_vibe_cluster_override') and params.get('reference_image_multiple'):
                cluster_info = params.get('_vibe_cluster_override') or {}
                print(f"✅ [PromptOverride] Vibe cluster: {cluster_info.get('name', '')}")
                api_parameters['normalize_reference_strength_multiple'] = params.get('normalize_reference_strength_multiple', False)
                api_parameters['reference_image_multiple'] = params.get('reference_image_multiple', [])
                api_parameters['reference_strength_multiple'] = params.get('reference_strength_multiple', [])
                if params.get('reference_information_extracted_multiple'):
                    api_parameters['reference_information_extracted_multiple'] = params['reference_information_extracted_multiple']
                    print(f"  - NAID3 IE values: {params['reference_information_extracted_multiple']}")
                print(f"  - {len(api_parameters['reference_image_multiple'])} vibe(s) added")
                print(f"  - Normalization: {api_parameters['normalize_reference_strength_multiple']}")
                print(f"  - Strengths: {api_parameters['reference_strength_multiple']}")
            elif _apply_vibe:
                # 🔄 Late Binding fallback for direct generation (non-queue)
                if params.get('_skip_vibe_transfer_late_binding'):
                    print("⏭️ [LateBinding] Vibe Transfer skipped")
                else:
                    middle_controller = getattr(self.app_context, "middle_section_controller", None)
                    if hasattr(middle_controller, "get_loaded_module_instance"):
                        vibe_module = middle_controller.get_loaded_module_instance("VibeTransferModule")
                    else:
                        vibe_module = next(
                            (
                                module
                                for module in getattr(middle_controller, "module_instances", []) or []
                                if module.__class__.__name__ == "VibeTransferModule"
                            ),
                            None,
                        )
                    if vibe_module:
                        vibe_data = vibe_module.get_vibe_transfer_multiple_data()
                        if vibe_data and vibe_data.get('reference_image_multiple'):
                            print("🔄 [LateBinding] Vibe Transfer from module (direct generation)")

                            # Update api_parameters with vibe transfer data
                            api_parameters['normalize_reference_strength_multiple'] = vibe_data['normalize_reference_strength_multiple']
                            api_parameters['reference_image_multiple'] = vibe_data['reference_image_multiple']
                            api_parameters['reference_strength_multiple'] = vibe_data['reference_strength_multiple']

                            # Add NAID3-specific parameter if present
                            if 'reference_information_extracted_multiple' in vibe_data:
                                api_parameters['reference_information_extracted_multiple'] = vibe_data['reference_information_extracted_multiple']

                            print(f"  - {len(vibe_data['reference_image_multiple'])} vibe(s) added")

            # ✅ Phase 3: Early Binding - GenerationRequest에서 NAI Character Reference 데이터 가져오기 - NAID4.5 · V5(4.5F 사양 · 2026-11-19)
            # V5 는 마스크가 있으면 CR 을 안 싣는다(웹 charRefInpainting=false · 2026-11-25) - 인페인트 강도 미러도 건너뛴다.
            from core.nai_character_reference_spec import adapt_payload as _adapt_cr_payload, cr_profile as _cr_profile
            _cr_prof = _cr_profile(model_spec)
            # 히스토리 '레퍼런스 정보' - 모듈 칸이 이 모델 · 작업에서 실제로 갔는지(재시도 · 다시 생성마다 새로)
            from core.ref_prompt_resolver import executed_reference_slots as _executed_reference_slots
            params.pop('_executed_reference_slots', None)
            # REFERENCE bypass(사용자 2026-11-25) - 이 장에 `ref:` 호출이 있을 때만 모듈 칸을 안 보낸다(칸은 그대로)
            # 이번 시도의 글에 ref: 가 있을 때만 - 캐시는 앞 시도의 호출을 물려받는다(리뷰 #2)
            _bypass_module_slots = bool(params.get('_reference_bypass')) and _ref_session.called
            _slot_record = _executed_reference_slots(params, _cr_prof, inpainting=(action_type == "infill"),
                                                     bypass=_bypass_module_slots)
            if _slot_record:
                params['_executed_reference_slots'] = _slot_record
            if _cr_prof is not None and (action_type != "infill" or _cr_prof.inpaint):
                generation_request = params.get('_generation_request')
                if _bypass_module_slots:
                    print("  - [REF] bypass - 모듈 칸은 안 보내고 ref: 호출만")
                elif generation_request and generation_request.nai_character_reference:
                    print("✅ [EarlyBinding] Character Reference Data from GenerationRequest")
                    nai_ref_data = generation_request.nai_character_reference

                    # Director 파라미터 추가
                    api_parameters['director_reference_descriptions'] = nai_ref_data.director_reference_descriptions
                    api_parameters['director_reference_images'] = nai_ref_data.director_reference_images
                    api_parameters['director_reference_information_extracted'] = nai_ref_data.director_reference_information_extracted
                    api_parameters['director_reference_secondary_strength_values'] = nai_ref_data.director_reference_secondary_strength_values
                    api_parameters['director_reference_strength_values'] = nai_ref_data.director_reference_strength_values

                    # Character Reference 활성화 시 skip_cfg_above_sigma 제거
                    if 'skip_cfg_above_sigma' in api_parameters:
                        del api_parameters['skip_cfg_above_sigma']
                        print("  - skip_cfg_above_sigma 파라미터 제거됨 (Character Reference 활성화)")

                    # Character Reference Module에서 추가된 파라미터들
                    api_parameters['controlnet_strength'] = nai_ref_data.controlnet_strength
                    api_parameters['inpaintImg2ImgStrength'] = nai_ref_data.inpaint_img2img_strength
                    if action_type == "infill":
                        self._mirror_nai_inpaint_img2img_strength(
                            api_parameters,
                            nai_ref_data.inpaint_img2img_strength,
                            model_name=model_name,
                            uses_v4_payload=model_spec.uses_v4_payload,
                        )
                    api_parameters['normalize_reference_strength_multiple'] = nai_ref_data.normalize_reference_strength_multiple

                    print(f"  - Director images: {len(nai_ref_data.director_reference_images)}")
                    print(f"  - Director strengths: {nai_ref_data.director_reference_strength_values}")
                    print(f"  - Fidelity values: {nai_ref_data.director_reference_secondary_strength_values}")
                elif params.get('director_reference_descriptions'):
                    # 🔄 Late Binding fallback for direct generation (non-queue)
                    print("🔄 [LateBinding] Character Reference from params (direct generation)")

                    # Director 파라미터 추가
                    api_parameters['director_reference_descriptions'] = params['director_reference_descriptions']
                    api_parameters['director_reference_images'] = params['director_reference_images']
                    api_parameters['director_reference_information_extracted'] = params['director_reference_information_extracted']
                    api_parameters['director_reference_secondary_strength_values'] = params['director_reference_secondary_strength_values']
                    api_parameters['director_reference_strength_values'] = params['director_reference_strength_values']

                    # Character Reference 활성화 시 skip_cfg_above_sigma 제거
                    if 'skip_cfg_above_sigma' in api_parameters:
                        del api_parameters['skip_cfg_above_sigma']
                        print("  - skip_cfg_above_sigma 파라미터 제거됨 (Character Reference 활성화)")

                    # Character Reference Module에서 추가된 파라미터들
                    if 'controlnet_strength' in params:
                        api_parameters['controlnet_strength'] = params['controlnet_strength']
                    if 'inpaintImg2ImgStrength' in params:
                        api_parameters['inpaintImg2ImgStrength'] = params['inpaintImg2ImgStrength']
                        if action_type == "infill":
                            self._mirror_nai_inpaint_img2img_strength(
                                api_parameters,
                                params['inpaintImg2ImgStrength'],
                                model_name=model_name,
                                uses_v4_payload=model_spec.uses_v4_payload,
                            )
                    if 'normalize_reference_strength_multiple' in params:
                        api_parameters['normalize_reference_strength_multiple'] = params['normalize_reference_strength_multiple']

                    print(f"  - Director images: {len(params['director_reference_images'])}")
                # `ref:` 호출 - 활성 칸 뒤에 이 장에만 덧붙인다(위에서 풀어 쓴 것 중 막히지 않은 것 · 메인 -> 캐릭터 순).
                if _ref_session.frames:
                    from core.ref_prompt_resolver import append_to_director_lists, describe
                    if api_parameters.get('reference_image_multiple'):
                        raise RefPromptError("Vibe 가 켜져 있어 ref: 를 쓸 수 없습니다 - Vibe 를 끄거나 ref: 를 빼세요")
                    append_to_director_lists(api_parameters, _ref_session.frames)
                    print(f"  - [REF] ref: {len(_ref_session.frames)}장 - {describe(_ref_session.frames)}")
                # 모델마다 갈라진 사양으로 한 번 맞춘다(유형 · Strength 상한 · Fidelity · 그림 캔버스/버킷).
                for _note in _adapt_cr_payload(api_parameters, model_spec, inpainting=(action_type == "infill")):
                    print(f"  - [CR] {_note}")

            # Inpaint 창의 요청 옵션(⚙ - 원본 덮기 · 강도 100% 의 img2img · color_correct ·
            # core/nai_inpaint_request_options.py). ⚠️ 자리가 계약이다: V4 블록이 add_original_image 를,
            # Character Reference 미러가 img2img 를 **다시 쓰므로** 그 둘보다 뒤여야 옵션이 먹는다. 사용자
            # Custom JSON 보다는 앞 - 직접 적은 JSON 이 끝까지 이긴다. 키가 없는 요청(기본 설정 · 다른
            # infill 호출자)은 아무것도 바뀌지 않는다. '강도 100% 일 때 img2img 뺌' 만은 강도가 Custom JSON 으로
            # 바뀔 수 있어 **최종 payload** 에서 정한다(아래 apply_img2img_at_full).
            if action_type == "infill":
                for _note in nai_inpaint_request_options.apply_to_api_parameters(api_parameters, params):
                    print(f"  - [Inpaint] {_note}")

            # 🔥 개선된 커스텀 파라미터 처리 (NAI용)
            _custom_nai_params = None
            if params.get('use_custom_api_params', False):
                _custom_nai_params = self._apply_custom_nai_params(
                    api_parameters,
                    params,
                    model_name=model_name,
                    action_type=action_type,
                    uses_v4_payload=model_spec.uses_v4_payload,
                )

            # 모델 레지스트리의 파라미터 규칙은 기존 NAI/custom payload 조립이 끝난
            # 뒤 적용한다. 동일 key는 모델 규칙이 최종 덮어쓰며, JSON 값은 요청별로
            # 복제해 queued NaiModelSpec의 스냅샷이 변형되지 않게 한다.
            # ⚠️ 규칙은 **사용자가 고른 모델**(`selected_model_spec`) 것을 쓴다 -
            # 대체가 일어나도 그렇다. 커스텀 모델에 인페인트 wire 가 없어 4.5 로
            # 떨어질 때도 사용자가 등록한 파라미터(steps 등)는 따라가야 한다
            # (`test_custom_model_without_inpaint_wire_falls_back_to_naid45_full`).
            #
            # 한때 "대체 후 모델 기준" 으로 바꿨다가 그 계약을 깼다. 대체 후 스펙을
            # 보는 것은 **payload capability 와 전송 방식**뿐이다 - 그건 서버가
            # 받아들이는 모양의 문제라 실제로 나갈 모델을 따라야 한다.
            model_overrides = dict(selected_model_spec.api_parameter_overrides)
            if model_overrides:
                api_parameters.update(copy.deepcopy(model_overrides))
                print(
                    f"🧩 [NAI Model] {selected_model_spec.key}: "
                    f"{len(model_overrides)} parameter override(s)"
                )

            # 커스텀 파라미터(use_custom_api_params)는 api_parameters를 직접 update하므로
            # 사용자 JSON에 width/height가 있으면 앞선 64배수 보정을 덮어쓸 수 있다. 이
            # 페이로드 직전 지점이 NAI로 나가는 진짜 마지막 단계이므로 여기서 최종 보정한다.
            self._snap_nai_api_parameters_resolution(api_parameters)

            # 강제 제거는 해상도 보정까지 포함한 모든 조립 단계보다 뒤에 둔다.
            # 사용자가 명시한 key가 뒤 단계에서 다시 생기지 않도록 payload 생성 직전
            # 단 한 번 pop하며, 없는 key는 안전하게 무시한다.
            model_removals = tuple(selected_model_spec.api_parameter_removals)  # 위와 같은 이유
            if model_removals:
                for key in model_removals:
                    api_parameters.pop(key, None)
                print(
                    f"🧹 [NAI Model] {selected_model_spec.key}: "
                    f"{len(model_removals)} parameter removal(s)"
                )

            # Inpaint '강도 100% 일 때 img2img = 뺌' 은 **최종 강도**로 정한다 - Custom JSON 이 강도를 바꿨으면 그 값.
            # 사용자 JSON · 모델 규칙이 img2img 를 직접 적었으면 건드리지 않는다.
            if action_type == "infill":
                _explicit_img2img = (
                    (isinstance(_custom_nai_params, dict) and "img2img" in _custom_nai_params)
                    or "img2img" in model_overrides
                )
                for _note in nai_inpaint_request_options.apply_img2img_at_full(
                        api_parameters, params, explicit_img2img=_explicit_img2img):
                    print(f"  - [Inpaint] {_note}")

            # 'add original image = 공홈'(NAIA 가 붙임)은 **최종 payload** 를 보고 건다 - Custom JSON · 모델 규칙이
            # add_original_image 를 다시 켰으면 서버가 덮으므로 NAIA 는 덮지 않는다. 표식은 결과를 받은
            # 목(call_generation_api)이 한 번 쓰고 걷는다.
            nai_inpaint_request_options.mark_local_blend(params, api_parameters, action_type)

            # 🎬 NAI 스트리밍 미리보기 사용 여부 결정
            # preview_callback이 있고 기본 txt2img(generate) 액션일 때만 스트리밍.
            # (img2img/infill은 일반 경로로 처리하여 호환성 보장)
            use_stream = (preview_callback is not None) and action_type == "generate"
            if use_stream:
                # stream 파라미터는 parameters 객체 내부에 위치 (SSE)
                api_parameters["stream"] = "sse"

            # 최종 페이로드 구성
            payload = {
                # 캐릭터 대사가 합쳐졌으면 그 값이다 - base_caption 과 **같은 문자열**
                # 이어야 한다(공홈도 두 자리가 같다).
                "input": (nai_input_override if nai_input_override is not None
                          else _ref_input),
                "model": model_name,
                "action": action_type,
                "parameters": api_parameters
            }

            # ⚠️ **V5 는 JSON 을 그대로 POST 하지 않는다.** `multipart/form-data` 의
            # `request` 파트에 JSON Blob 으로 감싸 보낸다(2026-08-19 웹 프론트 실측).
            # 이때 Content-Type 은 직접 넣으면 안 된다 - requests 가 boundary 를 붙여
            # 만들어야 한다. 넣어 두면 boundary 없는 헤더가 이겨서 서버가 파싱에 실패한다.
            nai_multipart = bool(getattr(model_spec, 'uses_multipart_request', False))
            headers = {"Authorization": f"Bearer {token}"}
            if not nai_multipart:
                headers["Content-Type"] = "application/json"

            # print("📤 NAI API 요청 페이로드:", payload)

            # API payload를 안전하게 저장
            self.app_context.store_api_payload(payload, "NAI")

            # 🎬 스트리밍 경로: generate-image-stream(SSE)으로 중간 프리뷰 수신 후 최종 이미지 반환
            if use_stream:
                steps_for_progress = api_parameters.get('steps', 28)
                image_bytes = self._stream_nai_request(
                    payload, headers, steps_for_progress,
                    progress_callback=progress_callback,
                    preview_callback=preview_callback,
                    multipart=nai_multipart,
                    deadline_guard=deadline_guard,
                    force_tls12=force_tls12,
                )
                self._cleanup_http_threads()
                if not image_bytes:
                    raise Exception("스트리밍 응답에서 최종 이미지를 받지 못했습니다.")
                try:
                    image = Image.open(io.BytesIO(image_bytes))
                    image.load()
                except Exception as e:
                    raise Exception(f"스트리밍 최종 이미지 처리 실패: {e}")
                return {'status': 'success', 'image': image, 'raw_bytes': image_bytes}

            # HTTP 세션을 사용하여 연결 정리
            # 총 대기 상한(NAI_REQUEST_DEADLINE_S)을 벽시계로 잰다 - 본문까지 다 받아야 끝이다.
            # 가드는 call_generation_api 가 준 것을 쓴다(재시도까지 같은 시계).
            guard = deadline_guard or _NaiDeadlineGuard()
            with self._nai_http_session(force_tls12) as session:
                try:
                    response = session.post(
                        self.NAI_V3_API_URL,
                        headers=headers,
                        timeout=guard.request_timeout(),
                        stream=True,
                        **self._nai_request_body_kwargs(payload, nai_multipart)
                    )
                except requests.exceptions.Timeout as exc:
                    raise NaiConnectionLost(guard.deadline_s) from exc
                with guard.watch(response):
                    _ = response.content   # 본문 전체를 상한 안에서 받아 둔다(아래 처리는 이 사본을 쓴다)
                # 세션 정리
                session.close()
                if hasattr(session, 'adapters'):
                    for adapter in session.adapters.values():
                        if hasattr(adapter, 'poolmanager') and adapter.poolmanager:
                            adapter.poolmanager.clear()

            # HTTP 스레드 정리
            self._cleanup_http_threads()
            response.raise_for_status()

            # 이미지 처리
            image_data = self._process_nai_response(response.content)
            if image_data:
                return {'status': 'success', 'image': image_data['image'], 'raw_bytes': image_data['raw_bytes']}
            else:
                raise Exception("응답에서 이미지를 처리할 수 없습니다.")

        except RefPromptError as e:
            # 프롬프트의 ref: 를 못 풀었다 - 다시 보내도 같다(폴더 · 이름 · 모델 · Vibe 충돌)
            print(f"❌ [REF] {e}")
            return {'status': 'error', 'message': f"ref: {e}", 'no_retry': True}
        except NaiConnectionLost as e:
            # 재시도하지 않는다(NaiConnectionLost 설명 참고) - call_generation_api 가 no_retry 를 보고 바로 돌려준다
            print(f"❌ {e}")
            return {'status': 'error', 'message': str(e), 'no_retry': True}
        except requests.exceptions.HTTPError as e:
            if e.response.status_code == NAI_ORIGIN_TIMEOUT_STATUS:
                # 서버가 제때 답하지 못했다 = Connection Lost. 다시 보내지 않는다(NAI_ORIGIN_TIMEOUT_STATUS 설명 참고)
                lost = NaiConnectionLost(origin_timeout_status=e.response.status_code)
                print(f"❌ {lost}")
                return {'status': 'error', 'message': str(lost), 'no_retry': True}
            body = _shorten_base64_in_error(e.response.text or "")
            unsupported_cref = _nai_unsupported_director_reference_message(e.response.status_code, body)
            if unsupported_cref:
                # 모델이 Character Reference 를 안 받는다 - 다시 보내도 같다. 바로 알린다(사용자 지시 2026-11-19).
                print(f"❌ {unsupported_cref} (HTTP {e.response.status_code}: {body})")
                return {'status': 'error', 'message': unsupported_cref, 'no_retry': True}
            error_message = f"API 오류 (HTTP {e.response.status_code}): {body}"
            print(f"❌ {error_message}")
            return {'status': 'error', 'message': error_message}
        except requests.exceptions.ConnectionError as e:
            # 보내기 전(연결 · TLS 핸드셰이크)에 끊겼으면 잠깐 뒤 다시 하면 대개 지나간다. 표식을 실어
            # call_generation_api 가 간격을 두고 다시 보내게 한다(핸드셰이크 실패면 남은 시도는 TLS 1.2).
            # 그 밖의 연결 오류(보낸 뒤 · 받는 중)는 예전 그대로 일반 오류다 - 서버가 이미 생성했을 수 있다.
            print(f"❌ NAI 연결 오류: {e}")
            before_send, tls_handshake = _nai_failed_before_sending(e)
            if not before_send:
                return {'status': 'error', 'message': str(e)}
            return {'status': 'error', 'message': str(e), 'transient': True, 'tls_error': tls_handshake}
        except Exception as e:
            print(f"❌ NAI API 호출 중 예외 발생: {e}")
            return {'status': 'error', 'message': str(e)}

    @staticmethod
    def _nai_http_session(force_tls12: bool = False) -> requests.Session:
        """NAI 생성 요청용 세션. `force_tls12` 면 TLS 1.2 로만 잇는다(_Tls12HttpAdapter 설명 참고)."""
        session = requests.Session()
        if force_tls12:
            session.mount("https://", _Tls12HttpAdapter())
        return session

    def _local_generation_timeout_seconds(self) -> Optional[int]:
        """로컬 생성(ComfyUI · WEBUI) 한 장의 한도 - Settings > 생성의 값을 **부르는 순간** context 에서 읽는다.

        0 = Off(제한 없음). context 가 이 값을 모르면(옛 AppContext · 시험의 None) ``None`` - 각 길목의 기본을 쓴다."""
        if not hasattr(self.app_context, local_generation_timeout.OPTION_KEY):
            return None
        return local_generation_timeout.configured_seconds(self.app_context)

    def _call_webui_api(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Stable Diffusion WebUI API를 호출합니다.

        ⚠️ Inpaint 모드:
        - NAI 사양의 작은 마스크(152x104 등)를 전달하면 자동으로 원본 이미지 크기로 변환됩니다.
        - mask_bytes에 NAI 사양 마스크를 그대로 전달해도 WebUI에서 정상 작동합니다.
        """
        try:
            webui_url = params.get('credential')
            if not webui_url:
                raise ValueError("WEBUI URL이 제공되지 않았습니다.")
            webui_url = self._normalize_webui_url(webui_url)

            is_img2img = 'image_bytes' in params and params['image_bytes'] is not None
            is_inpaint = is_img2img and params.get('type') == 'inpaint'
            api_endpoint = f"{webui_url}/sdapi/v1/img2img" if is_img2img else f"{webui_url}/sdapi/v1/txt2img"

            # WEBUI API 페이로드 구성
            payload = {
                "prompt": params.get('input', ''),
                "negative_prompt": params.get('negative_prompt', ''),
                "width": params.get('width', 1024),
                "height": params.get('height', 1216),
                "steps": params.get('steps', 28),
                "cfg_scale": params.get('cfg_scale', 5.0),
                "seed": params.get('seed', -1),
                "sampler_name": params.get('sampler', 'Euler a'),
                "scheduler": params.get('scheduler', 'SGM Uniform'),
                "n_iter": 1,
                "batch_size": 1,
                "restore_faces": False,
                "tiling": False,
                "save_images": True,
                "send_images": True,
                "do_not_save_samples": False,
                "do_not_save_grid": True
            }

            if is_img2img:
                payload["init_images"] = [base64.b64encode(params['image_bytes']).decode()]
                payload["denoising_strength"] = params.get('strength', 0.5)
                # 🔥 중요: img2img API에 필수 파라미터 추가
                payload["include_init_images"] = True

                if is_inpaint:
                    # 마스크 데이터 처리
                    mask_bytes = params.get('mask_bytes')
                    if not mask_bytes:
                        raise ValueError("Inpaint 모드에서는 mask_bytes가 필수입니다.")

                    # 마스크를 원본 이미지 크기로 변환 (NAI 작은 마스크 → WebUI 큰 마스크)
                    target_width = params.get('width', 1024)
                    target_height = params.get('height', 1216)
                    processed_mask = self._process_mask_for_webui(mask_bytes, target_width, target_height)
                    payload["mask"] = processed_mask

                    # 🔥 Inpaint 전용 파라미터 추가
                    payload["mask_blur"] = params.get('mask_blur', 4)
                    payload["inpainting_fill"] = params.get('inpainting_fill', 1)  # 0: fill, 1: original, 2: latent noise, 3: latent nothing
                    payload["inpaint_full_res"] = params.get('inpaint_full_res', True)
                    payload["inpaint_full_res_padding"] = params.get('inpaint_full_res_padding', 32)
                    payload["inpainting_mask_invert"] = params.get('inpainting_mask_invert', 0)  # 0: inpaint masked, 1: inpaint not masked
                    payload["initial_noise_multiplier"] = params.get('initial_noise_multiplier', 1.0)

                    print(f"🎨 [WEBUI Inpaint] 파라미터 설정 완료")
                    print(f"   - 마스크: {target_width}x{target_height} (NAI 작은 마스크 자동 변환 지원)")
                    print(f"   - mask_blur: {payload['mask_blur']}")
                    print(f"   - inpainting_fill: {payload['inpainting_fill']}")
                    print(f"   - inpaint_full_res: {payload['inpaint_full_res']}")
                    print(f"   - inpaint_full_res_padding: {payload['inpaint_full_res_padding']}")
                    print(f"   - inpainting_mask_invert: {payload['inpainting_mask_invert']}")

            self._apply_webui_hires_params(payload, params, is_img2img=is_img2img)

            # 🔥 WEBUI 전용 custom payload(alwayson_scripts) 주입.
            # NAI 경로의 use_custom_api_params와 분리된 키라 WEBUI payload가 NAI 생성으로 새지 않는다.
            # 값은 remote_params 경유(_normalized_params 병합)라 모든 생성 경로
            # (수동/랜덤/auto-gen 연속/Event Preset/Studio/Result Enhance)에 동일하게 적용된다.
            if self._coerce_bool_param(params.get('webui_custom_payload_enabled'), False):
                error = self._apply_custom_api_params(payload, params)
                if error:
                    return error

            print(f"📤 WEBUI API 요청 페이로드 요약:")
            print(f"   - 엔드포인트: {api_endpoint}")
            print(f"   - 해상도: {payload['width']}x{payload['height']}")
            print(f"   - 커스텀 스크립트: {len(payload.get('alwayson_scripts', {}))}개")

            self.app_context.store_api_payload(payload, "WEBUI")

            headers = {"Content-Type": "application/json"}
            # 한 장을 기다리는 한도 = Settings > 생성의 값(기본 180초 · Off = 제한 없음). 예전엔 300초 고정에 넘기면
            # 같은 장을 세 번 다시 보냈다 - WEBUI 는 버려진 첫 장을 계속 돌려 다음 장이 그 뒤에 줄만 섰다.
            # ⚠️ requests 의 읽기 한도는 '바이트 사이' 시간이다. WEBUI 는 그림이 다 돼야 답을 보내므로 곧 한 장의 시간이다.
            webui_timeout = self._local_generation_timeout_seconds()
            if webui_timeout is None:
                webui_timeout = local_generation_timeout.DEFAULT_SECONDS
            # HTTP 세션을 사용하여 연결 정리
            with requests.Session() as session:
                try:
                    response = session.post(
                        api_endpoint, headers=headers, json=payload,
                        timeout=(WEBUI_CONNECT_TIMEOUT_SECONDS, webui_timeout or None),
                    )
                except requests.exceptions.ReadTimeout:
                    self._cleanup_http_threads()
                    print(f"[WEBUI] timeout after {webui_timeout:g}s", flush=True)
                    return {
                        'status': 'error',
                        'message': local_generation_timeout.timeout_message(
                            'WEBUI', webui_timeout, 'WEBUI 에서는 그 작업이 끝날 때까지 계속 돌 수 있습니다'),
                        'no_retry': True,
                        'timeout': True,
                    }
                # 세션 정리
                session.close()
                if hasattr(session, 'adapters'):
                    for adapter in session.adapters.values():
                        if hasattr(adapter, 'poolmanager') and adapter.poolmanager:
                            adapter.poolmanager.clear()

            # HTTP 스레드 정리
            self._cleanup_http_threads()
            response.raise_for_status()

            result = response.json()

            if 'images' in result and len(result['images']) > 0:
                image_b64 = result['images'][0]
                image_data = base64.b64decode(image_b64)
                image = Image.open(io.BytesIO(image_data))

                info_text = result.get('info', '')
                # forge-neo / some forks return an empty or unreadable `info`, which would
                # leave the saved PNG with no metadata at all. If forge gives us nothing
                # readable, reconstruct an A1111-style infotext from the payload we just
                # sent (prompt/params + ADetailer/ControlNet summary) so the image always
                # carries metadata and the user can confirm what was dispatched.
                from utils.webui_generation_info import (
                    build_webui_infotext_from_payload,
                    extract_webui_infotext,
                    extract_webui_seed,
                )
                # Seed Fix OFF 면 seed=-1(WebUI 가 굴림)로 나가므로 실제 시드는 응답 info 로만 안다.
                # 여기서 꺼내 결과에 실어야 저장 메타·메타데이터 보기·시드 고정이 -1 대신 실제 값을 본다.
                actual_seed = extract_webui_seed(info_text)
                if extract_webui_infotext(info_text):
                    print(f"📋 WEBUI 생성 정보(forge): {str(info_text)[:100]}...")
                else:
                    info_text = build_webui_infotext_from_payload(payload, actual_seed)
                    print(f"📋 WEBUI info 비어있음 → payload에서 메타데이터 재구성 ({len(info_text)}자)")

                webui_result = {
                    'status': 'success',
                    'image': image,
                    'raw_bytes': image_data,
                    'generation_info': info_text
                }
                if actual_seed is not None:
                    webui_result['actual_seed'] = actual_seed
                return webui_result
            else:
                raise Exception("응답에서 이미지를 찾을 수 없습니다.")

        except requests.HTTPError as exc:
            response = exc.response
            if response is None:
                return {'status': 'error', 'message': str(exc)}
            try:
                body = response.json()
            except ValueError:
                body = None
            detail = body.get('detail') if isinstance(body, dict) else None
            message = f"WEBUI {response.status_code}: {detail or response.text[:300]}"
            # A1111 = "always on script X not found" · Forge Neo = "Script 'X' not found" (실측 2026-11-21)
            if response.status_code == 422 and 'not found' in message.casefold() and 'script' in message.casefold():
                message += " — Custom Payload 에서 그 스크립트를 끄세요."
            return {'status': 'error', 'message': message}
        except Exception as e:
            return {'status': 'error', 'message': str(e)}

    def _apply_custom_api_params(self, payload: dict, params: dict):
        result = normalize_custom_payload(params.get('webui_custom_payload', params.get('custom_api_params', '')))
        if not result['ok']:
            issue = next(item for item in result['issues'] if item['level'] == 'error')
            label = f"{issue['script']}: " if issue['script'] else ""
            return {'status': 'error', 'message': f"Custom Payload 오류: {label}{issue['message']}"}
        try:
            disabled = {name.casefold() for name in disabled_script_names(params.get('webui_custom_payload_disabled', []))}
        except ValueError as exc:
            return {'status': 'error', 'message': f"Custom Payload 오류: {exc}"}
        enabled = {name: script for name, script in result['scripts'].items() if name.casefold() not in disabled}
        if enabled:
            payload.setdefault('alwayson_scripts', {}).update(enabled)

    def _intelligent_json_corrector(self, text: str) -> str:
        """
        비정형적인 JSON 텍스트를 지능적으로 수정하여 유효한 JSON으로 변환합니다.
        - [NEW] placeholder '{…}' 또는 '{...}'를 빈 객체 '{}'로 변환
        - 외부 중괄호 추가
        - "args" 배열 내의 "숫자": 패턴 제거
        - 불필요한 쉼표 제거 (특히 배열 처리 후 발생하는 연속 쉼표)
        """
        corrected = text.strip()

        # 0. Placeholder를 빈 객체로 변환 (가장 먼저 처리)
        # re.DOTALL 플래그는 줄바꿈 문자가 포함된 경우도 처리합니다.
        # '…' (하나의 문자) 또는 '...' (세 개의 마침표)를 모두 찾습니다.
        corrected = re.sub(r'{\s*(?:…|\.{3})\s*}', '{}', corrected, flags=re.DOTALL)

        # 1. 외부 중괄호가 없다면 추가하여 완전한 객체 형태로 만들기
        if not corrected.startswith('{'):
            corrected = '{' + corrected
        if not corrected.endswith('}'):
            corrected = corrected + '}'

        # 2. "args": [...] 블록을 찾아 내부 컨텐츠만 수정 (가장 중요)
        def fix_args_array(match):
            # "args": [ 와 ] 사이의 모든 내용을 가져옴
            content = match.group(1)

            # content 내부에서 "숫자": 패턴을 모두 제거
            content_fixed = re.sub(r'"\d+"\s*:\s*', '', content)

            # "args": [ 와 수정된 내용을 다시 합쳐서 반환
            return f'"args": [{content_fixed}]'

        # "args" 배열을 찾아 fix_args_array 함수로 처리
        corrected = re.sub(r'"args"\s*:\s*\[(.*)\]', fix_args_array, corrected, flags=re.DOTALL)

        # 3. 전체 텍스트에서 발생할 수 있는 일반적인 오류 수정
        # 예: [ true, , false ] -> [ true, false ]
        corrected = re.sub(r',\s*,', ',', corrected)
        # 예: [ , true ] -> [ true ]
        corrected = re.sub(r'\[\s*,', '[', corrected)
        # 예: { , "key" ] -> { "key" }
        corrected = re.sub(r'{\s*,', '{', corrected)
        # 예: "key": value, } -> "key": value }
        corrected = re.sub(r',(\s*[}\]])', r'\1', corrected)

        return corrected

    def _snap_nai_api_parameters_resolution(self, api_parameters: dict) -> None:
        """NAI 페이로드의 width/height를 64배수로 최종 보정한다.

        ``use_custom_api_params``는 ``api_parameters``를 직접 update하므로 사용자 JSON에
        width/height가 있으면 앞선 보정을 덮어쓸 수 있다. 이 메서드는 페이로드 직전(POST
        직전)에 호출되어, 어떤 경로로 들어온 값이든 NAI가 거부하는 비-64 해상도가 나가지
        못하게 하는 최종 방어선이다."""
        width = api_parameters.get("width", 832)
        height = api_parameters.get("height", 1216)
        snapped_width, snapped_height = snap_resolution_to_multiple(width, height, 64)
        if (snapped_width, snapped_height) != (width, height):
            print(f"🧩 [NAI] 해상도 64배수 보정(payload 직전): {width}x{height} → {snapped_width}x{snapped_height}")
            api_parameters["width"] = snapped_width
            api_parameters["height"] = snapped_height

    @staticmethod
    def _mirror_nai_inpaint_img2img_strength(
        api_parameters: dict,
        strength: Any,
        *,
        model_name: str = "",
        uses_v4_payload: bool | None = None,
    ) -> None:
        is_v4_payload = (
            bool(uses_v4_payload)
            if uses_v4_payload is not None
            else 'nai-diffusion-4' in str(model_name or '')
        )
        if not is_v4_payload:
            return
        img2img = api_parameters.get("img2img")
        if isinstance(img2img, dict):
            img2img["strength"] = strength
            img2img.setdefault("color_correct", True)
        else:
            api_parameters["img2img"] = {
                "strength": strength,
                "color_correct": True,
            }

    @staticmethod
    def _reconcile_custom_nai_inpaint_img2img(
        api_parameters: dict,
        custom_params: dict,
        *,
        model_name: str = "",
        action_type: str = "",
        uses_v4_payload: bool | None = None,
    ) -> dict:
        # 중첩 img2img 는 V4/V4.5 인페인트 전용(V3 는 디노이징 미지원). 커스텀 img2img JSON 을
        # 생성된 img2img 와 병합해 일관 유지한다.
        is_v4_payload = (
            bool(uses_v4_payload)
            if uses_v4_payload is not None
            else 'nai-diffusion-4' in str(model_name or '')
        )
        if action_type != "infill" or not is_v4_payload:
            return custom_params
        custom_img2img = custom_params.get("img2img")
        if not isinstance(custom_img2img, dict):
            return custom_params
        merged = {}
        existing_img2img = api_parameters.get("img2img")
        if isinstance(existing_img2img, dict):
            merged.update(existing_img2img)
        merged.update(custom_img2img)
        reconciled = dict(custom_params)
        # nested img2img.strength is authoritative after custom JSON is applied;
        # keep other generated/custom img2img keys.
        reconciled["img2img"] = merged
        return reconciled

    def _apply_custom_nai_params(
        self,
        api_parameters: dict,
        params: dict,
        *,
        model_name: str = "",
        action_type: str = "",
        uses_v4_payload: bool | None = None,
    ) -> "dict | None":
        """
        NovelAI API 전용 커스텀 파라미터를 처리하고 api_parameters에 적용합니다.
        NAI는 직접 parameters 객체를 수정하는 방식을 사용합니다.
        적용한 사용자 JSON(dict)을 돌려준다 - 없거나 못 읽었으면 None(부르는 쪽이 '사용자가 직접 적은 키' 를 본다).
        """
        custom_params_text = params.get('custom_api_params', '').strip()
        if not custom_params_text:
            return

        try:
            # 1. 원본 텍스트로 바로 파싱 시도
            custom_params = json.loads(custom_params_text)
        except json.JSONDecodeError:
            # 2. 파싱 실패 시, 지능형 자동 수정 함수 호출
            print("Warning: JSON parsing failed. Attempting auto-correction...")
            corrected_text = self._intelligent_json_corrector(custom_params_text)
            try:
                # 수정된 텍스트로 다시 파싱
                custom_params = json.loads(corrected_text)
            except json.JSONDecodeError as e:
                # 최종 실패
                print(f"Error: Custom NAI parameters could not be applied. Error persisted after auto-correction.")
                print(f"   Error details: {e}")
                print(f"   Attempted correction: {corrected_text[:200]}...")
                return

        # 성공적으로 파싱된 경우 api_parameters에 업데이트
        if isinstance(custom_params, dict):
            applied_params = self._reconcile_custom_nai_inpaint_img2img(
                api_parameters,
                custom_params,
                model_name=model_name,
                action_type=action_type,
                uses_v4_payload=uses_v4_payload,
            )
            # NAI API parameters에 직접 병합
            api_parameters.update(applied_params)
            # 평면/중첩 strength 동기화 방향은 "사용자 JSON이 지정한 쪽"을 따른다:
            # 사용자가 img2img.strength(중첩)를 줬으면 중첩이 권위 → 평면을 중첩에 맞춤.
            # 평면 inpaintImg2ImgStrength만 줬으면 사용자 의도를 중첩으로 전파
            # (V4/V4.5 인페인트 서버는 중첩만 읽으므로, 평면만 갱신하면 무시된다. V3 은 제외).
            is_v4_payload = (
                bool(uses_v4_payload)
                if uses_v4_payload is not None
                else 'nai-diffusion-4' in str(model_name or '')
            )
            if action_type == "infill" and is_v4_payload:
                custom_img2img = custom_params.get("img2img")
                if (
                    isinstance(custom_img2img, dict)
                    and "strength" in custom_img2img
                    and isinstance(api_parameters.get("img2img"), dict)
                ):
                    api_parameters["inpaintImg2ImgStrength"] = api_parameters["img2img"]["strength"]
                elif (
                    "inpaintImg2ImgStrength" in custom_params
                    and isinstance(api_parameters.get("img2img"), dict)
                ):
                    api_parameters["img2img"]["strength"] = custom_params["inpaintImg2ImgStrength"]
            print(f"Custom NAI parameters applied: {len(custom_params)} parameters")

            # 적용된 파라미터들을 로그에 출력 (디버깅용)
            for key, value in custom_params.items():
                print(f"   - {key}: {value}")
            return custom_params
        return None

    def _stream_nai_request(self, payload: Dict[str, Any], headers: Dict[str, str], steps: int,
                            progress_callback=None, preview_callback=None,
                            multipart: bool = False,
                            deadline_guard: "_NaiDeadlineGuard | None" = None,
                            force_tls12: bool = False) -> bytes | None:
        """
        NovelAI generate-image-stream(SSE) 엔드포인트를 호출합니다.

        - 중간 단계(event_type='intermediate') 프레임은 preview_callback(image_bytes, step, total)으로 전달
        - 진행률은 progress_callback(message, current, total, percent)으로 전달
        - 최종(event_type='final') 프레임의 원본 바이트를 반환

        Returns:
            최종 이미지의 raw bytes (없으면 None)
        """
        # NAI_V3_API_URL = ".../ai/generate-image" → ".../ai/generate-image-stream"
        stream_url = self.NAI_V3_API_URL + "-stream"
        stream_headers = dict(headers)
        stream_headers["Accept"] = "text/event-stream"

        final_bytes = None
        try:
            steps = int(steps) if steps else 0
        except Exception:
            steps = 0

        # 총 대기 상한(NAI_REQUEST_DEADLINE_S)을 벽시계로 잰다. 프레임이 조금씩 계속 와도 상한이 되면 끊는다
        # (예전 (30, 300) 은 '한 번 읽기' 상한이라, 바이트가 이어지면 끝없이 기다렸다).
        guard = deadline_guard or _NaiDeadlineGuard()
        with self._nai_http_session(force_tls12) as session:
            try:
                response = session.post(
                    stream_url,
                    headers=stream_headers,
                    stream=True,
                    timeout=guard.request_timeout(),
                    **self._nai_request_body_kwargs(payload, multipart),
                )
            except requests.exceptions.Timeout as exc:
                raise NaiConnectionLost(guard.deadline_s) from exc
            try:
                with guard.watch(response):
                    # 오류 응답은 본문을 읽어 예외로 처리 (재시도/에러 표시 일관성)
                    if response.status_code not in (200, 201):
                        _ = response.content   # 닫기 전에 읽어 둔다 - 아니면 e.response.text 가 비어 CRef 미지원을 못 알아본다
                        response.raise_for_status()

                    for line in response.iter_lines(decode_unicode=True):
                        if not line:
                            continue
                        # SSE 데이터 라인만 처리 (event:/id: 라인은 무시)
                        if not line.startswith("data:"):
                            continue
                        data_str = line[len("data:"):].lstrip()
                        if not data_str:
                            continue
                        try:
                            event = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue

                        event_type = event.get("event_type")
                        img_b64 = event.get("image")
                        if not img_b64:
                            continue
                        try:
                            img_bytes = base64.b64decode(img_b64)
                        except Exception:
                            continue

                        if event_type == "final":
                            final_bytes = img_bytes
                            # 최종 프레임도 즉시 프리뷰에 반영 (완료 처리 전 잔상 방지)
                            if preview_callback is not None:
                                try:
                                    preview_callback(img_bytes, steps, steps)
                                except Exception:
                                    pass
                            # 최종 그림을 받았으면 스트림이 닫히기를 기다리지 않는다 - 서버가 늦게 닫으면
                            # 총 대기 상한에 걸려 이미 받은 그림을 버리게 된다.
                            break
                        else:
                            # intermediate 프레임
                            step_ix = event.get("step_ix", -1)
                            try:
                                cur = int(step_ix) + 1 if (step_ix is not None and int(step_ix) >= 0) else 0
                            except Exception:
                                cur = 0
                            if progress_callback is not None and steps > 0:
                                percent = int(min(max(cur / steps, 0.0), 1.0) * 100)
                                progress_callback(
                                    f"NAI 스트리밍 : {percent}% ({cur}/{steps})",
                                    cur, steps, percent,
                                )
                            if preview_callback is not None:
                                try:
                                    preview_callback(img_bytes, cur, steps)
                                except Exception as e:
                                    print(f"⚠️ 스트리밍 프리뷰 콜백 실패: {e}")
            finally:
                response.close()
                if hasattr(session, 'adapters'):
                    for adapter in session.adapters.values():
                        if hasattr(adapter, 'poolmanager') and adapter.poolmanager:
                            adapter.poolmanager.clear()

        return final_bytes

    def _process_nai_response(self, content: bytes) -> Dict[str, Any] | None:
        """NAI API의 응답(zip)을 처리하여 PIL Image와 원본 바이트를 반환합니다."""
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zipped:
                # zip 파일 내의 첫 번째 파일이 이미지
                image_bytes = zipped.read(zipped.infolist()[0])
                image = Image.open(io.BytesIO(image_bytes))
            return {'image': image, 'raw_bytes': image_bytes}
        except Exception as e:
            print(f"응답 데이터(zip) 처리 실패: {e}")
            return None

    def _call_comfyui_api(self, params: Dict[str, Any], progress_callback=None) -> Dict[str, Any]:
        """ComfyUI API를 호출합니다. 관리형 엔진(ANIMA)이면 보내고 받는 동안 '쓰는 중' 으로 센다 - ANIMA 모드를 떠난 뒤의
        자원 반환(core/anima_engine/mode_release.py)이 그동안은 엔진을 내리지 않는다."""
        from core.anima_engine import integration
        with integration.engine_in_use(self.app_context, params.get('credential')):
            return self._call_comfyui_api_once(params, progress_callback=progress_callback)

    def _call_comfyui_api_once(self, params: Dict[str, Any], progress_callback=None) -> Dict[str, Any]:
        """ComfyUI API를 한 번 호출합니다(_call_comfyui_api 가 부른다)."""
        try:
            # 1. ComfyUI 서버 URL 가져오기
            comfyui_url = params.get('credential')
            # ANIMA 는 작가를 '@이름' 으로 알아본다 - @ 없이 들어온 작가 태그에 조용히 붙인다(사용자 지정 09-29). 와일드카드가
            # 다 풀린 뒤의 마지막 자리 - 관리형 엔진 · 외부 ComfyUI(ANIMA 샘플링) 둘 다 여기를 지난다(core/anima_artist_tags.py).
            from core.anima_artist_tags import apply_to_request
            apply_to_request(params, self.app_context)   # 시도마다 그 시도의 모드로(EPS 로 바꿔 다시 부르면 원문)
            from core.anima_engine import integration
            if integration.is_managed_credential(comfyui_url):
                comfyui_url = integration.prepare_managed_request(self.app_context, params)
            if not comfyui_url:
                raise ValueError("ComfyUI 서버 URL이 제공되지 않았습니다.")

            # URL 정규화 (http:// 프로토콜 추가)
            if not comfyui_url.startswith("http"):
                comfyui_url = f"http://{comfyui_url}"
            # 끝의 '/' 는 ComfyUIService 가 떼어 보관한다 - 떼지 않고 비교하면 매 장 다른 주소로 보여 새 객체(새 연결)를
            # 만든다(Codex 리뷰 12-02 #2).
            comfyui_url = comfyui_url.rstrip('/')

            # 2. ComfyUI 서비스 초기화
            # 동시에 온 다른 요청이 캐시를 교체하더라도 검사한 서버에만 이 워크플로를 보낸다.
            service = self.comfyui_service
            if not service or service.server_url != comfyui_url:
                service = self.comfyui_service = ComfyUIService(comfyui_url)

            # 3. 연결 테스트 - 몇 초 안에 이 서버가 답했으면 건너뛴다(연속 생성마다 왕복 하나 · ComfyUIService.ensure_connection).
            #    큐 등록이 실패하면 표식을 지워 다음 시도는 예전처럼 검사부터 한다.
            ensure_connection = getattr(service, "ensure_connection", None)
            connected = ensure_connection() if callable(ensure_connection) else service.test_connection()
            if not connected:
                raise Exception("ComfyUI 서버에 연결할 수 없습니다.")

            # 4. 워크플로우 생성
            workflow = params.get('workflow')
            sent_workflow_ui = None
            lora = None         # 미리 만든 워크플로(위의 workflow)에는 걸지 않는다 - 실패 처리가 이 값을 본다
            if not isinstance(workflow, dict):
                workflow_manager = self.workflow_manager
                has_custom_workflow = bool(params.get("comfyui_workflow_has_custom"))
                custom_workflow = params.get("comfyui_workflow")
                if has_custom_workflow and isinstance(custom_workflow, dict):
                    node_map = params.get("comfyui_workflow_node_map")
                    if not isinstance(node_map, dict) or not node_map:
                        workflow_type = str(params.get("comfyui_workflow_type") or params.get("workflow_type") or "").strip().lower()
                        _ok, node_map = workflow_manager.validate_and_map_workflow(
                            custom_workflow,
                            allow_free=workflow_type in {"bypass", "free"},
                        )
                        if not _ok:
                            raise ValueError(f"ComfyUI custom workflow is invalid: {node_map}")
                    workflow_manager.user_workflow = copy.deepcopy(custom_workflow)
                    workflow_manager.user_workflow_ui = copy.deepcopy(params.get("_comfyui_workflow_ui"))
                    workflow_manager.user_workflow_node_map = copy.deepcopy(node_map)
                    params["_comfyui_workflow_mode"] = "custom"
                    if workflow_manager._is_bypass_workflow_type(node_map.get("workflow_type")):
                        params["workflow_type"] = "bypass"
                        params["sampling_mode"] = "bypass"
                else:
                    workflow_manager.clear_user_workflow()
                    params["_comfyui_workflow_mode"] = "basic"
                    comfyui_return_format.stamp_request(params, self.app_context)
                lora = comfyui_loras.prepare_request(params, comfyui_url)
                if lora is None:
                    workflow = workflow_manager.apply_params_to_workflow(params)
                else:
                    # 원문(input)은 그대로 둔다 - 기록 · 재시도가 같은 lora: 표기를 다시 읽는다.
                    built = {**params, "input": lora["input"], "_comfyui_lora_nodes": lora["loras"]}
                    workflow = workflow_manager.apply_params_to_workflow(built)
                    params["_comfyui_output_node_id"] = built.get("_comfyui_output_node_id")
                if not isinstance(workflow, dict):
                    raise ValueError("ComfyUI workflow could not be built from current parameters.")
                workflow_ui = workflow_manager.get_last_applied_workflow_ui()
                sent_workflow_ui = workflow_ui
                # LoRA 를 끼운 커스텀은 원본을 남긴다 - 재시도 · [그대로 다시] 가 이것에 다시 끼운다(두 번 들어간다)
                if workflow_ui and not (lora is not None and has_custom_workflow):
                    params["_comfyui_workflow_ui"] = workflow_ui
            sent_workflow_ui = sent_workflow_ui or params.get('_comfyui_workflow_ui')

            # 6. 진행률 콜백 설정
            # 🔧 FIX: QTimer.singleShot 및 app_context.publish를 워커 스레드에서 직접 호출하지 않음
            # 외부에서 전달된 progress_callback(시그널 emit)을 통해 메인 스레드로 안전하게 전달
            def _comfyui_progress(current: int, total: int):
                if total <= 0:
                    return

                progress_percent = int((current / total) * 100)

                # 5% 단위로 진행 바 생성 (총 20개 박스)
                filled_boxes = int(progress_percent / 5)
                empty_boxes = 20 - filled_boxes
                progress_bar = "■" * filled_boxes + "□" * empty_boxes

                message = f"ComfyUI 생성 : {progress_percent}% ({current}/{total}) [{progress_bar}]"

                # 스레드 안전: 외부 콜백 호출 (GenerationWorker의 시그널 emit)
                if progress_callback:
                    progress_callback(message, current, total, progress_percent)

            # 7. 이미지 생성 실행
            extra_pnginfo = build_comfyui_extra_pnginfo(
                workflow,
                sent_workflow_ui,
            )
            if params.get("_anima_meta"):
                extra_pnginfo["naia_profile"] = params["_anima_meta"]
            # 러너가 실행 중인 요청이면 중단 손잡이가 이 스레드에 묶여 있다(core/local_generation_cancel.py).
            from core.local_generation_cancel import current_handle
            cancel_handle = current_handle()
            result = service.generate_image(
                workflow,
                _comfyui_progress,
                extra_pnginfo=extra_pnginfo,
                preferred_output_node_id=params.get("_comfyui_output_node_id"),
                cancel_event=cancel_handle.event if cancel_handle is not None else None,
                timeout=self._local_generation_timeout_seconds(),
            )

            # 중단은 오류가 아니다 · 시간 초과는 다시 보내지 않는다 — 표식을 그대로 위로 넘긴다(아래 raise 는 표식을 지운다).
            if result and result.get('status') == 'cancelled':
                return result
            if result and result.get('status') == 'error' and result.get('no_retry'):
                print(f"[ComfyUI] generation failed without retry (timeout={bool(result.get('timeout'))})", flush=True)
                if result.get('rejected') and lora is not None:
                    comfyui_loras.on_send_failed(comfyui_url)      # 방금 지워진 LoRA 일 수 있다 - 다음 장은 목록을 새로 받는다
                return result

            if result and result['status'] == 'success':
                print(f"✅ ComfyUI 이미지 생성 완료: {result['filename']}")
                # 예약어 표 전체는 보낼 때만 쓴다 - 이 그림의 기록에는 쓴 예약어만 남긴다
                comfyui_loras.keep_used_keywords(params)
                # 빌드한 API 워크플로우를 결과에 노출한다 — 저장 단계(add_api_result)의
                # PNG 메타데이터 보강이 SaveImage가 없는(PreviewImage/커스텀) 워크플로우
                # 에서도 naia 워크플로우 청크를 임베드할 수 있게 한다. SaveImage 경로는
                # ComfyUI 서버가 extra_pnginfo로 이미 임베드하므로 보강 시 보존된다.
                if isinstance(workflow, dict):
                    result.setdefault('workflow_api', workflow)
                if sent_workflow_ui:
                    result.setdefault('workflow_ui', sent_workflow_ui)
                return result
            else:
                error_msg = result.get('message', '알 수 없는 오류') if result else 'API 호출 실패'
                if lora is not None:
                    comfyui_loras.on_send_failed(comfyui_url)
                raise Exception(error_msg)

        except comfyui_loras.ComfyLoraError as e:
            # 요청이 잘못됐다(서버에 없는 LoRA · 읽지 못한 표기) - 다시 보내도 같다.
            return {'status': 'error', 'message': e.message, 'no_retry': True}
        except Exception as e:
            print(f"❌ ComfyUI API 호출 중 예외 발생: {e}")
            return {'status': 'error', 'message': str(e)}

    def _process_mask_for_webui(self, mask_bytes: bytes, target_width: int, target_height: int) -> str:
        """
        WebUI용 마스크를 처리합니다. NAI 작은 마스크를 원본 이미지 크기로 자동 변환합니다.

        Args:
            mask_bytes (bytes): 마스크 바이너리 데이터 (NAI 작은 마스크 또는 큰 마스크)
            target_width (int): 목표 이미지 너비
            target_height (int): 목표 이미지 높이

        Returns:
            str: Base64로 인코딩된 처리된 마스크 문자열 (원본 이미지 크기)
        """
        try:
            # 이미지 데이터 로드
            img = Image.open(io.BytesIO(mask_bytes))

            # 1. 그레이스케일로 변환
            img_gray = img.convert('L')

            # 2. 이진화 적용 (임계값 기준으로 흑백으로 변환)
            threshold = 128
            img_binary = img_gray.point(lambda x: 255 if x > threshold else 0, '1')

            # 3. 마스크 크기 확인
            mask_width, mask_height = img_binary.size

            # 4. 마스크가 목표 크기보다 작으면 확대 (NAI 작은 마스크 대응)
            if mask_width < target_width or mask_height < target_height:
                print(f"🔍 [WebUI] 작은 마스크 감지: {mask_width}x{mask_height} → {target_width}x{target_height}")
                # NEAREST 보간으로 확대 (픽셀화된 경계 유지)
                img_resized = img_binary.resize((target_width, target_height), Image.NEAREST)
            else:
                # 이미 큰 마스크면 그대로 사용
                img_resized = img_binary
                print(f"✅ [WebUI] 마스크 크기 확인: {mask_width}x{mask_height} (변환 불필요)")

            # 5. RGB 모드로 변환
            img_final = img_resized.convert('RGB')

            # 6. Base64 인코딩
            buffer = io.BytesIO()
            img_final.save(buffer, format='PNG')
            base64_string = base64.b64encode(buffer.getvalue()).decode('utf-8')

            print(f"✅ [WebUI] 마스크 처리 완료: 최종 크기 {img_final.size}")
            return base64_string

        except Exception as e:
            print(f"❌ WebUI 마스크 처리 실패: {e}")
            import traceback
            traceback.print_exc()
            # 폴백: 원본 데이터를 그대로 base64 인코딩
            return base64.b64encode(mask_bytes).decode()

    # ─── Reference Inset 생성 시점 가드 ─────────────────────────────────
    def _reference_inset_should_inject(self, params: Dict[str, Any]) -> bool:
        """생성 시점에 reference inset 삽입이 필요한지 판단."""
        return reference_inset_should_inject_params(params, app_context=self.app_context)

    def _inject_reference_inset_into_prompt(self, prompt: str) -> str:
        """프롬프트 문자열에 'reference inset' 이 없으면 첫 person 토큰 직후에 삽입."""
        return inject_reference_inset_into_prompt(prompt)

    @staticmethod
    def _strip_nai_weight_for_match(token: str) -> str:
        """'0.5::1girl ::' / '1girl ::' / '1girl' 형태 모두에서 본문 태그만 추출."""
        return strip_nai_weight_for_match(token)

    def _process_mask_data(self, mask_bytes: bytes, is_nai: bool = True) -> str:
        """
        마스크 데이터를 처리하여 Base64 문자열로 반환합니다.

        Args:
            mask_bytes (bytes): 마스크 바이너리 데이터
            is_nai (bool): NAI API 여부 (True: NAI는 8배 확대, False: WebUI는 원본 크기)

        Returns:
            str: Base64로 인코딩된 처리된 마스크 문자열
        """
        import numpy as np

        try:
            # 이미지 데이터 로드
            img = Image.open(io.BytesIO(mask_bytes))

            # 1. 그레이스케일로 변환
            img_gray = img.convert('L')

            # 2. 이진화 적용 (임계값 기준으로 흑백으로 변환)
            threshold = 128
            img_binary = img_gray.point(lambda x: 255 if x > threshold else 0, '1')

            # 3. 원본 크기 저장
            original_width, original_height = img_binary.size

            if is_nai:
                # NAI: 8배 확대 (작은 마스크를 큰 이미지로 확대)
                scale_factor = 8
                new_width = int(original_width * scale_factor)
                new_height = int(original_height * scale_factor)

                # 이진 이미지 확대 - nearest neighbor 사용하여 픽셀화된 경계 유지
                img_resized = img_binary.resize((new_width, new_height), Image.NEAREST)

                # RGB 모드로 변환
                img_final = img_resized.convert('RGB')

                print(f"✅ [NAI] 마스크 처리 완료: {original_width}x{original_height} → {new_width}x{new_height}")
            else:
                # WebUI: 원본 크기 유지, RGB 변환만 수행
                img_final = img_binary.convert('RGB')

                print(f"✅ [WebUI] 마스크 처리 완료: {original_width}x{original_height} (원본 크기 유지)")

            # Base64 인코딩
            buffer = io.BytesIO()
            img_final.save(buffer, format='PNG')
            new_base64_string = base64.b64encode(buffer.getvalue()).decode('utf-8')

            return new_base64_string

        except Exception as e:
            print(f"❌ 마스크 데이터 처리 실패: {e}")
            import traceback
            traceback.print_exc()
            # 폴백: 원본 데이터를 그대로 base64 인코딩
            return base64.b64encode(mask_bytes).decode()

    def _extract_cropped_image(self, result: Dict[str, Any], parameters: Dict[str, Any]) -> Dict[str, Any]:
        """
        Extract only the mask area from the generated image.
        Returns the cropped image without EXIF data.

        Args:
            result: Generation result with image bytes
            parameters: Original generation parameters including full_mask_pil

        Returns:
            Modified result with cropped image
        """
        try:
            print("✂️ Starting cropped image extraction...")

            # 1. Get the generated image
            generated_image = result.get('image')
            if not generated_image:
                print("   ⚠️ No generated image found, returning original result")
                return result

            # 2. Get the mask
            mask_image = parameters.get('full_mask_pil')
            if mask_image:
                print(f"   ℹ️ Using provided mask: {mask_image.size}")

                # Ensure mask is in grayscale mode
                if mask_image.mode != 'L':
                    mask_image = mask_image.convert('L')

                if mask_image.size != generated_image.size:
                    print(f"   ℹ️ Resizing mask from {mask_image.size} to {generated_image.size}")
                    mask_image = mask_image.resize(generated_image.size, Image.NEAREST)

                # Find bounding box of the mask (white areas)
                mask_array = np.array(mask_image)
                white_pixels = np.where(mask_array > 127)

                if len(white_pixels[0]) > 0:
                    # Get bounding box of the masked area
                    y_min, y_max = white_pixels[0].min(), white_pixels[0].max()
                    x_min, x_max = white_pixels[1].min(), white_pixels[1].max()

                    # Compute an Enhance-friendly crop box: margin-trimmed,
                    # 128-aligned(when possible), aspect-preserving, and sized so
                    # an x1.5 Enhance lands near 1MP without aspect distortion.
                    crop_box = self._compute_enhance_ready_crop_box(
                        mask_bbox=(int(x_min), int(y_min), int(x_max), int(y_max)),
                        image_size=generated_image.size,
                    )
                    cropped_image = generated_image.crop(crop_box)
                    print(f"   ✅ Cropped to mask area: {cropped_image.size} "
                          f"(mask bbox was {x_max - x_min + 1}x{y_max - y_min + 1})")

                    # Strip EXIF by rebuilding pixels into a fresh image, then re-embed
                    # NovelAI tEXt chunks so Enhance / PNG Info 등 downstream 인식 경로가 유지됨.
                    clean_image = Image.new(cropped_image.mode, cropped_image.size)
                    clean_image.putdata(list(cropped_image.getdata()))

                    pnginfo = self._build_nai_pnginfo_for_cropped_image(generated_image, parameters)

                    buffer = io.BytesIO()
                    if pnginfo is not None:
                        clean_image.save(buffer, format='PNG', pnginfo=pnginfo)
                    else:
                        clean_image.save(buffer, format='PNG')
                    cropped_bytes = buffer.getvalue()

                    # 메모리상 PIL Image의 .info도 pnginfo를 반영해야 downstream 추출 경로
                    # (generation_controller._extract_info_from_image 등)가 메타데이터를 인식한다.
                    # 저장된 바이트에서 재오픈하여 tEXt 청크가 로드된 상태로 교체.
                    final_image = Image.open(io.BytesIO(cropped_bytes))
                    final_image.load()

                    result['image'] = final_image
                    result['image_bytes'] = cropped_bytes
                    result['raw_bytes'] = cropped_bytes

                    # 크롭 결과는 독립된 PNG이므로, 이후 히스토리/Enhance/재생성 경로가
                    # 원본 인페인트 파라미터로 오염되지 않도록 parameters dict를 정리한다.
                    # - width/height: 크롭된 실제 해상도로 갱신
                    # - 일회성 인페인트 플래그 제거 (cropped_image_request / full_mask_pil /
                    #   mask_bytes / type): 그대로 남기면 Enhance 재호출 시 오래된 마스크로
                    #   재크롭되어 해상도/영역이 왜곡됨.
                    cropped_w, cropped_h = final_image.size
                    parameters['width'] = cropped_w
                    parameters['height'] = cropped_h
                    for stale_key in ('cropped_image_request', 'full_mask_pil', 'mask_bytes', 'type'):
                        parameters.pop(stale_key, None)

                    print(f"   ✅ Cropped image extraction completed "
                          f"({cropped_w}x{cropped_h}, EXIF stripped, NAI tEXt preserved, inpaint flags cleared)")
                else:
                    print("   ⚠️ No mask area found, returning original image")
            else:
                print("   ⚠️ No mask provided, returning original image")

            return result

        except Exception as e:
            print(f"❌ Cropped image extraction failed: {e}")
            import traceback
            traceback.print_exc()
            # Return original result on error
            return result

    def _strip_reference_inset_tags(self, result: Dict[str, Any], parameters: Dict[str, Any]) -> Dict[str, Any]:  # noqa: C901
        """생성 완료 후 **이 코드가 넣은** 인셋 태그를 걷는다(사용자 지시 2026-10-18).

        - 요청 파라미터의 `input` - 히스토리의 생성 정보(Enhance · Outpainting 이 통째로 복사한다)
        - 결과 그림의 PNG 글 청크: `Comment`(JSON 의 prompt · v4_prompt.caption.base_caption) · `Description`
        - 알파에 숨은 생성 정보 사본(스텔스 - 알파가 254 · 255 뿐일 때) - 거기에도 태그가 남으므로 알파를 뗀다.
          진짜 투명한 그림(투명 배경)은 그대로 둔다.
        실패해도 결과는 그대로 돌려준다(만든 그림을 잃지 않는다). 표식은 결과가 실패여도 걷는다.
        """
        tags = {str(tag).strip().lower() for tag in (parameters.pop('_reference_inset_injected_tags', None) or [])
                if str(tag).strip()}
        if not tags:
            return result

        def clean(text: Any) -> Any:
            if not isinstance(text, str) or not text:
                return text
            parts = text.split(',')
            kept = [part for part in parts if part.strip().lower() not in tags]
            if len(kept) == len(parts):
                return text
            return ','.join(kept).lstrip(' ,\n\t')

        if isinstance(parameters.get('input'), str):
            parameters['input'] = clean(parameters['input'])
        # '인셋 태그를 넣어라' 표식도 걷는다 - 이 생성 정보를 복사하는 후처리(Enhance 등)가 다시 넣지 않게(Codex 리뷰).
        parameters.pop('reference_inset_tag_required', None)
        parameters.pop('reference_inset_vertical', None)
        if not (isinstance(result, dict) and result.get('status') == 'success'):
            return result
        try:
            raw = result.get('raw_bytes') or result.get('image_bytes')
            if isinstance(raw, (bytes, bytearray)) and bytes(raw).startswith(b'\x89PNG'):
                source = Image.open(io.BytesIO(bytes(raw)))
                source.load()
            else:
                source = result.get('image')
            if source is None:
                return result
            info = dict(getattr(source, 'info', {}) or {})
            if not info.get('Comment') and source.mode == 'RGBA':
                # 생성 정보가 알파의 숨은 사본에만 있다 - 먼저 읽어 글 청크로 옮긴다. 안 그러면 알파를 떼며 통째로 잃는다
                # (Codex 리뷰). NAI 의 숨은 사본은 같은 글 청크들을 담은 JSON 이다.
                try:
                    from utils.image_info import ImageMetadataExtractor

                    stealth = ImageMetadataExtractor._read_stealth_pnginfo(source)
                    hidden = json.loads(stealth) if stealth else None
                    if isinstance(hidden, dict):
                        for key, value in hidden.items():
                            if isinstance(value, dict):          # Comment 가 글이 아니라 객체로 든 사본도 있다
                                value = json.dumps(value, ensure_ascii=False)
                            if key not in info and isinstance(value, str):
                                info[key] = value
                except Exception as exc:   # noqa: BLE001 - 못 읽으면 알파를 떼지 않는다(아래)
                    print(f"[inset] stealth metadata read failed: {ascii(exc)}", flush=True)
            pnginfo = PngInfo()
            _chunk_texts: Dict[str, str] = {}
            for key in ("Title", "Description", "Software", "Source", "Comment", "Generation time", "Author"):
                value = info.get(key)
                if isinstance(value, bytes):
                    value = value.decode('utf-8', errors='ignore')
                if not isinstance(value, str) or not value:
                    continue
                if key == 'Description':
                    value = clean(value)
                elif key == 'Comment':
                    try:
                        payload = json.loads(value)
                        if isinstance(payload, dict):
                            if isinstance(payload.get('prompt'), str):
                                payload['prompt'] = clean(payload['prompt'])
                            for block in ('v4_prompt',):
                                caption = ((payload.get(block) or {}).get('caption') or {})
                                if isinstance(caption.get('base_caption'), str):
                                    caption['base_caption'] = clean(caption['base_caption'])
                            value = json.dumps(payload, ensure_ascii=False)
                    except (TypeError, ValueError):
                        value = clean(value)
                pnginfo.add_text(key, value)
                _chunk_texts[key] = value
            image = source
            if image.mode == 'RGBA':
                low, _high = image.getchannel('A').getextrema()
                # 알파가 숨은 생성 정보 사본뿐이면 **걷은 내용으로 다시 심는다**(사용자 지시 2026-10-18). 클립보드로 복사하면
                # 글 청크는 버려지고 알파만 남는다 - 사본을 떼면 붙여넣은 그림의 프롬프트를 못 읽는다. 진짜 투명한 그림은
                # 알파를 건드리지 않는다. 걷은 정보를 글 청크로 옮기지 못했으면(Comment 없음) 그대로 둔다.
                if low >= 254 and info.get('Comment'):
                    image = _embed_stealth_pnginfo(image, _chunk_texts)
            elif image.mode not in ('RGB', 'RGBA'):
                image = image.convert('RGB')
            buffer = io.BytesIO()
            image.save(buffer, format='PNG', pnginfo=pnginfo)
            cleaned_bytes = buffer.getvalue()
            final_image = Image.open(io.BytesIO(cleaned_bytes))
            final_image.load()
            result['image'] = final_image
            result['image_bytes'] = cleaned_bytes
            result['raw_bytes'] = cleaned_bytes
            print(f"[inset] removed injected tags from the result: {sorted(tags)}", flush=True)
        except Exception as exc:   # noqa: BLE001 - 태그를 못 걷어도 만든 그림은 돌려준다
            print(f"[inset] tag cleanup failed: {ascii(exc)}", flush=True)
        return result

    def _reference_inset_upscale_to_1mp(self, image: Image.Image, parameters: Dict[str, Any]) -> Image.Image:
        """칸을 빼고 남긴 그림을 NovelAI 업스케일(서버 배율 - 실측 2배)에 보내고 **1MP 넓이로** 줄인다(사용자 지시 2026-10-18).

        Anlas 가 든다. 실패하면 자른 그림을 그대로 돌려준다(만든 그림을 잃지 않는다). 메타데이터는 부르는 쪽이 다시 싣는다.
        """
        try:
            buffer = io.BytesIO()
            image.save(buffer, format='PNG')
            # 사용자가 **지목한 계정**이 있으면 그 계정으로(Result 의 Upscale 과 같은 규칙 - Codex 리뷰). 없으면 기본(메인).
            token = None
            try:
                from core.nai_account_service import NaiAccountService

                accounts = NaiAccountService(self.app_context)
                forced = accounts.forced_account()
                if forced:
                    token = next((tok for account_id, tok in accounts.active_accounts() if account_id == forced), None)
            except Exception as exc:   # noqa: BLE001 - 계정 하나 때문에 업스케일이 죽으면 안 된다
                print(f"[inset] auto upscale account pick failed: {ascii(exc)}", flush=True)
            upscaled = self.upscale_NAI(None, token=token, raw_bytes=buffer.getvalue(), model_key=parameters.get('model'))
            big = upscaled.get('image') if isinstance(upscaled, dict) and upscaled.get('status') == 'success' else None
            if big is None:
                print(f"[inset] auto upscale failed: {ascii((upscaled or {}).get('message'))}", flush=True)
                return image
            limit = 1024 * 1024
            width, height = big.size
            if width * height > limit:
                scale = (limit / float(width * height)) ** 0.5
                big = big.resize((max(1, int(width * scale)), max(1, int(height * scale))), Image.Resampling.LANCZOS)
            if big.mode not in ('RGB', 'RGBA'):
                big = big.convert('RGB')
            print(f"[inset] auto upscaled {image.size[0]}x{image.size[1]} -> {width}x{height} -> "
                  f"{big.size[0]}x{big.size[1]}", flush=True)
            return big
        except Exception as exc:   # noqa: BLE001 - 업스케일 실패가 만든 그림을 버리게 하면 안 된다
            print(f"[inset] auto upscale failed: {ascii(exc)}", flush=True)
            return image

    def _blend_inpaint_result_over_original(self, result: Dict[str, Any], parameters: Dict[str, Any]) -> Dict[str, Any]:
        """Inpaint 'add original image = 공홈' - NAI 가 원본을 안 덮고 준 그림을 **보낸 원본 위에** 붙인다.

        NAI 웹이 브라우저에서 하는 것과 같은 순서다(utils/inpaint_local_blend.py: 1/8 마스크 4칸 넓힘 -> 8배 ->
        상자 블러 20 두 번 -> 알파). 마스크는 **보낸 것과 같은 칸**을 쓴다. NAI 메타데이터(tEXt · 알파의 스텔스
        사본)는 받은 그림 것을 그대로 싣는다.

        ⚠️ 붙이는 짝은 **표식에 든 것** = NAI 가 실제로 받은 그림 · 마스크다(최종 payload 에서 떠 둔다 - Custom JSON 이
           둘을 바꿨어도 같은 짝). 표식은 쓰고 나면 걷고, 호출이 끝나면 call_generation_api 가 한 번 더 걷는다.
        ⚠️ 텍스트 청크는 이름 그대로 **전부** 옮기고 dpi 도 싣는다 - 자르기용 목록은 ``Generation_time`` 을 빠뜨린다.
        ⚠️ 붙이기가 실패하면 받은 그림(원본을 안 덮은 것)을 그대로 돌려주고 결과에 사유를 남긴다 - 만든 그림을
           버리지 않는다.
        """
        mark = parameters.pop(nai_inpaint_request_options.LOCAL_BLEND_MARK, None)
        try:
            from utils.inpaint_local_blend import blend_over_original

            generated = result.get('image')
            if generated is None:
                raise ValueError("the result has no image")
            sent, mask = nai_inpaint_request_options.sent_pair(mark)
            blended = blend_over_original(generated, sent, mask)
            save_kwargs: Dict[str, Any] = {}
            pnginfo = self._pnginfo_with_every_text_chunk(generated, parameters)
            if pnginfo is not None:
                save_kwargs['pnginfo'] = pnginfo
            dpi = (getattr(generated, 'info', None) or {}).get('dpi')
            if isinstance(dpi, (tuple, list)) and len(dpi) == 2:
                save_kwargs['dpi'] = tuple(dpi)
            buffer = io.BytesIO()
            blended.save(buffer, format='PNG', **save_kwargs)
            blended_bytes = buffer.getvalue()
            final_image = Image.open(io.BytesIO(blended_bytes))
            final_image.load()
            result['image'] = final_image
            result['image_bytes'] = blended_bytes
            result['raw_bytes'] = blended_bytes
            print(f"[inpaint] result blended over the original: {final_image.size[0]}x{final_image.size[1]}", flush=True)
            return result
        except Exception as exc:   # noqa: BLE001 - 붙이기 실패가 만든 그림을 버리게 하면 안 된다
            reason = str(exc) or type(exc).__name__      # 글이 빈 예외(MemoryError 등)도 사유를 남긴다 - 러너가 이것으로 알린다
            print(f"[inpaint] local blend failed - returning the image as NAI sent it: {reason}", flush=True)
            result['naia_inpaint_blend_error'] = reason
            return result

    def _pnginfo_with_every_text_chunk(self, source_image: Image.Image, parameters: Dict[str, Any]) -> "PngInfo | None":
        """받은 PNG 의 텍스트 청크를 **이름 그대로 전부** 옮긴다 - 같은 크기로 다시 저장할 때(인페인트 붙이기).

        자르기용 ``_build_nai_pnginfo_for_cropped_image`` 는 정해 둔 이름만 옮겨 NAI 의 ``Generation_time`` 이 빠진다
        (Codex 리뷰 2026-12-02). PNG 가 아니거나 NAI 청크가 없으면 그 함수로 떨어진다(생성 정보로 최소한을 만든다).
        """
        texts = getattr(source_image, 'text', None)
        if not isinstance(texts, dict) or not (texts.get('Software') and texts.get('Comment')):
            return self._build_nai_pnginfo_for_cropped_image(source_image, parameters)
        pnginfo = PngInfo()
        for key, value in texts.items():
            if isinstance(value, bytes):
                value = value.decode('utf-8', errors='ignore')
            if isinstance(key, str) and isinstance(value, str):
                pnginfo.add_text(key, value)
        return pnginfo

    def _crop_reference_inset_result(self, result: Dict[str, Any], parameters: Dict[str, Any]) -> Dict[str, Any]:
        """레퍼런스 인셋으로 만든 결과에서 **인셋 칸(과 칸 테두리)을 잘라 내고** 그린 부분만 남긴다.

        NAI 메타데이터(tEXt)는 잘라 낸 그림에 다시 싣는다 - PNG Info · Enhance · 히스토리가 그대로 알아본다
        (알파 채널의 스텔스 사본은 자르면서 사라진다). 요청 파라미터는 건드리지 않는다: 이것은 여전히 인셋
        생성이고, 이어가기는 핀에서 캔버스를 다시 읽는다. 실패하면 원본 결과를 그대로 돌려준다.

        ⚠️ **그 캔버스를 실제로 보낸 요청에서만** 자른다(`_reference_inset_crop_canvas` = 보낸 캔버스의 지문).
           Result 의 Enhance · Upscale 은 원본 결과의 생성 정보를 통째로 복사해 새 요청을 만든다 - 표식만 보고
           자르면 다듬어진 그림의 왼쪽을 한 번 더 잘라 낸다(사용자 제보 2026-10-09). 파생 요청은 그림을 바꿔
           싣거나 아예 안 싣기 때문에 지문이 안 맞는다. 표식은 쓰고 나면 요청에서 걷는다.
        """
        divider = int(parameters.pop('_reference_inset_crop_left', 0) or 0)
        expected = str(parameters.pop('_reference_inset_crop_canvas', '') or '')
        # 생성 후 자동 업스케일(사용자 지시 2026-10-18) - 아래 지문이 맞아 **실제로 자른 결과**에만 건다.
        auto_upscale = bool(parameters.pop('_reference_inset_auto_upscale', False))
        # 상하 모드면 칸이 **위**다 - 돌려 눕혀서 같은 길(왼쪽 자르기)로 자르고 다시 세운다.
        vertical = str(parameters.pop('_reference_inset_crop_axis', '') or '') == 'y'
        try:
            import hashlib

            from utils.reference_inpaint_preprocess import reference_inset_result_crop_box

            generated = result.get('image')
            if generated is None:
                return result
            sent = parameters.get('image_bytes')
            if (not expected or not isinstance(sent, (bytes, bytearray))
                    or hashlib.sha1(bytes(sent)).hexdigest()[:16] != expected):
                return result                      # 인셋 캔버스를 보낸 요청이 아니다(Enhance 등) - 자르지 않는다
            work = generated.transpose(Image.Transpose.TRANSPOSE) if vertical else generated
            box = reference_inset_result_crop_box(work, divider)
            if divider <= 0 or box[2] - box[0] < 64:
                return result                      # 남길 것이 없다 - 자르지 않는다
            cropped = work.crop(box)
            if vertical:
                cropped = cropped.transpose(Image.Transpose.TRANSPOSE)
            if cropped.mode not in ('RGB', 'RGBA'):
                cropped = cropped.convert('RGB')
            if auto_upscale:
                cropped = self._reference_inset_upscale_to_1mp(cropped, parameters)
            pnginfo = self._build_nai_pnginfo_for_cropped_image(generated, parameters)
            buffer = io.BytesIO()
            if pnginfo is not None:
                cropped.save(buffer, format='PNG', pnginfo=pnginfo)
            else:
                cropped.save(buffer, format='PNG')
            cropped_bytes = buffer.getvalue()
            final_image = Image.open(io.BytesIO(cropped_bytes))
            final_image.load()
            result['image'] = final_image
            result['image_bytes'] = cropped_bytes
            result['raw_bytes'] = cropped_bytes
            print(f"[inset] result cropped to the drawn area: {final_image.size[0]}x{final_image.size[1]}", flush=True)
            return result
        except Exception as exc:   # noqa: BLE001 - 자르기 실패가 만든 그림을 버리게 하면 안 된다
            print(f"[inset] result crop failed: {exc}", flush=True)
            return result

    # Enhance-ready crop 상수:
    # - CROP_MARGIN_PX: 마스크 bbox 안쪽으로 더 깎아낼 픽셀 (seam 에지 artifact 제거)
    # - ENHANCE_TARGET_PIXELS: 최종 Enhance 결과가 도달할 목표 면적 (NAI 저가격 티어 상한)
    # - ENHANCE_UPSCALE_FACTOR: Enhance의 x1.5 기본 배율. pre-upscale 목표 면적 역산에 사용.
    # - CROP_PRIMARY_ALIGN: 128 — ceiling(W·1.5/64)·64 보정이 W/H에 비대칭으로 걸려
    #   아스펙트가 뒤틀리는 것을 막기 위한 alignment. 128k × 1.5 = 192k = 64·3k 로
    #   정확히 떨어지므로 업스케일 후 아스펙트가 완벽히 보존된다.
    # - CROP_FALLBACK_ALIGN: 64 — 마스크가 너무 작아 128-align 불가할 때 폴백.
    CROP_MARGIN_PX = 12
    ENHANCE_TARGET_PIXELS = 1_048_576
    ENHANCE_UPSCALE_FACTOR = 1.5
    CROP_PRIMARY_ALIGN = 128
    CROP_FALLBACK_ALIGN = 64

    def _compute_enhance_ready_crop_box(
        self,
        mask_bbox: tuple,
        image_size: tuple,
    ) -> tuple:
        """마스크 bbox를 Enhance 친화적 crop box로 변환.

        단계:
        1. 마스크 bbox를 `CROP_MARGIN_PX` 만큼 안쪽으로 트림 — inpaint seam 전이
           픽셀이 crop 에지에 노출되지 않게 한다.
        2. 트림된 bbox 안에 내접하는 128-align(W, H) 중, pre-upscale 목표 면적
           `ENHANCE_TARGET_PIXELS / factor²` 에 가장 가깝고 bbox 아스펙트를 보존하는
           치수를 선택한다.
        3. 마스크 중심에 센터링하고 이미지 경계로 클램프한다. **픽셀 리샘플 없음.**

        128-align를 쓰는 이유: Enhance의 `math.ceil(dim * 1.5 / 64) * 64` 는 올림이므로
        W/H가 64-align 이지만 128-align가 아니면 올림 보정량이 W와 H에 서로 다르게
        걸려 결과 아스펙트가 원본과 미세하게 달라진다. 128 배수는 × 1.5 결과가 정확히
        64-align 이라 보정이 아예 발생하지 않는다.
        """
        x_min, y_min, x_max, y_max = mask_bbox
        img_w, img_h = image_size
        margin = self.CROP_MARGIN_PX

        # 1. Margin 트림 (seam 에지 제거)
        x0 = max(0, x_min + margin)
        y0 = max(0, y_min + margin)
        x1 = min(img_w - 1, x_max - margin)
        y1 = min(img_h - 1, y_max - margin)
        if x1 <= x0 or y1 <= y0:
            # margin이 bbox를 붕괴시킨 경우 원본 bbox로 폴백
            x0, y0, x1, y1 = x_min, y_min, x_max, y_max

        bbox_w = x1 - x0 + 1
        bbox_h = y1 - y0 + 1

        # 2. Pre-upscale 목표 면적
        target_area = self.ENHANCE_TARGET_PIXELS / (self.ENHANCE_UPSCALE_FACTOR ** 2)

        # 3. 128-align 과 64-align 후보를 모두 계산하고 총 distortion이 작은 쪽을 선택.
        #    - 128-align: upscale이 정확히 clean 하지만 grid가 거칠어 작은 bbox에서는
        #      bbox aspect 보존이 어려움.
        #    - 64-align: grid가 조밀해 bbox aspect에 더 가깝지만 x1.5 업스케일에서
        #      ceiling 보정이 W/H에 비대칭으로 걸려 약간의 aspect shift 가능.
        #    총 distortion = |crop_ar - bbox_ar| + |upscale_ar - crop_ar|
        bbox_aspect = bbox_w / max(1, bbox_h)

        candidates = []
        if bbox_w >= self.CROP_PRIMARY_ALIGN and bbox_h >= self.CROP_PRIMARY_ALIGN:
            candidates.append(self._find_aligned_crop_size(
                bbox_w, bbox_h, target_area, self.CROP_PRIMARY_ALIGN))
        candidates.append(self._find_aligned_crop_size(
            bbox_w, bbox_h, target_area, self.CROP_FALLBACK_ALIGN))

        best_crop = candidates[0]
        best_total_distortion = float('inf')
        for w, h in candidates:
            crop_ar = w / max(1, h)
            crop_ar_err = abs(crop_ar - bbox_aspect) / max(0.01, bbox_aspect)
            up_w = math.ceil(w * self.ENHANCE_UPSCALE_FACTOR / 64) * 64
            up_h = math.ceil(h * self.ENHANCE_UPSCALE_FACTOR / 64) * 64
            up_ar = up_w / max(1, up_h)
            up_ar_err = abs(up_ar - crop_ar) / max(0.01, crop_ar)
            total = crop_ar_err + up_ar_err
            # 동률/근소차에서는 primary (128-align, 먼저 추가된 쪽) 우선
            if total < best_total_distortion - 1e-9:
                best_total_distortion = total
                best_crop = (w, h)

        target_w, target_h = best_crop

        # 4. 마스크 중심에 센터링 후 이미지 경계 클램프
        mask_cx = (x_min + x_max + 1) // 2
        mask_cy = (y_min + y_max + 1) // 2
        crop_x = max(0, min(img_w - target_w, mask_cx - target_w // 2))
        crop_y = max(0, min(img_h - target_h, mask_cy - target_h // 2))

        return (crop_x, crop_y, crop_x + target_w, crop_y + target_h)

    def _find_aligned_crop_size(
        self,
        bbox_w: int,
        bbox_h: int,
        target_area: float,
        align: int,
    ) -> tuple:
        """bbox 안에 들어가는 align-배수 (W, H) 중 아스펙트 보존하며 target_area에
        가장 가까운 치수를 선택.

        전략: H를 `[align, max_h_aligned]` 전체에서 align 스텝 단위로 dense
        enumeration, 각 H에 대해 ideal_w 주변 ±1 align 스텝 + 경계값을 W 후보로 시도.
        각 (W, H) 에 대해
            score = |area/target - 1|  +  2 × |(W/H) / aspect - 1|
        를 계산하고 최소 score 조합을 선택. aspect 가중치를 면적보다 크게 두어
        업스케일 후 stretching이 최소화되도록 한다.

        H 후보를 전체 범위에서 enumerate하는 이유: tall/narrow bbox에서는 ideal_h가
        max_h 바깥으로 clamp되면서 ±2 국소 탐색이 의미 있는 중간 후보를 놓친다.
        align 스텝 기준 ~12개 이하의 후보라 exhaustive 탐색 비용도 무시 가능.
        """
        aspect = bbox_w / max(1, bbox_h)

        max_w_aligned = max(align, (bbox_w // align) * align)
        max_h_aligned = max(align, (bbox_h // align) * align)

        # H 후보: align 배수의 전체 범위 [align, max_h_aligned].
        # tall/narrow bbox (이상 h가 max_h로 clamp되는 경우)에서도 중간 h 값들을
        # 놓치지 않으려면 dense enumeration이 필수.
        h_candidates = list(range(align, max_h_aligned + align, align))
        if not h_candidates:
            h_candidates = [align]

        best = None
        best_score = float('inf')

        for h in h_candidates:
            if h > max_h_aligned or h < align:
                continue

            ideal_w = aspect * h
            ideal_w_steps = max(1, round(ideal_w / align))
            # W 후보: ideal 주변 ±1 + 경계값. dense enumeration은 과한 비용 없이
            # align-반올림 오차를 흡수.
            w_candidates = set()
            for delta in (-1, 0, 1):
                w_candidates.add(max(align, (ideal_w_steps + delta) * align))
            w_candidates.add(align)
            w_candidates.add(max_w_aligned)

            for w in w_candidates:
                w = min(w, max_w_aligned)
                if w < align:
                    continue

                area = w * h
                got_aspect = w / h
                area_err = abs(area - target_area) / target_area
                aspect_err = abs(got_aspect - aspect) / max(0.01, aspect)
                score = area_err + 2.0 * aspect_err

                if score < best_score:
                    best_score = score
                    best = (w, h)

        if best is None:
            best = (max_w_aligned, max_h_aligned)

        return best

    def _build_nai_pnginfo_for_cropped_image(
        self,
        source_image: Image.Image,
        parameters: Dict[str, Any],
    ) -> "PngInfo | None":
        """크롭된 이미지에 NAI tEXt 청크를 재주입하기 위한 PngInfo를 구성.

        1순위: 원본 생성 이미지의 `info` dict에 남아 있는 tEXt 청크를 그대로 복사.
        2순위(폴백): Comment/Software가 비어 있으면 parameters로부터 최소한의 NAI 메타데이터를 합성.
        `exif` 키는 의도적으로 제외하여 실제 EXIF는 붙지 않도록 한다.
        """
        try:
            pnginfo = PngInfo()
            source_info = getattr(source_image, 'info', {}) or {}

            preserved_keys = (
                "Title",
                "Description",
                "Software",
                "Source",
                "Comment",
                "Generation time",
                "Author",
            )
            added_any = False
            for key in preserved_keys:
                value = source_info.get(key)
                if isinstance(value, bytes):
                    value = value.decode('utf-8', errors='ignore')
                if isinstance(value, str) and value:
                    pnginfo.add_text(key, value)
                    added_any = True

            has_core_nai = bool(source_info.get("Software")) and bool(source_info.get("Comment"))
            if not has_core_nai:
                comment_payload: Dict[str, Any] = {
                    "prompt": parameters.get('input', '') or '',
                    "uc": parameters.get('negative_prompt', '') or '',
                }
                for src_key, dst_key in (
                    ('steps', 'steps'),
                    ('scale', 'scale'),
                    ('seed', 'seed'),
                    ('sampler', 'sampler'),
                    ('noise_schedule', 'noise_schedule'),
                    ('cfg_rescale', 'cfg_rescale'),
                    ('sm', 'sm'),
                    ('sm_dyn', 'sm_dyn'),
                ):
                    if src_key in parameters and parameters[src_key] is not None:
                        comment_payload[dst_key] = parameters[src_key]

                try:
                    comment_json = json.dumps(comment_payload, ensure_ascii=False)
                except Exception:
                    comment_json = None

                if not source_info.get("Software"):
                    pnginfo.add_text("Software", "NovelAI")
                    added_any = True
                if not source_info.get("Description"):
                    description_text = parameters.get('input', '') or ''
                    if description_text:
                        pnginfo.add_text("Description", description_text)
                        added_any = True
                if not source_info.get("Comment") and comment_json:
                    pnginfo.add_text("Comment", comment_json)
                    added_any = True

            return pnginfo if added_any else None
        except Exception as e:
            print(f"⚠️ Cropped image PngInfo 구성 실패: {e}")
            return None

    def _single_pass_outpainting(self, parameters: Dict[str, Any]) -> Dict[str, Any]:
        """
        단일 패스 Auto-Outpainting을 수행합니다.
        원본 이미지를 직접 캔버스에 배치하고, 마스크를 자동 생성하여 인페인트 요청합니다.

        Args:
            parameters: 생성 파라미터 (image_bytes 포함)

        Returns:
            아웃페인팅 결과 또는 에러
        """
        DEBUG_OUTPAINTING = False

        try:
            # 1. 원본 이미지 로드
            print("🎨 [Outpainting] Step 1: 원본 이미지 로드...")
            source_image = Image.open(io.BytesIO(parameters['image_bytes']))
            src_w, src_h = source_image.size
            print(f"   ✅ 원본 이미지: {src_w}x{src_h}")

            if DEBUG_OUTPAINTING:
                source_image.show()  # DEBUG: 원본 이미지

            # OutpaintWindow에서 미리 준비된 캔버스/마스크가 있는 경우 직접 사용
            if parameters.get('outpaint_canvas_bytes') and parameters.get('outpaint_mask_bytes'):
                print("🎨 [Outpainting] OutpaintWindow 데이터 사용...")
                canvas_bytes = parameters['outpaint_canvas_bytes']
                mask_bytes = parameters['outpaint_mask_bytes']
                canvas_width = parameters.get('outpaint_canvas_width', 1216)
                canvas_height = parameters.get('outpaint_canvas_height', 832)

                if DEBUG_OUTPAINTING:
                    Image.open(io.BytesIO(canvas_bytes)).show()  # DEBUG: 캔버스
                    Image.open(io.BytesIO(mask_bytes)).show()  # DEBUG: 마스크
            else:
                # 2. 기본 캔버스 생성 (가로 이미지 → 1:1, 세로/정사각 → 3:2)
                print("🎨 [Outpainting] Step 2: 캔버스 생성...")
                if src_w > src_h:
                    canvas_width = 1024
                    canvas_height = 1024
                else:
                    canvas_width = 1216
                    canvas_height = 832

                # 이미지를 캔버스에 맞게 스케일 (fit)
                fit_ratio = min(canvas_width / src_w, canvas_height / src_h)
                if fit_ratio < 1.0 or fit_ratio > 1.0:
                    new_w = int(src_w * fit_ratio)
                    new_h = int(src_h * fit_ratio)
                    # 8의 배수로 정렬
                    new_w = max(8, (new_w // 8) * 8)
                    new_h = max(8, (new_h // 8) * 8)
                    source_image = source_image.resize((new_w, new_h), Image.LANCZOS)
                    src_w, src_h = new_w, new_h
                    print(f"   ✅ 이미지 캔버스 맞춤: {new_w}x{new_h} (ratio={fit_ratio:.2f})")

                canvas = Image.new('RGB', (canvas_width, canvas_height), (255, 255, 255))

                # 8px 그리드에 맞춰 중앙 배치
                x_offset = ((canvas_width - src_w) // 2 // 8) * 8
                y_offset = ((canvas_height - src_h) // 2 // 8) * 8

                if source_image.mode == 'RGBA':
                    canvas.paste(source_image, (x_offset, y_offset), source_image)
                else:
                    canvas.paste(source_image, (x_offset, y_offset))

                print(f"   ✅ 캔버스: {canvas_width}x{canvas_height}, 이미지 위치: ({x_offset}, {y_offset})")

                if DEBUG_OUTPAINTING:
                    canvas.show()  # DEBUG: 캔버스 + 이미지

                # 3. 마스크 자동 생성
                print("🎨 [Outpainting] Step 3: 마스크 생성...")
                mask_array = np.full((canvas_height, canvas_width), 255, dtype=np.uint8)
                # 이미지 영역을 검정(보존)으로 설정
                mask_array[y_offset:y_offset + src_h, x_offset:x_offset + src_w] = 0

                # 경계 블렌딩 보더 (이미지 가장자리 8px를 마스크에 포함)
                border = 8
                if src_h > border * 2 and src_w > border * 2:
                    # 상단 가장자리
                    mask_array[y_offset:y_offset + border, x_offset:x_offset + src_w] = 255
                    # 하단 가장자리
                    mask_array[y_offset + src_h - border:y_offset + src_h, x_offset:x_offset + src_w] = 255
                    # 좌측 가장자리
                    mask_array[y_offset:y_offset + src_h, x_offset:x_offset + border] = 255
                    # 우측 가장자리
                    mask_array[y_offset:y_offset + src_h, x_offset + src_w - border:x_offset + src_w] = 255

                mask_full = Image.fromarray(mask_array, mode='L')

                if DEBUG_OUTPAINTING:
                    mask_full.show()  # DEBUG: 풀사이즈 마스크

                # NAI용 1/8 축소 마스크 생성
                api_mode = parameters.get('api_mode', 'NAI')
                if api_mode == "NAI":
                    small_w = canvas_width // 8
                    small_h = canvas_height // 8
                    mask_small = mask_full.resize((small_w, small_h), Image.NEAREST)
                    mask_small_array = np.array(mask_small)
                    mask_small_array = np.where(mask_small_array > 127, 255, 0).astype(np.uint8)

                    # Dilation으로 마진 확장 (블렌딩 개선)
                    margin = 4
                    try:
                        from scipy import ndimage
                        kernel = np.ones((margin * 2 + 1, margin * 2 + 1), dtype=np.uint8)
                        mask_small_array = ndimage.binary_dilation(
                            mask_small_array == 255, kernel
                        ).astype(np.uint8) * 255
                        print(f"   ✅ {margin}px 마진 확장 (scipy)")
                    except ImportError:
                        mask_copy = mask_small_array.copy()
                        for y in range(small_h):
                            for x in range(small_w):
                                if mask_copy[y, x] == 0:
                                    for dy in range(max(0, y - margin), min(small_h, y + margin + 1)):
                                        for dx in range(max(0, x - margin), min(small_w, x + margin + 1)):
                                            if mask_copy[dy, dx] == 255:
                                                mask_small_array[y, x] = 255
                                                break
                                        if mask_small_array[y, x] == 255:
                                            break
                        print(f"   ✅ {margin}px 마진 확장 (numpy)")

                    mask_to_encode = Image.fromarray(mask_small_array, mode='L')
                else:
                    # WebUI/ComfyUI는 풀사이즈 마스크 사용
                    mask_to_encode = mask_full

                # 마스크를 PNG 바이트로 변환
                mask_byte_arr = io.BytesIO()
                mask_to_encode.save(mask_byte_arr, format='PNG', compress_level=0, optimize=False)
                mask_bytes = mask_byte_arr.getvalue()

                # 캔버스를 PNG 바이트로 변환
                canvas_byte_arr = io.BytesIO()
                canvas.save(canvas_byte_arr, format='PNG')
                canvas_bytes = canvas_byte_arr.getvalue()

                print(f"   ✅ 마스크 생성 완료: {mask_to_encode.size}, 값: {np.unique(np.array(mask_to_encode))}")

            # 4. 인페인트 파라미터 구성
            print("🎨 [Outpainting] Step 4: 인페인트 파라미터 구성...")
            new_params = parameters.copy()
            new_params['image_bytes'] = canvas_bytes
            new_params['mask_bytes'] = mask_bytes
            new_params['width'] = canvas_width
            new_params['height'] = canvas_height
            new_params['type'] = 'inpaint'

            # strength 기본값 설정
            if 'strength' not in new_params or new_params['strength'] < 0.5:
                new_params['strength'] = 0.7

            # 무한 재귀 방지
            new_params.pop('auto_outpainting', None)
            new_params.pop('outpaint_canvas_bytes', None)
            new_params.pop('outpaint_mask_bytes', None)
            new_params.pop('outpaint_canvas_width', None)
            new_params.pop('outpaint_canvas_height', None)

            print(f"   ✅ 파라미터: {canvas_width}x{canvas_height}, strength={new_params.get('strength')}")

            # 5. API 호출
            print("🎨 [Outpainting] Step 5: API 호출...")
            result = self.call_generation_api(new_params)

            if result and result.get('status') == 'success':
                print("   ✅ Auto-Outpainting 완료!")
                if DEBUG_OUTPAINTING:
                    if 'image' in result and result['image']:
                        result['image'].show()  # DEBUG: 최종 결과
                    elif 'raw_bytes' in result:
                        Image.open(io.BytesIO(result['raw_bytes'])).show()
                return result
            else:
                print("   ❌ Auto-Outpainting 실패")
                return result or {'status': 'error', 'message': 'Auto-outpainting API 호출 실패'}

        except Exception as e:
            print(f"❌ Auto-Outpainting 오류: {e}")
            import traceback
            traceback.print_exc()
            return {'status': 'error', 'message': f'Auto-outpainting 실패: {e}'}

    # ── NAI Upscale ────────────────────────────────────────────────────────
    #
    # ⚠️ **같은 경로에 서로 다른 API 가 둘 있다.**(Swagger 대조 2026-08-27)
    #
    #   구형  `api.novelai.net/ai/upscale`   (NovelAI Primary API)
    #         AiUpscaleImageRequest = {image, width, height, scale(2|4)}
    #   신형  `image.novelai.net/ai/upscale` (Omegalaser API) <- 공식 사이트가 쓰는 것
    #         image.UpscaleRequest = {image, model, declared_blur_sigma?}
    #         "NovelAI's **standalone upscaler**"
    #
    # 신형에는 width/height/scale 이 **아예 없고** 대신 `model` 이 있다. 사용자 제보:
    # 같은 그림이 공식 사이트에서 1 Anlas, NAIA 에서 7 Anlas 였다 - NAIA 만 구형
    # 스키마를 구형 호스트로 보내고 있었다(2026-07 `229f558d` 은 공지가 `/user/*`
    # 만 다뤄서 여기를 일부러 안 옮겼다. 근거가 바뀌었다).
    #
    # ⚠️ 배율은 이제 **서버가 정한다**(신형에 scale 이 없다). 부르는 쪽은 돌아온
    #    크기를 그대로 쓴다 - 어디서도 ×2 를 가정하지 않는다.
    NAI_UPSCALE_URL = "https://image.novelai.net/ai/upscale"
    NAI_UPSCALE_LEGACY_URL = "https://api.novelai.net/ai/upscale"

    # 신형 업스케일러가 받아 주는 모델 이름. **실측 2026-08-27**:
    #   nai-diffusion-5-full     200
    #   nai-diffusion-5-curated  200
    #   nai-diffusion-4-5-full   400 "doesn't support standalone upscaling"
    #   nai-diffusion-4-full     400 (동일)   ·  nai-diffusion-3  400 (동일)
    NAI_UPSCALE_MODELS = ("nai-diffusion-5-full", "nai-diffusion-5-curated")

    def _nai_upscale_model_name(self, model_key: Any = None) -> str:
        """신형 업스케일에 실을 모델 이름.

        ⚠️ **원본이 무엇으로 생성됐는지는 상관없다.** 업스케일러는 올려 보낸 픽셀만
           본다 - `model` 은 "어느 업스케일러를 쓸 것인가" 를 고르는 값이고, 그걸
           가진 것은 V5 계열뿐이다. 그래서 4.5 로 만든 그림도 V5 이름으로 올린다.
           지금 세션 모델을 그대로 실으면 4.5 사용자는 400 을 맞고 구형으로 물러나
           **7배를 계속 낸다**(실측: 같은 그림 신형 1 Anlas vs 구형 7 Anlas).
        """
        try:
            from core.nai_model_contract import resolve_nai_model_for_context

            key = model_key or self.app_context._current_model_key()
            current = str(resolve_nai_model_for_context(self.app_context, key).api_model or "")
        except Exception:   # noqa: BLE001 - 이름 하나 때문에 업스케일이 죽으면 안 된다
            current = ""
        # 지금 모델이 이미 업스케일러를 가졌으면 그대로 쓰고, 아니면 기본값.
        return current if current in self.NAI_UPSCALE_MODELS else self.NAI_UPSCALE_MODELS[0]

    @generation_operation
    def _post_nai_upscale(self, image_b64: str, width: int, height: int,
                          token: str, model_key: Any = None):
        """신형으로 먼저 보내고, 거절당하면 구형으로 한 번 물러난다.

        ⚠️ **말없이 물러나지 않는다.** 구형은 같은 그림에 몇 배를 물리므로, 조용히
           폴백하면 사용자는 계속 비싸게 쓰면서 그 사실을 모른다. 어느 길로 갔는지
           호출부에 돌려주고 화면 메시지에 남긴다.
        """
        model = self._nai_upscale_model_name(model_key)
        attempts = [
            ("new", self.NAI_UPSCALE_URL, {"image": image_b64, "model": model}),
            # NAI 가 신형을 거절하면(모델 목록이 바뀌는 등) 여기로 물러난다. 구형은
            # 같은 그림에 7배를 물리므로 **조용히 물러나지 않는다** - 호출부가
            # 어느 길로 갔는지 화면에 적는다.
            ("legacy", self.NAI_UPSCALE_LEGACY_URL,
             {"image": image_b64, "width": width, "height": height, "scale": 2}),
        ]

        last = None
        for index, (route, url, body) in enumerate(attempts):
            with requests.Session() as session:
                response = session.post(url, json=body,
                                        headers={"Authorization": f"Bearer {token}"},
                                        timeout=60)
                session.close()
                if hasattr(session, "adapters"):
                    for adapter in session.adapters.values():
                        if hasattr(adapter, "poolmanager") and adapter.poolmanager:
                            adapter.poolmanager.clear()
            self._cleanup_http_threads()
            last = (route, response)
            if response.status_code in (200, 201):
                return route, response
            # 4xx 면 스키마/모델 문제일 수 있으니 남은 길을 시도한다. 5xx 는 서버
            # 문제라 다시 물어도 같은 답이 오므로 그대로 돌려준다.
            if index + 1 < len(attempts) and 400 <= response.status_code < 500:
                print(f"[upscale] {route} rejected ({response.status_code}) - falling back",
                      flush=True)
                continue
            break
        return last

    @generation_operation
    def upscale_NAI(self, pixmap: Any, token: str = None, raw_bytes: bytes = None,
                    model_key: Any = None) -> Dict[str, Any]:
        """
        NovelAI Upscale API를 사용하여 이미지를 2배 업스케일합니다.

        Args:
            pixmap: PIL Image or legacy image object. Headless callers should
                pass raw_bytes or a PIL Image.
            token: NAI 토큰 (선택적, 제공되지 않으면 context에서 가져옴)
            raw_bytes: 원본 PNG bytes (메타데이터 보존용, 제공 시 pixmap 재인코딩 생략)

        Returns:
            Dict with 'status', 'image' (PIL Image), 'raw_bytes', and 'message'
        """
        import zipfile

        try:
            # 토큰 가져오기
            if not token:
                token = self.app_context.secure_token_manager.get_token('nai_token')
                if not token:
                    return {
                        'status': 'error',
                        'message': 'NAI 토큰이 설정되지 않았습니다.'
                    }

            # Base64 인코딩 (raw_bytes 우선, 없으면 PIL Image만 지원)
            if raw_bytes:
                image_bytes = raw_bytes
            elif isinstance(pixmap, Image.Image):
                image_buffer = io.BytesIO()
                pixmap.save(image_buffer, format="PNG")
                image_bytes = image_buffer.getvalue()
            else:
                return {
                    'status': 'error',
                    'message': 'Upscale requires raw image bytes or a PIL image.'
                }
            img_base64 = base64.b64encode(image_bytes).decode()

            # 원본 이미지 크기
            width_attr = getattr(pixmap, "width", None)
            height_attr = getattr(pixmap, "height", None)
            width = width_attr() if callable(width_attr) else width_attr
            height = height_attr() if callable(height_attr) else height_attr
            if not width or not height:
                with Image.open(io.BytesIO(image_bytes)) as source_image:
                    width, height = source_image.size

            print(f"🔍 NAI Upscale API 호출 중... (원본: {width}x{height})")
            route, response = self._post_nai_upscale(img_base64, width, height, token, model_key)

            if response.status_code not in (200, 201):
                error_msg = f"API 에러 (코드: {response.status_code})"
                try:
                    error_detail = response.json()
                    error_msg = f"{error_msg}: {error_detail.get('message', 'Unknown error')}"
                except:
                    pass
                return {
                    'status': 'error',
                    'message': error_msg
                }

            # 응답이 ZIP 파일 형식
            try:
                zipped = zipfile.ZipFile(io.BytesIO(response.content))
                if not zipped.namelist():
                    return {
                        'status': 'error',
                        'message': '업스케일 결과가 비어있습니다.'
                    }

                # 첫 번째 이미지 추출
                file_info = zipped.infolist()[0]
                image_bytes = zipped.read(file_info)

                upscaled_image = self._image_result_from_bytes(image_bytes)

                if upscaled_image is None:
                    return {
                        'status': 'error',
                        'message': '업스케일된 이미지를 로드할 수 없습니다.'
                    }

                upscaled_width_attr = getattr(upscaled_image, "width", None)
                upscaled_height_attr = getattr(upscaled_image, "height", None)
                upscaled_width = upscaled_width_attr() if callable(upscaled_width_attr) else upscaled_width_attr
                upscaled_height = upscaled_height_attr() if callable(upscaled_height_attr) else upscaled_height_attr

                # ⚠️ 경로는 **이 요청의 지역 값**이다. 인스턴스에 담아 두면 두 탭이
                #    동시에 업스케일할 때 한쪽의 폴백 경고가 다른 쪽에 붙는다
                #    (Codex 리뷰 2026-08-27).
                legacy = route == "legacy"
                print(f"[upscale] ok route={'legacy' if legacy else 'new'} "
                      f"{width}x{height} -> {upscaled_width}x{upscaled_height}", flush=True)

                return {
                    'status': 'success',
                    'image': upscaled_image,
                    'raw_bytes': image_bytes,
                    'upscale_route': 'legacy' if legacy else 'new',
                    # 구형은 같은 그림에 몇 배를 물린다 - 조용히 물러나면 사용자는
                    # 계속 비싸게 쓰면서 그 사실을 모른다. 메시지에 남긴다.
                    'message': (f'이미지가 {upscaled_width}x{upscaled_height}로 업스케일되었습니다.'
                                + (' (구버전 경로로 처리됨 - Anlas 가 더 소모됩니다)' if legacy else ''))
                }

            except zipfile.BadZipFile:
                return {
                    'status': 'error',
                    'message': '업스케일 응답 형식이 올바르지 않습니다.'
                }

        except requests.exceptions.Timeout:
            return {
                'status': 'error',
                'message': 'API 요청 시간 초과 (60초)'
            }
        except requests.exceptions.ConnectionError:
            return {
                'status': 'error',
                'message': '네트워크 연결 오류'
            }
        except Exception as e:
            print(f"❌ 업스케일 실패: {e}")
            import traceback
            traceback.print_exc()
            return {
                'status': 'error',
                'message': f'업스케일 중 오류 발생: {str(e)}'
            }

    def get_anlas(self) -> int:
        """NAI 구독의 Anlas 잔액을 가져옵니다."""
        from core.generation_access_policy import access_policy
        if access_policy(self.app_context).blocked:
            return None
        if self.app_context.current_api_mode != "NAI":
            return None

        try:
            # NAI 토큰 가져오기 - secure_token_manager 사용
            nai_access_token = self.app_context.secure_token_manager.get_token('nai_token')
            if not nai_access_token:
                return None

            # HTTP 세션을 사용하여 연결 정리
            # NAI 서버 이전 공지(2026-07): /user/subscription 은 image.novelai.net 으로
            # 이전됨(기존 api.novelai.net 경로는 이미 죽음 → Anlas 조회 실패하던 것 수정).
            with requests.Session() as session:
                response = session.get(
                    "https://image.novelai.net/user/subscription",
                    headers={"Authorization": f"Bearer {nai_access_token}"},
                    timeout=3
                )
                # 세션 정리
                session.close()
                if hasattr(session, 'adapters'):
                    for adapter in session.adapters.values():
                        if hasattr(adapter, 'poolmanager') and adapter.poolmanager:
                            adapter.poolmanager.clear()

            # HTTP 스레드 정리
            self._cleanup_http_threads()

            if response.status_code == 200:
                data = response.json()
                training_steps = data.get('trainingStepsLeft', {})
                fixed_steps = int(training_steps.get('fixedTrainingStepsLeft', 0))
                purchased_steps = int(training_steps.get('purchasedTrainingSteps', 0))
                anlas = fixed_steps + purchased_steps
                return anlas

        except Exception as e:
            print(f"⚠️ Anlas 조회 실패: {e}")

        return None

    @generation_operation
    def nai_bg_removal_pil(self, pil_image: Image.Image, save_counter: int, token: str = None) -> Dict[str, Any]:
        """
        NovelAI BG-Removal API를 사용하여 이미지 배경을 제거합니다 (PIL Image 버전).

        Args:
            pil_image: PIL Image 형식의 이미지
            save_counter: 저장 카운터
            token: NAI 토큰 (선택적, 제공되지 않으면 context에서 가져옴)

        Returns:
            Dict with 'status', 'selected_image' (3rd image as PIL Image), and 'message'
        """
        import zipfile
        import io
        import base64

        try:
            # 토큰 가져오기
            if not token:
                token = self.app_context.secure_token_manager.get_token('nai_token')
                if not token:
                    return {
                        'status': 'error',
                        'message': 'NAI 토큰이 설정되지 않았습니다.'
                    }

            # PIL Image를 bytes로 변환
            img_buffer = io.BytesIO()
            pil_image.save(img_buffer, format="PNG")
            image_bytes = img_buffer.getvalue()

            # Base64 인코딩
            img_base64 = base64.b64encode(image_bytes).decode()

            # 원본 이미지 크기
            width, height = pil_image.size

            # API 요청 데이터
            data = {
                "image": img_base64,
                "width": width,
                "height": height,
                "req_type": "bg-removal"
            }

            # API 호출
            # HTTP 세션을 사용하여 연결 정리
            with requests.Session() as session:
                response = session.post(
                    "https://image.novelai.net/ai/augment-image",
                    json=data,
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=120  # 배경 제거는 시간이 더 걸릴 수 있음
                )
                # 세션 정리
                session.close()
                if hasattr(session, 'adapters'):
                    for adapter in session.adapters.values():
                        if hasattr(adapter, 'poolmanager') and adapter.poolmanager:
                            adapter.poolmanager.clear()

            # HTTP 스레드 정리
            self._cleanup_http_threads()

            if response.status_code != 200:
                error_msg = f"API 에러 (코드: {response.status_code})"
                try:
                    error_detail = response.json()
                    error_msg = f"{error_msg}: {error_detail.get('message', 'Unknown error')}"
                except:
                    pass
                return {
                    'status': 'error',
                    'message': error_msg
                }

            # 응답이 ZIP 파일 형식으로 3개 이미지 포함
            try:
                zipped = zipfile.ZipFile(io.BytesIO(response.content))
                file_list = zipped.namelist()

                if not file_list:
                    return {
                        'status': 'error',
                        'message': '배경 제거 결과가 비어있습니다.'
                    }

                # bg_removal 폴더 생성
                save_path = self.app_context.session_save_path / "bg_removal"
                save_path.mkdir(parents=True, exist_ok=True)

                # 모든 이미지 추출 및 저장
                images = []
                image_bytes_list = []
                suffixes = ["_masked", "_generated", "_blend"]

                for idx, file_info in enumerate(zipped.infolist()):
                    img_bytes = zipped.read(file_info)
                    image_bytes_list.append(img_bytes)

                    image_obj = self._image_result_from_bytes(img_bytes)
                    if image_obj is not None:
                        images.append(image_obj)
                        if idx < len(suffixes):
                            filename = f"{save_counter:05d}{suffixes[idx]}.png"
                            filepath = save_path / filename
                            filepath.write_bytes(img_bytes)

                # 3번째 이미지 선택 (인덱스 2)
                selected_image = None
                selected_bytes = None
                if len(images) >= 3:
                    selected_image = images[2]  # 3번째 이미지 (blend)
                    selected_bytes = image_bytes_list[2]
                elif images:
                    # 3개 미만인 경우 마지막 이미지 선택
                    selected_image = images[-1]
                    selected_bytes = image_bytes_list[-1]

                if not selected_image:
                    return {
                        'status': 'error',
                        'message': '배경 제거된 이미지를 로드할 수 없습니다.'
                    }

                return {
                    'status': 'success',
                    'selected_image': selected_image,  # 선택된 3번째 이미지
                    'raw_bytes': selected_bytes,  # 선택된 이미지의 원본 바이트
                    'message': f'배경 제거 완료: {len(images)}개 이미지 생성'
                }

            except zipfile.BadZipFile:
                return {
                    'status': 'error',
                    'message': '배경 제거 응답 형식이 올바르지 않습니다.'
                }

        except requests.exceptions.Timeout:
            return {
                'status': 'error',
                'message': 'API 요청 시간 초과 (120초)'
            }
        except requests.exceptions.ConnectionError:
            return {
                'status': 'error',
                'message': '네트워크 연결 오류'
            }
        except Exception as e:
            return {
                'status': 'error',
                'message': f'배경 제거 중 오류 발생: {str(e)}'
            }

    @generation_operation
    def upscale_NAI_from_inpaint(self, pil_image: Image.Image, target_width: int, target_height: int) -> Dict[str, Any]:
        """
        Inpaint 패널에서 PIL 이미지를 업스케일하고 원본 크기로 리사이징합니다.

        Args:
            pil_image: 업스케일할 PIL 이미지
            target_width: 최종 리사이징할 너비
            target_height: 최종 리사이징할 높이

        Returns:
            Dict with 'status', 'image' (PIL Image), and 'message'
        """
        try:
            # 1. PIL 이미지를 base64로 변환
            buffered = io.BytesIO()
            pil_image.save(buffered, format="PNG")
            image_base64 = base64.b64encode(buffered.getvalue()).decode('utf-8')

            # 2. NAI 토큰 가져오기
            token = self.app_context.secure_token_manager.get_token('nai_token')
            if not token:
                return {
                    'status': 'error',
                    'message': 'NAI 토큰이 없습니다.'
                }

            # 3. NAI Upscale API 호출
            # 디버깅: 원본 이미지 크기 확인
            print(f"🔍 DEBUG - Original image size: {pil_image.width}x{pil_image.height}")
            print(f"🔍 DEBUG - Target upscale size: {pil_image.width * 2}x{pil_image.height * 2}")
            print(f"🔍 DEBUG - Base64 string length: {len(image_base64)}")

            # ⚠️ 배율은 신형에서 서버가 정한다. 이 경로는 어차피 아래에서
            #    `target_width/height` 로 다시 리사이즈하므로 배율에 무관하다.
            route, response = self._post_nai_upscale(
                image_base64, pil_image.width, pil_image.height, token)
            print(f"[upscale] inpaint route={route} status={response.status_code}", flush=True)

            if response.status_code not in (200, 201):
                # 디버깅: 에러 응답 내용 확인
                try:
                    error_content = response.text
                    print(f"🔍 DEBUG - Error response content: {error_content}")

                    # JSON 응답인 경우 파싱 시도
                    try:
                        error_json = response.json()
                        print(f"🔍 DEBUG - Error JSON: {error_json}")
                    except:
                        pass
                except:
                    print(f"🔍 DEBUG - Could not read error response")

                return {
                    'status': 'error',
                    'message': f'API 오류: {response.status_code}\n응답: {response.text[:500] if response.text else "No response text"}'
                }

            # 4. 응답 처리 (ZIP 파일)
            zip_data = io.BytesIO(response.content)
            with zipfile.ZipFile(zip_data, 'r') as zip_file:
                image_data = zip_file.read(zip_file.namelist()[0])

            # 5. 업스케일된 이미지를 PIL로 변환
            upscaled_image = Image.open(io.BytesIO(image_data))

            # 6. 원본 크기로 리사이징 (LANCZOS)
            resized_image = upscaled_image.resize(
                (target_width, target_height),
                Image.Resampling.LANCZOS
            )

            print(f"✅ 업스케일 완료: {pil_image.width}x{pil_image.height} → "
                  f"{upscaled_image.width}x{upscaled_image.height} → "
                  f"{resized_image.width}x{resized_image.height}")

            return {
                'status': 'success',
                'image': resized_image,
                'raw_bytes': image_data,
                'message': '업스케일 성공'
            }

        except requests.exceptions.Timeout:
            return {
                'status': 'error',
                'message': '요청 시간 초과'
            }
        except requests.exceptions.ConnectionError:
            return {
                'status': 'error',
                'message': '네트워크 연결 오류'
            }
        except Exception as e:
            print(f"❌ 업스케일 실패: {e}")
            import traceback
            traceback.print_exc()
            return {
                'status': 'error',
                'message': f'업스케일 중 오류 발생: {str(e)}'
            }
