"""Headless Img2Img/Inpaint module state service.

This keeps Remote Web image-input behavior outside the WebSessionContext
container while preserving the existing context-facing API.
"""

from __future__ import annotations

import base64
import copy
import io
import json
import math
import threading
from typing import Any

from core.headless_image_utils import image_to_png_bytes
from core.nai_model_contract import inpaint_position_policy, nai_key_from_metadata, resolve_nai_model_for_context
from core.resolution_utils import MAX_1MP_PIXELS, MAX_NAI_SOURCE_PIXELS, snap_resolution_to_multiple


class LayerSessionChanged(RuntimeError):
    """레이어를 올리는 사이에 인페인트 세션이 바뀌었다(라우트는 409 로 돌려준다)."""


def _session_position_mode(characters: list[dict[str, Any]] | None) -> str:
    """인페인트 세션을 열 때의 POS 모드. **원본 그림을 따라간다.**

    ``auto``  - 캐릭터는 복원됐는데 좌표가 하나도 없다 = 원본이 공홈 AI's Choice
                (`use_coords: false`)로 나갔다는 뜻이다. 그 그림을 고치는 요청도
                좌표를 안 실어야 배치가 그대로 남는다.
    ``custom`` - 좌표가 하나라도 있으면 사용자가 자리를 정한 그림이다. 캐릭터가
                아예 없을 때도 이쪽이다(알 길이 없고, 예전 기본값이다).

    ⚠️ 좌표의 **유무**로 가른다. 값이 `{0.5, 0.5}` 인지로 가르면 안 된다 - NAI 는
       좌표를 안 쓸 때도 전원에게 그 기본값을 적어 두므로, 진짜로 한가운데를 고른
       사용자와 구분이 안 된다(`utils/image_info` 의 같은 주의).
    """
    if not characters:
        return "custom"
    for character in characters:
        if isinstance(character, dict) and character.get("position"):
            return "custom"
    return "auto"


# 세션을 **갈아 끼우는** 짧은 자리(닫기 · 열기의 마지막 확인과 설치 · 상태와 순번 읽기)를 묶는다.
# ⚠️ 닫기는 이벤트 루프에서, 열기는 워커에서 돈다 - 묶지 않으면 열기가 '그사이 닫혔나' 를 본 직후 닫기가
#    끼어들어, 닫혔다고 알린 세션이 서버에 다시 선다. 상태와 순번을 따로 읽으면 옛 세션에 닫은 뒤의 순번이
#    붙어 화면의 옛것 거르개를 통과한다(Codex 리뷰 2026-11-14). 안에서는 무거운 일을 하지 않는다.
_SESSION_SWAP_LOCK = threading.RLock()


class HeadlessImg2ImgService:
    def __init__(self, context: Any):
        self.context = context

    @staticmethod
    def _image_to_png_bytes(image) -> bytes:
        return image_to_png_bytes(image)

    @staticmethod
    def _image_preview_data_url(image, max_side: int = 1152) -> tuple[str, int, int]:
        """화면에 보여 줄 축소본. **JPEG 다.**

        ⚠️ 예전에는 `PNG optimize=True` 였다. 이건 화면용이지 전송본이 아닌데, 실측
           (832x1216 일러스트급 그림, 640px 축소본):
             PNG optimize=True   50.6 ms / base64 216 KB   <- 예전
             PNG optimize=False  11.6 ms / base64 220 KB
             JPEG q=82            0.5 ms / base64  62 KB
           캔버스를 굴릴 때마다 이걸 다시 만들어 WS 로 보낸다. 100배 느리고 3.5배
           무거운 쪽을 고를 이유가 없다.

        ⚠️ 그리고 **640px 은 너무 작았다.** 캔버스는 이 그림을 뷰어 폭(대략 1150px)에
           맞춰 늘려 그린다 - 2배 확대라 흐릿하게 보였다(사용자 제보 2026-08-26).
           1152 로 올리면 대개 원본 그대로라 줄이는 일조차 없어져 **더 빠르다**:
             960x1088 캔버스 기준  max 640: 15.4 ms / 74 KB / 화면 2.04배 확대
                                  max1152:  2.4 ms /113 KB / 원본 그대로
           오늘 아침(PNG 640px)이 50.6ms · 216KB · 흐릿이었으니 모든 면에서 낫다.
        ⚠️ **마스크에는 쓰지 마라.** 흑백 경계에 JPEG 링잉이 생긴다 - 마스크 미리보기는
           따로 PNG 로 만든다.
        ⚠️ 축소는 LANCZOS 를 유지한다. BILINEAR 이 3ms 빠르지만 그건 인코더가 아니라
           리샘플러 쪽이고, 눈에 보이는 계단이 3ms 값을 못 한다.
        """
        from PIL import Image

        preview = image.copy()
        preview.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        if preview.mode != "RGB":
            preview = preview.convert("RGB")
        buffer = io.BytesIO()
        preview.save(buffer, format="JPEG", quality=78)
        encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{encoded}", int(preview.width), int(preview.height)

    @staticmethod
    def _best_resolution(width: int, height: int, max_pixels: int = MAX_1MP_PIXELS) -> tuple[int, int]:
        ratio = max(1, int(width)) / max(1, int(height))
        best_w = int((max_pixels * ratio) ** 0.5)
        best_h = int((max_pixels / ratio) ** 0.5)
        best_w = (best_w // 64) * 64
        best_h = (best_h // 64) * 64
        while best_w * best_h > max_pixels:
            best_w -= 64
            best_h = int(best_w / ratio)
            best_h = (best_h // 64) * 64
        best_w = max(best_w, 64)
        best_h = max(best_h, 64)
        # 극단 종횡비(예: 1x300)에서는 위 64px 하한 클램프가 곱을 max_pixels 너머로
        # 되밀 수 있다. 긴 변을 64배수로 다시 줄여 곱<=max_pixels 계약을 지킨다.
        if best_w * best_h > max_pixels:
            if best_w >= best_h:
                best_w = max(64, ((max_pixels // best_h) // 64) * 64)
            else:
                best_h = max(64, ((max_pixels // best_w) // 64) * 64)
        return best_w, best_h

    @staticmethod
    def _provider_safe_original_resolution(
        width: int,
        height: int,
        max_pixels: int = MAX_1MP_PIXELS,
    ) -> tuple[int, int]:
        """Keep original size as closely as NAI allows without filling to 1MP."""
        width = max(1, int(width))
        height = max(1, int(height))
        snapped_w, snapped_h = snap_resolution_to_multiple(width, height, 64)
        if snapped_w * snapped_h <= max_pixels:
            return snapped_w, snapped_h

        scale = min(1.0, (max_pixels / max(1, width * height)) ** 0.5)
        target_w = max(64, (max(1, int(width * scale)) // 64) * 64)
        target_h = max(64, (max(1, int(height * scale)) // 64) * 64)
        if target_w * target_h > max_pixels:
            if target_w >= target_h:
                target_w = max(64, ((max_pixels // target_h) // 64) * 64)
            else:
                target_h = max(64, ((max_pixels // target_w) // 64) * 64)
        return target_w, target_h

    def _normalize_source_image(self, image, max_pixels: int = MAX_1MP_PIXELS):
        from PIL import Image

        if image.mode not in ("RGB", "RGBA"):
            image = image.convert("RGBA")
        width, height = image.size
        if width % 64 == 0 and height % 64 == 0 and width * height <= max_pixels:
            return image
        new_w, new_h = self._provider_safe_original_resolution(width, height, max_pixels)
        if (new_w, new_h) == (width, height):
            return image
        return image.resize((new_w, new_h), Image.Resampling.LANCZOS)

    def _resize_to_1mp(self, image):
        """이미지와 가장 가까운 비율의 64배수 ~1MP 해상도로 맞춘다 (업스케일 포함)."""
        from PIL import Image

        if image.mode not in ("RGB", "RGBA"):
            image = image.convert("RGBA")
        target = self._best_resolution(image.width, image.height)
        if target == image.size:
            return image
        return image.resize(target, Image.Resampling.LANCZOS)

    def _session_image_from_bytes(self, source_bytes: bytes, *, resize_1mp: bool):
        from PIL import Image

        with Image.open(io.BytesIO(source_bytes)) as opened:
            image = opened.convert("RGBA")
        # 끄면 **원본 크기를 지킨다** - 1MP 를 넘어도 그대로 간다(사용자 지정
        # 2026-08-29: 상한을 연다). 다만 NAI 가 받는 최대(1472x1472)까지다.
        # ⚠️ 1MP 를 넘기면 Anlas 가 나간다. 그래서 기본은 켜짐이고, 끄는 것은 사용자가
        #    ⚙ 에서 명시적으로 고르는 선택이다.
        if resize_1mp:
            return self._resize_to_1mp(image)
        return self._normalize_source_image(image, MAX_NAI_SOURCE_PIXELS)

    @staticmethod
    def _position_from_ratio(value: Any, width: int, height: int) -> dict[str, float] | None:
        """NAI 가 쓰는 0~1 비율 좌표를 **캔버스 픽셀**로 되돌린다.

        ⚠️ 두 좌표계가 섞여 있다. NAI `centers` 는 비율이고, 캔버스 마커는 픽셀이다.
           `to_canvas_position` 이 픽셀->비율이고 이것이 그 반대다.
        """
        if not isinstance(value, dict) or width <= 0 or height <= 0:
            return None
        try:
            ratio_x = float(value.get("x"))
            ratio_y = float(value.get("y"))
        except (TypeError, ValueError):
            return None
        if ratio_x != ratio_x or ratio_y != ratio_y:      # NaN 방어
            return None
        return {
            "x": round(min(1.0, max(0.0, ratio_x)) * width, 1),
            "y": round(min(1.0, max(0.0, ratio_y)) * height, 1),
        }

    def _session_characters_from_sources(
        self, params: dict[str, Any], prompt_ctx: dict[str, Any],
        width: int = 0, height: int = 0,
    ) -> list[dict[str, Any]]:
        """인페인트/img2img 세션 캐릭터 슬롯을 *소스 이미지의* 캐릭터로 채운다.

        future01(ui/img2img_window.py set_from_history_item) 패리티 — future02 헤드리스
        이관 때 누락돼 슬롯이 항상 비어 있던 회귀 복구. 우선순위:
          1) prompt_context['character_prompts']               (이미지 메타 직접 저장분)
          2) generation_params['sketchbook_character_prompts'] (소스가 img2img였던 경우)
          3) generation_params['_executed_characters'(+_uc)]   (NAI 실행 기록 — 일반 생성 이미지)
        세션은 항상 *특정 이미지* 에서 열리므로(외부/임포트 포함) 그 이미지의 캐릭터만 쓴다.
        라이브 메인 UI 캐릭터로 폴백하지 않는다 — 메타 없는 외부 이미지에 무관한 활성
        캐릭터를 silently 주입하는 의외 동작을 방지(Codex). 메타 없으면 빈 슬롯이 정상이며
        future01 set_from_history_item 도 라이브 폴백을 하지 않았다(그건 별개의 fresh-open 경로).
        반환 형식 = 세션/모듈스테이트가 쓰는 [{'prompt','uc','active','position'}].

        ⚠️ **좌표도 함께 복원한다.** 예전에는 프롬프트만 옮기고 좌표를 버렸다. 그래서
           인페인트 요청은 늘 `use_coords=False` 였고(화면에서 본 배치가 무시된다),
           캔버스 마커는 좌표가 있는 캐릭터만 그리므로 **뜰 수가 없었다** - 마커가
           없으니 끌어서 놓을 수도 없다(닭과 달걀). 사양 "인페인트 이미지에도 캐릭터
           좌표 배정 가능" 이 한 번도 동작하지 않았다(Codex 리뷰 2026-08-26 BLOCK 4).
        """
        def _norm(prompt, uc, active=True, position=None):
            text = str(prompt or "").strip()
            if not text:
                return None
            return {
                "prompt": text,
                "uc": str(uc or ""),
                "active": bool(active),
                "position": self._position_from_ratio(position, width, height),
            }

        # 1) prompt_context character_prompts
        cps = prompt_ctx.get("character_prompts")
        if isinstance(cps, list) and cps:
            out = [c for c in (
                _norm(item.get("prompt"), item.get("uc"), item.get("active", True),
                      item.get("position") or item.get("center"))
                for item in cps if isinstance(item, dict)
            ) if c]
            if out:
                return out
        # 2) sketchbook_character_prompts (dict 또는 (prompt, uc) 튜플/리스트)
        skb = params.get("sketchbook_character_prompts")
        if isinstance(skb, (list, tuple)) and skb:
            out = []
            for item in skb:
                if isinstance(item, dict):
                    c = _norm(item.get("prompt"), item.get("uc"), item.get("active", True),
                              item.get("position"))
                elif isinstance(item, (list, tuple)) and item:
                    c = _norm(item[0], item[1] if len(item) > 1 else "", True)
                else:
                    c = None
                if c:
                    out.append(c)
            if out:
                return out
        # 3) _executed_characters / _executed_characters_uc (병렬 리스트)
        ec = params.get("_executed_characters")
        if isinstance(ec, list) and ec:
            ucs = params.get("_executed_characters_uc") or []
            # ⚠️ 일반 생성 이미지에서 좌표를 나르는 것은 **이 키 하나뿐**이다.
            #    NAI PNG 의 Comment 안에도 `centers` 가 있지만 메타 추출기가 `char_caption`
            #    텍스트만 꺼내고 그것을 버린다(utils/image_info.py).
            pos = params.get("_executed_character_positions") or []
            out = []
            for i, prompt in enumerate(ec):
                c = _norm(prompt, ucs[i] if i < len(ucs) else "", True,
                          pos[i] if i < len(pos) else None)
                if c:
                    out.append(c)
            if out:
                return out
        return []

    def preview_restore_source(self, value: dict[str, Any]) -> dict[str, Any]:
        """고른 이미지에 **무엇이 들어 있는지**만 본다. 세션은 건드리지 않는다.

        무엇을 복원할지 묻는 대화상자가 이 값을 쓴다 - 없는 선택지를 내밀면
        사용자가 고른 뒤에야 실패를 보게 된다(사용자 지정 2026-09-10: 이미지를 먼저
        고르고, 그 다음에 묻는다).

        ⚠️ 조립은 `_restore_prompts` 와 **같은 함수**로 한다. 여기서 따로 세면 대화상자가
           말한 개수와 실제로 들어가는 개수가 갈린다.
        """
        state = self.context.img2img_session
        prompt_ctx = value.get("prompt_context") if isinstance(value.get("prompt_context"), dict) else {}
        params = value.get("generation_params") if isinstance(value.get("generation_params"), dict) else {}
        characters = self._session_characters_from_sources(
            params, prompt_ctx, int(state.get("width") or 0), int(state.get("height") or 0))
        main_prompt = str(prompt_ctx.get("main_prompt") or prompt_ctx.get("final_prompt") or "").strip()
        return {
            "label": str(value.get("label") or ""),
            "has_main": bool(main_prompt),
            "main_preview": main_prompt[:160],
            "character_count": len(characters),
            "character_previews": [str(c.get("prompt") or "")[:60] for c in characters[:4]],
        }

    def _restore_prompts(self, value: Any) -> dict[str, Any] | None:
        """EXIF 를 잃은 그림으로 연 세션에, **다른 출처의 프롬프트만** 되살린다.

        제보(2026-09-10): 만화를 그리는 사용자가 포토샵으로 고친 그림을 다시 들여오면
        메타데이터가 없어 캐릭터·메인 프롬프트가 빈 채로 인페인트가 열린다. 세션은
        "그 그림의 캐릭터만 쓴다"는 규칙이라(라이브 UI 폴백 없음) 빈 것이 정상 동작이고,
        고칠 자리는 **사용자가 출처를 직접 지목하는 길**이다.

        ⚠️ 캐릭터 조립은 반드시 `_session_characters_from_sources` 를 쓴다. 세션을 열 때와
           같은 함수여야 한다 - 손으로 다시 짜면 두 길이 갈린다(같은 실수 이력이 있다).
        ⚠️ **그림·마스크·캔버스는 건드리지 않는다.** 프롬프트만 바꾼다(사용자 지정).
           좌표는 캐릭터에 딸려 오므로 `position_mode` 는 원본을 따라 다시 정한다.
        """
        context = self.context
        state = context.img2img_session
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except Exception:
                return context._toast("프롬프트 복원 값을 읽지 못했습니다", level="error")
        if not isinstance(value, dict):
            return context._toast("프롬프트 복원 값이 비어 있습니다", level="error")

        prompt_ctx = value.get("prompt_context") if isinstance(value.get("prompt_context"), dict) else {}
        params = value.get("generation_params") if isinstance(value.get("generation_params"), dict) else {}
        characters = self._session_characters_from_sources(
            params, prompt_ctx, int(state.get("width") or 0), int(state.get("height") or 0))
        main_prompt = str(prompt_ctx.get("main_prompt") or prompt_ctx.get("final_prompt") or "").strip()

        if not characters and not main_prompt:
            # 여기서 조용히 성공하면 사용자는 "복원했는데 그대로" 를 보게 된다.
            return context._toast("그 이미지에는 복원할 프롬프트가 없습니다", level="error")

        # 무엇을 되살릴지는 **이미지를 고른 뒤** 사용자가 정한다(사용자 지정 2026-09-10).
        # 그림에 든 것과 고른 것이 어긋날 수 있으므로(캐릭터만 골랐는데 캐릭터가 없다)
        # 교집합이 비면 조용히 넘어가지 말고 그 사실을 말한다.
        scope = str(value.get("scope") or "both").strip().lower()
        if scope not in {"both", "main", "characters"}:
            scope = "both"
        want_main = scope in {"both", "main"} and bool(main_prompt)
        want_chars = scope in {"both", "characters"} and bool(characters)
        if not want_main and not want_chars:
            missing = "캐릭터" if scope == "characters" else "메인 프롬프트"
            return context._toast(f"그 이미지에는 {missing}가 없습니다", level="error")

        restored = []
        if want_main:
            state["main_prompt"] = main_prompt
            restored.append("메인 프롬프트")
        if want_chars:
            state["characters"] = characters
            state["position_mode"] = _session_position_mode(characters)
            restored.append(f"캐릭터 {len(characters)}명")
        label = str(value.get("label") or "").strip()
        return self.module_state({
            "_headless_extra_messages": [
                context._toast(
                    f"{' · '.join(restored)} 복원{f' ({label})' if label else ''}", level="success")
            ]
        })

    @staticmethod
    def _session_has_user_work(state: dict[str, Any]) -> bool:
        """이 세션에 **사람이 손댄 것**이 있는가. 있으면 덮어쓰기를 거절한다.

        마스크·확대·회전·이동·캔버스 크기 - 하나라도 처음과 다르면 작업물이다.
        (프롬프트 편집만 한 경우는 세지 않는다. 세션을 닫아도 원본 그림에서 다시
        복원되므로 잃는 것이 없다.)
        """
        # 손으로 고친 프롬프트·캐릭터도 작업이다. 이걸 안 세면, 글자만 고쳐 둔 채
        # 다른 그림을 인페인트로 열었을 때 **그 편집이 조용히 사라진다**
        # (Codex 리뷰 2026-08-27).
        if state.get("user_edited"):
            return True
        if state.get("has_mask") or state.get("user_mask_bytes"):
            return True
        # 올려 둔 이미지와 숨긴 베이스도 작업이다 - 덮어쓰면 다시 올릴 길이 없다.
        if state.get("layers") or state.get("base_visible", True) is False:
            return True
        if state.get("base_flip_x") or state.get("base_flip_y"):
            return True
        try:
            if abs(float(state.get("base_scale") or 1.0) - 1.0) > 1e-6:
                return True
            if abs(float(state.get("base_rotation") or 0.0)) > 1e-6:
                return True
        except (TypeError, ValueError):
            pass
        if int(state.get("base_offset_x") or 0) or int(state.get("base_offset_y") or 0):
            return True
        canvas = (int(state.get("canvas_width") or 0), int(state.get("canvas_height") or 0))
        base = (int(state.get("base_width") or 0), int(state.get("base_height") or 0))
        return canvas != base and all(canvas) and all(base)

    def open_session_from_bytes(self, *args, **kwargs):
        from core.headless_random_prompt_service import pipeline_swap_lock
        # ⚠️ 닫기 횟수는 **잠금을 기다리기 전에** 적는다. 열기는 그림을 풀고 줄이느라 수백 ms 가
        #    걸리고 잠금도 기다린다 - 그사이 [세션 닫기] 가 오면 늦게 끝난 열기가 방금 닫은 세션을
        #    다시 살렸다(Codex 조사 2026-11-14 F3). 닫기가 이긴다.
        kwargs["_closes_at_entry"] = self.close_count()
        with pipeline_swap_lock(self.context):
            return self._draft_locked_open_session_from_bytes(*args, **kwargs)

    # ------------------------------------------------------------------
    # 세션 순번 - 늦게 도착한 옛 상태를 화면이 버리게 한다
    # ------------------------------------------------------------------

    def close_count(self) -> int:
        return int(getattr(self.context, "_img2img_close_count", 0) or 0)

    def session_revision(self) -> int:
        return int(getattr(self.context, "_img2img_session_revision", 0) or 0)

    def _session_snapshot(self) -> tuple[dict[str, Any], int]:
        """세션과 그 순번을 **한 번에** 읽는다(닫기 · 설치와 엇갈리지 않게)."""
        with _SESSION_SWAP_LOCK:
            session = self.context.img2img_session
            return (session if isinstance(session, dict) else {}), self.session_revision()

    def _bump_session_revision(self) -> int:
        """열기 · 닫기마다 순번을 올린다. 화면은 이보다 낮은 순번의 img2img 상태를 버린다.

        ⚠️ 시각(ms)을 바닥으로 쓴다. 0 부터 세면 백엔드를 다시 켰을 때 순번이 되감겨, 옛
           순번을 들고 있는 화면이 새 서버의 상태를 전부 '옛것' 으로 버린다.
        """
        import time

        revision = max(self.session_revision() + 1, time.time_ns() // 1_000_000)
        self.context._img2img_session_revision = revision
        return revision

    def _draft_locked_open_session_from_bytes(
        self,
        image_bytes: bytes,
        *,
        label: str = "Result Image",
        mode: str = "img2img",
        generation_params: dict[str, Any] | None = None,
        prompt_context: dict[str, Any] | None = None,
        resize_1mp: bool = True,
        _closes_at_entry: int | None = None,
    ) -> dict[str, Any]:
        context = self.context
        if not image_bytes:
            raise ValueError("Image data is unavailable")
        # ⚠️ **살아 있는 세션을 말없이 덮지 않는다.** 아래에서 `img2img_session` 을 새
        #    dict 로 통째로 갈아 끼우는데, 예전에는 확인이 없어 인페인트를 다시 누르면
        #    칠한 마스크·캔버스 배치·가상 캐릭터 편집이 한 번에 사라졌다(Codex 리뷰
        #    2026-08-26). 진입점이 셋이라(헤더 버튼 · 결과 우클릭 · 드래그 업로드)
        #    화면에서 막는 것으로는 모자라다 - **여기가 목이다.**
        #    손댄 적이 없는 세션은 그냥 바꿔 준다 - 잘못 열었을 때 한 번 더 누르게
        #    만들 이유는 없다.
        prior = context.img2img_session or {}
        if prior.get("active") and self._session_has_user_work(prior):
            raise ValueError(
                "편집 중인 인페인트 세션이 있습니다. 먼저 [세션 닫기] 를 누른 뒤 다시 여세요."
            )
        # ⚠️ 진입 해상도는 **사용자 선택**이다(사용자 지정 2026-08-29).
        #    켜짐(기본) = 늘 ~1MP 표준으로 채운다(작은 그림은 업스케일).
        #    꺼짐 = 원본 크기를 지킨다. 다만 1MP 를 넘으면 여전히 줄인다
        #    (`_provider_safe_original_resolution` 의 상한) - 그 위는 유료 구간이라
        #    이 토글만으로 열지 않는다.
        resize_1mp = bool(resize_1mp)
        image = self._session_image_from_bytes(bytes(image_bytes), resize_1mp=resize_1mp)
        png_bytes = self._image_to_png_bytes(image)
        preview, preview_width, preview_height = self._image_preview_data_url(image)
        from core.event_map.draft import exit_for_owner
        exit_for_owner(context, "Inpaint")
        context._img2img_window_counter += 1
        params = dict(generation_params or {})
        prompt_ctx = dict(prompt_context or {})
        main_prompt = str(
            prompt_ctx.get("main_prompt")
            or prompt_ctx.get("final_prompt")
            or params.get("input")
            or params.get("_raw_input")
            or context.prompt_text
            or ""
        )
        negative_prompt = str(params.get("negative_prompt") or params.get("uc") or context.negative_prompt_text or "")
        clean_mode = "inpaint" if str(mode or "").lower() == "inpaint" else "img2img"
        # 모든 NAI 인페인트는 같은 캔버스를 쓴다. 일반 img2img는 팝업을 유지한다.
        # ⚠️ 판정이 실패하면 **예전 길**로 간다. 여기서 예외가 새면 결과 우클릭
        #    인페인트가 통째로 죽는데, 그건 캔버스를 못 쓰는 것보다 훨씬 나쁘다.
        try:
            canvas_supported = clean_mode == "inpaint"
        except Exception:
            canvas_supported = False
        # 세션 캐릭터를 **먼저** 만든다 - `position_mode` 를 이것으로 정하기 때문이다.
        session_characters = self._session_characters_from_sources(
            params, prompt_ctx, int(image.width), int(image.height)
        )
        source_preset = params.get("_pe_preset")
        if not isinstance(source_preset, dict) or not source_preset.get("name"):
            source_preset = None
        new_session = {
            "source_model": nai_key_from_metadata(params.get("model"), params.get("source")),
            "source_preset": copy.deepcopy(source_preset),
            "original_main_prompt": main_prompt,
            "original_negative_prompt": negative_prompt,
            "model_override": "",
            "swap": None,
            "active": True,
            "window_id": context._img2img_window_counter,
            "mode": clean_mode,
            "source_label": str(label or "Result Image"),
            "source_bytes": bytes(image_bytes),
            "resize_1mp": resize_1mp,
            "image_bytes": png_bytes,
            "width": int(image.width),
            "height": int(image.height),
            "preview": preview,
            "preview_width": preview_width,
            "preview_height": preview_height,
            "has_mask": False,
            "mask_bytes": b"",
            "mask_preview": "",
            # ── V5 가상 캔버스(사용자 지정 2026-08-26) ──────────────────
            # V5 는 인페인트를 별도 팝업으로 빼지 않고 Result 안에서 고친다. 그러려면
            # "이미지 = 캔버스" 라는 전제를 깨야 한다 - 베이스를 캔버스 안에서 옮기고
            # 비게 된 자리를 자동으로 연다.
            # ⚠️ `canvas_active` 가 꺼져 있으면 예전과 **완전히 같은 길**을 탄다.
            #    기존 img2img/인페인트 팝업의 동작을 바꾸지 않기 위해서다.
            # V5 인페인트면 처음부터 켜 둔다 - 이 길에서는 팝업이 열리지 않으므로
            # 꺼진 채로 두면 사용자에게 아무 편집 수단도 남지 않는다.
            "canvas_supported": canvas_supported,
            "canvas_active": canvas_supported,
            "canvas_width": int(image.width),
            "canvas_height": int(image.height),
            # POS 모드(사용자 지정 2026-08-29). 인페인트는 **해상도가 고정**이라
            # 좌표가 뜻을 가진다 - 화면에서 AUTO/CUSTOM 을 고르고, 여기서 그것을 보고
            # 좌표를 실을지 말지 정한다(AUTO = 안 싣는다 = `use_coords:false`).
            # ⚠️ **원본 그림을 따라간다**(사용자 지정 2026-08-30). AI's Choice 로 뽑은
            #    그림을 인페인트하는데 세션이 CUSTOM 으로 잡히면, 다음 요청이
            #    `use_coords: true` 로 나가 **배치가 통째로 달라진다** - 사용자는 같은
            #    그림을 고치려던 것인데 구도가 바뀐다.
            #
            #    판별은 복원된 좌표로 한다. `_executed_character_positions` 는
            #    `coords_given` 이 참일 때만 기록되고(`api_service`), 메타데이터 복원도
            #    `use_coords` 가 꺼져 있으면 좌표를 버린다(`utils/image_info.py`).
            #    그래서 **캐릭터는 있는데 좌표가 하나도 없으면 원본이 AI's Choice** 다.
            # ⚠️ 캐릭터가 아예 없으면 CUSTOM 으로 둔다 - 알 길이 없고, 그때는 사용자가
            #    직접 캐릭터를 더하며 자리를 잡는 흐름이라 예전 기본값이 맞다.
            # ⚠️ RAND 는 없다 - 세션 캐릭터에는 뜻이 없어 화면에서도 막는다.
            "position_mode": _session_position_mode(session_characters),
            "base_offset_x": 0,
            "base_offset_y": 0,
            "base_width": int(image.width),
            "base_height": int(image.height),
            # 베이스에 먹이는 변형. 캔버스 안에서 키우거나 돌린다.
            "base_scale": 1.0,
            "base_rotation": 0.0,
            # 변형을 먹인 뒤의 크기(화면이 손잡이를 그리는 데 필요하다).
            "placed_width": int(image.width),
            "placed_height": int(image.height),
            # ── 레이어(사용자 지정 2026-10-03) ──────────────────────────────
            # 베이스 위아래에 이미지를 더 올린다. 베이스는 `base_*` 키를 그대로 쓰고
            # (예전 계약), 덧붙인 것만 `layers` 에 산다. 쌓는 순서는 `layer_order`
            # 하나가 정한다 - 베이스도 그 안에서 `"base"` 로 자리를 갖는다.
            "layers": [],
            "layer_order": ["base"],
            # 이동·확대·회전이 먹는 레이어. 화면은 이것을 보고 선택 테두리를 그린다.
            "active_layer": "base",
            "base_visible": True,
            # 좌우 · 상하 반전(사용자 지정 2026-10-05). 합성은 반전 -> 확대 -> 회전 순서다.
            "base_flip_x": False,
            "base_flip_y": False,
            "layer_counter": 0,
            # 사용자가 칠한 마스크(캔버스 좌표). 빈 곳 마스크와는 따로 보관해야
            # 오프셋을 다시 옮겼을 때 칠한 것을 잃지 않는다.
            "user_mask_bytes": b"",
            # 사람이 이 세션의 글자/캐릭터를 손댔는가. 복원값은 세지 않는다 -
            # 아래 `set_param` 의 편집 분기에서만 켜진다.
            "user_edited": False,
            # 위 마스크가 **어느 캔버스에서** 칠해진 것인가(캔버스 픽셀).
            # 캔버스 크기가 바뀌었을 때 늘릴지 넓힐지를 여기로 가른다.
            "user_mask_canvas": (int(image.width), int(image.height)),
            "strength": 99 if clean_mode == "inpaint" else 70,
            "noise": 0,
            "repeat": 1,
            "main_prompt": main_prompt,
            "negative_prompt": negative_prompt,
            # 캐릭터 프롬프트 슬롯을 소스 이미지/라이브 메인 UI에서 자동 채움(future01 패리티 복구).
            # 좌표는 **이 이미지 크기 기준의 픽셀**로 들어온다. 세션이 열릴 때 캔버스가
            # 곧 이미지 크기이므로 그대로 캔버스 좌표가 된다.
            "characters": session_characters,
            # 생성 요청은 팝업 수명과 분리해 추적한다. 세션/마스크는 완료 뒤에도
            # 살아 있어 같은 마스크로 재시도할 수 있고, 다른 Web 클라이언트나 분리창도
            # 동일한 submission 상태를 관찰한다.
            "generation_sequence": 0,
            "generation_submission_id": "",
            "generation_status": "idle",
            "generation_expected_count": 0,
            "generation_dispatch_count": 0,
            "generation_queued_count": 0,
            "generation_started_count": 0,
            "generation_completed_count": 0,
            "generation_failed_count": 0,
            "generation_request_ids": [],
            "generation_dispatch_indices": [],
            "generation_started_request_ids": [],
            "generation_terminal_request_ids": [],
            "generation_error": "",
        }
        # ⚠️ **넣기 직전에 한 번 더 본다.** 위의 검사와 여기 사이에 그림을 풀고 줄이느라
        #    수백 ms 가 걸리고(워커 스레드), 그동안 이벤트 루프에서 레이어 업로드 · 마스크가
        #    들어올 수 있다 - 그대로 덮으면 방금 성공한 작업이 사라진다(Codex 재리뷰 2026-10-03).
        with _SESSION_SWAP_LOCK:
            current = context.img2img_session or {}
            if current.get("active") and self._session_has_user_work(current):
                raise ValueError(
                    "편집 중인 인페인트 세션이 있습니다. 먼저 [세션 닫기] 를 누른 뒤 다시 여세요."
                )
            if _closes_at_entry is not None and self.close_count() != _closes_at_entry:
                raise ValueError("여는 사이에 세션이 닫혀 열지 않았습니다. 다시 여세요.")
            context.img2img_session = new_session
            self._bump_session_revision()
        return self.module_state()

    @staticmethod
    def strength_value(raw: Any) -> float:
        try:
            value = int(raw)
        except Exception:
            value = 70
        return 1.0 if value == 99 else max(1, min(99, value)) / 100.0

    def validate_model_override(self, value: Any) -> str:
        """Resolve aliases strictly; an unknown key must never fall back to 4.5."""
        from core.nai_model_contract import (
            BUILTIN_NAI_MODEL_SPECS, NAI_LEGACY_KEY_ALIASES,
            normalize_nai_model_key, resolve_nai_model_spec,
        )

        if not isinstance(value, str):
            raise ValueError("Invalid inpaint model")
        key = normalize_nai_model_key(value)
        if not key:
            return ""
        getter = getattr(self.context, "_nai_model_registry", None)
        if callable(getter):
            registry = getter()
            if not registry.has_key(key):
                key = NAI_LEGACY_KEY_ALIASES.get(key, key)
            try:
                spec = registry.resolve(key)
            except (KeyError, ValueError) as exc:
                raise ValueError("Unknown inpaint model") from exc
        else:
            key = NAI_LEGACY_KEY_ALIASES.get(key, key)
            if key not in BUILTIN_NAI_MODEL_SPECS:
                raise ValueError("Unknown inpaint model")
            spec = resolve_nai_model_spec(key)
        if spec.family not in {"v4.5", "v5"}:
            raise ValueError("Inpaint model must be NAI v4.5 or v5")
        return spec.key

    def effective_model(self) -> str:
        state = self.context.img2img_session or {}
        return str(state.get("model_override") or self.context._current_model_key() or "")

    def position_policy(self) -> str:
        spec = resolve_nai_model_for_context(self.context, self.effective_model())
        return inpaint_position_policy(spec.key, {spec.key: spec})

    def _anlas_cost_fields(self) -> dict[str, Any]:
        """이 세션으로 생성하면 얼마인가. NAI 가 아니면 뜻이 없으니 0.

        인페인트는 크기와 무관하게 유료이므로 `cost_params_for_context` 가 세션을
        보고 **캔버스 해상도 + 유료 표식**을 세워 준다.
        """
        try:
            from core.nai_anlas_cost import cost_snapshot_for_context

            # 금액과 **그 차례**(`nai_cost_rev`)를 함께 싣는다. 금액은 파라미터 메시지 · 레퍼런스 인셋의 상태로도 화면에
            # 가고, 화면은 차례가 낮은 금액을 버린다 - 이 길만 번호가 없으면 늦게 온 옛 답이 방금 실은 금액을 덮는다
            # (Codex 리뷰 2026-10-10). NAI 가 아니면 0 이다.
            snapshot = cost_snapshot_for_context(self.context)
            snapshot.pop("params", None)
            return snapshot
        except Exception as exc:   # noqa: BLE001 - 금액 표시가 세션을 죽이면 안 된다
            print(f"[warn] inpaint anlas estimate failed: {ascii(exc)}", flush=True)
            return {}

    def module_state(self, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        context = self.context
        state, revision = self._session_snapshot()
        if not state.get("active"):
            # ⚠️ 세션이 끝난 상태도 금액을 싣는다. 끝나면 Generate 는 다시 일반 생성으로 나가는데(레퍼런스 인셋이 켜져
            #    있으면 그 캔버스로), 여기서 안 실으면 세션 때의 금액이 화면에 남는다 - 유료 인셋을 켠 채 무료 세션을
            #    열었다 닫으면 0 이 남았다(Codex 리뷰 2026-10-10).
            payload = context._module_state_payload("img2img", {
                "active": False, "session_revision": revision, **self._anlas_cost_fields(),
            })
            if extra:
                payload.update(extra)
            return payload
        characters = [
            {
                "id": index + 1,
                "active": bool(character.get("active", True)),
                "prompt": str(character.get("prompt") or ""),
                "uc": str(character.get("uc") or ""),
                # 캔버스 좌표(픽셀). 없으면 None - 화면이 마커를 안 그린다.
                "position": character.get("position") if isinstance(character.get("position"), dict) else None,
            }
            for index, character in enumerate(state.get("characters") or [])
        ]
        mode = str(state.get("mode") or "img2img")
        generation_status = str(state.get("generation_status") or "idle")
        generation_busy = generation_status in {"submitting", "queued", "running"}
        payload = context._module_state_payload("img2img", {
            "active": True,
            "session_revision": revision,
            "window_id": int(state.get("window_id", 0) or 0),
            "mode": mode,
            # ⚠️ 캔버스 상태를 여기 안 실으면 화면이 캔버스를 볼 방법이 없다.
            #    `canvas_state()` 만 만들어 두고 합치는 것을 빠뜨렸었다.
            **self.canvas_state(),
            # ⚠️ 금액을 **여기에도** 싣는다. 화면의 금액 칩은 params 페이로드로만
            #    갱신되는데, 캔버스 해상도는 이 모듈 상태로 바뀐다 - 안 실으면
            #    Wallpaper 로 바꿔 놓고도 칩이 옛 금액을 말한다(유료 경로다).
            #    계산은 `cost_params_for_context` 하나를 공유하므로 params 쪽과
            #    같은 답이 나온다.
            **self._anlas_cost_fields(),
            "source_label": str(state.get("source_label") or "Result Image"),
            "source_model": str(state.get("source_model") or ""),
            "source_preset": str((state.get("source_preset") or {}).get("name") or ""),
            "model_override": str(state.get("model_override") or ""),
            "effective_model": self.effective_model(),
            "swap": copy.deepcopy(state.get("swap")),
            "width": int(state.get("width", 0) or 0),
            "height": int(state.get("height", 0) or 0),
            "preview": str(state.get("preview") or ""),
            "preview_width": int(state.get("preview_width", 0) or 0),
            "preview_height": int(state.get("preview_height", 0) or 0),
            "has_mask": bool(state.get("has_mask")),
            "mask_preview": str(state.get("mask_preview") or ""),
            "strength": int(state.get("strength", 70) or 70),
            "strength_value": self.strength_value(state.get("strength", 70)),
            "noise": int(state.get("noise", 0) or 0),
            "noise_value": max(0, min(99, int(state.get("noise", 0) or 0))) / 100.0,
            "repeat": int(state.get("repeat", 1) or 1),
            "resize_1mp": bool(state.get("resize_1mp", True)),
            "main_prompt": str(state.get("main_prompt") or ""),
            "negative_prompt": str(state.get("negative_prompt") or ""),
            "characters": characters,
            # ⚠️ `has_mask` 는 **칠한 것 + 빈 곳**을 합친 값이다 - 생성이 가능한가를
            #    가리는 데는 맞지만, 화면의 라벨과 [지우기] 는 **칠한 것**에 대한
            #    이야기다. 둘을 한 값으로 쓰면 회전만 해도 "마스크 있음" 이라 하고,
            #    [지우기] 를 눌러도 표시가 안 바뀐다(사용자 제보 2026-08-27).
            "has_user_mask": bool(state.get("user_mask_bytes")),
            "requires_mask": mode == "inpaint" and not bool(state.get("has_mask")),
            "can_generate": (
                bool(state.get("image_bytes"))
                and (mode != "inpaint" or bool(state.get("has_mask")))
                and not generation_busy
            ),
            **self._generation_state_fields(state),
        })
        if extra:
            payload.update(extra)
        return payload

    @staticmethod
    def _generation_state_fields(state: dict[str, Any]) -> dict[str, Any]:
        return {
            "generation_submission_id": str(state.get("generation_submission_id") or ""),
            "generation_status": str(state.get("generation_status") or "idle"),
            "generation_expected_count": int(state.get("generation_expected_count", 0) or 0),
            "generation_queued_count": int(state.get("generation_queued_count", 0) or 0),
            "generation_started_count": int(state.get("generation_started_count", 0) or 0),
            "generation_completed_count": int(state.get("generation_completed_count", 0) or 0),
            "generation_failed_count": int(state.get("generation_failed_count", 0) or 0),
            "generation_request_ids": list(state.get("generation_request_ids") or []),
            "generation_error": str(state.get("generation_error") or ""),
        }

    def canvas_state(self) -> dict[str, Any]:
        """화면이 캔버스를 그리는 데 필요한 값. 이미지 바이트는 넣지 않는다(미리보기로 간다)."""
        state = self.context.img2img_session
        return {
            # 화면은 이 값으로 캔버스 패널을 띄울지 정한다. `canvas_active` 로는 안 된다 -
            # 사용자가 캔버스를 끄면 패널까지 사라져 다시 켤 방법이 없어진다.
            "canvas_supported": bool(state.get("canvas_supported")),
            "position_policy": self.position_policy(),
            "canvas_active": bool(state.get("canvas_active")),
            # 무엇 하러 연 캔버스인가. 화면은 이 값으로 '캐릭터 에셋 액자' 버튼을
            # 그때만 띄운다 - 늘 띄우면 평소 인페인트에 쓸데없는 버튼이 붙는다.
            "canvas_purpose": str(state.get("canvas_purpose") or ""),
            "canvas_width": int(state.get("canvas_width") or 0),
            "canvas_height": int(state.get("canvas_height") or 0),
            "position_mode": str(state.get("position_mode") or "custom"),
            "base_offset_x": int(state.get("base_offset_x") or 0),
            "base_offset_y": int(state.get("base_offset_y") or 0),
            "base_width": int(state.get("base_width") or 0),
            "base_height": int(state.get("base_height") or 0),
            "placed_width": int(state.get("placed_width") or 0),
            "placed_height": int(state.get("placed_height") or 0),
            "base_scale": float(state.get("base_scale") or 1.0),
            "base_rotation": float(state.get("base_rotation") or 0.0),
            # 레이어는 캔버스를 쓰는 세션에만 싣는다. 옛 img2img 팝업 길에는 뜻이 없고,
            # 베이스 썸네일을 굽느라 그림을 한 번 더 열 이유도 없다.
            **(self._layers_state(state) if state.get("canvas_supported") else {}),
        }

    # ------------------------------------------------------------------
    # 레이어(사용자 지정 2026-10-03)
    # ------------------------------------------------------------------

    # 덧붙일 수 있는 이미지 수. 레이어마다 원본 바이트와 디코드한 그림을 쥐고, 조작
    # 한 번마다 전부 다시 합성한다 - 끝없이 열어 두면 메모리와 합성 시간이 함께 는다.
    LAYER_LIMIT = 8
    # 올린 이미지의 긴 변 상한. 확대는 4배까지라 이보다 큰 원본은 합성만 느리게 한다.
    LAYER_MAX_SIDE = 2048
    # 새 레이어가 처음 앉는 크기 - 캔버스의 이 비율 안에 들어오게 줄인다(키우지는 않는다).
    # 캔버스를 꽉 채우면 베이스가 통째로 가려져 "그림이 사라졌다" 로 읽힌다.
    LAYER_INITIAL_FIT = 0.6
    LAYER_THUMB_SIDE = 112

    @staticmethod
    def _layer_order(state: dict[str, Any]) -> list[str]:
        """아래 -> 위 순서. 베이스와 덧붙인 레이어가 **꼭 한 번씩** 든다.

        ⚠️ 저장된 순서를 그대로 믿지 않는다. 지운 레이어가 남아 있거나 새 레이어가
           빠져 있으면 합성이 그것을 건너뛰거나 두 번 그린다 - 여기서 늘 맞춰 준다.
        """
        ids = ["base"] + [str(layer.get("id")) for layer in (state.get("layers") or [])]
        order: list[str] = []
        for layer_id in state.get("layer_order") or []:
            layer_id = str(layer_id)
            if layer_id in ids and layer_id not in order:
                order.append(layer_id)
        if "base" not in order:
            order.insert(0, "base")
        order.extend(layer_id for layer_id in ids if layer_id not in order)
        return order

    @staticmethod
    def _find_layer(state: dict[str, Any], layer_id: Any) -> dict[str, Any] | None:
        wanted = str(layer_id or "")
        for layer in state.get("layers") or []:
            if str(layer.get("id")) == wanted:
                return layer
        return None

    @staticmethod
    def _thumb_data_url(image: Any, max_side: int = 112) -> str:
        """레이어 목록에 띄울 작은 그림. 투명이 있으면 PNG(체크무늬가 비쳐야 한다)."""
        thumb = image.copy()
        thumb.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        if thumb.mode == "RGBA":
            thumb.save(buf, format="PNG", optimize=True)
            kind = "png"
        else:
            thumb.convert("RGB").save(buf, format="JPEG", quality=82)
            kind = "jpeg"
        return f"data:image/{kind};base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    def _base_thumb(self) -> str:
        state = self.context.img2img_session
        source = state.get("source_bytes") or state.get("image_bytes") or b""
        key = (int(state.get("window_id", 0) or 0), bool(state.get("resize_1mp", True)), len(source))
        cached = getattr(self, "_base_thumb_cache", None)
        if cached and cached[0] == key:
            return cached[1]
        try:
            url = self._thumb_data_url(self._base_image(), self.LAYER_THUMB_SIDE)
        except Exception:   # noqa: BLE001 - 썸네일 하나 때문에 상태가 죽으면 안 된다
            url = ""
        self._base_thumb_cache = (key, url)
        return url

    def _layer_image(self, layer: dict[str, Any]):
        """덧붙인 레이어의 그림. 세션이 사는 동안 바뀌지 않으므로 디코드한 것을 쥔다.

        ⚠️ 조작 한 번마다 레이어 수만큼 PNG 를 다시 푸는 것은 베이스에서 이미 한 번
           치른 실수다(`_base_image` 주석). 창 번호 + id + 바이트 길이가 같으면 그대로 준다.
        """
        from PIL import Image

        raw = layer.get("source_bytes") or b""
        if not raw:
            return None
        window = int(self.context.img2img_session.get("window_id", 0) or 0)
        key = (window, str(layer.get("id")), len(raw))
        cache = self._layer_cache()
        hit = cache.get(key)
        if hit is not None:
            return hit
        try:
            image = Image.open(io.BytesIO(bytes(raw)))
            image.load()
        except Exception as exc:   # noqa: BLE001 - 레이어 하나 때문에 합성이 죽으면 안 된다
            print(f"[v5-canvas] layer unreadable: {ascii(exc)}", flush=True)
            return None
        self._prune_layer_cache()
        cache[key] = image
        return image

    def _layer_cache(self) -> dict:
        cache = getattr(self, "_layer_image_cache", None)
        if not isinstance(cache, dict):
            cache = self._layer_image_cache = {}
        return cache

    def _prune_layer_cache(self) -> None:
        """지금 세션에 **없는** 레이어의 그림을 놓는다(다른 창 · 지운 레이어).

        ⚠️ 창이 바뀔 때만 버리면, 한 세션에서 올리고 지우기를 되풀이할 때 지운 그림이
           계속 쌓여 8장 상한이 메모리를 못 막는다(Codex 리뷰 2026-10-03).
        """
        state = self.context.img2img_session if isinstance(self.context.img2img_session, dict) else {}
        window = int(state.get("window_id", 0) or 0)
        alive = {str(layer.get("id")) for layer in state.get("layers") or []}
        cache = self._layer_cache()
        for key in [k for k in cache if k[0] != window or k[1] not in alive]:
            cache.pop(key, None)

    def _layers_state(self, state: dict[str, Any]) -> dict[str, Any]:
        """화면이 레이어 목록과 선택 테두리를 그리는 데 필요한 값(아래 -> 위)."""
        by_id = {str(layer.get("id")): layer for layer in state.get("layers") or []}
        rows: list[dict[str, Any]] = []
        for layer_id in self._layer_order(state):
            if layer_id == "base":
                rows.append({
                    "id": "base",
                    "kind": "base",
                    "name": "원본",
                    "visible": state.get("base_visible", True) is not False,
                    "width": int(state.get("base_width") or 0),
                    "height": int(state.get("base_height") or 0),
                    "offset_x": int(state.get("base_offset_x") or 0),
                    "offset_y": int(state.get("base_offset_y") or 0),
                    "placed_width": int(state.get("placed_width") or 0),
                    "placed_height": int(state.get("placed_height") or 0),
                    "scale": float(state.get("base_scale") or 1.0),
                    "rotation": float(state.get("base_rotation") or 0.0),
                    "flip_x": bool(state.get("base_flip_x")),
                    "flip_y": bool(state.get("base_flip_y")),
                    "thumb": self._base_thumb(),
                })
                continue
            layer = by_id.get(layer_id)
            if not layer:
                continue
            rows.append({
                "id": layer_id,
                "kind": "image",
                "name": str(layer.get("name") or "이미지"),
                "visible": layer.get("visible", True) is not False,
                "width": int(layer.get("width") or 0),
                "height": int(layer.get("height") or 0),
                "offset_x": int(layer.get("offset_x") or 0),
                "offset_y": int(layer.get("offset_y") or 0),
                "placed_width": int(layer.get("placed_width") or 0),
                "placed_height": int(layer.get("placed_height") or 0),
                "scale": float(layer.get("scale") or 1.0),
                "rotation": float(layer.get("rotation") or 0.0),
                "flip_x": bool(layer.get("flip_x")),
                "flip_y": bool(layer.get("flip_y")),
                "thumb": str(layer.get("thumb") or ""),
            })
        active = str(state.get("active_layer") or "base")
        if active != "base" and active not in by_id:
            active = "base"
        return {"layers": rows, "active_layer": active, "layer_limit": self.LAYER_LIMIT}

    def _normalize_layer_image(self, image_bytes: bytes):
        """올린 파일을 레이어 그림으로. 투명이 실제로 있을 때만 RGBA 로 둔다."""
        from PIL import Image, ImageOps

        image = Image.open(io.BytesIO(bytes(image_bytes)))
        image.load()
        try:
            image = ImageOps.exif_transpose(image)
        except Exception:   # noqa: BLE001 - EXIF 가 깨져 있어도 그림은 쓴다
            pass
        transparent = image.mode in ("RGBA", "LA", "PA") or (
            image.mode == "P" and "transparency" in image.info)
        image = image.convert("RGBA" if transparent else "RGB")
        if image.mode == "RGBA" and image.getchannel("A").getextrema() == (255, 255):
            # 알파가 있어도 전부 불투명이면 RGB 로 - 합성이 알파 붙여넣기를 안 탄다.
            image = image.convert("RGB")
        longest = max(image.width, image.height)
        if longest > self.LAYER_MAX_SIDE:
            ratio = self.LAYER_MAX_SIDE / float(longest)
            image = image.resize(
                (max(1, int(round(image.width * ratio))), max(1, int(round(image.height * ratio)))),
                Image.Resampling.LANCZOS)
        return image

    def prepare_layer(self, image_bytes: bytes, *, name: str = "") -> dict[str, Any]:
        """올린 파일을 레이어 재료로 만든다 - **세션을 건드리지 않는다**(워커 스레드용).

        ⚠️ 디코드·축소·PNG·썸네일은 느려서(큰 사진은 수백 ms) 워커에서 돌리지만, 세션에
           넣는 일은 `insert_layer` 가 **이벤트 루프에서** 한다. 둘을 한 함수로 워커에서
           돌렸더니 동시 업로드가 같은 `layer_counter` 를 읽어 같은 id 를 붙이거나, 삭제가
           목록을 갈아 끼운 사이에 버려진 목록에 붙어 사라질 수 있었다(Codex 리뷰
           2026-10-03 HIGH). WS 명령도 이벤트 루프에서 돌므로 거기서 넣으면 저절로 줄을 선다.
        """
        try:
            image = self._normalize_layer_image(image_bytes)
        except Exception as exc:
            raise RuntimeError("이미지를 읽지 못했습니다") from exc
        label = str(name or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
        if "." in label:
            label = label.rsplit(".", 1)[0]
        return {
            "image": image,
            "label": label[:40],
            "source_bytes": self._image_to_png_bytes(image),
            "thumb": self._thumb_data_url(image, self.LAYER_THUMB_SIDE),
        }

    def add_layer_from_bytes(self, image_bytes: bytes, *, name: str = "") -> dict[str, Any]:
        """한 스레드에서 다 하는 길(시험 · 동기 호출용). 라우트는 둘로 나눠 쓴다."""
        return self.insert_layer(self.prepare_layer(image_bytes, name=name))

    def insert_layer(self, prepared: dict[str, Any], *, window_id: Any = None) -> dict[str, Any]:
        """준비한 레이어를 **맨 위**에 넣고 그 레이어를 고른다.

        처음 자리는 캔버스 한가운데, 크기는 캔버스의 `LAYER_INITIAL_FIT` 안이다.
        `window_id` 를 주면 **그 세션일 때만** 넣는다 - 업로드가 오는 사이에 세션을 닫고
        다른 그림을 열면, 옛 세션의 이미지가 새 세션에 붙는다(Codex 리뷰 2026-10-03 HIGH).
        """
        from utils.v5_inpaint_canvas import clamp_scale, placed_size

        context = self.context
        state = context.img2img_session
        if not state.get("active"):
            raise RuntimeError("열려 있는 인페인트 세션이 없습니다")
        if window_id not in (None, "") and str(window_id) != str(state.get("window_id")):
            raise LayerSessionChanged("인페인트 세션이 바뀌었습니다 - 이미지를 다시 올려 주세요")
        if not state.get("canvas_supported"):
            raise RuntimeError("레이어는 V5 인페인트 캔버스에서만 쓸 수 있습니다")
        layers = state.setdefault("layers", [])
        if len(layers) >= self.LAYER_LIMIT:
            raise RuntimeError(f"레이어는 {self.LAYER_LIMIT}장까지 올릴 수 있습니다")
        image = prepared["image"]
        canvas_w, canvas_h = self._canvas_size(state)
        fit = min(1.0,
                  canvas_w * self.LAYER_INITIAL_FIT / max(1, image.width),
                  canvas_h * self.LAYER_INITIAL_FIT / max(1, image.height))
        scale = clamp_scale(fit)
        placed_w, placed_h = placed_size(image, scale)
        counter = int(state.get("layer_counter", 0) or 0) + 1
        layer_id = f"L{counter}"
        layer = {
            "id": layer_id,
            "name": (prepared.get("label") or f"이미지 {counter}")[:40],
            "source_bytes": prepared["source_bytes"],
            "width": int(image.width),
            "height": int(image.height),
            "offset_x": int(round((canvas_w - placed_w) / 2)),
            "offset_y": int(round((canvas_h - placed_h) / 2)),
            "scale": scale,
            "rotation": 0.0,
            "flip_x": False,
            "flip_y": False,
            "placed_width": int(placed_w),
            "placed_height": int(placed_h),
            "visible": True,
            "thumb": prepared.get("thumb") or "",
        }
        state["layer_counter"] = counter
        layers.append(layer)
        # 이미 푼 그림을 그대로 캐시에 넣는다 - 첫 합성이 PNG 를 다시 풀 이유가 없다.
        cache_key = (int(state.get("window_id", 0) or 0), layer_id, len(layer["source_bytes"]))
        self._layer_cache()[cache_key] = image
        state["layer_order"] = self._layer_order(state)      # 새 레이어는 맨 위(끝)에 붙는다
        state["active_layer"] = layer_id
        state["canvas_active"] = True
        print(f"[v5-canvas] layer added: {layer_id} {image.width}x{image.height} {image.mode}", flush=True)
        return self._recompose_canvas()

    def _layer_command(self, key: str, value: Any) -> dict[str, Any] | None:
        """`layer_*` 파라미터. 베이스(`"base"`)는 예전 `base_*` 길로 보낸다.

        ⚠️ 베이스를 따로 다시 짜지 않는다 - 확대/회전/초기화 규칙(앵커 · 캔버스 크기
           되돌리기 · 되돌리기와의 순서)은 `base_*` 쪽이 이미 실측으로 맞춰 둔 것이다.
        """
        context = self.context
        state = context.img2img_session
        payload = value if isinstance(value, dict) else {"id": value}
        layer_id = str(payload.get("id") or "base")
        layer = None if layer_id == "base" else self._find_layer(state, layer_id)
        if layer_id != "base" and layer is None:
            return context._toast("그 레이어는 이미 없습니다", level="error")

        if key == "layer_select":
            state["active_layer"] = layer_id
            return self.module_state()
        if key == "layer_visible":
            visible = context._coerce_bool(payload.get("visible", True))
            if layer is None:
                state["base_visible"] = visible
            else:
                layer["visible"] = visible
            return self._recompose_canvas()
        if key == "layer_move":
            order = self._layer_order(state)
            index = order.index(layer_id)
            step = -1 if str(payload.get("dir") or "").lower() == "down" else 1
            target = index + step
            if 0 <= target < len(order):
                order[index], order[target] = order[target], order[index]
                state["layer_order"] = order
                return self._recompose_canvas()
            return self.module_state()
        if key == "layer_remove":
            if layer is None:
                return context._toast("원본은 지울 수 없습니다 - 숨기려면 눈 단추를 누르세요", level="error")
            state["layers"] = [item for item in state.get("layers") or [] if item is not layer]
            state["layer_order"] = [item for item in self._layer_order(state) if item != layer_id]
            if str(state.get("active_layer") or "base") == layer_id:
                state["active_layer"] = "base"
            self._prune_layer_cache()
            return self._recompose_canvas()

        if key == "layer_flip":
            return self._flip_layer(layer, str(payload.get("axis") or "x").strip().lower())

        # ── 여기부터 기하 ────────────────────────────────────────────────
        if layer is None:
            if key == "layer_offset":
                return self._set_base_offset(payload)
            if key == "layer_scale":
                return self._set_base_transform(scale=payload.get("value"), at=payload.get("at"))
            if key == "layer_rotation":
                return self._set_base_transform(rotation=payload.get("value"), at=payload.get("at"))
            if key == "layer_reset":
                return self.set_param("base_reset", None)
            return None
        from utils.v5_inpaint_canvas import clamp_scale, normalize_rotation, placed_size

        if key == "layer_offset":
            position = self._normalized_position(payload)
            if position is None:
                return context._toast("레이어 위치를 읽지 못했습니다", level="error")
            layer["offset_x"] = int(round(position["x"]))
            layer["offset_y"] = int(round(position["y"]))
            return self._recompose_canvas()
        if key in {"layer_scale", "layer_rotation"}:
            at = payload.get("at")
            if not isinstance(at, dict):
                # ⚠️ 기준점이 없으면(슬라이더 · ± · 가운데 버튼 회전) **레이어 한가운데**를
                #    붙잡는다. 베이스처럼 캔버스 한가운데를 잡으면, 구석에 놓은 스티커를
                #    돌리는 순간 캔버스 반대편으로 휙 날아간다(실측 2026-10-03: 30° 에
                #    중심이 x 668 -> 761).
                at = {
                    "x": float(layer.get("offset_x") or 0) + float(layer.get("placed_width") or 0) / 2.0,
                    "y": float(layer.get("offset_y") or 0) + float(layer.get("placed_height") or 0) / 2.0,
                }
            anchor = self._anchor_from_canvas_point(at, layer_id)
            if key == "layer_scale":
                layer["scale"] = clamp_scale(payload.get("value"))
            else:
                layer["rotation"] = normalize_rotation(payload.get("value"))
            return self._recompose_canvas(anchor, anchor_layer=layer_id)
        if key == "layer_reset":
            image = self._layer_image(layer)
            canvas_w, canvas_h = self._canvas_size(state)
            if image is not None:
                fit = min(1.0,
                          canvas_w * self.LAYER_INITIAL_FIT / max(1, image.width),
                          canvas_h * self.LAYER_INITIAL_FIT / max(1, image.height))
                layer["scale"] = clamp_scale(fit)
                placed_w, placed_h = placed_size(image, layer["scale"])
                layer["offset_x"] = int(round((canvas_w - placed_w) / 2))
                layer["offset_y"] = int(round((canvas_h - placed_h) / 2))
            layer["rotation"] = 0.0
            layer["flip_x"] = layer["flip_y"] = False
            return self._recompose_canvas()
        return None

    @staticmethod
    def _oriented(image: Any, flip_x: Any, flip_y: Any):
        """반전을 먹인 그림. 안 뒤집었으면 **같은 객체**를 그대로 준다(예전과 바이트까지 같다)."""
        if not flip_x and not flip_y:
            return image
        from PIL import Image

        if flip_x:
            image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        if flip_y:
            image = image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        return image

    def _flip_layer(self, layer: dict[str, Any] | None, axis: str) -> dict[str, Any]:
        """좌우(`x`) · 상하(`y`) 반전 - **화면에 보이는 그대로** 거울처럼 뒤집는다.

        합성 순서는 반전 -> 확대 -> 회전이다. 돌려 둔 레이어를 그 자리에서 뒤집으려면 원본만
        뒤집어서는 안 된다: 거울(H)과 회전(R)은 `H·R(θ) = R(-θ)·H` 로 엇갈리므로 **회전의
        부호도 함께 바꾼다.** 안 바꾸면 왼쪽으로 30° 기운 스티커가 뒤집힌 뒤에도 왼쪽으로
        기울어 있다 - 거울상은 오른쪽으로 기운다.

        자리는 그대로다. 따로 붙잡을 필요가 없다 - θ 와 -θ 의 회전 상자는 크기가 같아
        (모서리 집합이 서로 거울상이다) 같은 오프셋이 곧 같은 한가운데다. 베이스도 같은 규칙이다.
        """
        from utils.v5_inpaint_canvas import normalize_rotation

        context = self.context
        state = context.img2img_session
        if axis not in {"x", "y"}:
            return context._toast("반전 방향을 읽지 못했습니다", level="error")
        flag = f"flip_{axis}"
        if layer is None:
            state[f"base_{flag}"] = not bool(state.get(f"base_{flag}"))
            state["base_rotation"] = normalize_rotation(-float(state.get("base_rotation") or 0.0))
        else:
            layer[flag] = not bool(layer.get(flag))
            layer["rotation"] = normalize_rotation(-float(layer.get("rotation") or 0.0))
        if not state.get("canvas_active"):
            return self.module_state()
        return self._recompose_canvas()

    def generation_event_payload(self) -> dict[str, Any]:
        """Small cross-client lifecycle event; deliberately excludes image/mask bytes."""
        state, revision = self._session_snapshot()
        if not state.get("active"):
            return {
                "type": "img2img_generation_state",
                "module_id": "img2img",
                "active": False,
                "session_revision": revision,
                "generation_status": "inactive",
                "can_retry": False,
                "can_generate": False,
            }
        mode = str(state.get("mode") or "img2img")
        fields = self._generation_state_fields(state)
        retryable = bool(state.get("image_bytes")) and (mode != "inpaint" or bool(state.get("has_mask")))
        generation_busy = fields["generation_status"] in {"submitting", "queued", "running"}
        return {
            "type": "img2img_generation_state",
            "module_id": "img2img",
            "active": True,
            "session_revision": revision,
            "window_id": int(state.get("window_id", 0) or 0),
            "mode": mode,
            # 화면이 옛 재개 dock 을 띄울지 정하는 데 쓴다 - V5 캔버스에는 이미
            # 편집/결과 보기/세션 닫기가 있어서 두 경로가 겹치면 안 된다.
            "canvas_supported": bool(state.get("canvas_supported")),
            "position_policy": self.position_policy(),
            "has_mask": bool(state.get("has_mask")),
            "can_retry": retryable,
            "can_generate": retryable and not generation_busy,
            **fields,
        }

    def _matches_generation(self, params: dict[str, Any] | None) -> bool:
        state = self.context.img2img_session if isinstance(self.context.img2img_session, dict) else {}
        params = params if isinstance(params, dict) else {}
        if not state.get("active"):
            return False
        try:
            marker_window = int(params.get("_img2img_window_id", 0) or 0)
        except (TypeError, ValueError):
            return False
        return (
            marker_window == int(state.get("window_id", 0) or 0)
            and str(params.get("_img2img_submission_id") or "")
            == str(state.get("generation_submission_id") or "")
        )

    def record_generation_dispatch(
        self,
        command: dict[str, Any],
        *,
        request_id: str = "",
        error: str = "",
    ) -> bool:
        overrides = command.get("overrides") if isinstance(command, dict) else None
        if not self._matches_generation(overrides):
            return False
        state = self.context.img2img_session
        try:
            index = int(overrides.get("_img2img_submission_index", -1))
        except (TypeError, ValueError):
            index = -1
        seen = state.setdefault("generation_dispatch_indices", [])
        if index in seen:
            return False
        seen.append(index)
        state["generation_dispatch_count"] = int(state.get("generation_dispatch_count", 0) or 0) + 1
        request_id = str(request_id or "")
        if request_id:
            ids = state.setdefault("generation_request_ids", [])
            if request_id not in ids:
                ids.append(request_id)
                state["generation_queued_count"] = int(state.get("generation_queued_count", 0) or 0) + 1
        else:
            state["generation_failed_count"] = int(state.get("generation_failed_count", 0) or 0) + 1
            if error:
                state["generation_error"] = str(error)
        return True

    def finalize_generation_dispatch(self) -> bool:
        state = self.context.img2img_session if isinstance(self.context.img2img_session, dict) else {}
        if not state.get("active") or str(state.get("generation_status") or "") != "submitting":
            return False
        if int(state.get("generation_queued_count", 0) or 0) > 0:
            state["generation_status"] = "queued"
        else:
            state["generation_status"] = "error"
            state["generation_error"] = str(state.get("generation_error") or "Generation enqueue failed")
        return True

    def record_generation_started(self, params: dict[str, Any] | None, request_id: str) -> bool:
        if not self._matches_generation(params):
            return False
        state = self.context.img2img_session
        request_id = str(request_id or "")
        seen = state.setdefault("generation_started_request_ids", [])
        if (
            not request_id
            or request_id in seen
            or request_id in state.setdefault("generation_terminal_request_ids", [])
        ):
            return False
        seen.append(request_id)
        state["generation_started_count"] = int(state.get("generation_started_count", 0) or 0) + 1
        state["generation_status"] = "running"
        return True

    def _record_generation_terminal(
        self,
        params: dict[str, Any] | None,
        request_id: str,
        *,
        error: str = "",
    ) -> bool:
        if not self._matches_generation(params):
            return False
        state = self.context.img2img_session
        request_id = str(request_id or "")
        terminal = state.setdefault("generation_terminal_request_ids", [])
        if not request_id or request_id in terminal:
            return False
        terminal.append(request_id)
        if error:
            state["generation_failed_count"] = int(state.get("generation_failed_count", 0) or 0) + 1
            state["generation_error"] = str(error)
        else:
            state["generation_completed_count"] = int(state.get("generation_completed_count", 0) or 0) + 1
        expected = int(state.get("generation_expected_count", 0) or 0)
        finished = (
            int(state.get("generation_completed_count", 0) or 0)
            + int(state.get("generation_failed_count", 0) or 0)
        )
        if expected > 0 and finished >= expected:
            failed = int(state.get("generation_failed_count", 0) or 0)
            completed = int(state.get("generation_completed_count", 0) or 0)
            if failed and completed:
                state["generation_status"] = "completed_with_errors"
            elif failed:
                state["generation_status"] = "error"
            else:
                state["generation_status"] = "completed"
        else:
            state["generation_status"] = "running"
        return True

    def record_generation_completed(self, params: dict[str, Any] | None, request_id: str) -> bool:
        return self._record_generation_terminal(params, request_id)

    def record_generation_failed(
        self,
        params: dict[str, Any] | None,
        request_id: str,
        error: str,
    ) -> bool:
        return self._record_generation_terminal(params, request_id, error=str(error or "Generation failed"))

    def _decode_mask(self, value: str) -> tuple[bytes, str, int]:
        # 디코드 본체는 utils.inpaint_mask 공유 유틸(캐릭터 벤치와 공용). 여기는
        # 세션 결합(활성 검사 + target_size)과 RuntimeError 계약만 유지한다.
        from utils.inpaint_mask import decode_mask_to_small_png

        context = self.context
        if not context.img2img_session.get("active"):
            raise RuntimeError("No active Img2Img session")
        target_size = (
            int(context.img2img_session.get("width") or 1),
            int(context.img2img_session.get("height") or 1),
        )
        try:
            decoded = decode_mask_to_small_png(str(value or ""), target_size)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
        return decoded.small_png, decoded.preview_data_url, decoded.painted_blocks

    # 사람이 손댔다고 볼 파라미터. 여기 있는 것을 바꾸면 세션이 "작업 중" 이 되어
    # 다른 그림으로 덮어쓸 때 먼저 물어본다(`_session_has_user_work`).
    # ⚠️ `mask_draft_dirty` 는 **적용 전 붓질**을 알리는 표다. 그 붓질은 브라우저
    #    안에만 있어서(격자 초안), 이 표가 없으면 백엔드는 `has_mask` 도 `user_edited`
    #    도 없는 빈 세션으로 보고 다른 그림을 **묻지도 않고** 덮어썼다 - 새 세션이
    #    열리면 window_id 가 바뀌어 초안이 통째로 미아가 된다(Codex HIGH 2026-08-28).
    _USER_EDIT_KEYS = ("main_prompt", "negative_prompt", "strength", "noise",
                       "add_character", "mask_draft_dirty", "position_mode",
                       "restore_prompts")
    _USER_EDIT_PREFIXES = ("char_prompt_", "char_uc_", "char_active_",
                           "remove_character_", "char_position_")

    def set_param(self, key: str, value: Any) -> dict[str, Any] | None:
        context = self.context
        if key == "close":
            with _SESSION_SWAP_LOCK:
                context.img2img_session = {}
                context._img2img_close_count = self.close_count() + 1
                self._bump_session_revision()
            # 닫은 세션의 레이어 그림을 붙잡고 있지 않는다.
            self._prune_layer_cache()
            return self.module_state()
        if not context.img2img_session.get("active"):
            return context._toast("No active Img2Img session", level="error")
        if key == "model_override":
            try:
                model = self.validate_model_override(value)
            except ValueError as exc:
                return context._toast(str(exc), level="error")
            context.img2img_session["model_override"] = model
            return self.module_state()
        if key in self._USER_EDIT_KEYS or key.startswith(self._USER_EDIT_PREFIXES):
            context.img2img_session["user_edited"] = True
        if key == "position_mode":
            # ⚠️ **RAND 는 받지 않는다**(사용자 지정). 세션 캐릭터에는 뜻이 없다.
            mode = str(value or "").strip().lower()
            if mode not in {"auto", "custom"}:
                return context._toast("가상 캐릭터에는 AI's Choice/CUSTOM 만 있습니다", level="error")
            context.img2img_session["position_mode"] = mode
        elif key == "main_prompt":
            context.img2img_session["main_prompt"] = str(value or "")
        elif key == "negative_prompt":
            context.img2img_session["negative_prompt"] = str(value or "")
        elif key == "restore_prompts":
            return self._restore_prompts(value)
        elif key == "strength":
            context.img2img_session["strength"] = max(1, min(99, int(float(value))))
        elif key == "noise":
            context.img2img_session["noise"] = max(0, min(99, int(float(value))))
        elif key == "mask_draft_dirty":
            # 값은 필요 없다 - 위에서 이미 `user_edited` 를 세웠다. 세션 내용은 그대로
            # 두고(초안 자체는 브라우저 소유) 덮어쓰기 경고만 켜는 것이 전부다.
            pass
        elif key == "repeat":
            context.img2img_session["repeat"] = max(1, min(99, int(float(value))))
        elif key == "resize_1mp":
            return self._set_resize_1mp(context._coerce_bool(value))
        elif key == "mask_png":
            mask_bytes, preview, _ = self._decode_mask(str(value or ""))
            context.img2img_session["mode"] = "inpaint"
            context.img2img_session["mask_bytes"] = mask_bytes
            context.img2img_session["mask_preview"] = preview
            context.img2img_session["has_mask"] = True
            # 캔버스 모드에서는 사용자가 칠한 것을 따로 붙잡아 둔다 - 오프셋을 다시
            # 옮기면 빈 곳 마스크가 달라지므로 합성을 매번 새로 해야 한다.
            context.img2img_session["user_mask_bytes"] = mask_bytes
            context.img2img_session["user_mask_canvas"] = self._canvas_size(context.img2img_session)
            if context.img2img_session.get("canvas_active"):
                return self._recompose_canvas()
        elif key == "clear_mask":
            context.img2img_session["mask_bytes"] = b""
            context.img2img_session["mask_preview"] = ""
            context.img2img_session["has_mask"] = False
            context.img2img_session["user_mask_bytes"] = b""
            context.img2img_session["user_mask_canvas"] = self._canvas_size(context.img2img_session)
            if context.img2img_session.get("canvas_active"):
                return self._recompose_canvas()
        elif key == "auto_mask":
            return self._auto_mask()
        elif key.startswith("layer_"):
            return self._layer_command(key, value)
        elif key == "canvas_active":
            return self._set_canvas_active(context._coerce_bool(value))
        elif key == "canvas_size":
            return self._set_canvas_size(value)
        elif key == "base_offset":
            return self._set_base_offset(value)
        elif key == "base_scale":
            # 값만 오면 캔버스 한가운데 기준. `{"value":…, "at":{"x":…,"y":…}}` 로 오면
            # 그 점을 붙잡는다(휠·중앙버튼 드래그가 커서를 붙잡는 데 쓴다).
            if isinstance(value, dict):
                return self._set_base_transform(scale=value.get("value"), at=value.get("at"))
            return self._set_base_transform(scale=value)
        elif key == "base_rotation":
            if isinstance(value, dict):
                return self._set_base_transform(rotation=value.get("value"), at=value.get("at"))
            return self._set_base_transform(rotation=value)
        elif key == "base_reset":
            state = context.img2img_session
            state["base_scale"], state["base_rotation"] = 1.0, 0.0
            state["base_offset_x"] = state["base_offset_y"] = 0
            state["base_flip_x"] = state["base_flip_y"] = False
            # 캔버스 크기도 원본으로 되돌린다. 이게 곧 "원본 그대로" 상태다 -
            # 화면의 `가상 캔버스` 토글이 하던 일을 초기화가 대신한다(사용자 지적
            # 2026-08-26: "역할이 모호합니다"). 실제로 토글은 켜나 끄나 결과가 같았다:
            # 캔버스=원본 크기 · 오프셋 0 · 배율 1 · 회전 0 이면 `build_payload` 가
            # 원본을 그대로 돌려주고 빈 곳 마스크도 안 생긴다.
            base_w = int(state.get("base_width") or 0)
            base_h = int(state.get("base_height") or 0)
            if base_w > 0 and base_h > 0:
                state["canvas_width"], state["canvas_height"] = base_w, base_h
            return self._recompose_canvas() if state.get("canvas_active") else self.module_state()
        elif key.startswith("char_position_"):
            index = context._index_from_key(key, "char_position_")
            chars = context.img2img_session.setdefault("characters", [])
            if index is not None and 0 <= index < len(chars):
                chars[index]["position"] = self._normalized_position(value)
        elif key == "add_character":
            context.img2img_session.setdefault("characters", []).append(
                {"active": True, "prompt": "", "uc": "", "position": self._new_character_seat()})
        elif key.startswith("remove_character_"):
            index = context._index_from_key(key, "remove_character_")
            chars = context.img2img_session.setdefault("characters", [])
            if index is not None and 0 <= index < len(chars):
                chars.pop(index)
        elif key.startswith("char_active_"):
            index = context._index_from_key(key, "char_active_")
            chars = context.img2img_session.setdefault("characters", [])
            if index is not None and 0 <= index < len(chars):
                chars[index]["active"] = context._coerce_bool(value)
        elif key.startswith("char_prompt_"):
            index = context._index_from_key(key, "char_prompt_")
            chars = context.img2img_session.setdefault("characters", [])
            if index is not None and 0 <= index < len(chars):
                chars[index]["prompt"] = str(value or "")
        elif key.startswith("char_uc_"):
            index = context._index_from_key(key, "char_uc_")
            chars = context.img2img_session.setdefault("characters", [])
            if index is not None and 0 <= index < len(chars):
                chars[index]["uc"] = str(value or "")
        elif key == "generate":
            state = context.img2img_session
            if str(state.get("generation_status") or "idle") in {"submitting", "queued", "running"}:
                return self.module_state({
                    "_headless_extra_messages": [
                        context._toast("Img2Img generation is already queued or running", level="info")
                    ]
                })
            sequence = int(state.get("generation_sequence", 0) or 0) + 1
            submission_id = f"{int(state.get('window_id', 0) or 0)}:{sequence}"
            repeat = max(1, min(99, int(state.get("repeat", 1) or 1)))
            state.update({
                "generation_sequence": sequence,
                "generation_submission_id": submission_id,
                "generation_status": "submitting",
                "generation_expected_count": repeat,
                "generation_dispatch_count": 0,
                "generation_queued_count": 0,
                "generation_started_count": 0,
                "generation_completed_count": 0,
                "generation_failed_count": 0,
                "generation_request_ids": [],
                "generation_dispatch_indices": [],
                "generation_started_request_ids": [],
                "generation_terminal_request_ids": [],
                "generation_error": "",
            })
            try:
                commands = self.generation_commands(submission_id=submission_id)
            except Exception as exc:
                # 직접 WebSocket 호출이나 stale UI에서도 준비 실패가 `submitting`으로
                # 고착되지 않게 한다. 세션/소스는 유지해 전제 보완 후 재시도할 수 있다.
                state["generation_status"] = "error"
                state["generation_error"] = str(exc)
                raise
            return self.module_state({"_headless_generation_commands": commands})
        else:
            return None
        return self.module_state()

    def _set_resize_1mp(self, enabled: bool) -> dict[str, Any]:
        """1MP 리사이즈 토글: 보관해 둔 원본 바이트에서 세션 이미지를 재파생한다."""
        context = self.context
        session = context.img2img_session
        if bool(session.get("resize_1mp", True)) == enabled:
            session["resize_1mp"] = enabled
            return self.module_state()
        source_bytes = session.get("source_bytes") or session.get("image_bytes") or b""
        try:
            image = self._session_image_from_bytes(bytes(source_bytes), resize_1mp=enabled)
        except Exception:
            return context._toast("이미지 리사이즈에 실패했습니다", level="error")
        size_changed = (int(session.get("width") or 0), int(session.get("height") or 0)) != image.size
        preview, preview_width, preview_height = self._image_preview_data_url(image)
        session["resize_1mp"] = enabled
        session["image_bytes"] = self._image_to_png_bytes(image)
        session["width"] = int(image.width)
        session["height"] = int(image.height)
        session["preview"] = preview
        session["preview_width"] = preview_width
        session["preview_height"] = preview_height
        if size_changed and (session.get("has_mask") or session.get("mask_bytes")):
            # 마스크는 세션 해상도 기준 좌표라 크기가 바뀌면 더 이상 유효하지 않다.
            session["mask_bytes"] = b""
            session["mask_preview"] = ""
            session["has_mask"] = False
        if size_changed:
            # ⚠️ **캔버스도 따라가야 한다.** 이 함수는 옛 img2img 팝업 시절 것이라
            #    "이미지 = 캔버스" 를 전제하고 `width/height` 만 고쳤다. V5 가상
            #    캔버스에서는 둘이 따로 살아서, 안 맞추면 새 크기의 베이스가 **옛
            #    크기의 캔버스** 안에 앉아 화면과 좌표가 어긋난다(POS 원도 같이 틀어진다).
            #    마스크를 이미 버리는 자리이므로 배치도 함께 처음 상태로 돌린다 -
            #    반만 맞추면 어디가 진짜인지 알 수 없게 된다.
            session["canvas_width"] = int(image.width)
            session["canvas_height"] = int(image.height)
            session["base_width"] = int(image.width)
            session["base_height"] = int(image.height)
            session["base_offset_x"] = 0
            session["base_offset_y"] = 0
            session["base_scale"] = 1.0
            session["base_rotation"] = 0.0
            session["base_flip_x"] = session["base_flip_y"] = False
        if session.get("canvas_active"):
            # ⚠️ 캔버스 세션은 **합성으로 끝낸다.** 위에서 만든 미리보기는 베이스 한 장뿐이라,
            #    그대로 돌려주면 화면에는 원본만 보이는데(숨긴 베이스가 다시 보이고 올린 레이어 ·
            #    옮긴 자리가 사라진다) 생성은 남아 있던 `canvas_dirty` 로 다시 합성해 **다른 그림**을
            #    보낸다(Codex 리뷰 2026-10-05: 1024x1024 처럼 크기가 그대로인 그림에서 드러났다).
            #    미리보기 · 마스크 · 전송본을 같은 길(`_recompose_canvas`)로 맞춘다.
            if size_changed:
                # 칠한 마스크는 옛 캔버스의 것이다 - 남겨 두면 방금 버린 마스크가 합성에서 되살아난다.
                session["user_mask_bytes"] = b""
                session["user_mask_canvas"] = (int(image.width), int(image.height))
            return self._recompose_canvas()
        return self.module_state()

    # ------------------------------------------------------------------
    # V5 가상 캔버스
    # ------------------------------------------------------------------

    def _new_character_seat(self) -> dict[str, float] | None:
        """새로 더한 슬롯이 설 자리 - **캔버스 한가운데**(캔버스 픽셀).

        ⚠️ 좌표 없이 두면 안 된다. NAI 는 한 명이라도 좌표가 비면 `use_coords` 를
           통째로 끄므로(`core/api_service.py` 의 `coords_given`), 사람을 하나
           더하는 것만으로 **원래 있던 사람들의 배치까지 사라진다.**
           실측(2026-08-26): C1·C2 를 앉힌 뒤 C3 에 글자를 적자 use_coords 가
           True -> False 로 떨어졌다(사용자 제보 + 스크린샷).

        ⚠️ 다만 **아무도 좌표가 없는 판은 깨지 않는다.** 원본이 좌표를 안 쓰던
           그림이면 복원된 슬롯이 전부 좌표 없이 들어온다 - 거기에 새 슬롯만 자리를
           주면 섞인 상태가 되어, 화면에는 표식이 서는데 NAI 는 여전히 전원을
           자동 배치한다(표식이 거짓말을 한다). 그 판은 그대로 자동 배치로 둔다.

        캔버스를 안 쓰는 옛 팝업 경로는 좌표 자체가 없는 길이라 건드리지 않는다.
        """
        state = self.context.img2img_session or {}
        if not state.get("canvas_active"):
            return None
        width = int(state.get("canvas_width") or 0)
        height = int(state.get("canvas_height") or 0)
        if width <= 0 or height <= 0:
            return None
        seated = [c for c in (state.get("characters") or []) if c.get("active", True)]
        if seated and not any(isinstance(c.get("position"), dict) for c in seated):
            return None
        return {"x": width / 2, "y": height / 2}

    @staticmethod
    def _normalized_position(value: Any) -> dict[str, float] | None:
        """캔버스 픽셀 좌표 {x, y}. 못 읽으면 None(= 좌표 없음)."""
        if not isinstance(value, dict):
            return None
        try:
            return {"x": float(value.get("x")), "y": float(value.get("y"))}
        except (TypeError, ValueError):
            return None

    def _base_image(self):
        """세션의 원본(베이스) 이미지. 캔버스 합성은 늘 여기서 다시 시작한다 -
        합성 결과를 다시 합성하면 배경이 겹겹이 쌓인다.

        ⚠️ 세션이 사는 동안 이 그림은 **안 바뀐다.** 그런데 조작 한 번마다 PNG 를
           다시 디코드하고 1MP 로 다시 줄이고 있었다(실측 9ms). 창 번호와 리사이즈
           설정이 그대로면 쓰던 것을 그대로 준다.
        """
        state = self.context.img2img_session
        source = state.get("source_bytes") or state.get("image_bytes")
        if not source:
            raise RuntimeError("Img2Img source image is unavailable")
        resize_1mp = bool(state.get("resize_1mp", True))
        key = (int(state.get("window_id", 0) or 0), resize_1mp, len(source))
        cached = getattr(self, "_base_image_cache", None)
        if cached and cached[0] == key:
            return cached[1]
        image = self._session_image_from_bytes(bytes(source), resize_1mp=resize_1mp)
        self._base_image_cache = (key, image)
        return image

    def _anchor_from_canvas_point(
        self, point: Any, layer_id: str = "base"
    ) -> tuple[float, float, float, float] | None:
        """캔버스의 한 점을 '지금 그림의 어느 자리인가' 로 바꿔 둔다.

        확대/회전을 하고 나서도 그 점이 같은 자리를 가리키게 하려면, 변형 **전에**
        비율로 재 둬야 한다. `layer_id` 가 어느 레이어의 자리로 잴지 정한다.

        ⚠️ 점을 안 주면 **캔버스 한가운데**다. 예전에는 앵커가 아예 없어 놓인 상자의
           좌상단이 고정됐고, 그래서 키울수록 그림이 우하단으로 도망갔다(실측: 200%
           에서 그림 한가운데가 캔버스 우하단 모서리, 400% 에서는 화면 밖).
        """
        state = self.context.img2img_session
        layer = None if layer_id == "base" else self._find_layer(state, layer_id)
        if layer_id != "base" and layer is None:
            return None
        canvas_w = int(state.get("canvas_width") or 0)
        canvas_h = int(state.get("canvas_height") or 0)
        source = layer if layer is not None else state
        placed_w = int(source.get("placed_width") or 0)
        placed_h = int(source.get("placed_height") or 0)
        if canvas_w <= 0 or canvas_h <= 0 or placed_w <= 0 or placed_h <= 0:
            return None
        try:
            anchor_x = float(point["x"])
            anchor_y = float(point["y"])
        except (TypeError, ValueError, KeyError):
            anchor_x, anchor_y = canvas_w / 2.0, canvas_h / 2.0
        if layer is not None:
            off_x = float(layer.get("offset_x") or 0)
            off_y = float(layer.get("offset_y") or 0)
        else:
            off_x = float(state.get("base_offset_x") or 0)
            off_y = float(state.get("base_offset_y") or 0)
        return (
            anchor_x,
            anchor_y,
            (anchor_x - off_x) / placed_w,
            (anchor_y - off_y) / placed_h,
        )

    def _compose_layers(
        self,
        base: Any,
        canvas_w: int,
        canvas_h: int,
        *,
        user_mask: Any = None,
        anchor: tuple[float, float, float, float] | None = None,
        anchor_layer: str = "base",
        encode_canvas: bool = False,
    ) -> dict[str, Any]:
        """베이스와 덧붙인 레이어를 `layer_order` 대로 쌓는다. 기하는 `compose_layers` 가 SSOT.

        ⚠️ `_recompose_canvas` 와 `_auto_mask` 가 **같은 함수**를 지난다. 자동 마스킹이
           베이스만 보고 빈 곳을 재면, 올려 둔 이미지가 덮은 자리까지 칠해 그 이미지를
           지워 버린다.
        """
        from utils.v5_inpaint_canvas import compose_layers

        state = self.context.img2img_session
        by_id = {str(layer.get("id")): layer for layer in state.get("layers") or []}
        specs: list[dict[str, Any]] = []
        for layer_id in self._layer_order(state):
            if layer_id == "base":
                specs.append({
                    "id": "base",
                    "image": self._oriented(base, state.get("base_flip_x"), state.get("base_flip_y")),
                    "offset_x": int(state.get("base_offset_x") or 0),
                    "offset_y": int(state.get("base_offset_y") or 0),
                    "scale": state.get("base_scale", 1.0),
                    "rotation": state.get("base_rotation", 0.0),
                    "visible": state.get("base_visible", True) is not False,
                    "anchor": anchor if anchor_layer == "base" else None,
                })
                continue
            layer = by_id.get(layer_id)
            image = self._layer_image(layer) if layer else None
            if image is None:
                continue
            specs.append({
                "id": layer_id,
                "image": self._oriented(image, layer.get("flip_x"), layer.get("flip_y")),
                "offset_x": int(layer.get("offset_x") or 0),
                "offset_y": int(layer.get("offset_y") or 0),
                "scale": layer.get("scale", 1.0),
                "rotation": layer.get("rotation", 0.0),
                "visible": layer.get("visible", True) is not False,
                "anchor": anchor if anchor_layer == layer_id else None,
            })
        return compose_layers(
            specs, canvas_w=canvas_w, canvas_h=canvas_h,
            user_mask=user_mask, encode_canvas=encode_canvas,
        )

    def _recompose_canvas(
        self,
        anchor: tuple[float, float, float, float] | None = None,
        *,
        encode_canvas: bool = False,
        anchor_layer: str = "base",
    ) -> dict[str, Any]:
        """캔버스/오프셋/칠한 마스크로 전송용 이미지와 마스크를 다시 만든다.

        ⚠️ `encode_canvas=False` 면 **전송용 PNG 를 만들지 않는다.** 조작 한 번마다
           캔버스 전체를 PNG 로 굽고 있었는데(실측 62ms), 그건 생성할 때나 필요한
           물건이다. 대신 `canvas_dirty` 를 세워 두고, `generation_commands` 가
           그때 한 번 굽는다.

        `anchor` 는 `anchor_layer` 레이어에만 먹는다(확대/회전한 그 레이어).
        """
        from PIL import Image

        state = self.context.img2img_session
        base = self._base_image()
        state["base_width"], state["base_height"] = int(base.width), int(base.height)

        canvas_w = int(state.get("canvas_width") or base.width)
        canvas_h = int(state.get("canvas_height") or base.height)

        user_mask = None
        raw = state.get("user_mask_bytes") or b""
        if raw:
            try:
                user_mask = Image.open(io.BytesIO(bytes(raw))).convert("L")
                # ⚠️ 칠한 마스크는 NAI 규약대로 **1/8 로 줄여** 보관돼 있다
                #    (`_decode_mask` -> `decode_mask_to_small_png`). 그대로 넘기면
                #    `merge_masks` 가 첫 겹의 크기를 기준으로 삼아 빈 곳 마스크까지
                #    1/8 로 끌어내리고, `downscale_mask` 가 거기서 또 1/8 을 한다
                #    -> 1/64. 캔버스 좌표로 되돌려 놓고 합쳐야 한다.
                # 1) 먼저 **자기 캔버스**로 되돌린다. 저장본은 1/8 축소본이라
                #    그대로 넘기면 `merge_masks` 가 첫 겹의 크기를 기준으로 삼아
                #    빈 곳 마스크까지 1/8 로 끌어내리고 `downscale_mask` 가 거기서
                #    또 1/8 을 한다 -> 1/64.
                own_w, own_h = self._user_mask_canvas(state, canvas_w, canvas_h)
                if user_mask.size != (own_w, own_h):
                    user_mask = user_mask.resize((own_w, own_h), Image.Resampling.NEAREST)
                # 2) 그 뒤 캔버스가 바뀌었으면 **늘리지 말고** 넓히거나 잘라낸다.
                #    칠한 자국은 "여기를 다시 그려라" 는 표시라 캔버스 좌표에 붙어
                #    있어야 한다. 예전에는 새 크기로 resize 해서, 캔버스 비율을 바꾸면
                #    얼굴에 칠한 자국이 얼굴 밖으로 미끄러졌다(실측 2026-08-27:
                #    1216x832 -> 832x1216 에서 (300,204) 가 (205,298) 로 갔다).
                #    캔버스 원점은 늘 좌상단이므로 그 기준으로 맞춘다.
                if (own_w, own_h) != (canvas_w, canvas_h):
                    moved = Image.new("L", (canvas_w, canvas_h), 0)
                    moved.paste(user_mask, (0, 0))      # 넘치는 부분은 PIL 이 자른다
                    user_mask = moved
                    # ⚠️ **잘린 것을 저장하지 않는다.** 한때 여기서 새 크기로 다시
                    #    적었는데, 캔버스를 줄이면 바깥으로 나간 자국이 **영영**
                    #    사라져 다시 넓혀도 못 돌아왔다(Codex 리뷰 2026-08-27).
                    #    저장본은 칠할 때의 캔버스 그대로 두고, 쓸 때만 맞춘다 -
                    #    줄였다 넓히면 가려졌던 자국이 그대로 돌아온다.
                    #    화면용 미리보기는 지금 캔버스 기준이라 여기서 만든다.
                    state["mask_preview"] = self._mask_preview_data_url(user_mask)
            except Exception as exc:   # noqa: BLE001 - 마스크 하나 때문에 세션이 죽으면 안 된다
                print(f"[v5-canvas] user mask unreadable: {exc}", flush=True)
                user_mask = None

        payload = self._compose_layers(
            base, canvas_w, canvas_h,
            user_mask=user_mask, anchor=anchor, anchor_layer=anchor_layer,
            encode_canvas=encode_canvas,
        )
        if encode_canvas:
            state["image_bytes"] = payload["canvas_bytes"]
            state["canvas_dirty"] = False
        else:
            # 전송본은 미뤄 둔다. 화면은 아래 미리보기만 있으면 된다.
            state["canvas_dirty"] = True
        state["width"], state["height"] = payload["width"], payload["height"]
        # 가두고 앵커를 먹인 뒤의 기하를 각 레이어에 되적는다 - 화면은 이 값으로
        # 선택 테두리를 그리고, 다음 조작은 이 값에서 시작한다.
        geometry = payload["layers"]
        base_geo = geometry["base"]
        state["base_offset_x"], state["base_offset_y"] = base_geo["offset_x"], base_geo["offset_y"]
        state["placed_width"], state["placed_height"] = base_geo["placed_width"], base_geo["placed_height"]
        state["base_scale"], state["base_rotation"] = base_geo["scale"], base_geo["rotation"]
        for layer in state.get("layers") or []:
            geo = geometry.get(str(layer.get("id")))
            if geo:
                layer.update(geo)
        state["mask_bytes"] = payload["mask_bytes"]
        state["has_mask"] = bool(payload["has_mask"])
        if payload["has_mask"]:
            state["mode"] = "inpaint"
        preview, preview_w, preview_h = self._image_preview_data_url(payload["canvas_image"])
        state["preview"], state["preview_width"], state["preview_height"] = preview, preview_w, preview_h
        return self.module_state()

    def _auto_mask(self) -> dict[str, Any]:
        """빈 곳과 **그 경계**를 한 번에 칠한다(사용자 지정 2026-08-26).

        ⚠️ 빈 곳만 딱 열면 이음매가 그대로 남는다. 베이스를 밀거나 돌린 자리에는 늘
           경계가 생기고, 그 위를 조금 덮어야 모델이 이어 그린다.
        ⚠️ 부풀리기는 **1/8 마스크 위에서** 한다. 캔버스 크기에서 16px 커널을 돌리면
           1216x832 기준 수천만 번 비교다 - 어차피 NAI 로는 1/8 이 나간다.
        """
        from PIL import Image

        from utils.v5_inpaint_canvas import (
            AUTO_MASK_RADIUS_PX,
            MASK_SCALE,
            dilate_mask,
            downscale_mask,
            mask_is_empty,
            merge_masks,
            png_bytes,
        )

        state = self.context.img2img_session
        base = self._base_image()
        canvas_w = int(state.get("canvas_width") or base.width)
        canvas_h = int(state.get("canvas_height") or base.height)
        # 지금 놓인 그대로의 빈 곳. 기하는 `compose_layers` 가 SSOT 다 - 여기서 다시
        # 계산하면 화면이 보는 것과 어긋날 자리가 생긴다. 올려 둔 레이어가 덮은 곳은
        # 빈 곳이 아니다(베이스만 보면 그 레이어를 칠해 지운다).
        # 빈 곳만 알면 된다 - 캔버스를 굽고 버릴 이유가 없다(62ms).
        probe = self._compose_layers(base, canvas_w, canvas_h, user_mask=None, encode_canvas=False)
        gap = probe.get("mask_image")
        if gap is None or mask_is_empty(gap):
            return self.context._toast(
                "빈 곳이 없습니다 - 캔버스를 넓히거나 베이스를 옮겨 보세요", level="error"
            )
        grown = dilate_mask(downscale_mask(gap), AUTO_MASK_RADIUS_PX, scale=MASK_SCALE)
        # ⚠️ 손으로 칠한 것을 **덮지 않는다.** `자동으로 마스킹을 해준다` 는 더하는 것이지
        #    지우는 것이 아니다 - 예전에는 그대로 덮어써서 칠한 자리가 사라졌다
        #    (Codex 리뷰 2026-08-26 BLOCK 2). 지우는 길은 `마스크 지우기` 가 따로 있다.
        painted = state.get("user_mask_bytes") or b""
        if painted:
            try:
                existing = Image.open(io.BytesIO(bytes(painted))).convert("L")
                if existing.size != grown.size:
                    existing = existing.resize(grown.size, Image.Resampling.NEAREST)
                grown = merge_masks(grown, existing) or grown
            except Exception as exc:   # noqa: BLE001 - 칠한 것 하나 때문에 자동 마스킹이 죽으면 안 된다
                print(f"[v5-canvas] painted mask unreadable, auto mask only: {exc}", flush=True)
        state["mode"] = "inpaint"
        state["user_mask_bytes"] = png_bytes(grown)
        state["user_mask_canvas"] = (canvas_w, canvas_h)
        state["mask_preview"] = self._mask_preview_data_url(
            grown.resize((canvas_w, canvas_h), Image.Resampling.NEAREST))
        print(f"[v5-canvas] auto mask: gap + {AUTO_MASK_RADIUS_PX}px edge", flush=True)
        return self._recompose_canvas()

    def _set_canvas_active(self, active: bool) -> dict[str, Any]:
        state = self.context.img2img_session
        state["canvas_active"] = bool(active)
        if not active:
            # 캔버스를 끄면 예전 길로 돌아간다 - 베이스를 그대로 전송한다.
            base = self._base_image()
            state["image_bytes"] = self._image_to_png_bytes(base)
            state["canvas_dirty"] = False      # 방금 구웠다
            state["width"], state["height"] = int(base.width), int(base.height)
            state["base_offset_x"] = state["base_offset_y"] = 0
            state["mask_bytes"] = state.get("user_mask_bytes") or b""
            state["has_mask"] = bool(state["mask_bytes"])
            preview, pw, ph = self._image_preview_data_url(base)
            state["preview"], state["preview_width"], state["preview_height"] = preview, pw, ph
            return self.module_state()
        return self._recompose_canvas()

    @staticmethod
    def _canvas_size(state: dict[str, Any]) -> tuple[int, int]:
        """이 세션의 캔버스 크기(픽셀). 아직 없으면 베이스 크기다."""
        return (int(state.get("canvas_width") or state.get("base_width") or 1),
                int(state.get("canvas_height") or state.get("base_height") or 1))

    @staticmethod
    def _user_mask_canvas(state: dict[str, Any], canvas_w: int, canvas_h: int) -> tuple[int, int]:
        """저장된 칠한 마스크가 **어느 캔버스**의 것인가.

        적어 둔 것이 없으면(옛 세션) 지금 캔버스의 것으로 본다 - 예전 동작 그대로다.
        """
        own = state.get("user_mask_canvas")
        if isinstance(own, (tuple, list)) and len(own) == 2:
            try:
                width, height = int(own[0]), int(own[1])
                if width > 0 and height > 0:
                    return width, height
            except (TypeError, ValueError):
                pass
        return int(canvas_w), int(canvas_h)

    @staticmethod
    def _mask_preview_data_url(mask: Any) -> str:
        """칠한 마스크의 화면용 data URL. 손으로 짜던 자리가 여럿이라 하나로 모은다.

        ⚠️ **알파를 함께 싣는다(LA).** 화면은 CSS `mask-image` 로 쓰는데, 알파가 없는
           흑백 PNG 는 브라우저가 전체를 불투명으로 보아 그림 전체가 덮인다
           (사용자 제보 2026-08-27). L 채널은 그대로라 파이썬 쪽 소비자는 그대로다.
        """
        from PIL import Image

        from utils.v5_inpaint_canvas import png_bytes

        flat = mask if mask.mode == "L" else mask.convert("L")
        return "data:image/png;base64," + base64.b64encode(
            png_bytes(Image.merge("LA", (flat, flat)))).decode("ascii")

    def _set_canvas_size(self, value: Any) -> dict[str, Any]:
        from core.resolution_utils import parse_resolution_pair, snap_resolution_to_multiple

        pair = parse_resolution_pair(value)
        if not pair:
            return self.context._toast("캔버스 해상도를 읽지 못했습니다", level="error")
        width, height = snap_resolution_to_multiple(*pair)
        state = self.context.img2img_session
        state["canvas_width"], state["canvas_height"] = int(width), int(height)
        state["canvas_active"] = True
        return self._recompose_canvas()

    def _set_base_transform(
        self, *, scale: Any = None, rotation: Any = None, at: Any = None
    ) -> dict[str, Any]:
        """확대/회전. 오프셋과 달리 **캔버스를 자동으로 켜지 않는다** - 캔버스가 꺼진
        상태에서 베이스를 돌리면 전송 이미지가 말없이 달라져 예전 동작이 깨진다.

        `at` 은 붙잡을 캔버스 좌표. 안 주면 캔버스 한가운데다.
        ⚠️ 앵커는 **바꾸기 전에** 재야 한다 - 바꾼 뒤에 재면 이미 도망간 자리를 잰다.
        """
        from utils.v5_inpaint_canvas import clamp_scale, normalize_rotation

        state = self.context.img2img_session
        anchor = self._anchor_from_canvas_point(at if isinstance(at, dict) else None)
        if scale is not None:
            state["base_scale"] = clamp_scale(scale)
        if rotation is not None:
            state["base_rotation"] = normalize_rotation(rotation)
        if not state.get("canvas_active"):
            return self.module_state()
        return self._recompose_canvas(anchor)

    def _set_base_offset(self, value: Any) -> dict[str, Any]:
        position = self._normalized_position(value)
        if position is None:
            return self.context._toast("베이스 위치를 읽지 못했습니다", level="error")
        state = self.context.img2img_session
        state["base_offset_x"] = int(round(position["x"]))
        state["base_offset_y"] = int(round(position["y"]))
        state["canvas_active"] = True
        return self._recompose_canvas()

    def composed_canvas_png(self) -> bytes:
        """지금 캔버스에 놓인 그대로를 PNG 로 굽는다 — **생성하지 않는다**.

        캐릭터 에셋은 세로 스탠딩을 기대하는데 결과가 가로면 그대로 저장돼 오작동한다
        (사용자 제보 2026-08-31: 1152x896 을 저장했다). 그래서 저장 전에 704x1344
        캔버스에 맞춰 놓고, 그 합성본을 에셋으로 넘긴다.

        ⚠️ 조작 때마다 굽지 않는다(`encode_canvas=False` 가 기본, 실측 62ms).
           여기서만 한 번 굽는다.
        """
        state = self.context.img2img_session
        if not state.get("canvas_active"):
            raise ValueError("캔버스가 열려 있지 않습니다.")
        if state.get("canvas_dirty", True) or not state.get("image_bytes"):
            self._recompose_canvas(encode_canvas=True)
        data = state.get("image_bytes") or b""
        if not data:
            raise ValueError("캔버스를 합성하지 못했습니다.")
        return bytes(data)

    def generation_commands(self, *, submission_id: str = "") -> list[dict[str, Any]]:
        state = self.context.img2img_session
        # ⚠️ 조작 중에는 전송본을 안 굽는다(`_recompose_canvas(encode_canvas=False)`).
        #    **여기가 그것을 굽는 유일한 자리다** - 빠뜨리면 화면과 다른 옛 그림이
        #    NAI 로 나간다. `image_bytes` 를 읽는 곳은 여기뿐이라 이 한 줄로 족하다.
        if state.get("canvas_dirty") and state.get("canvas_active"):
            self._recompose_canvas(encode_canvas=True)
        if not state.get("image_bytes"):
            raise RuntimeError("Img2Img source image is unavailable")
        mode = str(state.get("mode") or "img2img")
        if mode == "inpaint" and not state.get("mask_bytes"):
            raise RuntimeError("Inpaint mask is required")
        overrides: dict[str, Any] = {
            "input": str(state.get("main_prompt") or ""),
            "_raw_input": str(state.get("main_prompt") or ""),
            "negative_prompt": str(state.get("negative_prompt") or ""),
            "strength": self.strength_value(state.get("strength", 70)),
            "noise": max(0, min(99, int(state.get("noise", 0) or 0))) / 100.0,
            "image_bytes": state["image_bytes"],
            "width": int(state.get("width") or 832),
            "height": int(state.get("height") or 1216),
            "type": "inpaint" if mode == "inpaint" else "img2img",
            "_remote_queue_source": "Inpaint" if mode == "inpaint" else "Img2Img",
            "_remote_queue_label": str(state.get("source_label") or "Result Image"),
        }
        if state.get("model_override"):
            overrides["model"] = state["model_override"]
        if mode == "inpaint":
            overrides["mask_bytes"] = state.get("mask_bytes")
            # Empty means zero session characters, never a fallback to the main module.
            overrides["_inpaint_session_characters"] = True
            # ⚙ 요청 옵션(원본 덮기 · 강도 100% 의 img2img · color_correct). 값은 서버가 쥐므로 세션을 어느
            # 길로 열었든 여기서 같은 값이 실린다. **기본값이면 아무 키도 안 싣는다** - 요청이 예전과 같다.
            from core import nai_inpaint_request_options

            overrides.update(nai_inpaint_request_options.request_overrides(self.context))
        # ⚠️ 예전에는 (prompt, uc) 튜플만 실어 **좌표가 통째로 버려졌다**
        #    (api_service: "Sketchbook은 위치 미지원 -> 기본값(0.5, 0.5)").
        #    dict 로 실으면 그쪽이 position 을 함께 읽는다. 좌표를 안 준 캐릭터가
        #    하나라도 있으면 NAI 쪽에서 use_coords 가 꺼지므로(전원분이 있어야 켜짐)
        #    섞여 있어도 예전과 같은 결과가 된다.
        from utils.v5_inpaint_canvas import to_canvas_position

        canvas_w = int(state.get("width") or 0)
        canvas_h = int(state.get("height") or 0)
        char_data = []
        policy = self.position_policy() if mode == "inpaint" else "continuous"
        for character in state.get("characters") or []:
            if policy == "none":
                break
            if not character.get("active", True):
                continue
            prompt = str(character.get("prompt") or "").strip()
            if not prompt:
                continue
            entry = {"prompt": prompt, "uc": str(character.get("uc") or "").strip()}
            position = character.get("position")
            # ⚠️ AUTO 면 좌표를 **안 싣는다.** `api_service` 의 `coords_given` 이 전원분
            #    좌표가 있을 때만 켜지므로, 안 실으면 저절로 `use_coords:false` 가 되어
            #    공홈의 AI's Choice 와 같아진다([[project_pos_auto_ai_choice]]).
            #    좌표를 지우는 것이 아니라 **이번 요청에만 안 싣는다** - CUSTOM 으로
            #    되돌리면 앉혀 둔 자리가 그대로 살아난다.
            if str(state.get("position_mode") or "custom").lower() == "auto":
                position = None
            if isinstance(position, dict):
                ratio = to_canvas_position(canvas_w, canvas_h, position.get("x"), position.get("y"))
                if ratio:
                    if policy == "grid5":
                        # Use the unrounded ratio: 0.1999 belongs to the first cell.
                        ratio = {
                            axis: (2 * min(4, max(0, math.floor(
                                min(1.0, max(0.0, float(position[axis]) / size)) * 5
                            ))) + 1) / 10
                            for axis, size in (("x", canvas_w), ("y", canvas_h))
                        }
                    entry["position"] = ratio
            char_data.append(entry)
        if char_data:
            overrides["sketchbook_character_prompts"] = char_data
        repeat = max(1, min(99, int(state.get("repeat", 1) or 1)))
        if repeat > 1:
            overrides["img2img_batch_request"] = True
            overrides["img2img_batch_total"] = repeat
        overrides["img2img_batch_window_id"] = int(state.get("window_id", 0) or 0)
        submission_id = str(submission_id or state.get("generation_submission_id") or "")
        commands = []
        for index in range(repeat):
            command_overrides = dict(overrides)
            command_overrides["_img2img_window_id"] = int(state.get("window_id", 0) or 0)
            command_overrides["_img2img_submission_id"] = submission_id
            command_overrides["_img2img_submission_index"] = index
            commands.append({
                "type": "generate",
                "api_mode": "NAI",
                "overrides": command_overrides,
            })
        return commands
