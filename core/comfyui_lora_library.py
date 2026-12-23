"""외부 ComfyUI LoRA 의 정리 정보 - 표시 이름 · 분류 · 즐겨찾기 · 숨김 · 고친 트리거 워드(사용자 지시 2026-12-23).

- 이 PC 의 사용자 데이터에만 둔다. 서버의 파일은 이름도 자리도 바꾸지 않는다(ComfyUI 에 그런 API 가 없다).
- 한 칸 = 카드(학습) 하나 - 같은 학습의 에폭 파일들이 같은 칸을 쓴다. 에폭이 늘거나 줄어도 그대로다.
- 예약어 파일(comfyui_loras.json)과 섞지 않는다 - 그쪽은 저장할 때 통째로 다시 써서 모르는 키를 지운다.
- 서버에서 파일을 옮기거나 이름을 바꾸면 칸이 끊긴다. 짝이 하나로 정해질 때만 후보로 알리고, 옮기는 것은 사용자가 누른다.
"""
from __future__ import annotations

import threading
import uuid
from pathlib import Path
from typing import Any

from core import comfyui_loras
from core.comfyui_lora_catalog import split_epoch
from core.comfyui_loras import ComfyLoraError

STORE_NAME = "comfyui_lora_library.json"
DEFAULT_FOLDERS = (("character", "캐릭터"), ("style", "스타일"), ("outfit", "의상"))
MAX_FOLDERS = 100
MAX_TITLE = 80
MAX_FOLDER_NAME = 40
MAX_TRIGGER = 500
EDITABLE = ("title", "folder", "favorite", "hidden", "trigger")

_LOCK = threading.RLock()


def card_key(name: Any) -> str:
    return split_epoch(name)[0]


def _path(context: Any) -> Path:
    return Path(context._save_path(STORE_NAME))


def _one_line(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def load(context: Any) -> dict[str, Any]:
    from core.safe_json_file import read_json_safely
    data = read_json_safely(_path(context))
    if not isinstance(data, dict) or not isinstance(data.get("items") or {}, dict) or not isinstance(data.get("folders") or [], list):
        return {"folders": [{"id": key, "name": label} for key, label in DEFAULT_FOLDERS], "items": {}}
    folders = [{"id": str(row["id"]), "name": str(row["name"])} for row in data.get("folders") or []
               if isinstance(row, dict) and row.get("id") and row.get("name")]
    items = {str(key): row for key, row in (data.get("items") or {}).items() if isinstance(row, dict)}
    return {"folders": folders, "items": items}


def _write(context: Any, data: dict[str, Any]) -> None:
    from core.safe_json_file import read_json_safely, write_json_safely
    # 있는데 못 읽는 파일(다른 프로그램이 잡고 있다)을 빈 목록으로 알고 덮으면 정리한 것을 잃는다. 깨진 파일은
    # read_json_safely 가 .corrupt-* 로 옮겨 두므로 여기 걸리지 않는다.
    if _path(context).exists() and read_json_safely(_path(context)) is None and _path(context).exists():
        raise ComfyLoraError("STORE_BUSY", "정리 정보 파일을 지금 읽을 수 없어 저장하지 않았습니다. 잠시 뒤 다시 해 주세요.")
    write_json_safely(_path(context), {"version": 1, "folders": data["folders"], "items": data["items"]})


def item_fields(data: dict[str, Any], name: str) -> dict[str, Any]:
    """화면에 주는 값. 지운 분류를 가리키면 미분류다. trigger 가 None 이면 고친 적이 없다(메타의 것을 쓴다)."""
    row = data["items"].get(card_key(name)) or {}
    folder = str(row.get("folder") or "")
    trigger = row.get("trigger")
    return {
        "card": card_key(name),
        "title": str(row.get("title") or ""),
        "folder": folder if any(f["id"] == folder for f in data["folders"]) else "",
        "favorite": row.get("favorite") is True,
        "hidden": row.get("hidden") is True,
        "trigger": trigger if isinstance(trigger, str) else None,
    }


def _stamp(record: dict[str, Any], row: dict[str, Any]) -> None:
    """끊겼을 때 짝을 찾을 단서 - 이 칸을 마지막으로 고칠 때의 파일."""
    record.update(name=row["name"], size=row.get("size") or 0, modified=row.get("modified"))


def edit_item(context: Any, row: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    """row = 서버 목록의 줄(있는 파일인지는 부르는 쪽이 본다). 받은 것만 바꾼다 - 다른 탭이 고친 칸을 되돌리지 않는다."""
    with _LOCK:
        data = load(context)
        record = data["items"].setdefault(card_key(row["name"]), {})
        for key in EDITABLE:
            if key not in changes:
                continue
            value = changes[key]
            if key in ("favorite", "hidden"):
                record[key] = value is True
            elif key == "folder":
                value = str(value or "")
                if value and all(f["id"] != value for f in data["folders"]):
                    raise ComfyLoraError("FOLDER_NOT_FOUND", "그 분류가 없습니다. 목록을 다시 읽어 주세요.")
                record[key] = value
            elif key == "trigger":
                record[key] = None if value is None else _one_line(value, MAX_TRIGGER)
            else:
                record[key] = _one_line(value, MAX_TITLE)
        _stamp(record, row)
        _write(context, data)
        return item_fields(data, row["name"])


def touch(context: Any, row: dict[str, Any], *, thumb: bool = False) -> None:
    """예약어 · 썸네일만 붙인 카드도 칸을 남긴다 - 파일 이름이 바뀌었을 때 함께 옮길 수 있게.
    썸네일은 파일마다 따로라 어느 파일에 붙였는지도 적는다."""
    with _LOCK:
        data = load(context)
        record = data["items"].setdefault(card_key(row["name"]), {})
        _stamp(record, row)
        if thumb:
            record["thumb_name"] = row["name"]
        _write(context, data)


def edit_folder(context: Any, op: str, folder_id: str = "", name: str = "") -> list[dict[str, str]]:
    with _LOCK:
        data = load(context)
        folders = data["folders"]
        found = next((f for f in folders if f["id"] == folder_id), None)
        if op in ("add", "rename"):
            name = _one_line(name, MAX_FOLDER_NAME)
            if not name:
                raise ComfyLoraError("FOLDER_NAME", "분류 이름을 적어 주세요.")
            if any(f["name"].casefold() == name.casefold() and f["id"] != folder_id for f in folders):
                raise ComfyLoraError("FOLDER_TAKEN", f"'{name}' 분류가 이미 있습니다.")
        if op != "add" and found is None:
            raise ComfyLoraError("FOLDER_NOT_FOUND", "그 분류가 없습니다. 목록을 다시 읽어 주세요.")
        if op == "add":
            if len(folders) >= MAX_FOLDERS:
                raise ComfyLoraError("FOLDER_LIMIT", f"분류는 {MAX_FOLDERS}개까지 만들 수 있습니다.")
            folders.append({"id": uuid.uuid4().hex[:12], "name": name})
        elif op == "rename":
            found["name"] = name
        elif op == "delete":
            folders.remove(found)
            for record in data["items"].values():
                if record.get("folder") == folder_id:
                    record["folder"] = ""
        else:
            raise ComfyLoraError("FOLDER_OP", "알 수 없는 작업입니다.")
        _write(context, data)
        return folders


def orphans(data: dict[str, Any], rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    """서버 목록에서 사라진 칸과, 하나로 정해지는 짝(없으면 to 가 빈 글자).

    크기만으로는 짝짓지 않는다 - 같은 설정으로 학습한 LoRA 는 크기가 모두 같다. 고친 시각까지 같거나 파일 이름이 같아야 한다."""
    present = {card_key(row["name"]) for row in rows}
    free = [row for row in rows if card_key(row["name"]) not in data["items"]]
    result = []
    for card, record in data["items"].items():
        if card in present:
            continue
        size, modified = record.get("size"), record.get("modified")
        same = ({card_key(row["name"]) for row in free if size and modified is not None and (row.get("size"), row.get("modified")) == (size, modified)}
                or {card_key(row["name"]) for row in free if card_key(row["name"]).rsplit("/", 1)[-1] == card.rsplit("/", 1)[-1]})
        result.append({"from": card, "title": str(record.get("title") or card.rsplit("/", 1)[-1]),
                       "to": next(iter(same)) if len(same) == 1 else ""})
    return result


def move_record(context: Any, old: str, row: dict[str, Any]) -> None:
    """끊긴 칸을 새 카드로 옮긴다. 새 카드에 이미 칸이 있으면 거절한다. 예약어 · PNG 를 먼저 옮긴다 - 그것이 실패하면
    칸이 옛 자리에 남아 다시 이을 수 있다."""
    with _LOCK:
        data = load(context)
        new = card_key(row["name"])
        if old not in data["items"] or new in data["items"]:
            raise ComfyLoraError("CHAIN_CHANGED", "그사이 목록이 바뀌었습니다. 다시 읽어 주세요.")
        record = data["items"].pop(old)
        members = [other["name"] for other in row["members"]]
        record["thumb_name"] = comfyui_loras.move_marks(context, old, str(record.get("thumb_name") or record.get("name") or ""), members)
        _stamp(record, row)
        data["items"][new] = record
        _write(context, data)


def keep_marks(context: Any, data: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    """예약어 · PNG 는 파일(에폭)에 붙는다. 그 에폭만 서버에서 사라지고 같은 학습의 다른 파일이 남았으면 그 파일로 옮긴다."""
    cards: dict[str, list[str]] = {}
    for row in rows:
        cards.setdefault(card_key(row["name"]), []).append(row["name"])
    lost = {card: str(record["thumb_name"]) for card, record in data["items"].items()
            if card in cards and record.get("thumb_name") and record["thumb_name"] not in cards[card]}
    for name in comfyui_loras.load_keywords(context):
        if name not in cards.get(card_key(name), [name]):
            lost.setdefault(card_key(name), "")
    for card, thumb_name in lost.items():
        try:
            moved = comfyui_loras.move_marks(context, card, thumb_name, cards[card])
            with _LOCK:
                fresh = load(context)
                if moved and card in fresh["items"]:
                    fresh["items"][card]["thumb_name"] = moved
                    _write(context, fresh)
        except (OSError, ComfyLoraError) as exc:           # 목록은 보여야 한다 - 다음에 읽을 때 다시 옮긴다
            print(f"[warn] comfyui lora marks not moved: {ascii(exc)}", flush=True)

