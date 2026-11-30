"""프롬프트의 `ref:` 호출 - 보관함 그림을 **그 장에만** Character Reference 칸으로 더한다(사용자 지시 2026-11-25).

문법(쉼표로 나뉜 한 조각 전체가 호출이어야 한다) - 분류 -> 폴더 -> 그림(사용자 2026-11-25):
    ref:분류:이름[:강도]          분류의 그 그림(이름 = 보관함에 보이는 이름 · 대소문자 무시 · 또는 해시 앞 6자 이상)
    ref:분류:폴더:이름[:강도]     그 폴더 안의 그 그림(그림이 많아 이름이 겹칠 때 · 사용자 2026-11-25)
                                  칸이 셋이면 끝이 숫자일 때 강도(`ref:분류:이름:1.5`) · 아니면 폴더:이름
    ref:분류:__폴더__[:강도]      분류 안 그 폴더에서 무작위 한 장
    ref:분류:__*폴더__[:강도]     그 폴더를 차례로(장마다 다음 그림 · 프로세스가 살아 있는 동안)
    ref:__분류__[:강도] · ref:__*분류__[:강도]   분류 전체에서 무작위 · 차례로
분류 = 캐릭터 · 의상 · 스타일. 폴더는 분류 아래에서만 부른다 - 옛 `ref:폴더:이름` · `ref:__폴더__` 는 새 글을 알려 주고 멈춘다.
강도를 빼면 1.0(사용자 결정).

종류: 의상 = Outfit(costume) · 스타일 = Style · 캐릭터 = **Character 고정**(사용자 2026-11-25) - 분류 이름 뒤
`&스타일` = Char&Style · `&의상` = 같은 옷 유지(Prefer same outfit · V5). 예: `ref:캐릭터&스타일&의상:__STEL_ABYSS__` ·
`ref:캐릭터&의상:무무`. 보관 그림에 저장된 종류는 프롬프트 호출에 쓰지 않는다 - 글에 적힌 것이 곧 보낸 것이다.
의상 · 스타일에 `&` 를 붙이면 멈춘다.
Fidelity(V4.5)는 그림에 저장된 값. 그림은 보관함 원본(images/<해시>.png) - 모델에 맞추기는 요청 목의 adapt_payload 가 한다.

활성 칸은 건드리지 않는다 - 요청에만 칸을 덧붙인다(활성 칸에 더하기 · 사용자 결정).
"""
from __future__ import annotations

import math
import random
import re
import threading
from collections import Counter
from typing import Any

from core.nai_character_reference_spec import (
    STRENGTH_STORE_MAX,
    source_image_data,
)

REF_PREFIX = "ref:"
STRENGTH_DEFAULT = 1.0
GROUP_TYPE = {"outfit": "costume", "style": "style"}
_WILD = re.compile(r"__(\*?)(.+?)__(?::\s*(.*))?", re.S)
_SUB_WILD = re.compile(r"__(\*?)(.+?)__", re.S)          # `ref:분류:__폴더__` 의 폴더 자리
GROUP_HEADS = ("캐릭터", "의상", "스타일")                 # 호출의 맨 앞 = 분류 이름
# 캐릭터 폴더 이름 뒤의 종류 말(사용자 2026-11-25) - 순서는 이 차례로 적는다(자동완성 · 기록)
MOD_STYLE, MOD_OUTFIT = "스타일", "의상"
_MODS = (MOD_STYLE, MOD_OUTFIT)
# 자동완성의 종류 줄 - (붙는 말, 스타일, 같은 옷)
CHAR_VARIANTS = (("&스타일", True, False), ("&의상", False, True), ("&스타일&의상", True, True))
_HASH_PREFIX_MIN = 6

# 차례 호출(`ref:__*폴더__`)의 다음 자리 - 폴더 id 마다. 재시도는 같은 해석을 다시 쓰므로 넘기지 않는다(api_service).
_sequence: dict[str, int] = {}
_sequence_lock = threading.Lock()


class RefPromptError(ValueError):
    """사용자에게 그대로 보여 줄 글."""


def is_ref_token(text: Any) -> bool:
    return str(text or "").strip()[:4].lower() == REF_PREFIX


def is_number(text: Any) -> bool:
    try:
        float(str(text).strip())
    except ValueError:
        return False
    return True


def parse_ref_token(text: str) -> dict[str, Any]:
    token = str(text).strip()
    # 마지막 다듬기가 괄호를 `\(` 로 감싼다 - 이름의 괄호는 글 그대로 읽는다
    body = token[4:].strip().replace("\\(", "(").replace("\\)", ")")
    match = _WILD.fullmatch(body)
    sub_folder = ""
    if match:
        mode = "sequential" if match.group(1) else "random"
        folder, name, strength_text = match.group(2).strip(), "", match.group(3)
    else:
        parts = [part.strip() for part in body.split(":")]
        if len(parts) not in (2, 3, 4) or not parts[0] or not parts[1]:
            raise RefPromptError(f"'{token}' - ref:분류:이름 · ref:분류:폴더:이름 · ref:분류:__폴더__ 로 쓰세요(끝에 :강도)")
        mode, folder, name, strength_text = "name", parts[0], parts[1], None
        # 칸이 넷 = 폴더:이름:강도 · 셋 = 끝이 숫자면 이름:강도, 아니면 폴더:이름(사용자 2026-11-25 - 많이 쌓이면 이름이 겹친다)
        if len(parts) == 4 or (len(parts) == 3 and not is_number(parts[2])):
            sub_folder, name = parts[1], parts[2]
            strength_text = parts[3] if len(parts) == 4 else None
            if not name:
                raise RefPromptError(f"'{token}' - 이름이 비었습니다")
        elif len(parts) == 3:
            strength_text = parts[2]
        inner = None if sub_folder else _SUB_WILD.fullmatch(name)
        if inner:
            mode, sub_folder, name = ("sequential" if inner.group(1) else "random"), inner.group(2).strip(), ""
            if not sub_folder:
                raise RefPromptError(f"'{token}' - 폴더 이름이 비었습니다")
    if not folder:
        raise RefPromptError(f"'{token}' - 폴더 이름이 비었습니다")
    base, *mods = [piece.strip() for piece in folder.split("&")]
    strength = STRENGTH_DEFAULT
    if strength_text is not None:
        try:
            strength = float(str(strength_text).strip())
        except ValueError:
            raise RefPromptError(f"'{token}' - 강도 '{strength_text}' 를 숫자로 읽지 못했습니다") from None
        if not math.isfinite(strength) or strength < 0:
            raise RefPromptError(f"'{token}' - 강도는 0 이상이어야 합니다")
        strength = min(STRENGTH_STORE_MAX, strength)
    return {"token": token, "mode": mode, "folder": folder, "base": base, "mods": tuple(mods), "name": name,
            "strength": strength, "style": False, "outfit": False, "suffix": "",
            "sub": sub_folder}


def mods_suffix(style: bool, outfit: bool) -> str:
    return ("&" + MOD_STYLE if style else "") + ("&" + MOD_OUTFIT if outfit else "")


def find_call_folder(folders: dict[str, dict[str, Any]], call: dict[str, Any]) -> dict[str, Any] | None:
    """호출의 폴더 - 글 그대로의 이름이 먼저(이름에 '&' 가 든 옛 폴더) · 없으면 `&` 앞 이름 + 종류 말.
    찾으면 call 에 style · outfit · suffix 를 적는다. 종류 말이 틀렸거나 캐릭터 폴더가 아니면 멈춘다."""
    folder = folders.get(call["folder"].casefold())
    if folder is not None or not call["mods"]:
        return folder
    # 이름에 '&' 가 든 옛 폴더 + 종류 말(`ref:a&b&의상`) - 있는 폴더 중 가장 긴 이름이 폴더, 나머지가 종류 말(리뷰 #5)
    parts = [call["base"], *call["mods"]]
    for cut in range(len(parts) - 1, 0, -1):
        folder = folders.get("&".join(parts[:cut]).casefold()) if parts[0] else None
        if folder is not None:
            mods = parts[cut:]
            break
    else:
        return None
    bad = [mod for mod in mods if mod not in _MODS]
    if bad:
        raise RefPromptError(f"'{call['token']}' - '&{bad[0]}' 은 모르는 말입니다 - &{MOD_STYLE} · &{MOD_OUTFIT} 만 붙습니다")
    if folder["group"] != "character":
        raise RefPromptError(f"'{call['token']}' - &{MOD_STYLE} · &{MOD_OUTFIT} 은 캐릭터 분류에만 붙습니다")
    call["style"], call["outfit"] = MOD_STYLE in mods, MOD_OUTFIT in mods
    call["suffix"] = mods_suffix(call["style"], call["outfit"])
    return folder


def split_ref_tokens(prompt: Any) -> tuple[Any, list[str]]:
    """쉼표 조각 중 `ref:` 호출을 걷는다 - (남은 프롬프트, 호출들). 호출이 없으면 원문을 그대로 돌려준다."""
    if not isinstance(prompt, str) or REF_PREFIX not in prompt.lower():
        return prompt, []
    kept, found = [], []
    for piece in prompt.split(","):
        (found if is_ref_token(piece) else kept).append(piece.strip())
    if not found:
        return prompt, []
    return ", ".join(piece for piece in kept if piece), found


def _pick(call: dict[str, Any], folder: dict[str, Any]) -> dict[str, Any]:
    items = [item for item in folder["items"] if item.get("has_image", True)]
    if not items:
        raise RefPromptError(f"'{call['token']}' - 폴더 '{folder['name']}' 에 그림이 없습니다")
    if call["mode"] == "random":
        return random.choice(items)
    if call["mode"] == "sequential":
        with _sequence_lock:
            index = _sequence.get(folder["id"], 0)
            _sequence[folder["id"]] = index + 1
        return items[index % len(items)]
    wanted = call["name"].casefold()
    hits = [item for item in items if str(item.get("display_name") or "").casefold() == wanted]
    if not hits and len(wanted) >= _HASH_PREFIX_MIN:
        hits = [item for item in items if str(item.get("file_hash") or "").casefold().startswith(wanted)]
    if not hits:
        raise RefPromptError(f"'{call['token']}' - 폴더 '{folder['name']}' 에 '{call['name']}' 이 없습니다")
    if len(hits) > 1:
        raise RefPromptError(f"'{call['token']}' - 폴더 '{folder['name']}' 에 '{call['name']}' 이 {len(hits)}장입니다"
                             " - 이름을 하나로 바꾸거나 해시 앞자리로 부르세요")
    return hits[0]


def _reference_type(group: str, call: dict[str, Any] | None = None) -> str:
    """보낼 종류. 캐릭터 = Character 고정 + 글의 `&스타일` · `&의상`(사용자 2026-11-25) - 같은 옷 유지는 `&의상` 을
    적었을 때만 켠다. 보관 그림에 저장된 종류는 보지 않는다(글이 곧 보낸 것)."""
    if group in GROUP_TYPE:
        return GROUP_TYPE[group]
    style, outfit = bool((call or {}).get("style")), bool((call or {}).get("outfit"))
    if style:
        return "character&style" if outfit else "character&style_anyoutfit"
    return "character_mainoutfit" if outfit else "character"


def _one_line(text: Any) -> str:
    pieces = [piece.strip() for line in str(text or "").splitlines() for piece in line.split(",")]
    return ", ".join(piece for piece in pieces if piece and not is_ref_token(piece))


def call_text(item: dict[str, Any], group: str) -> tuple[str, str]:
    """부른 자리에 넣을 (프롬프트, 네거티브). 꺼 두었으면 둘 다 빈 글.
    캐릭터 그림 = 캐릭터 프롬프트(슬롯을 대치) · 의상 · 스타일 = 호출 프롬프트(부른 자리에)."""
    if item.get("call_prompt_on") is False:
        return "", ""
    if group == "character":
        return _one_line(item.get("character_prompt")), _one_line(item.get("character_uc"))
    return _one_line(item.get("call_prompt")), _one_line(item.get("call_uc"))


_CALL_NAME_BAD = (":", ",", "__", "\\")


def call_names(folder_items: list[dict[str, Any]]) -> dict[str, str]:
    """폴더 안 그림마다 **그 그림 하나만** 가리키는 호출 이름(해시 -> 이름) - 호출 복사 · 자동완성 · 와일드카드 기록이 같이 쓴다.
    - 이름이 있고 폴더에서 하나뿐이고 갈라지는 글자가 없으면 이름.
    - 아니면 해시 앞 8자 - 그 8자가 다른 그림의 **이름**이거나 다른 해시와 겹치면 해시 전체(`_pick` 은 이름을 먼저 본다 ·
      Codex 리뷰 2차 #2). 빈도는 한 번만 센다(분류 전체 폴더가 커도 줄마다 다시 훑지 않는다 · 2차 #10)."""
    names = Counter(str(item.get("display_name") or "").casefold() for item in folder_items)
    prefixes = Counter(str(item.get("file_hash") or "")[:8].casefold() for item in folder_items)
    out: dict[str, str] = {}
    for item in folder_items:
        file_hash = str(item.get("file_hash") or "")
        name = str(item.get("display_name") or "")
        if (name and name != file_hash and name == name.strip() and names[name.casefold()] == 1
                and not any(mark in name for mark in _CALL_NAME_BAD)):
            out[file_hash] = name
            continue
        short = file_hash[:8]
        out[file_hash] = file_hash if (names.get(short.casefold()) or prefixes[short.casefold()] > 1) else short
    return out


def path_ok(folder_name: str) -> bool:
    """폴더 이름을 `ref:분류:폴더:이름` 의 가운데에 그대로 쓸 수 있나(갈라지는 글자가 없나)."""
    name = str(folder_name or "")
    return bool(name) and name == name.strip() and not any(mark in name for mark in _CALL_NAME_BAD)


def path_call(head_name: str, suffix: str, folder_name: str, name: str, strength: float = STRENGTH_DEFAULT) -> str:
    """폴더 안 그림을 부르는 글 - 숫자처럼 생긴 이름(해시 앞자리 `12345678`)은 강도로 읽히지 않게 강도를 붙인다."""
    tail = "" if strength == STRENGTH_DEFAULT else f":{strength:g}"
    if not tail and is_number(name):
        tail = f":{STRENGTH_DEFAULT:g}"
    return f"ref:{head_name}{suffix}:{folder_name}:{name}{tail}"


def resolved_call(frame: dict[str, Any], folder_items: list[dict[str, Any]]) -> str:
    """고른 그림을 다시 같은 그림으로 부르는 글 - 와일드카드 호출을 기록에 남길 때(파생 요청이 다시 굴리지 않게)."""
    name = call_names(folder_items).get(frame["file_hash"]) or str(frame["file_hash"])
    strength = "" if frame["strength"] == STRENGTH_DEFAULT else f":{frame['strength']:g}"
    return f"ref:{frame.get('head') or frame['folder']}{frame.get('suffix') or ''}:{name}{strength}"


def check_pickable(call: dict[str, Any], folder: dict[str, Any]) -> None:
    """고르기 전에 틀린 호출을 잡는다(이름 없음 · 이름 겹침 · 빈 폴더) - 차례를 굴리지 않는다(Codex 리뷰 2차 #4)."""
    if call["mode"] == "name":
        _pick(call, folder)                       # 이름 호출은 굴림이 없다 - 찾기만 한다
    elif not any(item.get("has_image", True) for item in folder["items"]):
        raise RefPromptError(f"'{call['token']}' - 폴더 '{folder['name']}' 에 그림이 없습니다")


def _folder_index(library: Any) -> dict[str, dict[str, Any]]:
    return {folder["name"].casefold(): folder for folder in library.callable_folders()}


def resolve_ref_call(library: Any, token: str, *, folders: dict[str, dict[str, Any]] | None = None,
                     scope: str = "main") -> dict[str, Any]:
    """호출 하나를 칸으로. 못 찾으면 RefPromptError(생성을 멈추고 까닭을 보여 준다).
    캐릭터 분류는 캐릭터 프롬프트에서만 부른다(사용자 결정) - 메인에서 부르면 고르기 전에 멈춘다(차례가 안 넘어간다)."""
    folders = folders if folders is not None else _folder_index(library)
    call, folder = locate_ref_call(token, folders, scope)
    return frame_for(library, call, folder)


def is_group_head(folder: dict[str, Any]) -> bool:
    """호출의 맨 앞에 오는 분류(분류 전체 폴더 · 분류 이름을 쓰는 옛 폴더) - 사용자 폴더는 그 아래(`__폴더__`)에만 온다."""
    return bool(folder.get("virtual")) or folder["name"].casefold() in GROUP_HEADS


def _old_form_error(call: dict[str, Any], folders: dict[str, dict[str, Any]]) -> RefPromptError:
    """맨 앞이 분류가 아니다 - 옛 글(`ref:폴더:이름` · `ref:__폴더__`)이면 새 글을 알려 준다."""
    # 폴더 찾기는 해석기와 같다(find_call_folder) - 글 그대로 · 없으면 `&` 로 끊은 앞부분 중 **가장 긴 이름**이 폴더,
    # 나머지가 종류 말. `ref:a&b&의상:무무` 가 `a` 로 읽혀 '분류가 아닙니다' 만 나오던 것(Codex 리뷰 #2 · 11-30)
    target, rest = folders.get(call["folder"].casefold()), []
    if target is None and call["base"]:
        parts = [call["base"], *call["mods"]]
        for cut in range(len(parts), 0, -1):
            found = folders.get("&".join(parts[:cut]).casefold())
            if found is not None and not is_group_head(found):
                target, rest = found, parts[cut:]
                break
    if target is not None and not is_group_head(target):
        group = GROUP_LABEL.get(target["group"], target["group"])
        mods = "".join("&" + mod for mod in rest)
        # 안내 글은 그대로 붙여 쓰면 같은 그림이 나와야 한다 - 폴더 · 강도를 잃지 않는다(Codex 리뷰 11-30 #2)
        strength = call.get("strength", STRENGTH_DEFAULT)
        tail = "" if strength == STRENGTH_DEFAULT else f":{strength:g}"
        if call["mode"] != "name":
            hint = f"ref:{group}{mods}:__{'*' if call['mode'] == 'sequential' else ''}{target['name']}__{tail}"
        elif path_ok(target["name"]):
            hint = path_call(group, mods, target["name"], call["name"], strength)
        else:
            hint = f"ref:{group}{mods}:{call['name']}{tail}"
        return RefPromptError(f"'{call['token']}' - 폴더는 분류 아래에서 부릅니다 - {hint} 처럼 쓰세요")
    return RefPromptError(f"'{call['token']}' - '{call['base']}' 은 분류가 아닙니다 - "
                          "ref:캐릭터: · ref:의상: · ref:스타일: 로 시작합니다")


def locate_ref_call(token: str, folders: dict[str, dict[str, Any]], scope: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """호출의 분류 · 폴더를 찾고 부를 수 있는 자리인지 본다 - 그림은 아직 안 고른다(차례가 안 넘어간다).
    돌려주는 폴더 = 그림을 고를 곳(`__폴더__` 면 그 폴더 · 아니면 분류 전체) · 분류는 call["head"]."""
    call = parse_ref_token(token)
    heads = {key: folder for key, folder in folders.items() if is_group_head(folder)}
    head = find_call_folder(heads, call)
    if head is None:
        raise _old_form_error(call, folders)
    folder = head
    if call["sub"]:
        wanted = call["sub"].casefold()
        folder = next((f for f in folders.values() if not is_group_head(f) and f["group"] == head["group"]
                       and f["name"].casefold() == wanted), None)
        if folder is None:
            raise RefPromptError(f"'{call['token']}' - {head['name']} 분류에 폴더 '{call['sub']}' 이 없습니다")
    call["head"] = head
    if scope != "char" and head["group"] == "character":
        raise RefPromptError(f"'{call['token']}' - 캐릭터 분류는 캐릭터 프롬프트 칸에서만 부를 수 있습니다")
    return call, folder


def frame_for(library: Any, call: dict[str, Any], folder: dict[str, Any]) -> dict[str, Any]:
    """찾은 폴더에서 그림을 고르고(차례 · 무작위는 여기서 굴린다) 칸을 만든다."""
    from PIL import Image

    item = _pick(call, folder)
    file_hash = str(item["file_hash"])
    settings = item.get("settings") or {}
    try:
        with Image.open(library.character_image_path(file_hash)) as opened:
            opened.load()
            image_data = source_image_data(opened)
    except RefPromptError:
        raise
    except Exception as exc:
        raise RefPromptError(f"'{call['token']}' - 그림을 읽지 못했습니다({type(exc).__name__})") from None
    try:
        fidelity = max(0.0, min(1.0, float(settings.get("fidelity", 0.8))))
    except (TypeError, ValueError):
        fidelity = 0.8
    prompt, uc = call_text(item, folder["group"])
    frame = {
        "token": call["token"],
        "mode": call["mode"],
        "folder": folder["name"],
        "group": folder["group"],
        "file_hash": file_hash,
        "display_name": str(item.get("display_name") or ""),
        "name": str(item.get("display_name") or file_hash),
        "reference_type": _reference_type(folder["group"], call),
        "head": (call.get("head") or folder)["name"],
        "suffix": call.get("suffix") or "",
        "strength": call["strength"],
        "secondary_strength": round((1.0 - fidelity) * 20) / 20.0,
        "prompt": prompt,
        "uc": uc,
        "image_data": image_data,
    }
    if call.get("sub") and path_ok(folder["name"]):
        # 폴더에서 고른 그림 = 폴더 경로로 기록(`ref:캐릭터:폴더:이름`) - 이름은 폴더 안에서 하나면 된다
        name = call_names(folder["items"]).get(file_hash) or file_hash
        frame["call"] = path_call(frame["head"], frame["suffix"], folder["name"], name, call["strength"])
    else:
        # 분류에서 고른 그림 = 분류 이름으로(`ref:캐릭터:이름`) - 이름은 분류 안에서 하나인 것으로
        frame["call"] = resolved_call(frame, (call.get("head") or folder)["items"])
    return frame


def resolve_ref_tokens(library: Any, tokens: list[str], *, scope: str = "char") -> list[dict[str, Any]]:
    """호출들을 칸으로(시험 · 도구용 - 생성 길은 RefCallSession)."""
    folders = _folder_index(library) if tokens else {}
    return [resolve_ref_call(library, token, folders=folders, scope=scope) for token in tokens]


def _join(*texts: Any) -> str:
    return ", ".join(str(text).strip() for text in texts if str(text or "").strip())


class RefCallSession:
    """NAI 요청 하나(시도 하나)의 `ref:` 호출 - 프롬프트 · 캐릭터 프롬프트를 **부른 자리에서** 풀어 쓴다.

    - 메인(`scope="main"` · 앞뒤 고정 포함): 호출 자리에 호출 프롬프트 · 네거티브는 메인 네거티브 끝에.
    - 캐릭터(`scope="char"`): 의상 · 스타일은 호출 자리에 · 캐릭터 그림은 그 슬롯을 대치(캐릭터 프롬프트가 맨 앞,
      슬롯에 따로 적은 태그는 뒤에 남는다) · 네거티브는 그 캐릭터의 네거티브 끝에.
    - 막힘(그림도 글도 안 넣음): V4.5 의 Outfit · V5 인페인트. CR 을 못 받는 모델은 오류(멈춤).
    - 해석은 `cache`(params 에 둔다)에 자리 + 글로 적어 재시도가 같은 그림을 쓴다(차례 호출이 안 넘어간다).
    """

    def __init__(self, library_getter, cache: dict, *, profile: Any, inpainting: bool, model_name: str = "",
                 pins: dict[str, str] | None = None):
        self._library_getter = library_getter
        self._library = None
        self._folders = None
        self.cache = cache
        # 다시 생성(같은 그림) 고정 - 열쇠(자리 + 호출 글) -> 그때 고른 그림의 호출(`ref_pins`). 없으면 평소대로 굴린다.
        self.pins = pins if isinstance(pins, dict) else {}
        self.profile = profile
        self.inpainting = inpainting
        self.model_name = model_name
        self.frames: list[dict[str, Any]] = []
        # 캐시는 재시도가 물려받는다 - 앞 시도의 호출이 이번 글에 없을 수 있다(`<ref:..|smile>` 다시 굴림).
        # 이번 시도에 만난 호출만 표시해 bypass 판정 · 기록이 그것만 본다(리뷰 #2).
        for frame in cache.values():
            if isinstance(frame, dict):
                frame["met"] = False

    @staticmethod
    def has_call(text: Any) -> bool:
        """이 글에 `ref:` 호출이 있나(풀지 않고 본다)."""
        return isinstance(text, str) and REF_PREFIX in text.lower() and any(is_ref_token(p) for p in text.split(","))

    @property
    def called(self) -> bool:
        """이번 시도의 글에 `ref:` 호출이 있었나(막힌 호출도 센다) - REFERENCE bypass 가 이것을 본다."""
        return any(isinstance(frame, dict) and frame.get("met") for frame in self.cache.values())

    def _locate(self, token: str, scope: str) -> tuple[dict[str, Any], dict[str, Any]]:
        if self._library is None:
            self._library = self._library_getter()
            self._folders = _folder_index(self._library)
        return locate_ref_call(token, self._folders, scope)

    def _locate_at(self, key: str, piece: str, scope: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """이 자리의 호출을 찾는다 - 다시 생성 고정(`pins`)이 있으면 그때 고른 그림의 호출로(차례가 안 넘어간다).
        고정한 그림이 없어졌으면(지움 · 이름 바뀜) 원래 호출로 다시 고른다."""
        pinned = self.pins.get(key)
        if pinned:
            try:
                call, folder = self._locate(pinned, scope)
                if not self._group_block(folder["group"]):
                    check_pickable(call, folder)
                call["pinned_from"] = piece
                return call, folder
            except RefPromptError as exc:
                print(f"  - [REF] 다시 생성 고정 {pinned} 을 못 찾아 {piece} 로 다시 고른다 - {exc}")
        return self._locate(piece, scope)

    def _group_block(self, group: str) -> str:
        """그림을 고르기 전에 정해지는 막힘(모델 · 작업 · 분류만 본다) - 막힌 호출은 그림을 고르지도 읽지도 않는다."""
        from core.nai_character_reference_spec import wire_type

        if self.inpainting and not self.profile.inpaint:
            return "V5 인페인트는 Character Reference 를 받지 않는다"
        if group in GROUP_TYPE and wire_type(GROUP_TYPE[group], self.profile) is None:
            return "이 모델은 Outfit 을 받지 않는다"
        return ""

    def blocked(self, frame: dict[str, Any]) -> str:
        from core.nai_character_reference_spec import wire_type

        if frame.get("unpicked"):
            return frame["blocked"]
        if self.inpainting and not self.profile.inpaint:
            return "V5 인페인트는 Character Reference 를 받지 않는다"
        if wire_type(frame["reference_type"], self.profile) is None:
            return "이 모델은 Outfit 을 받지 않는다"
        return ""

    def render(self, text: Any, scope: str, slot: int = 0) -> tuple[Any, str]:
        """(풀어 쓴 글, 덧붙일 네거티브). 호출이 없으면 글을 그대로 돌려준다."""
        if not isinstance(text, str) or REF_PREFIX not in text.lower():
            return text, ""
        pieces = text.split(",")
        if not any(is_ref_token(piece) for piece in pieces):
            return text, ""
        if self.profile is None:
            raise RefPromptError(f"이 모델({self.model_name})은 Character Reference 를 받지 않아 ref: 를 쓸 수 없습니다")
        # 1) 이 글의 호출을 **모두** 찾고 자리를 본다 - 하나라도 틀리면 아무것도 고르기 전에 멈춘다(Codex 리뷰 #3:
        #    앞 호출이 차례를 먹은 뒤 뒤 호출이 오류면, 고쳐 다시 눌렀을 때 한 장을 건너뛰었다).
        located: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
        occurrence = 0
        for piece in pieces:
            piece = piece.strip()
            if is_ref_token(piece):
                key = f"{scope}|{slot}|{occurrence}|{piece}"
                occurrence += 1
                if key not in self.cache:
                    call, folder = located[key] = self._locate_at(key, piece, scope)
                    if not self._group_block(folder["group"]):
                        check_pickable(call, folder)        # 막힌 호출은 고르지 않으니 묻지도 않는다
        lead, kept, negatives = [], [], []
        occurrence = 0
        for piece in pieces:
            piece = piece.strip()
            if not is_ref_token(piece):
                kept.append(piece)
                continue
            key = f"{scope}|{slot}|{occurrence}|{piece}"
            occurrence += 1
            frame = self.cache.get(key)
            if frame is None:
                call, folder = located[key]
                reason = self._group_block(folder["group"])
                if reason:
                    # 2) 막힌 호출은 고르지 않는다(빈 폴더 · 지운 그림이어도 멈추지 않는다 · 와일드카드는 그대로 남는다)
                    frame = {"token": call["token"], "mode": call["mode"], "folder": folder["name"],
                             "group": folder["group"], "call": call["token"], "strength": call["strength"],
                             "prompt": "", "uc": "", "unpicked": True, "blocked": reason}
                else:
                    frame = frame_for(self._library, call, folder)
                if call.get("pinned_from"):
                    # 기록은 원래 호출 글 · 원래 방식으로 - 이 그림을 다시 생성해도 같은 열쇠로 다시 고정된다
                    frame.update(token=piece, mode=parse_ref_token(piece)["mode"], pinned=True)
                frame.update(scope=scope, slot=slot, occurrence=occurrence - 1)
                self.cache[key] = frame
            frame["met"] = True
            frame["blocked"] = self.blocked(frame)
            if frame["blocked"]:
                print(f"  - [REF] {piece} - {frame['blocked']} - 그림도 글도 넣지 않았다")
                continue
            self.frames.append(frame)
            if frame["prompt"]:
                (lead if (scope == "char" and frame["group"] == "character") else kept).append(frame["prompt"])
            if frame["uc"]:
                negatives.append(frame["uc"])
        return _join(*lead, *kept), _join(*negatives)


def finish_main_prompt(prompt: Any, cache: dict) -> Any:
    """끝난 요청의 메인 프롬프트 - 와일드카드 호출(`ref:__폴더__`)을 고른 그림의 호출로 바꿔 둔다.
    기록 · 다시 생성 · 파생 요청이 다시 굴리지 않는다. 이름 호출은 그대로."""
    if not isinstance(prompt, str) or not cache:
        return prompt
    pieces = prompt.split(",")
    occurrence = 0
    changed = False
    for index, piece in enumerate(pieces):
        token = piece.strip()
        if not is_ref_token(token):
            continue
        frame = cache.get(f"main|0|{occurrence}|{token}")
        occurrence += 1
        if frame and frame.get("mode") in ("random", "sequential"):
            pieces[index] = (" " if index else "") + frame["call"]
            changed = True
    return ",".join(pieces) if changed else prompt


def ref_picks(cache: dict) -> list[dict[str, Any]]:
    """생성 정보에 남길 짧은 기록(그림 base64 는 안 남긴다) - 히스토리 '레퍼런스 정보' 가 읽는다."""
    keys = ("token", "mode", "call", "scope", "slot", "occurrence", "group", "folder", "name", "file_hash",
            "reference_type", "strength", "blocked")
    picks = []
    for frame in (cache or {}).values():
        if not frame.get("met", True):
            continue                # 앞 시도에만 있던 호출(이번 장에는 안 갔다) - 리뷰 #2
        pick = {key: frame.get(key) for key in keys}
        secondary = frame.get("secondary_strength")
        pick["fidelity"] = round(1.0 - float(secondary), 2) if isinstance(secondary, (int, float)) else None
        applied = not frame.get("blocked")
        pick["prompt_applied"] = bool(frame.get("prompt") or frame.get("uc")) and applied
        pick["prompt"] = str(frame.get("prompt") or "") if applied else ""
        pick["uc"] = str(frame.get("uc") or "") if applied else ""
        picks.append(pick)
    return picks


def ref_pins(picks: Any) -> dict[str, str]:
    """다시 생성(같은 그림)용 고정 - 기록(`ref_prompt_picks`)의 **캐릭터 칸** 와일드카드 호출을 그때 고른 그림의 호출로.

    사용자 결정 2026-11-30: [그대로 다시] · Enhance · Outpaint = 고정 / [다시 열기] · 리롤 · [현재 캐릭터로] = 다시 굴림.
    메인 프롬프트는 끝날 때 이미 고른 그림의 호출로 바뀌어 기록된다(`finish_main_prompt`) - 여기선 캐릭터 칸만.
    열쇠 = `char|슬롯|몇째 호출|호출 글` - 지금 슬롯의 그 자리에 **같은 호출 글**이 있을 때만 먹는다(슬롯 글을 바꿨으면 새 글을
    따른다 - 일반 결과의 늦은 바인딩 그대로). 옛 기록(몇째 호출이 없다)은 슬롯 안 차례로 센다."""
    pins: dict[str, str] = {}
    counted: dict[Any, int] = {}
    for pick in picks if isinstance(picks, list) else []:
        if not isinstance(pick, dict) or pick.get("scope") != "char":
            continue
        slot = pick.get("slot")
        occurrence = pick.get("occurrence")
        if not isinstance(occurrence, int):
            occurrence = counted.get(slot, 0)
        counted[slot] = occurrence + 1
        token, call = str(pick.get("token") or ""), str(pick.get("call") or "")
        if pick.get("mode") in ("random", "sequential") and call and call != token and not pick.get("blocked"):
            pins[f"char|{slot}|{occurrence}|{token}"] = call
    return pins


def pin_ref_picks(params: Any) -> None:
    """[그대로 다시] · Enhance · Outpaint 의 요청에 캐릭터 칸 고정을 싣는다(기록은 생성 직전에 비워지므로 그 전에)."""
    if not isinstance(params, dict):
        return
    params.pop("_ref_pins", None)
    pins = ref_pins(params.get("ref_prompt_picks"))
    if pins:
        params["_ref_pins"] = pins


def executed_reference_slots(params: dict[str, Any], profile: Any, *, inpainting: bool = False,
                             bypass: bool = False) -> list[dict[str, Any]]:
    """CR 모듈 칸 기록(`_reference_slots`)에 '실제로 갔는가' 를 붙인다. 목록 길이가 안 맞으면(다른 길이 실은
    레퍼런스 · 옛 기록) 남기지 않는다 - 엉뚱한 칸을 보여 주느니 없는 편이 낫다."""
    from core.nai_character_reference_spec import wire_type

    slots = params.get("_reference_slots")
    images = params.get("director_reference_images")
    if not isinstance(slots, list) or not slots or not isinstance(images, list) or len(images) != len(slots):
        return []
    out = []
    for slot in slots:
        if not isinstance(slot, dict):
            return []
        if profile is None:
            reason = "이 모델은 Character Reference 를 받지 않는다"
        elif inpainting and not profile.inpaint:
            reason = "V5 인페인트는 Character Reference 를 받지 않는다"
        elif bypass:
            reason = "REFERENCE bypass - 이 장은 ref: 호출만 보냈다"
        elif wire_type(slot.get("reference_type"), profile) is None:
            reason = "이 모델은 Outfit 을 받지 않는다"
        else:
            reason = ""
        out.append({**slot, "blocked": reason})
    return out


def append_to_director_lists(api_parameters: dict[str, Any], frames: list[dict[str, Any]]) -> None:
    """요청의 director_* 목록 뒤에 칸을 붙인다(활성 칸 뒤 · adapt_payload 전에)."""
    if not frames:
        return
    # ⚠️ 새 목록으로 - 활성 칸 목록은 params · GenerationRequest 의 것을 그대로 가리킨다(같은 객체).
    #    제자리에 붙이면 재시도마다 칸이 또 붙고, 생성 정보 · 파생 요청에 base64 가 남는다.
    added = {
        "director_reference_descriptions": [
            {"caption": {"base_caption": frame["reference_type"], "char_captions": []}, "legacy_uc": False}
            for frame in frames],
        "director_reference_images": [frame["image_data"] for frame in frames],
        "director_reference_information_extracted": [1 for _ in frames],
        "director_reference_strength_values": [frame["strength"] for frame in frames],
        "director_reference_secondary_strength_values": [frame["secondary_strength"] for frame in frames],
    }
    for key, values in added.items():
        api_parameters[key] = list(api_parameters.get(key) or []) + values
    # CR 을 실을 때의 곁 설정 - 활성 칸이 없고 ref: 만 있어도 같게(headless_character_reference_service.active_params)
    api_parameters.pop("skip_cfg_above_sigma", None)
    api_parameters.setdefault("controlnet_strength", 1)
    api_parameters.setdefault("inpaintImg2ImgStrength", 1)
    api_parameters["normalize_reference_strength_multiple"] = True


# ── 자동완성(프롬프트 칸에서 `ref:` 를 치면) ────────────────────────────────────
GROUP_LABEL = {"character": "캐릭터", "outfit": "의상", "style": "스타일"}
TYPE_LABEL = {"costume": "Outfit", "style": "Style", "character&style": "Char&Style + 같은 옷",
              "character&style_anyoutfit": "Char&Style", "character": "Character",
              "character_mainoutfit": "Character + 같은 옷"}


def _rank(text: str, needle: str) -> int | None:
    low = text.casefold()
    if not needle:
        return 3
    if low == needle:
        return 0
    if low.startswith(needle):
        return 1
    if needle in low:
        return 2
    return None


def item_text(item: dict[str, Any], group: str) -> dict[str, str]:
    """미리보기 · 마우스 카드에 보일 '넣는 글' - 꺼 두어도 글은 보이고 상태로 알린다(on · off · empty)."""
    if group == "character":
        prompt, uc = _one_line(item.get("character_prompt")), _one_line(item.get("character_uc"))
    else:
        prompt, uc = _one_line(item.get("call_prompt")), _one_line(item.get("call_uc"))
    state = "off" if item.get("call_prompt_on") is False else ("on" if (prompt or uc) else "empty")
    return {"call_prompt": prompt, "call_uc": uc, "prompt_state": state}


def describe_ref_call(library: Any, token: str, scope: str = "") -> dict[str, Any]:
    """프롬프트 칸의 호출 하나를 설명한다(마우스 카드) - 차례를 굴리지 않는다. 못 부르면 ok=False + 이유."""
    try:
        call, folder = locate_ref_call(str(token or "").strip(), _folder_index(library), scope)
        reference_type = _reference_type(folder["group"], call)
        where = call["head"]["name"] + call["suffix"] + (f" › {folder['name']}" if call["sub"] else "")
        base = {"ok": True, "token": call["token"], "folder": where,
                "group": GROUP_LABEL.get(folder["group"], folder["group"]), "strength": call["strength"],
                "type": TYPE_LABEL.get(reference_type, reference_type)}
        if call["mode"] != "name":
            check_pickable(call, folder)
            return {**base, "kind": "wild", "mode": call["mode"], "count": len(folder["items"]),
                    "thumbs": _thumbs(folder)}
        item = _pick(call, folder)
        return {**base, "kind": "item", "file_hash": str(item.get("file_hash") or ""),
                "name": str(item.get("display_name") or item.get("file_hash") or ""),
                "thumb": str(item.get("thumbnail_url") or ""),
                "same_outfit_off": folder["group"] == "character" and not call["outfit"],
                **item_text(item, folder["group"])}
    except RefPromptError as exc:
        return {"ok": False, "token": str(token or ""), "error": str(exc)}


def _thumbs(folder: dict[str, Any], count: int = 6) -> list[str]:
    return [str(i.get("thumbnail_url")) for i in folder["items"] if i.get("thumbnail_url")][:count]


def search_ref_calls(library: Any, query: str, limit: int = 14, scope: str = "") -> list[dict[str, Any]]:
    """`ref:` 뒤에 친 글로 후보를 낸다 - 분류 -> 폴더 -> 그림(사용자 2026-11-25).
    - (빈 글) 분류 셋(캐릭터 아래 종류 줄 셋) · 글을 치면 분류 · 폴더(`ref:분류:__폴더__`) · 그림(`ref:분류:이름`)
    - `__` · `__*`: 분류 전체 무작위 · 차례 + 이름이 맞는 폴더의 호출
    - `분류:` 다음: 분류 전체 무작위 · 차례 · 그 분류의 폴더(`폴더:` · `__폴더__` · `__*폴더__`) · 그림 - 줄에는 콜론 뒤만 보인다
    - `분류:폴더:` 다음: 그 폴더의 그림만(`ref:분류:폴더:이름`) · 폴더에 든 그림은 어디서든 폴더 경로로 넣는다
    - 강도(`:1.5`)를 치는 중이면 후보 없음.
    `scope="main"`(메인 · 앞뒤 고정 칸) = 캐릭터 분류는 빼고(거기서 못 부른다 · 사용자 결정)."""
    text = str(query or "").strip()
    parts = text.split(":")
    if len(parts) >= 4:
        return []
    folders = library.callable_folders()
    if scope == "main":
        folders = [folder for folder in folders if folder["group"] != "character"]
    heads = [folder for folder in folders if is_group_head(folder)]
    subs = [folder for folder in folders if not is_group_head(folder)]
    head_of: dict[str, dict[str, Any]] = {}
    for head in heads:                       # 분류마다 머리 하나 - 분류 전체 폴더가 먼저
        if head.get("virtual") or head["group"] not in head_of:
            head_of[head["group"]] = head
    # 사용자 폴더에 든 그림 = 폴더 경로로 부른다(그림이 많이 쌓여 분류 안 이름이 겹쳐도 폴더 안에선 하나 · 사용자 2026-11-25)
    home = {str(item.get("file_hash")): folder for folder in subs if path_ok(folder["name"]) for item in folder["items"]}
    ranked: list[tuple[int, int, dict[str, Any]]] = []
    names_by_folder: dict[str, dict[str, str]] = {}

    def names_of(folder):
        if folder["id"] not in names_by_folder:
            names_by_folder[folder["id"]] = call_names(folder["items"])
        return names_by_folder[folder["id"]]

    def wild_ok(folder, sequential):
        # 그림이 없으면 반드시 실패한다(2차 #9) · `*` 로 시작하는 옛 폴더의 무작위는 `__*폴더__` 가 되어
        # 차례 호출로 읽힌다 - 그 줄은 안 낸다(2차 #3 · 차례는 `__**폴더__` 로 맞게 읽힌다)
        has = any(item.get("has_image", True) for item in folder["items"])
        return has and (sequential or not folder["name"].startswith("*"))

    def type_of(folder, style=False, outfit=False):
        reference_type = _reference_type(folder["group"], {"style": style, "outfit": outfit})
        return TYPE_LABEL.get(reference_type, reference_type)

    def group_of(folder):
        return GROUP_LABEL.get(folder["group"], folder["group"])

    def head_row(head):
        count = len(head["items"])
        return {"tag": head["name"], "value": f"ref:{head['name']}:", "_wc_type": "ref_folder", "cat": "",
                "group": group_of(head), "desc": f"{type_of(head)} · {count}장",
                "preview": f"{type_of(head)} · {count}장 - 고르면 폴더 · 그림을 이어서 고릅니다", "thumbs": _thumbs(head)}

    def variant_row(head, suffix, style, outfit):
        # 캐릭터 분류의 종류 줄(사용자 2026-11-25) - 폴더 · 그림을 고르기 전에 종류를 정한다 · 들여 쓴다(ref_variant)
        kind = type_of(head, style, outfit)
        return {"tag": head["name"] + suffix, "value": f"ref:{head['name']}{suffix}:", "_wc_type": "ref_folder",
                # 줄 오른쪽 설명은 없다(사용자 2026-11-25 - 이름이 잘렸다) · 종류는 미리보기 칸에만
                "cat": "", "group": group_of(head), "desc": "", "ref_variant": True, "thumbs": _thumbs(head),
                "preview": f"보내는 종류 {kind} · {len(head['items'])}장 - 고르면 폴더 · 그림을 이어서 고릅니다"}

    def group_wild_row(head, sequential, suffix="", style=False, outfit=False):
        mark = "*" if sequential else ""
        return {"tag": f"__{mark}{head['name']}{suffix}__", "value": f"ref:__{mark}{head['name']}{suffix}__",
                "_wc_type": "ref_wild", "cat": "", "group": group_of(head),
                "desc": "분류 전체 차례로" if sequential else "분류 전체 무작위",
                "preview": f"{type_of(head, style, outfit)} · "
                           + ("장마다 다음 그림" if sequential else "장마다 무작위 한 장")
                           + f" · {len(head['items'])}장 · 끝에 :1.5 처럼 강도(생략 = 1.0)",
                "thumbs": _thumbs(head)}

    def sub_row(head, folder, sequential, suffix="", style=False, outfit=False):
        mark = "*" if sequential else ""
        count = len(folder["items"])
        return {"tag": f"{head['name']}{suffix}:__{mark}{folder['name']}__",
                "value": f"ref:{head['name']}{suffix}:__{mark}{folder['name']}__",
                "_wc_type": "ref_wild", "cat": "", "group": group_of(head),
                "desc": f"{'차례로' if sequential else '무작위'} · {count}장",
                "preview": f"{type_of(head, style, outfit)} · 폴더 {folder['name']} · "
                           + ("장마다 다음 그림" if sequential else "장마다 무작위 한 장")
                           + " · 끝에 :1.5 처럼 강도(생략 = 1.0)",
                "thumbs": _thumbs(folder)}

    def folder_row(head, folder, suffix="", style=False, outfit=False):
        # 폴더 열기 - 고르면 `ref:분류:폴더:` 까지 넣고 그 폴더의 그림만 이어서 띄운다
        count = len(folder["items"])
        return {"tag": f"{head['name']}{suffix}:{folder['name']}", "value": f"ref:{head['name']}{suffix}:{folder['name']}:",
                "_wc_type": "ref_folder", "cat": "", "group": group_of(head), "desc": f"폴더 · {count}장",
                "preview": f"{type_of(head, style, outfit)} · 폴더 {folder['name']} · {count}장 - 고르면 이 폴더의 그림만 이어서 고릅니다",
                "thumbs": _thumbs(folder)}

    def folder_open_ok(folder):
        return path_ok(folder["name"]) and any(item.get("has_image", True) for item in folder["items"])

    def item_value(head, item, suffix):
        file_hash = str(item.get("file_hash") or "")
        folder = home.get(file_hash)
        if folder is not None:
            return path_call(head["name"], suffix, folder["name"], names_of(folder).get(file_hash, file_hash))
        return f"ref:{head['name']}{suffix}:{names_of(head).get(file_hash, file_hash)}"

    def item_row(head, item, suffix="", style=False, outfit=False):
        kind = type_of(head, style, outfit)
        return {"tag": f"{head['name']}{suffix}:{item.get('display_name') or item.get('file_hash')}",
                "value": item_value(head, item, suffix),
                "_wc_type": "ref_item", "cat": "", "group": group_of(head),
                "desc": kind, "preview": f"{kind} · 끝에 :1.5 처럼 강도(생략 = 1.0)",
                "thumb": str(item.get("thumbnail_url") or ""),
                # 미리보기 칸 아래에 보일 '넣는 글'(사용자 2026-11-25) · 캐릭터는 `&의상` 이 없으면 같은 옷 유지를 끈다
                "same_outfit_off": head["group"] == "character" and not outfit, **item_text(item, head["group"])}

    def subs_in(head):
        return [folder for folder in subs if folder["group"] == head["group"]]

    if len(parts) in (2, 3):
        call = {"token": "ref:" + text, "folder": parts[0].strip(), "base": parts[0].split("&")[0].strip(),
                "mods": tuple(piece.strip() for piece in parts[0].split("&")[1:]), "style": False, "outfit": False,
                "suffix": ""}
        try:
            head = find_call_folder({h["name"].casefold(): h for h in heads}, call)
        except RefPromptError:
            return []
        if head is None:
            return []
        mods = (call["suffix"], call["style"], call["outfit"])
        rest = parts[1].strip()
        cut = len(f"ref:{head['name']}{call['suffix']}:")

        def short(row):
            row["label"] = row["value"][cut:]          # 분류를 친 단계 = 줄에는 콜론 뒤만(사용자 2026-11-25)
            return row

        def labelled(row, item, call_name, name_only):
            display = str(item.get("display_name") or "")
            if display == str(item.get("file_hash") or ""):
                display = ""                      # 이름 없는 그림 = 해시 앞자리만(해시 전체를 또 보이지 않는다)
            # 이름이 겹치면 넣는 글은 해시 앞자리다 - 이름만 보이면 어느 쪽인지 모른다(리뷰 #11)
            row["label"] = (f"{display} · {call_name}" if display and display.casefold() != name_only.casefold()
                            else call_name)
            row["desc"] = ""
            return row

        if len(parts) == 3:
            # `ref:분류:폴더:` = 그 폴더의 그림만 · 폴더가 아니면 `이름:강도` 를 치는 중이다
            wanted = rest.casefold()
            folder = next((f for f in subs_in(head) if f["name"].casefold() == wanted and path_ok(f["name"])), None)
            if folder is None:
                return []
            needle = parts[2].strip().casefold()
            inner = len(f"ref:{head['name']}{call['suffix']}:{folder['name']}:")
            for index, item in enumerate(folder["items"]):
                rank = _rank(str(item.get("display_name") or ""), needle)
                if rank is None and len(needle) >= 2 and str(item.get("file_hash") or "").casefold().startswith(needle):
                    rank = 2
                if rank is not None:
                    row = item_row(head, item, *mods)
                    row["value"] = path_call(head["name"], call["suffix"], folder["name"],
                                             names_of(folder).get(str(item.get("file_hash")), str(item.get("file_hash"))))
                    name_only = row["value"][inner:].split(":")[0]
                    ranked.append((rank, index, labelled(row, item, name_only, name_only)))
        elif rest.startswith("__"):
            sequential_only = rest.startswith("__*")
            needle = rest[3 if sequential_only else 2:].rstrip("_").strip().casefold()
            for index, folder in enumerate(subs_in(head)):
                rank = _rank(folder["name"], needle)
                if rank is None:
                    continue
                for n, seq in enumerate((True,) if sequential_only else (False, True)):
                    if wild_ok(folder, seq):
                        ranked.append((rank, index * 2 + n, short(sub_row(head, folder, seq, *mods))))
        else:
            needle = rest.casefold()
            if not needle:
                ranked += [(-1, n, group_wild_row(head, seq, *mods)) for n, seq in enumerate((False, True))
                           if wild_ok(head, seq)]
            for index, folder in enumerate(subs_in(head)):
                rank = _rank(folder["name"], needle)
                if rank is not None:
                    if folder_open_ok(folder):
                        ranked.append((rank, index * 3, short(folder_row(head, folder, *mods))))
                    ranked += [(rank, index * 3 + 1 + n, short(sub_row(head, folder, seq, *mods)))
                               for n, seq in enumerate((False, True)) if wild_ok(folder, seq)]
            for index, item in enumerate(head["items"]):
                rank = _rank(str(item.get("display_name") or ""), needle)
                if rank is None and len(needle) >= 2 and str(item.get("file_hash") or "").startswith(needle):
                    rank = 2
                if rank is not None:
                    row = item_row(head, item, *mods)
                    call_name = row["value"][cut:]
                    name_only = call_name.split(":")[1] if str(item.get("file_hash")) in home else call_name
                    ranked.append((rank, 10_000 + index, labelled(row, item, call_name, name_only)))
    elif text.startswith("__"):
        sequential = text.startswith("__*")
        needle = text[3 if sequential else 2:].rstrip("_").strip().casefold()
        for index, head in enumerate(heads):
            rank = _rank(head["name"], needle)
            if rank is not None and wild_ok(head, sequential):
                ranked.append((rank, index * 4, group_wild_row(head, sequential)))
            # `__캐릭터&` 처럼 종류 말을 치는 중이면 그 와일드카드 줄
            if "&" in needle and head["group"] == "character" and wild_ok(head, sequential):
                for n, (suffix, style, outfit) in enumerate(CHAR_VARIANTS):
                    variant_rank = _rank(head["name"] + suffix, needle)
                    if variant_rank is not None:
                        ranked.append((variant_rank, index * 4 + 1 + n,
                                       group_wild_row(head, sequential, suffix, style, outfit)))
        # 폴더 이름을 쳤다면 그 분류 아래의 폴더 호출로(`ref:__STEL` -> ref:캐릭터:__STEL_ABYSS__)
        if needle:
            for index, folder in enumerate(subs):
                rank = _rank(folder["name"], needle)
                head = head_of.get(folder["group"])
                if rank is not None and head is not None and wild_ok(folder, sequential):
                    ranked.append((rank, 1_000 + index, sub_row(head, folder, sequential)))
    else:
        needle = text.casefold()
        head_part = needle.split("&", 1)[0].strip() if "&" in needle else ""
        for index, head in enumerate(heads):
            rank = _rank(head["name"], needle)
            if rank is not None:
                ranked.append((rank, index * 6, head_row(head)))
            # 캐릭터 분류 = 바로 아래에 종류 줄 셋 - 분류 이름이 맞을 때만 · `&` 를 친 뒤에는 `&` 앞이 맞을 때만
            # (종류 말만 쳐도 `캐릭터&의상` 이 걸렸다 - 사용자 2026-11-25 '의상에 캐릭터 데이터')
            if head["group"] == "character":
                for n, (suffix, style, outfit) in enumerate(CHAR_VARIANTS):
                    if rank is not None:
                        variant_rank = rank
                    elif head_part and _rank(head["name"], head_part) is not None:
                        variant_rank = _rank(head["name"] + suffix, needle)
                    else:
                        variant_rank = None
                    if variant_rank is not None:
                        ranked.append((variant_rank, index * 6 + 1 + n, variant_row(head, suffix, style, outfit)))
            if rank is not None and needle:
                ranked += [(rank, index * 6 + 4 + n, group_wild_row(head, seq))
                           for n, seq in enumerate((False, True)) if wild_ok(head, seq)]
        if needle:
            order = len(heads) * 6
            # 폴더 이름을 바로 쳐도 그 분류 아래의 폴더 호출로(사용자 2026-11-25 - 폴더는 분류에 속한다)
            for folder in subs:
                rank = _rank(folder["name"], needle)
                head = head_of.get(folder["group"])
                if rank is not None and head is not None:
                    if folder_open_ok(folder):
                        ranked.append((rank, order, folder_row(head, folder)))
                        order += 1
                    for seq in (False, True):
                        if wild_ok(folder, seq):
                            ranked.append((rank, order, sub_row(head, folder, seq)))
                            order += 1
            for head in heads:
                for item in head["items"]:
                    rank = _rank(str(item.get("display_name") or ""), needle)
                    if rank is not None:
                        ranked.append((rank + 4, order, item_row(head, item)))
                        order += 1
    ranked.sort(key=lambda entry: (entry[0], entry[1]))
    return [row for _, _, row in ranked[:limit]]

def describe(frames: list[dict[str, Any]]) -> str:
    return " · ".join(f"{f['folder']}:{f['name']}({f['reference_type']} {f['strength']:g})" for f in frames)
