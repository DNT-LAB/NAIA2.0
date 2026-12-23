"""Headless Auto Save and Save Directory module state service."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import os
from pathlib import Path
import threading
from typing import Any
import re

from core import image_classification
from core import result_image_payload_service as result_images
from core.headless_payload_utils import is_loopback_host


AUTO_SAVE_DEFAULTS = {
    "auto_save": True,
    "save_as_webp": False,
    "history_limit_enabled": False,
    "max_history_length": 2000,
    "memory_action": 1,
    # Ctrl+S 빠른 저장. 보고 있는 이미지를 지정 경로로 따로 남긴다.
    #   quicksave_mode   Auto Save 가 켜져 있을 때 원본을 어떻게 할지
    #                    copy = 남긴다(기본) / move = 원본을 지운다
    #                    Auto Save 가 꺼져 있으면 원본이 없으므로 항상 새로 쓴다.
    #   quicksave_dir    빈 문자열이면 저장 폴더와 같은 곳을 쓴다
    #   quicksave_folder date = 세션 시작 일자 폴더 아래 / flat = 지정 경로 바로 아래
    # 일괄 저장/다운로드 순서(사용자 요청 2026-08-31). 기록은 새것이 앞이라
    # 예전에는 **가장 나중에 만든 것부터** 번호가 붙었다 - 만든 순서가 자연스럽다.
    "bulk_save_order": "oldest",
    "quicksave_mode": "copy",
    "quicksave_dir": "",
    "quicksave_folder": "date",
}
BULK_SAVE_ORDER_OPTIONS = [
    {"value": "oldest", "label": "오래된 이미지 먼저"},
    {"value": "newest", "label": "최근 이미지 먼저"},
]
QUICKSAVE_MODE_OPTIONS = [
    {"value": "copy", "label": "복사 (원본 유지)"},
    {"value": "move", "label": "이동 (원본 삭제)"},
]
QUICKSAVE_FOLDER_OPTIONS = [
    {"value": "date", "label": "세션 일자 폴더 아래"},
    {"value": "flat", "label": "지정 경로 바로 아래"},
]
AUTO_SAVE_MEMORY_ACTION_OPTIONS = [
    {"value": 1, "label": "[1] 1장씩 자동저장+정리"},
    {"value": 2, "label": "[2] 1장씩 저장없이 삭제"},
    {"value": 3, "label": "[3] 자동생성 중단"},
]
SAVE_DIRECTORY_FILENAME_OPTIONS = [
    {"value": "number_only", "label": "번호만 (00001.png)"},
    {"value": "time_number", "label": "시간_번호 (143052_00001.png)"},
    {"value": "datetime", "label": "날짜_시간 (20250108_143052.png)"},
    {"value": "prompt", "label": "프롬프트 (prompt.png)"},
    {"value": "wildcard", "label": "와일드카드 (wildcard.png)"},
]
SAVE_DIRECTORY_CLASSIFICATION_OPTIONS = [
    {"value": "none", "label": "분류 없음"},
    {"value": "prompt_recognition", "label": "프롬프트 인식"},
    # 사용자 요청 2026-11-18: 할당량 때문에 4.5 와 5 를 오가며 만든 그림을 모델별로 가른다.
    # 모델 폴더는 NAI 그림만 만든다(ComfyUI · WebUI 는 나누지 않음 - 사용자 지정).
    {"value": "model_type", "label": "모델 종류 (V5 · V4.5 …)"},
    {"value": "model_type_prompt", "label": "모델 종류 → 프롬프트 인식"},
]
# NAI 모델 계열 -> 저장 하위 폴더 이름. 계열은 nai_model_contract 의 spec.family 다.
NAI_FAMILY_FOLDERS = {
    "v5": "V5",
    "v4.5": "V4.5",
    "v4.0": "V4",
    "v4": "V4",
    "v3": "V3",
}


# 뒤에서 도는 자동 저장(generation_runner._start_deferred_auto_save) - 같은 그림을 다른 길로 저장하면 그 저장을 기다린다.
# 안 기다리면 손 저장 · Ctrl+S 가 메모리 바이트로 파일을 하나 더 만든다(예전엔 저장이 끝난 뒤에야 화면에 떴다).
PENDING_AUTO_SAVE_WAIT_SECONDS = 60.0
_AUTO_SAVE_OWNER = threading.local()


@contextmanager
def auto_save_owner():
    """이 스레드가 그 자동 저장 자신이다 - 제 저장을 기다리지 않는다."""
    previous = getattr(_AUTO_SAVE_OWNER, "active", False)
    _AUTO_SAVE_OWNER.active = True
    try:
        yield
    finally:
        _AUTO_SAVE_OWNER.active = previous


def auto_save_in_flight(item: Any) -> bool:
    pending = getattr(item, "auto_save_pending", None)
    return pending is not None and not pending.is_set()


class HeadlessSaveService:
    def __init__(self, context: Any):
        self.context = context
        self._counter_lock = threading.Lock()

    def enforce_history_limit(self) -> tuple[list[Any], str]:
        """Apply the live/restored policy at insertion, under pool -> commit -> store locks.

        Never drop unsaved bytes if saving fails. Stop mode retains completed
        results (including manual/in-flight results beyond the limit); the
        generation runner stops loops before announcing completion.
        """
        context = self.context
        state = context.auto_save_state
        if not context._coerce_bool(state.get("history_limit_enabled", False)):
            return [], ""
        limit = context._coerce_int(state.get("max_history_length"), default=2000,
                                    minimum=100, maximum=10000)
        action = context._coerce_int(state.get("memory_action"), default=1, minimum=1, maximum=3)
        store = context.result_store
        with store.history_mutation():
            if action == 3:
                reason = (f"히스토리가 설정한 {limit}장에 도달하여 자동 생성을 중단했습니다."
                          if store.history_total() >= limit else "")
                return [], reason
            evicted = []
            while store.history_total() > limit:
                oldest = store._items[-1]
                if auto_save_in_flight(oldest):
                    break   # 뒤의 저장이 이 잠금을 기다린다 - 여기서 기다리면 서로 막힌다. 다음 장에서 다시 줄인다.
                if action == 1:
                    try:
                        context.save_history_item(oldest)
                    except Exception as exc:
                        return evicted, f"히스토리 자동 저장 실패: {exc}. 이미지를 유지하고 자동 생성을 중단했습니다."
                # Only release the in-memory entry. Saved files stay on disk.
                store.remove_item(oldest)
                evicted.append(oldest)
            return evicted, ""

    def history_limit_notice(self) -> str:
        """히스토리 큐 제한이 켜져 있을 때 **자동 생성 중에 무슨 일이 일어나는지** 한 줄. 꺼져 있으면 빈 글.

        Auto Gen 을 켜는 순간에 보여 준다(사용자 지정 2026-10-06). 제한은 설정 창 안에 있고 한 번 켜 두면
        잊기 쉬운데, 그 결과(멈춤 · 삭제)는 한참 뒤 자리를 비운 사이에 온다.
        """
        context = self.context
        state = context.auto_save_state
        if not context._coerce_bool(state.get("history_limit_enabled", False)):
            return ""
        limit = context._coerce_int(state.get("max_history_length"), default=2000, minimum=100, maximum=10000)
        action = context._coerce_int(state.get("memory_action"), default=1, minimum=1, maximum=3)
        total = context.result_store.history_total()
        head = f"히스토리 큐 제한이 켜져 있습니다({limit}장 · 지금 {total}장)"
        if action == 3:
            if total >= limit:
                return f"{head} — 이미 한도에 닿아 다음 한 장 뒤에 자동 생성이 멈춥니다."
            return f"{head} — {limit}장에 도달하면 자동 생성이 멈춥니다."
        if action == 2:
            return f"{head} — {limit}장을 넘으면 오래된 그림부터 저장 없이 지웁니다."
        return f"{head} — {limit}장을 넘으면 오래된 그림부터 저장한 뒤 히스토리에서 내립니다."

    def auto_save_state_payload(self) -> dict[str, Any]:
        context = self.context
        state = dict(AUTO_SAVE_DEFAULTS)
        state.update({
            key: context.auto_save_state.get(key)
            for key in AUTO_SAVE_DEFAULTS
            if key in context.auto_save_state
        })
        state["auto_save"] = context._coerce_bool(state["auto_save"])
        state["save_as_webp"] = context._coerce_bool(state["save_as_webp"])
        state["history_limit_enabled"] = context._coerce_bool(state["history_limit_enabled"])
        state["max_history_length"] = int(state["max_history_length"] or 2000)
        state["memory_action"] = int(state["memory_action"] or 1)
        state["unsaved_history_count"] = context.result_store.unsaved_history_count()
        state["memory_action_options"] = list(AUTO_SAVE_MEMORY_ACTION_OPTIONS)
        state["bulk_save_order"] = (str(state.get("bulk_save_order") or "oldest")
                                    if str(state.get("bulk_save_order")) in {"oldest", "newest"}
                                    else "oldest")
        state["bulk_save_order_options"] = list(BULK_SAVE_ORDER_OPTIONS)
        state["quicksave_mode"] = (str(state.get("quicksave_mode") or "copy")
                                   if str(state.get("quicksave_mode")) in {"copy", "move"}
                                   else "copy")
        state["quicksave_folder"] = (str(state.get("quicksave_folder") or "date")
                                     if str(state.get("quicksave_folder")) in {"date", "flat"}
                                     else "date")
        state["quicksave_dir"] = str(state.get("quicksave_dir") or "")
        state["quicksave_mode_options"] = list(QUICKSAVE_MODE_OPTIONS)
        state["quicksave_folder_options"] = list(QUICKSAVE_FOLDER_OPTIONS)
        # 실제로 어디에 떨어지는지 보여 준다 — 경로를 비워 두면 저장 폴더를 따라간다.
        state["quicksave_resolved"] = str(self.quicksave_directory())
        return context._module_state_payload("auto_save", state)

    # ── Ctrl+S 빠른 저장 ────────────────────────────────────────────────────
    def quicksave_directory(self) -> Path:
        """빠른 저장이 떨어질 폴더. 경로가 비면 저장 폴더를 따라간다."""
        context = self.context
        raw = str(context.auto_save_state.get("quicksave_dir") or "").strip()
        if raw:
            base = Path(raw).expanduser()
            if not base.is_absolute():
                base = context._output_root() / base
        else:
            base = self.current_save_directory(use_timestamp_folder=False)
        folder = str(context.auto_save_state.get("quicksave_folder") or "date")
        return base / context.session_timestamp if folder == "date" else base

    def quicksave_filename(self, source_name: str, caption: Path | None = None) -> str:
        """`<세션시작시간>_<원래 이름>`. 이름 규칙은 강제다(사용자 지정).

        같은 세션에서 같은 파일을 두 번 저장해도 덮어쓰지 않도록 번호를 붙인다.
        """
        stem = Path(str(source_name or "image.png")).stem
        suffix = Path(str(source_name or "image.png")).suffix or ".png"
        base = f"{self.context.session_timestamp}_{stem}"
        directory = self.quicksave_directory()
        name = f"{base}{suffix}"
        n = 2
        while (directory / name).exists() or not self.caption_fits(directory / name, caption):
            name = f"{base}_{n}{suffix}"
            n += 1
        return name

    def save_directory_state_payload(self, client_host: str | None = None) -> dict[str, Any]:
        context = self.context
        base_path = str(context.save_directory_state.get("base_path") or "output")
        use_timestamp_folder = context._coerce_bool(
            context.save_directory_state.get("use_timestamp_folder", True)
        )
        control_allowed = True if client_host is None else is_loopback_host(client_host)
        control_reason = "" if control_allowed else "Save directory control is local-only."
        state = {
            "base_path": base_path,
            "current_save_directory": str(self.current_save_directory(base_path, use_timestamp_folder)),
            "session_timestamp": context.session_timestamp,
            "use_timestamp_folder": use_timestamp_folder,
            "save_counter": int(context.save_directory_state.get("save_counter", 1) or 1),
            "filename_format": str(context.save_directory_state.get("filename_format") or "number_only"),
            "filename_format_options": list(SAVE_DIRECTORY_FILENAME_OPTIONS),
            "classification_method": str(context.save_directory_state.get("classification_method") or "none"),
            "classification_method_options": list(SAVE_DIRECTORY_CLASSIFICATION_OPTIONS),
            "classification_rules": str(context.save_directory_state.get("classification_rules") or ""),
            "control_allowed": control_allowed,
            "control_block_reason": control_reason,
            "browse_allowed": control_allowed,
            "browse_block_reason": control_reason,
        }
        return context._module_state_payload("save_directory", state)

    def set_auto_save_param(
        self,
        key: str,
        value: Any,
        *,
        client_host: str | None = None,
    ) -> dict[str, Any] | None:
        context = self.context
        if key == "quicksave_dir":
            # 임의의 절대 경로를 받는 유일한 키다. save_directory 와 같은 경계를
            # 걸지 않으면 Cloudflare 로 노출된 세션이 서버 파일시스템 아무 곳에나
            # 쓸 수 있게 된다 — 원격에서는 값을 받지 않고 현재 상태만 돌려준다.
            if client_host is not None and not is_loopback_host(client_host):
                return self.auto_save_state_payload()
            context.auto_save_state[key] = str(value or "")
        elif key == "bulk_save_order":
            clean = str(value or "")
            if clean not in {o["value"] for o in BULK_SAVE_ORDER_OPTIONS}:
                return None
            context.auto_save_state[key] = clean
        elif key in {"quicksave_mode", "quicksave_folder"}:
            allowed = ({o["value"] for o in QUICKSAVE_MODE_OPTIONS}
                       if key == "quicksave_mode"
                       else {o["value"] for o in QUICKSAVE_FOLDER_OPTIONS})
            clean = str(value or "")
            if clean not in allowed:
                return None
            context.auto_save_state[key] = clean
        elif key in {"auto_save", "save_as_webp", "history_limit_enabled"}:
            context.auto_save_state[key] = context._coerce_bool(value)
            if key == "auto_save":
                context.remote_options["auto_save"] = bool(context.auto_save_state[key])
        elif key == "max_history_length":
            context.auto_save_state[key] = context._coerce_int(
                value,
                default=2000,
                minimum=100,
                maximum=10000,
            )
        elif key == "memory_action":
            context.auto_save_state[key] = context._coerce_int(value, default=1, minimum=1, maximum=3)
        else:
            return None
        context.save_remote_ui_state()
        return self.auto_save_state_payload()

    def set_save_directory_param(
        self,
        key: str,
        value: Any,
        *,
        client_host: str | None = None,
    ) -> dict[str, Any] | None:
        context = self.context
        if client_host is not None and not is_loopback_host(client_host):
            return self.save_directory_state_payload(client_host)
        if key == "base_path":
            path_value = str(value or "").strip()
            if path_value:
                context.save_directory_state[key] = path_value
        elif key == "use_timestamp_folder":
            context.save_directory_state[key] = context._coerce_bool(value)
        elif key == "filename_format":
            allowed = {item["value"] for item in SAVE_DIRECTORY_FILENAME_OPTIONS}
            if str(value or "") in allowed:
                context.save_directory_state[key] = str(value)
        elif key == "classification_method":
            allowed = {item["value"] for item in SAVE_DIRECTORY_CLASSIFICATION_OPTIONS}
            if str(value or "") in allowed:
                context.save_directory_state[key] = str(value)
        elif key == "classification_rules":
            context.save_directory_state[key] = str(value or "")
        elif key == "save_counter":
            # 재시작하면 1 로 돌아가지만(RUNTIME_SAVE_DIRECTORY_KEYS), 세션 도중에도 다시
            # 1 부터 세고 싶을 때가 있다. 번호가 겹쳐도 unique_output_path 가
            # `00001 (1).png` 로 비키므로 기존 파일을 덮어쓰지는 않는다.
            context.save_directory_state[key] = context._coerce_int(
                value,
                default=1,
                minimum=1,
                maximum=999999,
            )
        else:
            return None
        context.save_remote_ui_state()
        return self.save_directory_state_payload(client_host)

    def save_unsaved_history(self) -> dict[str, Any]:
        context = self.context
        # 사용자 요청 2026-08-31: 번호가 **만든 순서**로 붙게 고를 수 있다.
        oldest_first = self.auto_save_state_payload().get("bulk_save_order") != "newest"
        items = context.result_store.unsaved_items(oldest_first=oldest_first)
        if not items:
            return {"saved": 0, "remaining": 0, "paths": []}
        save_as_webp = context._coerce_bool(self.auto_save_state_payload().get("save_as_webp"))
        directory = self.current_save_directory()
        directory.mkdir(parents=True, exist_ok=True)
        saved_paths: list[str] = []
        for item in list(items):
            self.wait_pending_auto_save(item)
            if str(getattr(item, "filepath", "") or ""):
                continue   # 뒤에서 돌던 자동 저장이 방금 저장했다 - 두 번째 파일을 만들지 않는다
            target = self._save_history_item_to_directory(item, directory, save_as_webp=save_as_webp)
            saved_paths.append(str(target))
        return {
            "saved": len(saved_paths),
            "remaining": context.result_store.unsaved_history_count(),
            "paths": saved_paths,
            "current_save_directory": str(directory),
        }

    def wait_pending_auto_save(self, item: Any) -> None:
        """이 그림의 자동 저장이 뒤에서 도는 중이면 끝날 때까지 기다린다(그 저장 자신 · history_mutation 안이면 안 기다린다)."""
        if not auto_save_in_flight(item) or getattr(_AUTO_SAVE_OWNER, "active", False):
            return
        holds = getattr(self.context.result_store, "holds_history_mutation", None)
        if callable(holds) and holds():
            return
        if not item.auto_save_pending.wait(PENDING_AUTO_SAVE_WAIT_SECONDS):
            raise TimeoutError("자동 저장이 아직 끝나지 않았습니다. 저장이 끝난 뒤 다시 시도하세요.")

    def save_history_item(self, item: Any) -> dict[str, Any]:
        context = self.context
        self.wait_pending_auto_save(item)
        existing_path = str(getattr(item, "filepath", "") or "")
        if existing_path and Path(existing_path).is_file():
            return {
                "saved": 0,
                "remaining": context.result_store.unsaved_history_count(),
                "paths": [existing_path],
                "path": existing_path,
                "current_save_directory": str(Path(existing_path).parent),
            }
        save_as_webp = context._coerce_bool(self.auto_save_state_payload().get("save_as_webp"))
        directory = self.current_save_directory()
        directory.mkdir(parents=True, exist_ok=True)
        target = self._save_history_item_to_directory(item, directory, save_as_webp=save_as_webp)
        return {
            "saved": 1,
            "remaining": context.result_store.unsaved_history_count(),
            "paths": [str(target)],
            "path": str(target),
            "current_save_directory": str(directory),
        }

    def quicksave_item(self, item: Any, *, allow_move: bool = True) -> dict[str, Any]:
        """보고 있는 이미지를 빠른 저장 경로로 남긴다(Ctrl+S).

        **원본이 이미 디스크에 있는 경우**(Auto Save 가 켜져 있었다)는 복사하거나
        옮긴다 — 다시 인코딩하면 메타데이터가 상하고 파일이 커진다.
        원본이 없으면(Auto Save 꺼짐) 메모리의 바이트를 그대로 쓴다.

        이름은 `<세션시작시간>_<원래 이름>` 으로 강제한다(사용자 지정).

        `allow_move=False` 면 설정이 '이동'이어도 복사한다. 원격(LAN)에서 부른
        경우가 그렇다 — 복사는 파일을 하나 더 만드는 것뿐이지만 이동은 **주인이
        놔둔 자리에서 원본을 치우는** 일이라, 남의 기기에서 시킬 수 있으면 안 된다.
        대상 폴더(`quicksave_dir`)는 이미 로컬에서만 바꿀 수 있다(set_auto_save_param).
        """
        import shutil

        context = self.context
        self.wait_pending_auto_save(item)   # 자동 저장된 원본을 복사하도록(메모리 바이트로 따로 쓰지 않게)
        mode = str(context.auto_save_state.get("quicksave_mode") or "copy")
        if not allow_move and mode == "move":
            mode = "copy"
        directory = self.quicksave_directory()
        directory.mkdir(parents=True, exist_ok=True)

        # 이미 이 항목을 빠른 저장했는가. 이름을 먼저 짓고 비교하면 안 된다 —
        # quicksave_filename 은 충돌을 피하려 매번 새 이름을 내주므로 제자리 판정이
        # 영원히 거짓이 되고, 이동 모드에서는 누를 때마다 파일이 다시 옮겨진다.
        done = str(getattr(item, "quicksave_path", "") or "")
        if done and Path(done).is_file():
            return {"ok": True, "path": done, "mode": "noop",
                    "directory": str(Path(done).parent)}

        source = str(getattr(item, "filepath", "") or "")
        if source and Path(source).is_file():
            src = Path(source)
            caption = self.caption_of(item, src) if mode == "move" else None
            target = directory / self.quicksave_filename(src.name, caption)
            if src.resolve() == target.resolve():
                # 이미 그 자리다. 이동이었어도 지우면 안 된다.
                self._remember_quicksave(item, target)
                return {"ok": True, "path": str(target), "mode": "noop",
                        "directory": str(directory)}
            if mode == "move":
                shutil.move(str(src), str(target))
                try:
                    service = getattr(context, "_output_index_service", None)
                    if service is not None:
                        service.forget_paths([src])
                except Exception:
                    pass
                # 히스토리가 옛 경로를 가리키면 뷰어가 깨진다. 새 경로로 돌린다.
                context.result_store.mark_saved(item, target)
            else:
                shutil.copy2(str(src), str(target))
            self.save_caption(item, target, source=src, mode=mode, caption=caption)
            self._note_index_saved(target)
            self._remember_quicksave(item, target)
            return {"ok": True, "path": str(target), "mode": mode,
                    "directory": str(directory)}

        # 원본이 없다(Auto Save 꺼짐) — 메모리에서 새로 쓴다. `move` 는 의미가 없다.
        #
        # 일반 저장 헬퍼를 쓰면 안 된다: 그쪽은 filename_format/카운터/분류 하위
        # 폴더를 적용하고 항목을 saved 로 표시한다. 빠른 저장은 이름 규칙이 강제고
        # (`<세션시작시간>_<원래 이름>`) Auto Save 와는 별개의 사본이므로, 항목의
        # 저장 상태를 건드리면 미저장 개수가 어긋난다.
        save_as_webp = context._coerce_bool(
            context.auto_save_state.get("save_as_webp"))
        # item.filename 은 이미 `.png` 로 끝난다 — 그대로 쓰면 확장자가 겹친다.
        extension = ".webp" if save_as_webp else ".png"
        stem = Path(str(getattr(item, "filename", "") or "image")).stem or "image"
        target = directory / self.quicksave_filename(stem + extension)
        if save_as_webp:
            from core.output_index.webp_exif import webp_bytes_for_disk

            target.write_bytes(webp_bytes_for_disk(item))
        else:
            png_bytes, _ = result_images.history_item_png_payload(item, label=item.filename)
            target.write_bytes(png_bytes)
        self.save_caption(item, target)
        self._note_index_saved(target)
        self._remember_quicksave(item, target)
        return {"ok": True, "path": str(target), "mode": "write",
                "directory": str(directory)}

    def caption_fits(self, image: Path, caption: Path | None = None) -> bool:
        """이 이름으로 저장해도 캡션 파일이 다른 그림의 것 · 사용자의 TXT 와 섞이지 않는가.

        자동 태깅이 꺼져 있고 함께 옮길 캡션도 없으면 늘 참이다(이름 짓기가 예전 그대로).
        """
        from core.lora_trainer import sidecar

        return not (caption or sidecar.enabled(self.context)) or sidecar.free(image)

    @staticmethod
    def caption_of(item: Any, image: Path) -> Path | None:
        """옮기기 전에 찾아 두는, 그림을 따라갈 캡션 파일."""
        from core.lora_trainer import sidecar

        try:
            return sidecar.owned(image, item)
        except Exception:   # noqa: BLE001 - 곁다리 파일이 저장을 막으면 안 된다
            return None

    def save_caption(self, item: Any, target: Path, *, source: Path | None = None, mode: str = "", caption: Path | None = None) -> None:
        """그림 옆에 LoRA 학습용 캡션을 남긴다([자동 태깅 활성화]). 실패해도 그림 저장은 그대로 성공이다."""
        try:
            from core.lora_trainer import sidecar

            if mode == "move" and sidecar.moved(caption, target):
                return
            if mode == "copy" and source is not None:
                sidecar.copied(self.context, item, source, target)
            else:
                sidecar.saved(self.context, item, target)
        except Exception as exc:   # noqa: BLE001 - 곁다리 파일이 그림 저장을 막으면 안 된다
            print(f"[warn] lora caption not saved: {ascii(exc)}", flush=True)

    def _note_index_saved(self, target: Path) -> None:
        try:
            from core.output_index.service import output_index_service
            output_index_service(self.context).note_saved(target)
        except Exception:
            pass

    def _remember_quicksave(self, item: Any, target: Path) -> None:
        """이 항목을 어디에 빠른 저장했는지 기억한다(중복 저장/재이동 방지)."""
        try:
            item.quicksave_path = str(target)
        except Exception:
            pass
        self.context.result_store.remember_saved_path(item, target)

    def save_history_items(
        self,
        items: list[Any],
        *,
        save_as_webp: bool | None = None,
        same_directory: bool = False,
    ) -> dict[str, Any]:
        """고른 히스토리 항목을 한 번에 저장한다.

        **단건 저장과 같은 규칙을 따른다.** 형식은 Auto Save 설정을 그대로 쓰고
        (`save_as_webp=None`), 분류 폴더도 그대로 적용한다. 예전에는 WebP 를
        강제하고 분류를 건너뛰었는데, 같은 버튼이 상황에 따라 다른 곳에 다른
        형식으로 저장하면 나중에 파일을 못 찾는다(사용자 결정 2026-08-05).
        호출자가 명시하면 그때만 다르게 간다.

        **이미 저장된 항목은 건너뛴다.** 단건에는 있던 가드가 여기에는 없어서,
        두 번 누르면 파일이 두 배가 되고 `mark_saved` 가 `filepath` 를 새 파일로
        재지정해 **원본이 고아로 남았다**(병합 전 필수 #1).
        """
        context = self.context
        if save_as_webp is None:
            # 플래그 하나만 필요하다 — `auto_save_state_payload()` 는 모듈 상태 전체를
            # 만들면서 `context._module_state_payload` 까지 부른다. 기본값 처리는 같게
            # 두되 그 의존은 끌고 오지 않는다.
            save_as_webp = context._coerce_bool(context.auto_save_state.get(
                "save_as_webp", AUTO_SAVE_DEFAULTS.get("save_as_webp")))
        directory = self.current_save_directory()
        directory.mkdir(parents=True, exist_ok=True)
        saved_paths: list[str] = []
        skipped: list[str] = []
        failed: list[dict[str, str]] = []
        seen_ids: set[str] = set()

        for item in list(items or []):
            history_id = str(getattr(item, "history_id", "") or "")
            if not history_id or history_id in seen_ids:
                continue
            seen_ids.add(history_id)
            try:
                self.wait_pending_auto_save(item)
                # 이미 디스크에 있는 것은 다시 쓰지 않는다(단건 save_history_item 과 같은 판정).
                existing = str(getattr(item, "filepath", "") or "")
                if existing and Path(existing).is_file():
                    skipped.append(existing)
                    continue
                target = self._save_history_item_to_directory(
                    item,
                    directory,
                    save_as_webp=bool(save_as_webp),
                    apply_classification=not bool(same_directory),
                )
                saved_paths.append(str(target))
            except Exception as exc:
                failed.append({
                    "history_id": history_id,
                    "error": str(exc),
                })

        return {
            "saved": len(saved_paths),
            "skipped": len(skipped),
            "skipped_paths": skipped,
            "failed": failed,
            "paths": saved_paths,
            "format": "webp" if save_as_webp else "png",
            "same_directory": bool(same_directory),
            "current_save_directory": str(directory),
            "remaining": context.result_store.unsaved_history_count(),
        }

    def current_save_directory(
        self,
        base_path: str | None = None,
        use_timestamp_folder: bool | None = None,
        classification_subfolder: str | None = None,
    ) -> Path:
        context = self.context
        raw_base = str(base_path or context.save_directory_state.get("base_path") or "output")
        base = Path(raw_base).expanduser()
        if not base.is_absolute():
            if raw_base.strip() in {"", "output"}:
                base = context._output_root()
            else:
                base = context._output_root() / base
        if use_timestamp_folder is None:
            use_timestamp_folder = context._coerce_bool(
                context.save_directory_state.get("use_timestamp_folder", True)
            )
        directory = base / context.session_timestamp if use_timestamp_folder else base
        # 분류 하위 폴더는 타임스탬프 폴더 뒤에 붙는다(데스크톱 get_save_directory와 동일 순서):
        #   timestamp ON : base/<timestamp>/<classification>/<file>
        #   timestamp OFF: base/<classification>/<file>
        if classification_subfolder:
            for part in Path(classification_subfolder).parts:
                directory = directory / part
        return directory

    def next_save_filename(self, item: Any, extension: str) -> str:
        context = self.context
        with self._counter_lock:
            counter = int(context.save_directory_state.get("save_counter", 1) or 1)
            context.save_directory_state["save_counter"] = counter + 1
        filename_format = str(context.save_directory_state.get("filename_format") or "number_only")
        if filename_format == "time_number":
            stem = f"{datetime.now().strftime('%H%M%S')}_{counter:05d}"
        elif filename_format == "datetime":
            stem = datetime.now().strftime("%Y%m%d_%H%M%S")
        elif filename_format == "prompt":
            prompt = ""
            params = getattr(item, "generation_params", {}) or {}
            if isinstance(params, dict):
                prompt = str(params.get("input") or params.get("prompt") or "")
            stem = self.safe_filename_stem(prompt or "prompt")
        elif filename_format == "wildcard":
            stem = self.safe_filename_stem(Path(getattr(item, "filename", "") or "wildcard").stem)
        else:
            stem = f"{counter:05d}"
        return f"{stem}.{extension}"

    def _classification_subfolder_for_item(self, item: Any) -> str | None:
        """이 아이템의 태그에 분류 규칙을 적용해 저장 하위 폴더를 결정합니다.

        method가 "none"/빈값이면 분류는 no-op(None)이며 기존 저장 경로가 그대로 유지됩니다.
        """
        context = self.context
        method = str(context.save_directory_state.get("classification_method") or "none")
        if method == "none":
            return None
        parts: list[str] = []
        if method in {"model_type", "model_type_prompt"}:
            # 모델을 모르는 그림(NAI 가 아닌 것 · 바깥에서 들여온 것)은 모델 폴더 없이 간다.
            model_folder = self._item_model_folder(item)
            if model_folder:
                parts.append(model_folder)
        if method in {"prompt_recognition", "model_type_prompt"}:
            rules = str(context.save_directory_state.get("classification_rules") or "")
            # 분류는 켰지만 규칙이 비어/공백이면 분류하지 않는다(no-op). 안 그러면 빈 규칙에서
            # classify가 "misc"를 돌려줘 모든 이미지가 misc/ 로 쏠리는 footgun이 된다(Codex MEDIUM).
            # 규칙 없는 활성은 기존처럼 베이스 폴더에 저장.
            if rules.strip():
                prompt_folder = image_classification.classify(
                    self._item_classification_tags(item),
                    "prompt_recognition",
                    rules,
                )
                if prompt_folder:
                    parts.append(prompt_folder)
        return "/".join(parts) if parts else None

    def _item_model_folder(self, item: Any) -> str | None:
        """이 그림을 **만든** NAI 모델의 계열 폴더(V5 · V4.5 …). NAI 가 아니거나 모르면 None.

        ⚠️ 지금 고른 모델이 아니라 그림에 남은 모델을 본다 - 4.5 로 만든 뒤 V5 로 바꾸고
           일괄 저장해도 V4.5 로 가야 한다.
        ⚠️ 인페인트 wire 이름(`nai-diffusion-5-full-inpainting`)도 같은 계열로 묶는다 -
           `nai_key_from_exact_name` 이 정확히 아는 이름만 키로 바꾼다(부분 문자열 매칭 금지).
        """
        params = getattr(item, "generation_params", {}) or {}
        if not isinstance(params, dict):
            return None
        api_mode = str(params.get("api_mode") or "").strip().upper()
        if api_mode and api_mode != "NAI":
            return None
        raw_model = str(params.get("model") or "").strip()
        if not raw_model:
            return None
        from core.nai_model_contract import nai_key_from_exact_name, nai_model_badge

        def family_of(key: str) -> str:
            try:
                return str(nai_model_badge(key, self.context).get("family") or "")
            except Exception:
                return ""

        # 적힌 키 그대로 먼저 본다(내장 키 · 사용자 등록 키). 업데이트 전에 `NAID5.0F` 같은 옛 별칭 이름으로
        # 등록한 사용자 모델이 있으면 생성도 그 모델로 갔다 - 별칭 번역을 먼저 하면 다른 계열 폴더로 간다(Codex 리뷰).
        family = family_of(raw_model)
        if not family:
            # wire 이름(`nai-diffusion-5-full-inpainting`) · 옛 별칭 · 표시 라벨 -> 정확히 아는 이름만 키로 바꾼다.
            exact = nai_key_from_exact_name(raw_model)
            if exact:
                family = family_of(exact)
        return NAI_FAMILY_FOLDERS.get(family)

    @staticmethod
    def _item_classification_tags(item: Any) -> str:
        """분류에 사용할 프롬프트 문자열을 아이템에서 추출합니다.

        저장 메타와 일관되도록, add_api_result가 기록한 실행본 프롬프트를 우선 사용한다:
        prompt_context["main_prompt"]/["final_prompt"] → generation_params["input"]/["prompt"].
        분리는 image_classification.classify 내부에서 split_tags_smart로 수행한다.
        """
        prompt_context = getattr(item, "prompt_context", {}) or {}
        if isinstance(prompt_context, dict):
            for key in ("main_prompt", "final_prompt"):
                value = prompt_context.get(key)
                if isinstance(value, str) and value.strip():
                    return value
        params = getattr(item, "generation_params", {}) or {}
        if isinstance(params, dict):
            for key in ("input", "prompt"):
                value = params.get(key)
                if isinstance(value, str) and value.strip():
                    return value
        return ""

    def _save_history_item_to_directory(
        self,
        item: Any,
        directory: Path,
        *,
        save_as_webp: bool,
        apply_classification: bool = True,
    ) -> Path:
        context = self.context
        # 분류 하위 폴더(없으면 None)를 결정해 전달받은 기준 디렉터리 뒤에 붙인다.
        subfolder = self._classification_subfolder_for_item(item) if apply_classification else None
        if subfolder:
            for part in Path(subfolder).parts:
                directory = directory / part
            directory.mkdir(parents=True, exist_ok=True)
        extension = "webp" if save_as_webp else "png"
        filename = self.next_save_filename(item, extension)
        if save_as_webp:
            from core.output_index.webp_exif import webp_bytes_for_disk

            data = webp_bytes_for_disk(item)
        else:
            data, _ = result_images.history_item_png_payload(item, label=item.filename)
        target = self._write_unique_output(directory / filename, data, self.caption_fits)
        self.save_caption(item, target)
        self._note_index_saved(target)
        context.result_store.mark_saved(item, target)
        context.save_remote_ui_state()
        return target

    @staticmethod
    def safe_filename_stem(value: str, *, max_length: int = 120) -> str:
        clean = re.sub(r'[<>:"/\\|?*\x00-\x1F]+', "_", str(value or "")).strip(" ._")
        clean = re.sub(r"\s+", " ", clean)
        return (clean[:max_length].strip(" ._") or "naia-result")

    @staticmethod
    def _write_unique_output(path: Path, data: bytes, fits=lambda _path: True) -> Path:
        """인코딩이 끝난 뒤 이름을 배타적으로 확보한다. 동시에 같은 이름을 고른 다른 저장은 번호를 붙인다."""
        index = 0
        while True:
            target = path if not index else path.with_name(f"{path.stem} ({index}){path.suffix}")
            if not fits(target):
                index += 1
                continue
            try:
                stream = target.open("xb")
            except FileExistsError:
                index += 1
                continue
            created = None
            try:
                with stream:
                    created = os.fstat(stream.fileno())
                    if stream.write(data) != len(data):
                        raise OSError("이미지 파일을 끝까지 쓰지 못했습니다.")
            except OSError:
                # 미완성 파일만 정리한다. 다른 프로세스가 경로를 바꿔 놓았으면 건드리지 않는다.
                try:
                    if created is not None and os.path.samestat(created, target.stat(follow_symlinks=False)):
                        target.unlink()
                except OSError:
                    pass
                raise
            return target
