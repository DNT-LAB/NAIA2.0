"""Read-only reader for the event map index.

Contract, inherited from the observed corpus and kept deliberately narrow:

* A count is the number of **distinct posts carrying every pinned tag at once**.
  It is never a union of pairwise edges, and never a confidence score.
* A tag missing from a result does not prove it cannot happen -- only that it
  was not observed often enough under these pins.
* Nothing here infers who acts on whom, or any negation.

Ranking is `lift = P(tag | pins) / P(tag)`, not raw frequency. Frequency alone
returns `1girl`, `solo` and `looking at viewer` for every pin in the corpus
(measured 2026-09-11); lift is what makes the map navigable.
"""
from __future__ import annotations

from collections import OrderedDict
from functools import lru_cache
import json
from pathlib import Path
import mmap
import random
import sqlite3
import threading
import time
import zlib

import numpy as np

from .pack import PackReader, is_pack
from .policy import POLICY_VERSION, color_exclusion_reason, normalize

SCHEMA = "naia-event-map-v1"
MAX_PINS = 16
MAX_EXCLUDE = 32
MAX_SAMPLES = 50
NOTE = ("관측 수는 같은 게시물에 함께 달린 횟수다. 의도의 정확도도, 행위의 주체/대상도,"
        " 없는 태그가 '일어나지 않는다' 는 뜻도 아니다.")

# 후보 순위를 낼 때 실제로 펴 보는 게시물 수의 상한.
#
# ⚠️ 이게 없으면 `1girl`(610만건)을 핀으로 꽂는 순간 서버가 **13초** 멈춘다(실측
#    2026-09-11. 대부분이 SQLite 가 610만 행을 꺼내는 9초다 - 세는 값이 아니다).
#    상한을 넘으면 교집합 전체에서 **고르게 건너뛰며** 표본을 뜬다.
#
# **교집합 건수(`observed_posts`)는 표본과 무관하게 언제나 정확하다** - 그건 게시물을
# 펴지 않고 목록 교집합만으로 나오기 때문이다. 표본이 흔드는 것은 후보 순위뿐이고,
# 그럴 때는 `sampled` 로 밝힌다.
#
# ⚠️ 이 상한을 **더 내리지 마라.** 표본은 교집합이 작을수록 빨리 깨진다(실측 2026-09-11:
#    1/8 표본이 핀 1개에서는 상위 8개 중 7개를 지켰지만 핀 3개에서는 1개만 남았다).
#    상한은 교집합이 **클 때만** 걸리므로 안전하다 - 작은 교집합은 애초에 상한 밑이다.
SCAN_CAP = 120_000

# 순위를 낼 때 기댓값에 얹는 **사전 무게**.
#
# ⚠️ 날 lift(P(t|핀)/P(t))로 줄을 세우면 **전역에서 희귀한 태그가 몇 건으로 1등을 한다.**
#    실측 2026-09-11: `armpits + armpit crease`(2,583건)의 1위가 `heart ring bottom`
#    이었다 - 겨우 **8건**이다. 그 8건이 통계적으로 우연은 아니지만, 전체에 100건뿐인
#    태그는 사용자가 **타고 갈 만한 자리가 아니다**.
#
#    그래서 lift 대신 `관측 / (기댓값 + PRIOR)` 로 세운다. 기댓값이 1보다 한참 작은
#    희귀 태그는 분모가 사실상 PRIOR 로 고정돼 몇 건으로는 못 올라오고, 기댓값이 큰
#    태그는 PRIOR 가 묻혀 원래 lift 그대로다.
#    ⚠️ 화면에 보여 주는 `lift` 는 **날 lift 그대로**다 - 그게 사용자가 읽는 값이고,
#       줄 세우기에만 눌린 점수를 쓴다. 둘을 같은 이름으로 합치지 말 것.
SORT_MODES = ("lift", "posts", "mix")   # explore 후보 정렬(사용자 지정 2026-09-12 밤)
RANK_PRIOR = 3.0

# explore 후보 문턱(`min_posts`)을 교집합 크기에 맞춰 내린다.
#
# ⚠️ 고정 5건이면 교집합이 5건일 때 **다섯 게시물 전부에 달린 태그만** 남는다(제보 2026-09-17:
#    핀 5개로 좁혔더니 '함께 달린 태그' 가 6개뿐이고 실제 조합에 보이는 태그 대부분이 빠졌다).
#    문턱은 큰 교집합의 잡음을 거르는 것이지 성능 장치가 아니다 - 세는 비용은 문턱과 무관하다.
#    교집합 MIN_POSTS_STEP 건마다 1씩 올려 `min_posts` 에서 멈춘다(200건 미만 = 1건이면 나온다).
#    희귀 태그는 줄 세우기의 PRIOR 가 이미 아래로 민다.
MIN_POSTS_STEP = 100


def flat_name(name) -> str:
    """대조용 이름 - 소문자 · 밑줄 = 공백(이모티콘 `@_@` 와 화면 글 `@ @` 를 같은 것으로 · 2026-11-30)."""
    return str(name or "").lower().replace("_", " ")


def flat_needle(text) -> str:
    """이름 찾기(가운데 일치)에 쓸 글. `flat_name` 과 같되 **밑줄 · 공백만** 친 글은 아무것도 찾지 않는다 -
    `_` 하나가 공백 하나로 바뀌어 여러 낱말 태그 수만 개를 줍던 것을 막는다(Codex 리뷰 #2 · 49,305개 · 75ms)."""
    flat = flat_name(text)
    if flat.strip() or not str(text or "").strip():
        return flat                     # 빈 글은 빈 글 그대로(찾기 없음 = 전부 - 부르는 쪽 뜻 그대로)
    return "\x00"


def effective_min_posts(matched: int, min_posts: int) -> int:
    return max(1, min(int(min_posts), int(matched) // MIN_POSTS_STEP))


BODY_MAGIC = b"NAIAMAPR"
BODY_HEADER = 24         # magic 8 + 게시물 수 8 + 오프셋 표 위치 8
GATHER_BATCH = 250_000   # 한 번에 긁는 게시물 수. 색인 배열이 메모리를 먹지 않게 끊는다.
# sample() 의 후보 풀(핀 ∩ 분면 − 제외 − 영구 제외 → 찾기 조건) 캐시 - 색인 하나에 하나(2026-11-01 · Codex 설계 논의).
# Wire-Flow 이벤트 맵 쿼리는 생성마다 같은 설정으로 부른다: 풀 짓기 150~250ms 가 매번 반복됐다. 뽑기(난수)는 매번 한다.
# 1인 G·S 풀이 33.6MiB · 전체 풀이 69.6MiB(int64) - 예산을 넘는 풀 하나는 담지 않는다.
POOL_CACHE_BYTES = 128 << 20
POOL_CACHE_ITEMS = 64
POSTING_CACHE_ITEMS = 512
POSTING_CACHE_BYTES = 384 << 20


def _intersect_sorted(acc: np.ndarray, arr: np.ndarray) -> np.ndarray:
    """오름차순·중복 없는 두 배열의 교집합. 한쪽이 훨씬 크면 작은 쪽을 큰 쪽에서 이진 탐색한다 -
    `np.intersect1d` 는 둘을 이어 붙여 정렬하므로 큰 쪽(수백만) 크기만큼 비용을 낸다.
    작은 쪽 |a| 에 대해 O(|a| log |b|) 로 끝난다(2026-09-13 실측: [-1 허용] 1.2s -> 수백 ms)."""
    if acc.size == 0 or arr.size == 0:
        return np.empty(0, dtype=np.int64)
    small, big = (acc, arr) if acc.size <= arr.size else (arr, acc)
    if big.size < small.size * 8:
        return np.intersect1d(acc, arr, assume_unique=True)
    at = np.searchsorted(big, small)
    at[at == big.size] = 0
    return small[big[at] == small]


def decode_postings(buf: bytes) -> np.ndarray:
    """Decode short posting deltas per value; keep the generic path for the rest."""
    if not buf:
        return np.empty(0, dtype=np.int64)
    raw = np.frombuffer(buf, dtype=np.uint8)
    ends = np.flatnonzero(raw < 0x80)
    if ends.size == 0:
        raise ValueError("postings 바이트가 varint 로 끝나지 않는다")
    if ends[0] >= 5 or ends[-1] != raw.size - 1:
        return _decode_postings_generic(buf)
    lens = np.diff(ends, prepend=-1)
    if np.any(lens[1:] > 3):
        return _decode_postings_generic(buf)
    count = 0
    for i, byte in enumerate(raw[:ends[0] + 1].tolist()):
        count |= (byte & 0x7F) << (7 * i)
    e, ln = ends[1:1 + count], lens[1:1 + count]
    if e.size != count:
        raise ValueError("postings 개수와 실제 값이 안 맞는다")
    vals = raw[e].astype(np.int64)
    two = np.flatnonzero(ln >= 2)
    vals[two] = (vals[two] << 7) | (raw[e[two] - 1] & 0x7F)
    three = np.flatnonzero(ln == 3)
    vals[three] = (vals[three] << 7) | (raw[e[three] - 2] & 0x7F)
    return np.cumsum(vals + 1) - 1


def _decode_postings_generic(buf: bytes) -> np.ndarray:
    """`개수 + 차분 varint` 를 오름차순 절대값 배열로 편다. **postings 전용**이다.

    바이트를 배열로 눕혀서 한 번에 푼다 - 파이썬으로 한 바이트씩 돌면 `1girl`
    (610만건) 하나에 1.4초가 든다(실측 2026-09-11). 게시물 본문은 아예 varint 가
    아니라 날 uint16 이므로 이 경로를 안 탄다.

    풀이: varint 는 **마지막 바이트만 최상위 비트가 0** 이다. 그 자리를 끝으로 보고
    묶음마다 `(byte & 0x7F) << (7 * 묶음_내_위치)` 를 더하면 값이 나온다.
    """
    if not buf:
        return np.empty(0, dtype=np.int64)
    raw = np.frombuffer(buf, dtype=np.uint8)
    ends = np.flatnonzero(raw < 0x80)
    if ends.size == 0:
        raise ValueError("postings 바이트가 varint 로 끝나지 않는다")
    starts = np.empty(ends.size, dtype=np.int64)
    starts[0] = 0
    starts[1:] = ends[:-1] + 1
    within = np.arange(raw.size, dtype=np.int64) - np.repeat(starts, ends - starts + 1)
    contrib = (raw & 0x7F).astype(np.int64) << (7 * within)
    values = np.add.reduceat(contrib, starts)
    # 첫 값은 개수, 나머지가 차분이다. 차분은 '앞 값 다음부터 몇 칸' 이라 +1 한다.
    count = int(values[0])
    deltas = values[1:1 + count]
    if deltas.size != count:
        raise ValueError("postings 개수와 실제 값이 안 맞는다")
    return np.cumsum(deltas + 1) - 1


def _decode_deltas(buf: bytes, pos: int = 0) -> tuple[list[int], int]:
    """느린 참조 구현. `decode_postings` 가 맞는지 시험에서 맞대는 용도로만 둔다."""
    count = 0
    shift = 0
    while True:
        byte = buf[pos]
        pos += 1
        count |= (byte & 0x7F) << shift
        if byte < 0x80:
            break
        shift += 7
    out = []
    prev = -1
    for _ in range(count):
        value = 0
        shift = 0
        while True:
            byte = buf[pos]
            pos += 1
            value |= (byte & 0x7F) << shift
            if byte < 0x80:
                break
            shift += 7
        prev += value + 1
        out.append(prev)
    return out, pos


class EventMapIndex:
    """Opens the index read-only. One instance is shared per process.

    두 형식을 연다:
      - `.naiamap` 한 파일 (core/event_map/pack.py) - 지금 빌더가 만드는 것
      - 예전 두 파일 `event_map.sqlite3` + `event_map.records.bin` - 옮겨 가는 동안만
    어느 쪽이든 아래 속성은 같다: by_id/by_name/observed/role/lane · offsets/body(numpy 뷰)
    · part_arr(게시물 -> 분면) · posting(tid).
    """

    def __init__(self, path: str | Path):
        path = Path(path).resolve()
        if not path.is_file():
            raise FileNotFoundError(path)
        self.path = path
        self.body_path = path
        # 후보 풀 캐시 - 여는 중 실패해도 close() 가 비울 수 있게 로더보다 먼저(리뷰 2026-11-01).
        self._pool_cache: OrderedDict[tuple, np.ndarray] = OrderedDict()
        self._pool_bytes = 0
        self._pool_lock = threading.Lock()
        self.pool_stats = {"hits": 0, "misses": 0}
        self._posting_cache: OrderedDict[int, np.ndarray] = OrderedDict()
        self._posting_bytes = 0
        self._posting_lock = threading.Lock()
        self.db = None
        self._pack = None
        self._body_file = self._body_map = None
        if is_pack(path):
            self._load_pack(path)
        else:
            self._load_legacy(path)
        self.partitions: list[str] = list(self.meta.get("partitions") or [])
        self.total_posts: int = int(self.meta.get("records") or 0)
        # 오프셋은 **rid 로 색인**된다. rid 가 1부터라 표는 게시물 수보다 길다.
        if self.offsets.size <= self.total_posts:
            n = self.offsets.size
            self.close()
            raise ValueError("오프셋 표가 게시물 수보다 짧다 (%d <= %d)" % (n, self.total_posts))

    # -- 여는 법 두 가지 ---------------------------------------------------------
    def _load_pack(self, path: Path) -> None:
        pk = PackReader(path)
        self._pack = pk
        self.meta = pk.json_of("meta")
        if self.meta.get("schema") != SCHEMA or self.meta.get("state") != "ready":
            self.close()
            raise ValueError("이벤트 맵 색인이 호환되지 않거나 미완성이다")
        self._set_tags(pk.json_of("tags"))
        start, length = pk.span("post_index")
        self._post_index = np.frombuffer(pk.map, dtype="<u8", count=length // 8, offset=start)
        self._post_base = pk.span("postings")[0]
        start, length = pk.span("partitions")
        self.part_arr = np.frombuffer(pk.map, dtype=np.uint8, count=length, offset=start)
        start, length = pk.span("offsets")
        self.offsets = np.frombuffer(pk.map, dtype="<u4", count=length // 4, offset=start)
        start, length = pk.span("body")
        dtype = self._record_dtype()
        self.body = np.frombuffer(pk.map, dtype=dtype,
                                  count=length // self.record_width, offset=start)

    def _load_legacy(self, path: Path) -> None:
        self.db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, check_same_thread=False)
        self.meta = {k: json.loads(v) for k, v in self.db.execute("SELECT key,value FROM meta")}
        if self.meta.get("schema") != SCHEMA or self.meta.get("state") != "ready":
            self.close()
            raise ValueError("이벤트 맵 색인이 호환되지 않거나 미완성이다")
        rows = []
        for tid, name, observed, role, details in self.db.execute(
                "SELECT id,name,observed,role,details FROM tags ORDER BY id"):
            info = json.loads(details)
            # 빌더가 붙인 갈래(general/adult). 성인 갈래는 원본 preset_eligible 이 False 라
            # 그것만 보면 전부 떨어진다 - E/Q 배선이 빠졌던 바로 그 자리다.
            lane = info.get("map_lane") or ("general" if info.get("preset_eligible") else None)
            if tid != len(rows):
                self.close()
                raise ValueError("태그 id 가 0부터 빈틈없이 이어지지 않는다")
            rows.append([name, observed, role or info.get("role") or "unreviewed", lane])
        self._set_tags(rows)
        row = self.db.execute("SELECT data FROM post_partitions").fetchone()
        self.part_arr = np.frombuffer(zlib.decompress(row[0]) if row else b"", dtype=np.uint8)
        # 게시물 본문은 sqlite 옆의 평면 파일이다.
        name = self.meta.get("record_body") or (path.stem + ".records.bin")
        body_path = path.with_name(str(name))
        if not body_path.is_file():
            self.close()
            raise FileNotFoundError("게시물 본문 파일이 없다: %s" % body_path)
        self.body_path = body_path
        self._body_file = open(body_path, "rb")
        self._body_map = mmap.mmap(self._body_file.fileno(), 0, access=mmap.ACCESS_READ)
        if self._body_map[:8] != BODY_MAGIC:
            self.close()
            raise ValueError("게시물 본문 파일 형식이 다르다: %s" % body_path)
        n_offsets = int.from_bytes(self._body_map[8:16], "little")
        off_at = int.from_bytes(self._body_map[16:24], "little")
        self.offsets = np.frombuffer(self._body_map, dtype="<u4", count=n_offsets, offset=off_at)
        dtype = self._record_dtype()
        self.body = np.frombuffer(self._body_map, dtype=dtype,
                                  count=(off_at - BODY_HEADER) // self.record_width,
                                  offset=BODY_HEADER)

    def _record_dtype(self) -> str:
        """본문 한 칸의 폭. 정렬된 날 정수다.

        어휘가 65,535개를 넘으면 빌더가 uint32 로 쓰고 meta["record_width"] 에 적는다
        (Full 코퍼스로 지은 판이 어휘 10만이라 그렇다). 옛 색인에는 안 적혀 있어 2로 본다.
        ⚠️ 폭을 상수로 박지 마라. uint32 본문을 uint16 으로 읽으면 길이가 두 배인 쓰레기가
           나오는데 **빌더의 자가 검증은 통과한다** - 엔트리 수는 맞으니까.
        """
        width = int(self.meta.get("record_width") or 2)
        if width not in (2, 4):
            raise ValueError("모르는 본문 폭이다: %r" % width)
        self.record_width = width
        return "<u2" if width == 2 else "<u4"

    def _set_tags(self, rows) -> None:
        """[[이름, 관측 수, 갈래, lane], ...] (id = 순서) 로 태그표를 세운다."""
        self.by_id = {}
        self.by_name = {}
        self.observed = {}
        self.role = {}
        self.eligible = {}
        self.lane = {}
        self.color = {}
        # 색상은 **정책과 무관하게 항상** 후보에서 뺀다(사용자 지정 2026-09-12). 색상은 이벤트로
        # 이어지지 않는다는 것이 정책이 아니라 맵의 전제라서다. meta 의 color_policy 는 기록으로만
        # 남고 여기서는 읽지 않는다 - `--policy none` 판(full-20260912)에서 `black bikini`·
        # `yellow shirt` 가 후보로 올라오던 것이 그 값을 읽던 흔적이다.
        self.policy_mode = self.meta.get("policy_mode", "full")
        color_on = True
        underscored = []
        for tid, (name, observed, role, lane) in enumerate(rows):
            if "_" in name:
                underscored.append(tid)
            self.by_id[tid] = name
            self.by_name[name] = tid
            self.observed[tid] = int(observed)
            self.role[tid] = role or "unreviewed"
            self.lane[tid] = lane
            self.eligible[tid] = lane is not None
            self.color[tid] = color_on and color_exclusion_reason(name) is not None
        # 점수 계산은 태그 수만큼 한 번에 돈다 - 파이썬 반복문 대신 배열로 든다.
        size = len(rows)
        self.n_tags = size
        self._filter_masks = {}
        # 소문자 이름표는 문자열 찾기를 처음 할 때 만든다 - 색인을 열 때마다 태그 전체를 돌지 않는다(사용자 지시 2026-10-31)
        self._filter_names = None
        self._set_twins(underscored)
        self.obs_arr = np.array([self.observed[t] for t in range(size)], dtype=np.int64)
        self.usable_arr = np.array([self.eligible[t] for t in range(size)], dtype=bool)
        # 쌍둥이는 후보 줄에 대표(밑줄형 · 게시물이 많은 쪽) 하나만 낸다 - 둘 다 같은 합집합 수를 갖는다.
        for tid, head in self._twin_head.items():
            if tid != head:
                self.usable_arr[tid] = False
        self.color_arr = np.array([self.color[t] for t in range(size)], dtype=bool)
        # 인원 태그(1girl·solo ...)는 핀이 아니라 분면 필터다 - explore 후보에서 뺀다(post/mix 정렬에서 맨 위를 차지했다).
        self.population_arr = np.array([self.role.get(t) == "population" for t in range(size)], dtype=bool)

    def _set_twins(self, underscored) -> None:
        """밑줄형 · 공백형 쌍둥이를 **색인을 열 때** 묶는다(밑줄 든 이름만 본다 - 어휘 전체를 돌지 않는다).

        색인에는 이모티콘이 두 벌로 들어 있다 - `@_@` 40,311 · `@ @` 7,321 · `^_^` · `^ ^` 등 17쌍(실측 2026-11-30),
        두 벌이 한 게시물에 같이 달린 적은 없다. 화면 글은 공백형이라 한쪽만 찾으면 큰 쪽을 놓쳤다(사용자 제보
        2026-11-30 '@ @ 가 검색되지 않는다'). 그래서 **게시물 목록 단계에서 한 태그로 본다**: `posting()` 은
        합집합을, `observed` · `obs_arr` 는 합을, `_count_tags` 는 둘에 같은 합을 준다. 그러면 칩 · 핀 · 제외 ·
        스테이징 · 뽑기 · 카드 예상치 · lift 가 모두 같은 집합을 본다(Codex 리뷰 #2 - 길마다 따로 합치니 어긋났다).
        ⚠️ 본문(`body`)은 그대로 날 id 다 - 본문을 직접 긁는 곳은 `resolve_all` 로 둘 다 찾거나 `spread_twins` 를 거친다.
        """
        groups: dict[str, list[int]] = {}
        for tid in underscored:
            groups.setdefault(flat_name(self.by_id[tid]), []).append(tid)
        self._twins = {}
        self._twin_head = {}
        self._twin_groups = []
        self._raw_observed = {}
        for key, members in groups.items():
            space = self.by_name.get(key)
            group = sorted(set(members + ([space] if space is not None else [])))
            if len(group) < 2:
                continue
            group = tuple(group)
            head = max(group, key=lambda t: (self.observed[t], -t))
            total = sum(self.observed[t] for t in group)
            for t in group:
                self._twins[t] = group
                self._twin_head[t] = head
                self._raw_observed[t] = self.observed[t]
                self.observed[t] = total
            self._twin_groups.append(np.array(group, dtype=np.int64))

    def spread_twins(self, counts: np.ndarray) -> np.ndarray:
        """본문을 날 id 로 센 수(태그마다 몇 게시물)를 쌍둥이 합으로 맞춘다(제자리 · 돌려주기도 한다).
        두 벌이 한 게시물에 같이 달린 적이 없어 합이 곧 합집합 수다."""
        for group in self._twin_groups:
            counts[group] = counts[group].sum()
        return counts

    def tag_rows(self) -> list:
        """태그표를 `.naiamap` 의 tags 구역 모양으로 돌려준다(변환 도구가 쓴다).
        ⚠️ 관측 수는 **날 값** - 쌍둥이 합을 파일에 쓰면 다시 열 때 두 번 더해진다."""
        return [[self.by_id[t], self._raw_observed.get(t, self.observed[t]), self.role[t], self.lane[t]]
                for t in range(self.n_tags)]

    def posting_blob(self, tid: int) -> bytes:
        """태그의 게시물 목록을 **압축된 채로** 준다(`zlib(개수 + 차분 varint)`)."""
        if self._pack is not None:
            a, b = int(self._post_index[tid]), int(self._post_index[tid + 1])
            return bytes(self._pack.map[self._post_base + a:self._post_base + b])
        row = self.db.execute("SELECT data FROM postings WHERE tag=?", (tid,)).fetchone()
        return row[0] if row else b""

    def clear_pool_cache(self) -> None:
        with self._pool_lock:
            self._pool_cache.clear()
            self._pool_bytes = 0

    def clear_posting_cache(self) -> None:
        with self._posting_lock:
            self._posting_cache.clear()
            self._posting_bytes = 0

    def close(self) -> None:
        from .draft import TEXT_CACHE
        TEXT_CACHE.retire(self)
        self.clear_posting_cache()
        self.clear_pool_cache()
        # numpy 뷰가 mmap 을 붙들고 있으면 닫히지 않는다 - 먼저 놓는다.
        self.offsets = self.body = self.part_arr = self._post_index = None
        if self._pack is not None:
            self._pack.close()
            self._pack = None
        if self._body_map is not None:
            self._body_map.close()
            self._body_map = None
        if self._body_file is not None:
            self._body_file.close()
            self._body_file = None
        if self.db is not None:
            self.db.close()
            self.db = None

    # -- 태그 ---------------------------------------------------------------
    def resolve(self, tag: str) -> int | None:
        # ⚠️ 원래 이름을 먼저 찾는다. 색인 이름은 원본 규칙대로 **이모티콘의 밑줄을
        #    남겨 뒀다**(`>_<`·`^_^`·`o_o` 등 16개). 곧장 normalize 하면 `> <` 가 돼서
        #    핀으로 꽂을 수도, 뽑은 조합에서 되찾을 수도 없었다(실측 2026-09-11).
        # ⚠️ `a or b or c` 로 쓰지 마라 - id 0 은 가장 흔한 태그(`1girl`)라 거짓으로 읽힌다.
        text = str(tag or "").strip()
        for key in (text, text.lower(), normalize(text)):
            tid = self.by_name.get(key)
            if tid is not None:
                return tid
        return None

    def twins(self, tid: int) -> tuple[int, ...]:
        """같은 태그의 밑줄형 · 공백형 id(자기 포함) - `_set_twins` 가 색인을 열 때 묶어 둔다."""
        return self._twins.get(int(tid), (int(tid),))

    def resolve_all(self, tag: str) -> tuple[int, ...]:
        """`resolve` + 쌍둥이(밑줄형 · 공백형). 없으면 ()."""
        tid = self.resolve(tag)
        return () if tid is None else self.twins(tid)

    def twin_head(self, tid: int) -> int:
        """쌍둥이 중 게시물이 많은 쪽(날 관측 수 기준) - 후보 줄에 한 번만 낼 때 보일 이름."""
        return self._twin_head.get(int(tid), int(tid))

    def fold_twins(self, keep: np.ndarray) -> np.ndarray:
        """후보 줄(keep)에 쌍둥이가 둘 이상 남으면 하나만 남긴다(대표가 있으면 대표). 수는 이미 합이라 더하지 않는다."""
        for group in self._twin_groups:
            live = [int(t) for t in group if keep[t]]
            if len(live) < 2:
                continue
            head = self._twin_head[live[0]]
            head = head if head in live else live[0]
            for t in live:
                if t != head:
                    keep[t] = False
        return keep

    def describe(self, tag: str) -> dict | None:
        tid = self.resolve(tag)
        if tid is None:
            return None
        return {"tag": self.by_id[tid], "observed": self.observed[tid],
                "role": self.role[tid], "lane": self.lane.get(tid),
                "color_only": self.color[tid],
                "map_eligible": self.eligible[tid] and not self.color[tid]}

    def rating_counts(self, tag: str) -> dict | None:
        """태그가 달린 게시물 수를 등급(g/s/q/e)별로 센다 - 분면 바이트만 보므로 정확하다(Assist 등급 게이트).
        맵에 없는 태그는 None."""
        tid = self.resolve(tag)
        return None if tid is None else dict(self._rating_counts(tid))

    @lru_cache(maxsize=4096)
    def _rating_counts(self, tid: int) -> tuple:
        _, owner = self._partition_of(self.posting(tid))
        per_part = np.bincount(owner, minlength=len(self.partitions))
        out: dict[str, int] = {}
        for pid in np.flatnonzero(per_part):
            rating = self.partitions[int(pid)].partition("_")[0]
            out[rating] = out.get(rating, 0) + int(per_part[pid])
        return tuple(sorted(out.items()))

    def posting(self, tid: int) -> np.ndarray:
        """태그의 게시물 목록(오름차순). 항목 수와 바이트 예산 안에서 캐시한다."""
        with self._posting_lock:
            while self._posting_cache and (self._posting_bytes > POSTING_CACHE_BYTES
                                           or len(self._posting_cache) > POSTING_CACHE_ITEMS):
                _, old = self._posting_cache.popitem(last=False)
                self._posting_bytes -= old.nbytes
            hit = self._posting_cache.get(tid)
            if hit is not None:
                self._posting_cache.move_to_end(tid)
                return hit
        rids = self._decode_posting(tid)
        group = self._twins.get(tid)
        if group is not None:
            # 쌍둥이는 게시물 합집합 하나 - 어느 쪽 이름으로 물어도 같은 목록이다(`_set_twins`)
            rids = np.unique(np.concatenate([rids] + [self._decode_posting(t) for t in group if t != tid]))
        with self._posting_lock:
            hit = self._posting_cache.get(tid)
            if hit is not None:
                self._posting_cache.move_to_end(tid)
                rids = hit
            elif rids.nbytes <= POSTING_CACHE_BYTES:
                self._posting_cache[tid] = rids
                self._posting_bytes += rids.nbytes
            while self._posting_cache and (self._posting_bytes > POSTING_CACHE_BYTES
                                           or len(self._posting_cache) > POSTING_CACHE_ITEMS):
                _, old = self._posting_cache.popitem(last=False)
                self._posting_bytes -= old.nbytes
        return rids

    def _decode_posting(self, tid: int) -> np.ndarray:
        blob = self.posting_blob(tid)
        return decode_postings(zlib.decompress(blob)) if blob else np.empty(0, dtype=np.int64)

    def _partition_of(self, rids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """게시물 -> 분면. 파이썬 반복문으로 돌면 610만 번이라 배열로 민다."""
        keep = rids[rids < self.part_arr.size]
        return keep, self.part_arr[keep]

    # -- 탐색 ---------------------------------------------------------------
    def _matching_posts(self, tids: list[int], parts: set[int] | None) -> np.ndarray:
        lists = sorted((self.posting(t) for t in tids), key=len)
        if not lists or lists[0].size == 0:
            return np.empty(0, dtype=np.int64)
        acc = lists[0]
        for arr in lists[1:]:
            acc = _intersect_sorted(acc, arr)
            if acc.size == 0:
                return acc
        if parts is not None:
            acc, owner = self._partition_of(acc)
            acc = acc[self._part_lut(parts)[owner]]
        return acc

    @staticmethod
    def _part_lut(parts: set[int]) -> np.ndarray:
        """분면 번호(uint8) -> 고른 분면인가. `np.isin` 보다 빠르고 순서 · 뜻이 같다."""
        lut = np.zeros(256, dtype=bool)
        lut[[int(p) for p in parts]] = True
        return lut

    def matching_tags(self, clean: str, exact: bool = False) -> np.ndarray:
        """Shared vocabulary matcher for body filters and Draft posting unions."""
        key = (clean, exact)
        tidmask = self._filter_masks.get(key)
        if tidmask is None:
            tidmask = np.zeros(self.n_tags, dtype=bool)
            if exact:
                for tid in self.resolve_all(clean):       # 쌍둥이(`@_@` · `@ @`)를 같이
                    tidmask[tid] = True
            else:
                # 밑줄 = 공백으로 본다 - 칩 글은 공백형인데 색인 이모티콘은 밑줄형도 있다(2026-11-30)
                if self._filter_names is None:
                    self._filter_names = [flat_name(self.by_id[t]) for t in range(self.n_tags)]
                needle = flat_needle(clean)
                tidmask = np.fromiter((needle in name for name in self._filter_names),
                                      dtype=bool, count=self.n_tags)
            if len(self._filter_masks) >= 256:
                self._filter_masks.clear()
            self._filter_masks[key] = tidmask
        return tidmask

    def filter_posts(self, rids, groups) -> np.ndarray:
        """AND chip groups over gathered post bodies; never union tag postings."""
        if not groups or not rids.size:
            return rids
        starts = self.offsets[rids].astype(np.int64)
        lengths = self.offsets[rids + 1].astype(np.int64) - starts
        before = np.zeros(rids.size, dtype=np.int64)
        np.cumsum(lengths[:-1], out=before[1:])
        picks = np.repeat(starts - before, lengths) + np.arange(int(lengths.sum()), dtype=np.int64)
        gathered = self.body[picks]
        nonempty = lengths > 0
        reduce_at = before[nonempty]
        keep = np.ones(rids.size, dtype=bool)
        for group in groups:
            matched = np.ones(rids.size, dtype=bool)
            for token in group["terms"]:
                negate = token.startswith("-")
                clean = token[1:] if negate else token
                exact = clean.startswith("*")
                clean = clean[1:] if exact else clean
                tidmask = self.matching_tags(clean, exact)
                hit = np.zeros(rids.size, dtype=bool)
                if gathered.size:
                    hit[nonempty] = np.logical_or.reduceat(tidmask[gathered], reduce_at)
                matched &= ~hit if negate else hit
            keep &= ~matched if group.get("invert", False) else matched
        return rids[keep]

    def posts_for(self, pins, *, exclude=None, ratings=None, persons=None, block=None, filters=None) -> np.ndarray:
        """이 조합(핀 전부 · 제외 없음 · 고른 분면 · 영구 제외 밖)에 맞는 게시물 rid(오름차순). 스테이징의 수 세기용."""
        wanted, unknown = self._resolve_many(pins)
        if unknown:
            return np.empty(0, dtype=np.int64)
        excluded, _ = self._resolve_many(exclude)
        excluded = [t for t in excluded if t not in wanted]     # 쌍둥이는 posting() 이 합집합으로 뺀다
        parts = self._partition_filter(ratings, persons)
        if wanted:
            rids = self._matching_posts(wanted, parts)
        else:
            # Only positive, non-inverted terms can seed a zero-pin staging row.
            term = next((t for g in (filters or []) if not g.get("invert", False)
                         for t in g["terms"] if not t.startswith("-")), None)
            if term is None:
                return np.empty(0, dtype=np.int64)
            if term.startswith("*"):
                tid = self.resolve(term[1:])
                rids = self.posting(tid) if tid is not None else np.empty(0, dtype=np.int64)
            else:
                from .draft import TEXT_CACHE
                rids = TEXT_CACHE.posts(self, term)
            if parts is not None:
                rids, owner = self._partition_of(rids)
                rids = rids[self._part_lut(parts)[owner]]
        rids = self._without(rids, excluded)
        return self.filter_posts(self._unblocked(rids, block), filters)

    def _matching_posts_relaxed(self, tids: list[int], parts: set[int] | None) -> np.ndarray:
        """핀 n개 중 **n-1개 이상**이 달린 게시물([-1 허용], 사용자 지시 2026-09-13).

        '하나 뺀 교집합' n개의 합집합이다 - 전부 달린 게시물도 당연히 들어온다. 합집합을 먼저
        만들면 흔한 핀(breasts 수백만)의 postings 를 통째로 정렬해야 해서 이 길로 간다.
        """
        if len(tids) < 2:
            return self._matching_posts(tids, parts)
        acc = np.empty(0, dtype=np.int64)
        for skip in range(len(tids)):
            part = self._matching_posts(tids[:skip] + tids[skip + 1:], None)
            if part.size:
                acc = part if acc.size == 0 else np.union1d(acc, part)
        if parts is not None and acc.size:
            acc, owner = self._partition_of(acc)
            acc = acc[self._part_lut(parts)[owner]]
        return acc

    def _count_tags(self, rids: np.ndarray) -> np.ndarray:
        """주어진 게시물들에 달린 태그를 센다. 평면 본문에서 한 번에 긁는다.

        게시물마다 길이가 달라도 색인 배열 하나로 모아 뜰 수 있다:
        각 게시물의 시작 위치를 길이만큼 늘어놓고, 거기에 '누적 길이를 뺀 일련번호'를
        더하면 원하는 자리들이 그대로 나온다. 파이썬 반복문이 하나도 없다.
        """
        counts = np.zeros(self.n_tags, dtype=np.int64)
        starts_all = self.offsets[rids].astype(np.int64)
        lengths_all = (self.offsets[rids + 1].astype(np.int64) - starts_all)
        for at in range(0, rids.size, GATHER_BATCH):
            starts = starts_all[at:at + GATHER_BATCH]
            lengths = lengths_all[at:at + GATHER_BATCH]
            total = int(lengths.sum())
            if not total:
                continue
            before = np.zeros(lengths.size, dtype=np.int64)
            np.cumsum(lengths[:-1], out=before[1:])
            picks = np.repeat(starts - before, lengths) + np.arange(total, dtype=np.int64)
            counts += np.bincount(self.body[picks], minlength=self.n_tags)[:self.n_tags]
        return self.spread_twins(counts)

    def _resolve_many(self, tags) -> tuple[list[int], list[str]]:
        """이름 목록 -> (색인 id 목록, 색인에 없는 이름). 순서를 지키고 중복은 한 번만."""
        found: list[int] = []
        missing: list[str] = []
        for raw in tags or ():
            tid = self.resolve(raw)
            if tid is None:
                missing.append(normalize(raw))
            elif tid not in found:
                found.append(tid)
        return found, missing

    def _without(self, rids: np.ndarray, excluded: list[int]) -> np.ndarray:
        """제외 태그가 **하나라도** 달린 게시물을 뺀다(Dev0714 Quick Search 우클릭과 같다).

        ⚠️ 정확히 그 태그만 뺀다 - `sex` 를 빼도 `group sex` 는 남는다.
        """
        for tid in excluded:
            if rids.size == 0:
                break
            rids = rids[~np.isin(rids, self.posting(tid), assume_unique=True)]
        return rids

    def _partition_filter(self, ratings, persons) -> set[int] | None:
        if not ratings and not persons:
            return None
        ratings = {str(r).lower() for r in (ratings or [])}
        persons = {str(p) for p in (persons or [])}
        keep = set()
        for pid, name in enumerate(self.partitions):
            rating, _, person = name.partition("_")
            if ratings and rating not in ratings:
                continue
            if persons and person not in persons:
                continue
            keep.add(pid)
        return keep

    def _live_posts(self, parts: set[int] | None) -> np.ndarray:
        """본문이 비지 않은 게시물 전부(분면을 주면 그 분면만). rid 오름차순."""
        live = self.offsets[1:] > self.offsets[:-1]      # 길이 > 0 (int64 로 바꿔 차분하지 않는다)
        if parts is not None:
            owner = self.part_arr[:live.size]
            live &= self._part_lut(parts)[owner]
        return np.flatnonzero(live).astype(np.int64)

    def _candidate_pool(self, wanted: list[int], excluded: list[int], parts: set[int] | None,
                        block, filters) -> np.ndarray:
        """sample() 의 후보 풀 - 같은 열쇠면 캐시에서. 열쇠 = (핀 · 제외 tid · 분면 · 영구 제외 글 · 찾기 조건).

        영구 제외는 글로 가린다: 막을 것은 `build_block(이 색인, 글)` 이 정하므로 같은 색인 · 같은 글이면 같다.
        글이 없는 막을 것(`PermanentBlock` 이 아닌 것)이 오면 캐시를 쓰지 않는다. 색인을 닫으면 캐시도 비운다.
        """
        token = None if block is None else getattr(block, "text", None)
        cacheable = block is None or isinstance(token, str)
        key = (tuple(sorted(set(wanted))), tuple(sorted(set(excluded))),
               None if parts is None else tuple(sorted(parts)), token,
               json.dumps(filters, sort_keys=True, ensure_ascii=False) if filters else "")
        if cacheable:
            with self._pool_lock:
                hit = self._pool_cache.get(key)
                if hit is not None:
                    self._pool_cache.move_to_end(key)
                    self.pool_stats["hits"] += 1
                    return hit
        pool = self._matching_posts(wanted, parts) if wanted else self._live_posts(parts)
        rids = self.filter_posts(self._unblocked(self._without(pool, excluded), block), filters)
        if cacheable and rids.nbytes <= POOL_CACHE_BYTES:
            with self._pool_lock:
                self.pool_stats["misses"] += 1
                if key not in self._pool_cache:
                    self._pool_cache[key] = rids
                    self._pool_bytes += rids.nbytes
                while self._pool_cache and (self._pool_bytes > POOL_CACHE_BYTES
                                            or len(self._pool_cache) > POOL_CACHE_ITEMS):
                    _, old = self._pool_cache.popitem(last=False)
                    self._pool_bytes -= old.nbytes
        return rids

    @staticmethod
    def _unblocked(rids: np.ndarray, block) -> np.ndarray:
        """영구 제외(`core.event_map.permanent.PermanentBlock`)에 걸린 태그가 달린 게시물을 뺀다."""
        if block is None or rids.size == 0:
            return rids
        return rids[~block.posts[rids]]

    def browse(self, *, ratings=None, persons=None, allowed=None, limit=40, min_posts=5,
               include_color=False, scan_cap=SCAN_CAP, prior=RANK_PRIOR, offset=0, block=None) -> dict:
        """핀 **없이** 고른 분면(인원·등급)에서 특징적인 태그를 낸다 - 첫 화면(대분류 → 태그)용.

        기준선은 코퍼스 전체다: 그 분면에서의 비율 ÷ 전체에서의 비율. `allowed` (태그 불리언
        마스크)로 대분류 하나에 가둔다. 분면의 게시물이 많으면 explore 와 같이 고르게 표본을 뜬다
        - 여기서 세는 것은 흔한 태그들이라 표본으로 충분하다.
        """
        started = time.perf_counter()
        parts = self._partition_filter(ratings, persons)
        rids = self._unblocked(self._live_posts(parts), block)
        out = {"schema": SCHEMA, "ratings": sorted(ratings or []), "persons": sorted(persons or []),
               "observed_posts": int(rids.size), "candidates": [], "corpus_posts": self.total_posts,
               "count_meaning": "고른 분면의 게시물 수", "note": NOTE}
        if rids.size == 0:
            out["status"] = "no_match"
            return out
        scanned = rids
        sampled = rids.size > scan_cap > 0
        if sampled:
            scanned = rids[np.linspace(0, rids.size - 1, scan_cap).astype(np.int64)]
        out["scanned_posts"] = int(scanned.size)
        out["sampled"] = sampled
        counts = self._count_tags(scanned)
        out["min_posts"] = int(min_posts)   # 화면 문구가 문턱을 글자로 박지 않게 같이 보낸다
        keep = (counts >= min_posts) & self.usable_arr & (self.obs_arr > 0)
        if not include_color:
            keep &= ~self.color_arr
        if block is not None:
            keep &= ~block.tags
        out["_pool"] = keep.copy()      # 갈래 필터 전의 풀(카테고리 탭의 개수용). 서비스가 지운다.
        if allowed is not None:
            keep &= allowed
        # ⚠️ 첫 화면은 explore 의 눌린 점수로 세우면 안 된다. `1girl_solo` 는 코퍼스의 절반이라
        #    어떤 태그도 그 분면에 크게 치우치지 않고, 표본에서 5건 겨우 넘긴 희귀 태그가 lift 2 로
        #    맨 위에 온다(실측: `shirt in mouth`·`double fox shadow puppet`). 여기서는
        #    **지지도 × lift** 로 세운다 - 많이 나오면서 이 분면에 치우친 것이 위다.
        out["candidates"] = self._rank(counts, keep, int(scanned.size), rids.size, sampled, limit, prior,
                                       support_weighted=True, offset=offset)
        out["candidate_pool"] = int(keep.sum())
        out["status"] = "matched" if out["candidates"] else "no_match"
        out["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
        return out

    def browse_groups(self, *, groups, ratings=None, persons=None, limit=5, min_posts=5,
                      scan_cap=SCAN_CAP, prior=RANK_PRIOR, block=None) -> dict:
        """browse 와 같은 줄 세우기를 **여러 태그 묶음에 한 번의 집계로** 낸다(3단 지도의 그룹 화면용).

        그룹 하나를 고르면 그 안의 절이 15개 안팎이다. 절마다 browse 를 부르면 같은 게시물을 15번
        센다(분면이 크면 한 번에 수백 ms) - 여기서는 한 번 세고 묶음마다 `_rank` 만 다시 한다.
        `groups` 는 태그 불리언 마스크 목록이고, 결과의 `groups` 는 같은 순서다.
        """
        started = time.perf_counter()
        parts = self._partition_filter(ratings, persons)
        rids = self._unblocked(self._live_posts(parts), block)
        out = {"schema": SCHEMA, "ratings": sorted(ratings or []), "persons": sorted(persons or []),
               "observed_posts": int(rids.size), "corpus_posts": self.total_posts,
               "count_meaning": "고른 분면의 게시물 수", "note": NOTE,
               "groups": [{"candidates": [], "candidate_pool": 0} for _ in groups]}
        if rids.size == 0:
            out["status"] = "no_match"
            return out
        scanned = rids
        sampled = rids.size > scan_cap > 0
        if sampled:
            scanned = rids[np.linspace(0, rids.size - 1, scan_cap).astype(np.int64)]
        out["scanned_posts"] = int(scanned.size)
        out["sampled"] = sampled
        out["min_posts"] = int(min_posts)
        counts = self._count_tags(scanned)
        keep = (counts >= min_posts) & self.usable_arr & (self.obs_arr > 0) & ~self.color_arr
        if block is not None:
            keep &= ~block.tags
        out["_pool"] = keep.copy()
        for slot, mask in zip(out["groups"], groups):
            k = keep & mask
            slot["candidate_pool"] = int(k.sum())
            if slot["candidate_pool"]:
                slot["candidates"] = self._rank(counts, k, int(scanned.size), rids.size, sampled, limit, prior,
                                                support_weighted=True)
        out["status"] = "matched" if any(g["candidates"] for g in out["groups"]) else "no_match"
        out["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
        return out

    def _rank(self, counts, keep, base, matched, sampled, limit, prior,
              support_weighted: bool = False, sort: str = "lift", offset: int = 0) -> list[dict]:
        """explore/browse 공통 줄 세우기. lift 는 언제나 날 값으로 보인다.

        explore : `sort` 로 고른다(사용자 지정 2026-09-12 밤).
            lift  `관측/(기댓값+PRIOR)` - 핀 교집합 안에서 **치우친** 것. 핀이 흔하면(breasts) 희귀 태그가 위.
            posts `관측` - 많이 함께 달린 순. 흔한 태그가 위.
            mix   `관측 × ln(lift)` - G² 통계량의 태그별 기여분. 지지도와 치우침을 곱으로 절충한다.
                  lift ≤ 1 은 0 이하라 맨 뒤로 간다.
        browse  : `관측 × lift` - 분면 안에서 **많이 나오면서** 치우친 것(첫 화면용).
        """
        total = self.total_posts or 1
        picked = np.flatnonzero(keep)
        seen_arr = counts[picked].astype(np.float64)
        global_arr = self.obs_arr[picked].astype(np.float64)
        share_arr = seen_arr / base
        expected_arr = base * global_arr / total
        lift_arr = share_arr / (global_arr / total)
        if support_weighted:
            score_arr = seen_arr * lift_arr
        elif sort == "posts":
            score_arr = seen_arr
        elif sort == "mix":
            score_arr = seen_arr * np.log(np.maximum(lift_arr, 1e-9))
        else:
            score_arr = seen_arr / (expected_arr + prior)
        rows = sorted(zip(score_arr.tolist(), lift_arr.tolist(), share_arr.tolist(),
                          counts[picked].tolist(), picked.tolist()), reverse=True)
        factor = (matched / base) if base else 1.0
        return [
            {"tag": self.by_id[tid], "observed": seen,
             "observed_estimate": seen if not sampled else int(round(seen * factor)),
             "share": round(share, 6), "lift": round(lift, 2), "score": round(score, 3),
             "role": self.role.get(tid), "lane": self.lane.get(tid),
             "observed_total": self.observed.get(tid)}
            for score, lift, share, seen, tid in rows[offset:offset + limit]
        ]

    def explore(self, pins, *, exclude=None, ratings=None, persons=None, limit=24,
                min_posts=5, include_color=False, roles=None, allowed=None,
                scan_cap=SCAN_CAP, prior=RANK_PRIOR, sort="lift", offset=0, relax=0,
                candidate_excluded=None, block=None) -> dict:
        """핀 전체를 동시에 만족하는(그리고 제외 태그가 없는) 게시물에서 다음 후보를 센다.
        `relax=1` 이면 핀 n개 중 n-1개만 있는 게시물까지 센다([-1 허용]) - `strict_posts` 에 정확 일치 수를 같이 준다."""
        started = time.perf_counter()
        if not isinstance(pins, (list, tuple)) or not 1 <= len(pins) <= MAX_PINS:
            raise ValueError("핀은 1~%d개여야 한다" % MAX_PINS)
        if exclude is not None and (not isinstance(exclude, (list, tuple))
                                    or len(exclude) > MAX_EXCLUDE):
            raise ValueError("제외 태그는 %d개까지다" % MAX_EXCLUDE)
        wanted, unknown = self._resolve_many(pins)
        excluded, unknown_ex = self._resolve_many(exclude)
        excluded = [t for t in excluded if t not in wanted]
        out = {
            "schema": SCHEMA, "policy": POLICY_VERSION,
            "pins": [self.by_id[t] for t in wanted],
            "unknown_pins": unknown,
            "exclude": [self.by_id[t] for t in excluded],
            # 색인에 없는 제외 태그는 거를 게시물도 없다 - 조용히 무시하되 알려 준다.
            "unknown_exclude": unknown_ex,
            "ratings": sorted(ratings or []), "persons": sorted(persons or []),
            "observed_posts": 0, "counts_by_partition": [], "candidates": [],
            "corpus_posts": self.total_posts,
            "count_meaning": "핀 전부가 같은 게시물에 함께 달린 수",
            "proves_actor_direction": False, "proves_negation": False,
            "note": NOTE,
        }
        if unknown or not wanted:
            out["status"] = "unknown_tag" if unknown else "no_pins"
            return out

        parts = self._partition_filter(ratings, persons)
        rids = self._unblocked(self._without(self._matching_posts(wanted, parts), excluded), block)
        out["strict_posts"] = int(rids.size)
        out["relaxed"] = False
        if relax and len(wanted) >= 2:
            rids = self._unblocked(self._without(self._matching_posts_relaxed(wanted, parts), excluded), block)
            out["relaxed"] = True
            out["count_meaning"] = "핀 %d개 중 %d개 이상이 같은 게시물에 함께 달린 수" % (len(wanted), len(wanted) - 1)
        out["observed_posts"] = int(rids.size)
        if rids.size == 0:
            out["status"] = "no_match"
            out["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return out

        # 상한을 넘으면 앞쪽만 자르지 않고 **고르게 건너뛰며** 뜬다. rid 는 대체로
        # 분면 순서라, 앞에서 자르면 한 등급/인원만 보게 된다.
        scanned = rids
        sampled = rids.size > scan_cap > 0
        if sampled:
            scanned = rids[np.linspace(0, rids.size - 1, scan_cap).astype(np.int64)]
        out["scanned_posts"] = int(scanned.size)
        out["sampled"] = sampled
        if sampled:
            out["sample_note"] = ("교집합이 커서 후보 순위는 %s건을 고르게 뽑아 셌다."
                                  " 관측 수 자체는 정확하다." % format(len(scanned), ","))

        # 분면별 내역은 **교집합 전체**에서 센다. 게시물을 펴지 않고 바이트 하나만 보면
        # 되므로 표본과 상관없이 정확하다.
        _, owner = self._partition_of(rids)
        per_part = np.bincount(owner, minlength=len(self.partitions))
        out["counts_by_partition"] = [
            {"partition": self.partitions[p], "posts": int(per_part[p])}
            for p in np.argsort(-per_part) if per_part[p]
        ]

        counts = self._count_tags(scanned)
        base = int(scanned.size)
        total = self.total_posts or 1
        floor = effective_min_posts(rids.size, min_posts)
        out["min_posts"] = floor
        keep = (counts >= floor) & self.usable_arr & (self.obs_arr > 0)
        if not include_color:
            keep &= ~self.color_arr
        keep &= ~self.population_arr      # 인원은 분면 필터 - 후보로 내지 않는다
        keep[[tw for t in wanted + excluded for tw in self.twins(t)]] = False
        if roles:
            roles = set(roles)
            by_role = np.zeros(self.n_tags, dtype=bool)
            for tid, role in self.role.items():
                if role in roles:
                    by_role[tid] = True
            keep &= by_role
        if candidate_excluded is not None:
            keep &= ~candidate_excluded
        if block is not None:
            keep &= ~block.tags
        out["_pool"] = keep.copy()      # 갈래 필터 전의 풀(카테고리 탭의 개수용). 서비스가 지운다.
        if allowed is not None:
            keep &= allowed

        # 표본을 떴으면 `observed` 는 **표본 안에서 센 수**다. 화면이 곱셈을 잘못하는 일이
        # 없도록 교집합 전체로 환산한 추정치를 따로 실어 보낸다(표본이 아니면 같은 값).
        if sort not in SORT_MODES:
            raise ValueError("정렬은 %s 중 하나다" % "/".join(SORT_MODES))
        out["sort"] = sort
        out["candidates"] = self._rank(counts, keep, base, rids.size, sampled, limit, prior, sort=sort, offset=offset)
        out["candidate_pool"] = int(keep.sum())
        out["status"] = "matched"
        out["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
        return out

    def drill(self, candidates, *, exclude=None, ratings=None, persons=None, min_posts=20) -> dict:
        """후보를 **주어진 순서대로** 하나씩 핀으로 꽂는다(Assist v2 가 쓴다).

        꽂으면 풀이 ``min_posts`` 밑으로 떨어지는 후보는 건너뛰고 다음 후보로 간다 - 멈추지 않는다.
        순서(무엇을 먼저 꽂을지)는 호출자가 정한다. 인원 태그는 핀이 아니라 분면 필터라 건너뛴다.

        교집합을 이어서 좁힌다. 핀마다 처음부터 다시 풀면(sample 반복) 흔한 태그(smile 330만)가 낀
        요청이 7초까지 걸렸다(실측 2026-09-23).
        """
        started = time.perf_counter()
        parts = self._partition_filter(ratings, persons)
        excluded, unknown_ex = self._resolve_many(exclude)
        pins: list[str] = []
        left: list[str] = []
        trail: list[int] = []
        acc = None
        for raw in candidates or ():
            tid = self.resolve(raw)
            if tid is None:
                left.append(normalize(raw))
                continue
            name = self.by_id[tid]
            if tid in excluded or name in pins or self.role.get(tid) == "population":
                continue
            if acc is None:
                cand = self.posting(tid)
                if parts is not None:
                    cand, owner = self._partition_of(cand)
                    cand = cand[np.isin(owner, np.fromiter(parts, dtype=np.uint8, count=len(parts)))]
            else:
                cand = _intersect_sorted(acc, self.posting(tid))
            n = int(self._without(cand, excluded).size) if excluded else int(cand.size)
            if n >= max(1, int(min_posts)):
                acc = cand
                pins.append(name)
                trail.append(n)
            else:
                left.append(name)
        if acc is None:
            posts = int(self._without(self._live_posts(parts), excluded).size)
        else:
            posts = trail[-1]
        return {"pins": pins, "left": left, "trail": trail, "posts": posts,
                "exclude": [self.by_id[t] for t in excluded], "unknown_exclude": unknown_ex,
                "ratings": sorted(ratings or []), "persons": sorted(persons or []),
                "min_posts": max(1, int(min_posts)),
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)}

    def post_tags(self, rid: int, *, pinned, include_color: bool) -> dict:
        """One observed post, with the same population/pin/rest order as sample."""
        wanted = [tw for t in pinned for tw in self.twins(t)]      # 핀 `@ @` 로 뽑힌 게시물엔 `@_@` 가 달려 있을 수 있다
        pinned = set(wanted)
        tids = self.body[self.offsets[rid]:self.offsets[rid + 1]].tolist()
        kept = [t for t in tids if include_color or t in pinned or not self.color_arr[t]]
        population = [t for t in kept if self.role.get(t) == "population"]
        head = population + [t for t in wanted if t in kept and t not in population]
        rest = [t for t in kept if t not in set(head)]
        return {"tags": [self.by_id[t] for t in head + rest],
                "partition": self.partitions[self.part_arr[rid]] if rid < self.part_arr.size else None,
                "dropped_color": len(tids) - len(kept)}

    def sample(self, pins, *, exclude=None, ratings=None, persons=None, n=5,
               include_color=False, seed=None, block=None, filters=None) -> dict:
        """핀 전부를 포함하는 **실제 게시물**을 무작위로 골라 그 게시물의 태그 전체를 준다.

        Dev0714 Interactive 창 Quick Search 의 랜덤 프롬프트와 같은 동작이다. 돌려주는
        조합은 이어 붙인 것이 아니라 **게시물 하나에 실제로 함께 달린 태그**다.

        알아 둘 것
          - 색인 어휘(일반 + 성인 갈래) 안의 태그만 담긴다. 원본이 분류하지 못한 태그
            (`brown eyes` 등)와 메타(`monochrome` 등)는 원래 게시물에 있었어도 빠진다.
          - 색상은 기본으로 뺀다(맵 정책). 단 **핀으로 꽂은 태그는 색상이어도 남긴다.**
          - 교집합 전체에서 고르게 뽑는다 - 표본 상한(SCAN_CAP)과 무관하다.
          - 핀이 없으면 분면(인원·등급) 전체에서 뽑는다 - [랜덤 프롬프트 할당](사용자 지정 2026-09-12 밤).
        """
        started = time.perf_counter()
        if not isinstance(pins, (list, tuple)) or len(pins) > MAX_PINS:
            raise ValueError("핀은 %d개까지다" % MAX_PINS)
        if exclude is not None and (not isinstance(exclude, (list, tuple))
                                    or len(exclude) > MAX_EXCLUDE):
            raise ValueError("제외 태그는 %d개까지다" % MAX_EXCLUDE)
        n = max(1, min(int(n), MAX_SAMPLES))
        wanted, unknown = self._resolve_many(pins)
        excluded, unknown_ex = self._resolve_many(exclude)
        excluded = [t for t in excluded if t not in wanted]
        out = {
            "schema": SCHEMA, "policy": POLICY_VERSION,
            "pins": [self.by_id[t] for t in wanted],
            "unknown_pins": unknown,
            "exclude": [self.by_id[t] for t in excluded],
            "unknown_exclude": unknown_ex,
            "ratings": sorted(ratings or []), "persons": sorted(persons or []),
            "observed_posts": 0, "samples": [],
            "kind": "observed_post_tag_set",
            "note": "게시물 하나에 실제로 함께 달린 태그다(색인 어휘 안에서). 합성하지 않았다.",
        }
        if unknown:
            out["status"] = "unknown_tag"
            return out
        parts = self._partition_filter(ratings, persons)
        rids = self._candidate_pool(wanted, excluded, parts, block, filters)
        out["observed_posts"] = int(rids.size)
        if rids.size == 0:
            out["status"] = "no_match"
            out["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return out

        rng = random.Random(seed)
        for i in rng.sample(range(int(rids.size)), min(n, int(rids.size))):
            post = self.post_tags(int(rids[i]), pinned=wanted, include_color=include_color)
            out["samples"].append({"tags": post["tags"], "prompt": ", ".join(post["tags"]),
                                   "partition": post["partition"], "dropped_color": post["dropped_color"]})
        out["status"] = "matched"
        out["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
        return out


_INDEX: EventMapIndex | None = None


def load_index(path: str | Path) -> EventMapIndex:
    """Process-wide singleton; the index is read-only and safe to share."""
    global _INDEX
    if _INDEX is None or _INDEX.path != Path(path).resolve():
        if _INDEX is not None:
            _INDEX.close()
        _INDEX = EventMapIndex(path)
    return _INDEX
