"""가변 프롬프트(사용자 요청 2026-12-07) - Random 때 랜덤 본문에서 일부 태그를 빼고, 함께 자주 나오는 덜 흔한 태그를 넣는다.

"Anima 는 가중치로는 변동이 크지 않았다" - 그래서 가중치 대신 **내용**을 흔든다. 자리: PE 전처리에서 태그 필터
**앞**(넣은 태그도 필터 · 숨김을 거친다), Auto-Weight 가중치 **전**(넣은 태그도 보통 태그처럼 가중치 · 기록 · 재배정을 탄다).

- 넣기: 빼지 않을 구체적인 태그 2개를 핀으로 이벤트 맵 색인(`EventMapIndex.explore`)에 묻는다(지금 등급 · 인원 분면 ·
  Search 영구 제외 반영). 함께 달린 태그를 lift(치우침) 순으로 400개 받아, 그 공기 수를 **압축 창 빈도 슬라이더와 같은
  로그 눈금**(흔함 0% → 희귀 100%)에 얹고 60~80% 구간(기본)만 남긴다 - 연관되면서 너무 흔하지도 희귀하지도 않은 태그.
  넣을 갈래만 · 이미 있는 태그 · 함의로 겹치는 태그(있는 태그가 함의 · 있는 태그나 뺀 태그를 함의)는 뺀다. 본문 끝에 붙는다
  (자리를 흔들려면 태그 섞기).
- 빼기: 깊이 0 의 낱 태그 중 색인이 아는 일반 태그(인원 갈래 · 색인 밖 = 캐릭터 · 작품 · 작가 · 메타는 제외)이고 뺄 갈래에
  든 것만. 핀은 빼지 않는다.
- 손대지 않는 것: 사용자 괄호 · 가중치 · NAI 겹침 안, `#` 주석, 와일드카드 토큰, Draft, 와일드카드 단독.
- 실패(색인 없음 · 교집합 부족 · 오류)는 원문 그대로 - report 의 status 로 남는다.
"""
from __future__ import annotations

from collections import OrderedDict
import json
import math
from pathlib import Path
import re
import threading
import time
import weakref

from core.danbooru_weight_stats import strip_weight_syntax

AXES = ("clothing", "body", "cast", "expression", "action", "adult", "scene", "object", "situation", "meta")
# 고를 수 있는 갈래 = 사물 · 배경 · 상황, 기본 = 상황(사용자 결정 12-07 - 의상 이벤트 쪽은 넣기 어렵다). AXES 는 빈도 축을
# 그리는 범위다(빈도 축은 연관 후보 전체로 그린다). 넣을 후보는 넣을 갈래만으로 따로 받는다(12-08 넓히기 - 아래 ENOUGH_CHOICES).
POOL_LIMIT = 400          # lift 순 후보를 이만큼 받아 빈도 축을 그린다
SCAN_CAP = 10_000         # 교집합이 크면 고르게 건너뛰며 센다(순위만 흔들린다 - index.SCAN_CAP 주석).
#                           실측 12-07: 핀 하나 4.7만 게시물 = 30k 에서 36ms · 10k 에서 13ms(데운 뒤) - [Random] 마다 돈다
MIN_MATCH = 300           # 핀 교집합이 이보다 작으면 다른 핀으로 다시 묻는다(실측 12-07: 300 아래는 후보가 엉뚱해진다)
MIN_SHARE = 0.002         # 후보의 최소 지지도(교집합 대비) - 작은 교집합에서 색인 문턱이 5 아래로 내려간다
MIN_LIFT = 2.5            # 넣을 후보는 핀과 이만큼은 엮여야 한다(관측/기댓값). 이름 거르기가 아니다 - 핀 하나의 교집합이
                          # 크면 그냥 흔한 태그(gyaru lift 중앙값 2.45)가 지지도 문턱을 넘어 온갖 본문에 붙었다.
                          # 실측 12-08(실제 DB 줄 160 x 5 · 사용자 Auto Hide): 최다 태그 11.5% -> 7.7% · 서로 다른 태그
                          # 341 -> 362 · 살아남는 추가 2.84 -> 2.63 · 빈 실행 11% 그대로
ANCHOR_FLOOR = 1_000      # 관측 수가 이보다 적은 태그는 핀으로 안 쓴다(실측 12-07: 200 이면 등급 · 인원 분면에서 교집합이 비어
#                           [Random] 절반이 no_match 였다)
SINGLE_PIN_CEILING = 50_000    # 핀 하나로 물을 때 이보다 흔한 태그는 안 쓴다(흔한 핀 하나 = 1~7초, 실측 12-07)
ANCHOR_POOL = 6           # 가장 구체적인 태그 이만큼에서 핀을 고른다
PAIR_TRIES = 3            # 물어볼 핀 짝 수
SINGLE_TRIES = 3          # 그 뒤 물어볼 핀 하나 수(흔한 것부터 - 교집합이 넉넉하다)
TRIES = PAIR_TRIES + SINGLE_TRIES   # 핀 묶음 수 상한 - 묶음마다 색인을 두 번 묻는다(빈도 축 · 넣을 갈래)
ENOUGH_CHOICES = 12       # 넣을 후보가 이만큼 모이면 더 묻지 않는다 - 못 모이면 가장 많이 모인 핀 묶음을 쓴다.
#                           사용자 12-08 '넓히기' - 실측(최근 본문 60개 x 5번, 상황 갈래 · 구간 70): 연관 후보 400개 중 상황
#                           갈래가 2~4개뿐이라 후보가 평균 6.3개(4개 미만 38%)였다. 넣을 갈래로 따로 받고 핀 묶음 중 가장
#                           많은 것을 쓰면 평균 18.3개(4개 미만 7%) · 중앙값 35ms. 내용으로 거르지 않는다(최종 거르기는 PE 필터).
CACHE_ITEMS = 64
PLAN_CHOICES = 80         # [생성] 때 다시 뽑을 후보를 이만큼 기억한다(메타데이터 - 런 기록에는 안 남는다)
ADD_SHARE = 0.25          # 후보 하나가 들어가는 몫의 상한 - 넣는 수 = min(넣기, 후보 수 x 이 값(확률 반올림)).
#                           사용자 12-08 "birthday 가 온갖 곳에" · "가끔씩 나와야 즐거운 법" - 실측(최근 그림 16장 본문 x 40번):
#                           후보가 평균 6.2개인데 넣기 5 라 매번 3.4개 = 목록을 거의 통째로 넣어, 연관이 센 태그(happy birthday ·
#                           anniversary · valentine)가 같은 본문에서 Random 마다 나왔다. 이제 한 후보는 네 번에 한 번 꼴.

BAND_WIDTH = 40           # 빈도 구간 폭(%) - 사용자 12-08 "랜덤 데이터 구간을 넓힙시다"(20 -> 40). 설정 '구간' 은 시작점이고,
#                           끝이 100 을 넘으면 시작을 당겨 폭을 지킨다(70 -> 60~100 - band_start)
SKIP_PATH = Path(__file__).resolve().parent.parent / "data" / "danbooru_variable_skip.json"

_cache: OrderedDict = OrderedDict()
_lock = threading.Lock()
_skip_state: dict = {"stamp": None, "tags": frozenset(), "patterns": ()}

_QUALIFIED = re.compile(r"^.+ \(([^()]+)\)$")
# 괄호 꼬리가 일반 분류어인 태그는 넣어도 된다(`photo (object)` `star (sky)`). 꼬리가 작품 이름이면(`vision (genshin impact)`
# `infection monitor (arknights)`) 그 작품 전용 물건이라 엉뚱하다 - 작품 이름은 색인에 없으니, 꼬리가 색인의 일반 태그이거나
# 아래 분류어일 때만 넣는다(실측 12-07: 사물 · 배경 · 상황 갈래의 꼬리 붙은 태그 1,300여 개를 갈래별로 살펴 정했다).
_GENERIC_QUALIFIERS = frozenset({
    "object", "food", "animal", "flower", "plant", "place", "season", "sky", "planet", "weapon", "creature",
    "substance", "relationship", "nonsexual", "structure", "city", "material", "fruit", "bird", "insect", "fish",
    "drink", "tool", "instrument", "furniture", "vehicle", "sport", "basic", "cheerleading", "chess", "zodiac",
    "constellation", "computer", "doll", "toy", "playing card", "card game", "music", "cooking", "projectile",
    "mask", "robot", "battleship", "bound", "guard", "sculpture", "poker", "baseball", "fencing", "riding", "sailing",
})
_FOREIGN_GROUPS = ("meta", "franchise")   # 꼬리가 밈 · 작품 갈래면 넣지 않는다
_WORDY = re.compile(r"[a-z]")   # 글자가 하나도 없는 태그(`?` `!` `...`)는 넣지 않는다 - 뜻이 없다(실측 12-07)
_NUMBERED = re.compile(r"^(\d)\+?(girl|boy)s?$")
_MULTI = {"multiple girls": ("girl", 3), "multiple boys": ("boy", 3)}


def _skip_rule() -> tuple[frozenset, tuple]:
    """넣지 않을 태그(사용자 12-08: 'patchouli day, birthday 등 너무 자주 반복되는 희귀 item 을 제거') - 데이터 파일을
    런타임에 읽는다(고치면 다음 Random 부터). 연관 · 빈도 계산에는 손대지 않고 넣을 후보를 고르는 맨 끝에서만 쓴다
    (사용자 12-08 '매트릭스가 꼬일 수 있으니 - 종단에서 최종 필터링'). 파일이 없거나 깨지면 거르지 않는다."""
    try:
        stat = SKIP_PATH.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        return frozenset(), ()
    with _lock:
        if _skip_state["stamp"] == stamp:
            return _skip_state["tags"], _skip_state["patterns"]
    tags, patterns = frozenset(), ()
    try:
        data = json.loads(SKIP_PATH.read_text(encoding="utf-8"))
        tags = frozenset(_clean(t) for t in data.get("tags") or [] if isinstance(t, str))
        patterns = tuple(re.compile(p) for p in data.get("patterns") or [] if isinstance(p, str))
    except (OSError, ValueError, TypeError, AttributeError, re.error):
        tags, patterns = frozenset(), ()
    with _lock:
        _skip_state.update(stamp=stamp, tags=tags, patterns=patterns)
    return tags, patterns


def skipped(tag) -> bool:
    """가변 프롬프트가 넣지 않는 태그인가(data/danbooru_variable_skip.json)."""
    name = _clean(tag)
    tags, patterns = _skip_rule()
    return bool(name) and (name in tags or any(p.search(name) for p in patterns))


def _clean(tag) -> str:
    if not isinstance(tag, str):
        return ""
    return strip_weight_syntax(tag).strip().lower().replace("_", " ")


_FRAGMENT_HEAD = re.compile(r"^(?:\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+)\s*::|\s*[{\[])+")
_FRAGMENT_TAIL = re.compile(r"(?:\s*::|\s*[}\]])+\s*$")
_INNER_WEIGHT = re.compile(r":\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+)\s*$")   # 벗긴 `(a:1.2)` 안의 `:1.2`
_PAREN_WEIGHT = re.compile(r":\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+)\s*\)\s*$")


def _wrapped(text: str) -> bool:
    """`(eraser)` · `((a))` 처럼 첫 `(` 가 맨 끝 `)` 에서 닫히는가 - 그러면 바깥 괄호는 강조 표식이다(`star (sky)` 는 아니다)."""
    if not (text.startswith("(") and text.endswith(")")):
        return False
    depth = 0
    for i, ch in enumerate(text):
        depth += (ch == "(") - (ch == ")")
        if depth == 0:
            return i == len(text) - 1
    return False


def _bare(tag) -> str:
    """묶음 조각에서 맨 태그(`1.2::eraser` · `desk ::` · `{book` · `desk}` · `(a` · `b:1.2)` -> 태그). '있는 태그' 를 셀 때만 쓴다 -
    여러 태그 묶음 안의 태그도 이미 말한 것이다(Codex 리뷰 12-07: 묶음 안 eraser 를 또 넣고, {book} 옆에 notebook 을 넣었다)."""
    text = _clean(tag)
    for _ in range(8):   # 겹친 표식(`1.2::{(a` · `b:1.1)} ::`)을 바깥부터 벗긴다
        before = text
        text = _FRAGMENT_TAIL.sub("", _FRAGMENT_HEAD.sub("", text)).strip()
        # 둥근 괄호는 짝이 안 맞을 때만 벗긴다 - `star (sky)` 의 꼬리는 태그 이름이다
        if text.count("(") > text.count(")") and text.startswith("("):
            text = text[1:].strip()
        elif _wrapped(text):   # 짝 맞은 강조 괄호(Codex 2차 리뷰 12-07) - `((a:1.2))` 의 안쪽 가중치도(3차)
            text = _INNER_WEIGHT.sub("", text[1:-1]).strip()
        if text.count(")") > text.count("("):
            text = _PAREN_WEIGHT.sub("", text) if _PAREN_WEIGHT.search(text) else text[:-1] if text.endswith(")") else text
            text = text.strip()
        if text == before:
            break
    return _clean(text)


def person_partition(tags) -> str | None:
    """프롬프트의 인원 태그 -> 이벤트 맵 인원 구획 이름(모르면 None = 분면을 거르지 않는다).
    assist_korean.partition_of 와 같은 표 - 그 모듈은 형태소 분석기를 끌고 와서 여기 옮겨 둔다."""
    girls = boys = 0
    solo = False
    for raw in tags:
        tag = _clean(raw)
        if tag == "solo":
            solo = True
            continue
        if tag in _MULTI:
            kind, n = _MULTI[tag]
        else:
            match = _NUMBERED.match(tag.replace(" ", ""))
            if not match:
                continue
            kind, n = match.group(2), int(match.group(1))
        if kind == "girl":
            girls = max(girls, n)
        else:
            boys = max(boys, n)
    if girls == 0 and boys == 0:
        return None
    if girls >= 2 and boys >= 2:
        return "multiple_girls_multiple_boys"
    if girls == 1 and boys >= 2:
        return "1girl_multiple_boys"
    if boys == 1 and girls >= 2:
        return "1boy_multiple_girls"
    if girls == 1 and boys == 1:
        return "1girl_1boy"
    if girls == 2 and boys == 0:
        return "2girls"
    if boys == 2 and girls == 0:
        return "2boys"
    if girls >= 3:
        return "multiple_girls"
    if boys >= 3:
        return "multiple_boys"
    if girls == 1:
        return "1girl_solo" if solo else "1girl"
    return "1boy_solo" if solo else "1boy"


def band_bounds(observed, start: int, width: int = 20) -> tuple[float, float] | None:
    """압축 창 빈도 슬라이더의 [start, start+width]% 구간 -> (작은 값, 큰 값).
    자리 = (log 최대 - log f) / (log 최대 - log 최소) - eventCompressWindow.mjs posOf 의 로그 눈금(흔함 0 → 희귀 1).
    값이 한 가지뿐이면 축이 없다 -> None."""
    values = [int(v) for v in observed if v and v > 0]
    if not values or max(values) == min(values):
        return None
    top, bottom = math.log(max(values)), math.log(min(values))
    span = top - bottom
    near = max(0, min(100, start)) / 100
    far = max(0, min(100, start + width)) / 100
    return math.exp(top - far * span), math.exp(top - near * span)


def band_start(start: int) -> int:
    """설정 '구간' 시작 -> 실제 시작(폭 BAND_WIDTH 가 100 안에 들게). 화면 글자(danbooruFeedback.mjs)와 같은 규칙."""
    return max(0, min(int(start), 100 - BAND_WIDTH))


def _units(tags) -> list[tuple[int, int]] | None:
    """깊이 0 단위의 (시작, 끝+1). 닫히지 않은 괄호 · 겹침이 있으면 None(손대지 않는다)."""
    from core.danbooru_weight_post import _bracket_delta, _nai_delta

    units, depth, nai = [], 0, 0
    for i, raw in enumerate(tags):
        if depth <= 0 and nai <= 0:
            units.append([i, i + 1])
        else:
            units[-1][1] = i + 1
        tag = raw.strip() if isinstance(raw, str) else ""
        nai = max(0, nai + _nai_delta(tag))
        depth = max(0, depth + _bracket_delta(tag))
    if depth > 0 or nai > 0:
        return None
    return [tuple(u) for u in units]


def _plain(raw) -> bool:
    """손대도 되는 낱 태그 - 사용자 가중치 · 괄호 · 와일드카드 · 주석이 아닌 것."""
    if not isinstance(raw, str):
        return False
    tag = raw.strip()
    if not tag or tag.startswith("#") or "__" in tag or "<" in tag or ">" in tag:
        return False
    return strip_weight_syntax(tag) == tag


def _pool(service, idx, anchors: tuple, rating: str | None, person: str | None,
          axes: tuple = AXES) -> tuple[list, int]:
    """(후보 [(태그, 공기 수, 갈래, lift)], 교집합 게시물 수) - `axes` 갈래의 연관 후보를 lift 순으로(lift 가 없는 색인은 None).
    같은 조건(색인 · 핀 · 분면 · 영구 제외 · 갈래)은 캐시에서."""
    text = service.permanent_text()
    key = (id(idx), anchors, rating, person, text, tuple(axes))
    with _lock:
        hit = _cache.get(key)
        if hit is not None:
            owner, value = hit
            if owner() is idx:   # id 는 놓아준 색인의 것을 새 색인이 물려받을 수 있다(Codex 리뷰 12-07)
                _cache.move_to_end(key)
                return value
            del _cache[key]
    result = idx.explore(list(anchors), ratings=[rating] if rating else None, persons=[person] if person else None,
                         limit=POOL_LIMIT, min_posts=5, include_color=False, allowed=service.group_mask(axes),
                         scan_cap=SCAN_CAP, sort="lift", candidate_excluded=service.candidate_excluded(),
                         block=service.permanent_block(idx, text))
    pool = []
    for row in result.get("candidates", []):
        tid = idx.resolve(row["tag"])
        # observed = 표본(SCAN_CAP) 안의 수 · observed_estimate = 교집합 전체로 늘린 수. 문턱(MIN_SHARE x 교집합)과
        # 같은 눈금이어야 한다 - 표본 수로 재면 교집합이 클수록 멀쩡한 후보가 문턱에 걸렸다(Codex 리뷰 12-07)
        seen = row.get("observed_estimate", row["observed"])
        lift = row.get("lift")
        pool.append((row["tag"], int(seen), service.group_of(tid) if tid is not None else "",
                     float(lift) if lift is not None else None))
    value = (pool, int(result.get("observed_posts") or 0))
    with _lock:
        _cache[key] = (weakref.ref(idx), value)
        while len(_cache) > CACHE_ITEMS:
            _cache.popitem(last=False)
    return value


def _closure(tag: str, implies: dict, cache: dict) -> frozenset:
    from core.danbooru_weight_post import _implied

    return _implied(tag, implies, cache)


def _generic(tag: str, service, idx) -> bool:
    """넣어도 되는 태그 - 글자가 있고, 괄호 꼬리가 있으면 그 꼬리가 일반 분류어다."""
    if not _WORDY.search(tag):
        return False
    match = _QUALIFIED.match(tag)
    if not match:
        return True
    qualifier = match.group(1)
    if qualifier in _GENERIC_QUALIFIERS:
        return True
    tid = idx.resolve(qualifier)
    return tid is not None and service.group_of(tid) not in _FOREIGN_GROUPS


def _attempts(known: list, rng, implies: dict, cache: dict) -> list[tuple]:
    """물어볼 핀 묶음들(차례대로) - 구체적인 태그 짝(서로 함의로 겹치지 않게 - 겹치면 교집합이 한 태그와 같다)을
    무작위 차례로, 그 뒤 핀 하나 - 너무 흔하지 않은 것 중 **흔한** 것부터(교집합이 넉넉하다).
    모두 빼기에서 지킬 태그다."""
    specific = sorted((k for k in known if k[2] >= ANCHOR_FLOOR), key=lambda k: (k[2], k[1]))[:ANCHOR_POOL]
    rng.shuffle(specific)
    pairs = []
    for i, a in enumerate(specific):
        for b in specific[i + 1:]:
            if a[1] in _closure(b[1], implies, cache) or b[1] in _closure(a[1], implies, cache):
                continue
            pairs.append(tuple(sorted((a[1], b[1]))))
    singles = sorted((k for k in known if ANCHOR_FLOOR <= k[2] <= SINGLE_PIN_CEILING), key=lambda k: (-k[2], k[1]))
    return pairs[:PAIR_TRIES] + [(k[1],) for k in singles[:SINGLE_TRIES]]


def cut_count(n: int, ratio: float, rng) -> int:
    """n 개 중 ratio 만큼 - 소수 부분은 확률 반올림(30% x 5 = 1.5 -> 1 또는 2)."""
    if ratio <= 0 or n <= 0:
        return 0
    exact = ratio * n
    return min(n, int(exact) + (1 if rng.random() < exact - int(exact) else 0))


def draw_additions(choices: list, present: set, add_count: int, rng, implies: dict | None = None,
                   cache: dict | None = None) -> list:
    """후보에서 최대 add_count 개를(후보 수 x ADD_SHARE 를 넘지 않게) 무작위로 - 있는 태그와 함의로 겹치는 것(있는 태그가 함의 · 있는 태그나 뺀 태그를
    함의)과 서로 겹치는 것은 건너뛴다. [Random] 과 [생성] 다시 바꾸기가 같은 규칙을 쓴다."""
    from core.danbooru_weight_post import load_implications

    implies = load_implications() if implies is None else implies
    cache = {} if cache is None else cache
    pool = [tag for tag in choices if _clean(tag) not in present and not skipped(tag)]   # 목록을 고친 뒤의 [생성] 도
    add_count = min(add_count, cut_count(len(pool), ADD_SHARE, rng))   # 넣기 = 상한 - 짧은 목록을 통째로 넣지 않는다
    rng.shuffle(pool)
    added = []
    for tag in pool:
        if len(added) == add_count:
            break
        mine = _closure(tag, implies, cache)
        if any(tag in _closure(p, implies, cache) for p in present) or mine & present:
            continue
        if any(tag in _closure(a, implies, cache) or a in mine for a in added):
            continue
        added.append(tag)
    return added


def vary(tags: list, settings: dict, rng, service, *, rating: str | None = None, hidden=None) -> dict | None:
    """`tags`(랜덤 본문)를 제자리에서 바꾸고 보고를 돌려준다(꺼져 있으면 None). `service` = EventMapService 또는 None.
    `hidden(names) -> set` = 이 사용자의 PE 가 지울 태그(Auto Hide). 그런 후보는 건너뛰어 다음 순위가 채운다 - 넣자마자
    지워져 넣기 자리를 날리지 않게(사용자 12-08: 'PE 는 사용자마다 다릅니다 - AutoHide 에 포함된 단어가 있으면 후순위
    태그를 반환')."""
    from core.danbooru_weight_post import DEFAULTS, load_implications

    if not settings.get("variable_on", DEFAULTS["variable_on"]):
        return None
    started = time.perf_counter()
    report = {"status": "ok", "anchors": [], "removed": [], "added": [], "band": None, "matched": 0, "ms": 0,
              "auto_hidden": 0}
    if service is None:
        return dict(report, status="unavailable")
    from core.event_map.service import MapQueryError

    try:
        idx = service.index()
    except MapQueryError:
        return dict(report, status="unavailable")
    units = _units(tags)
    if units is None:
        return dict(report, status="unclosed")
    cut_ratio = settings.get("variable_cut", DEFAULTS["variable_cut"]) / 100
    add_count = settings.get("variable_add", DEFAULTS["variable_add"])
    start = settings.get("variable_band", DEFAULTS["variable_band"])
    cut_axes = set(settings.get("variable_cut_axes", DEFAULTS["variable_cut_axes"]))
    add_axes = set(settings.get("variable_add_axes", DEFAULTS["variable_add_axes"]))
    implies, cache = load_implications(), {}

    known = []   # (위치, 태그, 관측 수, 갈래) - 손댈 수 있는 낱 태그
    for begin, end in units:
        if end - begin != 1 or not _plain(tags[begin]):
            continue
        clean = _clean(tags[begin])
        tid = idx.resolve(clean)
        if tid is None or idx.population_arr[tid]:
            continue
        known.append((begin, clean, int(idx.obs_arr[tid]), service.group_of(tid)))

    # 물을 핀 - 교집합이 MIN_MATCH 이상인 묶음마다 넣을 후보를 세어 가장 많은 묶음을 쓴다(ENOUGH_CHOICES 면 멈춘다).
    # 빈도 구간은 연관 후보 전체(AXES)로 그리고, 후보는 넣을 갈래만으로 따로 받아 그 구간에 얹는다 - 갈래 하나로
    # 구간을 그리면 값이 몰려 구간이 지지도 문턱 아래로 내려간다(실측 12-08: 후보 0개가 60%). 쓴 핀은 빼지 않는다.
    present = {_bare(t) for t in tags} - {""}   # 뺀 태그 · 묶음 안 태그도 든다 - 다시 넣지 않는다
    best, matched, tried = None, 0, ()   # best = (후보, 핀, 교집합, 구간)
    if add_count > 0:
        person = person_partition(tags)
        mine_axes = tuple(sorted(add_axes))
        for pins in _attempts(known, rng, implies, cache):
            full, seen = _pool(service, idx, pins, rating, person)
            if best is None:
                tried, matched = pins, seen   # 모두 실패하면 마지막 묶음을 보고한다
            bounds = band_bounds([row[1] for row in full], band_start(start), BAND_WIDTH) if seen >= MIN_MATCH else None
            if bounds is None:
                continue
            low, high = bounds
            floor = max(5, MIN_SHARE * seen)
            mine, _seen = _pool(service, idx, pins, rating, person, mine_axes)
            found = [tag for tag, obs, group, lift in mine
                     if low <= obs <= high and obs >= floor and group in add_axes and _clean(tag) not in present
                     and (lift is None or lift >= MIN_LIFT)   # 흔해서 붙은 것 말고 핀과 엮인 것
                     and _generic(_clean(tag), service, idx) and not skipped(tag)]   # 넣지 않을 목록 = 맨 끝
            gone = _hidden_of(hidden, found)
            if gone:   # Auto Hide 가 지울 후보 - 다음 순위가 자리를 채운다(후보 수에도 안 센다)
                found = [tag for tag in found if tag not in gone]
            if best is None or len(found) > len(best[0]):
                best = (found, pins, seen, bounds)
                report["auto_hidden"] = len(gone)
                tried, matched = pins, seen
            if len(found) >= ENOUGH_CHOICES:
                break
        report.update(anchors=list(tried), matched=matched)

    # 빼기 - 뺄 갈래의 낱 태그 중 핀이 아닌 것(확률 반올림)
    eligible = [k for k in known if k[3] in cut_axes and k[1] not in tried]
    removed_at = sorted(k[0] for k in rng.sample(eligible, cut_count(len(eligible), cut_ratio, rng)))
    removed = [_clean(tags[i]) for i in removed_at]

    # 넣기 - 빈도 축 구간 · 넣을 갈래 · 지지도 · 함의 겹침을 거른 후보에서 무작위로
    added, choices = [], []
    if add_count > 0:
        if best is not None:
            choices, _pins, _seen, bounds = best
            report["band"] = [round(bounds[0], 1), round(bounds[1], 1)]
            # 있는 태그가 이 태그를 함의(이미 말한 것) · 이 태그가 있는 태그 · 뺀 태그를 함의(겹침 · 컷 무효)
            added = draw_additions(choices, present, add_count, rng, implies, cache)
        else:
            report["status"] = "no_match"
            removed_at, removed = [], []   # 반쪽만 바꾸지 않는다 - 원문 그대로(Codex 리뷰 12-07)

    if report["status"] == "ok":
        # [생성] 때 다시 바꾸기(사용자 요청 12-07)가 색인을 다시 묻지 않도록 - 뺄 수 있던 태그 · 넣을 후보 · 핀.
        # 메타데이터 `_danbooru_variable_plan` 으로 옮겨지고(밑줄 키 = 런 기록에 안 남는다) 필터 · 가중치가 붙는다.
        report["_plan"] = {"cut": [k[1] for k in eligible], "choices": choices[:PLAN_CHOICES],
                           "pins": list(tried), "added": list(added), "removed": list(removed),
                           # [생성] 의 함의 검사도 [Random] 처럼 본문 전체를 본다 - 가중치 기록이 없는 사용자 묶음
                           # (`(book:1.2)` · `{book}`)도 '이미 말한 것'이다(Codex 리뷰 12-07)
                           "present": sorted({_bare(t) for t in tags} - {""})}

    for i in reversed(removed_at):
        del tags[i]
    tags.extend(added)   # 본문 끝(Codex 자문 12-07 - 자리 흔들기는 태그 섞기 몫)
    report.update(removed=removed, added=added, ms=round((time.perf_counter() - started) * 1000))
    return report


def _hidden_of(hidden, names: list) -> set:
    """Auto Hide 판정 - 실패하면 아무것도 안 지운다(PE 필터가 뒤에서 어차피 거른다)."""
    if hidden is None or not names:
        return set()
    try:
        return set(hidden(list(names)) or ())
    except Exception:
        return set()


def clear_cache() -> None:
    with _lock:
        _cache.clear()
