"""`image "the user's own words"`: the user's past pictures, for the page in core.agent_album_page.

What is in a picture never goes to the agent: no prompt, no tag, no file path, whatever the rating. Agents run at providers
with their own rules, and the user did not choose to send these there. The agent passes the words on and is told how many
were found; the user looks at them, and makes one again, on the page.

Pictures come from the app's index of its output folders (read only; the app alone writes it) and from the CLI's own folder,
which the index does not know. A word is looked up among the tags of these pictures only, so that few meanings are left.
"""
from __future__ import annotations

from array import array
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from functools import cached_property
import json
import os
from pathlib import Path
import re
import sqlite3
from types import SimpleNamespace
from typing import Any, Callable, Iterable, NamedTuple

from core.agent_pictures import PictureError

MOST = 10    # pictures that one press makes


class AlbumError(PictureError):
    pass


class Picture(NamedTuple):
    path: str
    size: int
    mtime_ns: int
    engine: str      # NovelAI, ANIMA, ComfyUI, WebUI or empty
    model: str
    width: int
    height: int
    seed: int | None
    tags: bytes      # numbers of Album.names, 4 bytes each

    @property
    def time(self) -> float:
        return self.mtime_ns / 1e9


# -- which pictures there are --

def engine_of(source: int, model: str) -> str:
    from core.nai_model_contract import nai_key_from_metadata
    from core.output_index.store import COMFYUI, NAI, NAIA, WEBUI
    if source == NAI or nai_key_from_metadata(model, model):
        return "NovelAI"
    if source == WEBUI:
        return "WebUI"
    if "anima" in model.lower():
        return "ANIMA"
    return "ComfyUI" if source in {COMFYUI, NAIA} else ""


class Album:
    """All pictures of one NAIA folder, newest first, and the tags on them."""

    def __init__(self, source: Any, more: Iterable[str] = ()):
        self.names: dict[str, int] = {}      # tag -> its number
        self.indexed = False                 # whether the app has an index at all
        found: dict[str, Picture] = {}
        self._from_index(source.cache_dir / "output_index" / "index.sqlite3", found)
        folder = source.user_root / "cli_images"
        for path in [*(folder.glob("*.png") if folder.is_dir() else ()), *map(Path, more)]:
            if (key := os.path.normcase(os.path.abspath(path))) not in found and (row := self.read(path)):
                found[key] = row
        self.pictures = sorted(found.values(), key=lambda row: -row.mtime_ns)

    def _from_index(self, file: Path, found: dict[str, Picture]) -> None:
        from core.output_index.store import EXIST
        if not file.is_file():
            return
        try:
            with closing(sqlite3.connect(file.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
                db.execute("BEGIN")   # one state of the index, also while the app writes
                self.names = {tag.replace("\\", ""): number for number, tag in db.execute("SELECT id, tag FROM vocab")}
                alias = {number: self.names[tag.replace("\\", "")] for number, tag in db.execute("SELECT id, tag FROM vocab WHERE tag LIKE '%\\%'")}
                engines: dict[tuple[int, str], str] = {}
                for root, rel, name, size, mtime, source, model, width, height, seed, tags in db.execute(
                        "SELECT r.path, d.rel, f.name, f.size, f.mtime_ns, f.source, f.model, f.width, f.height, f.seed, f.tags FROM files f "
                        "JOIN dirs d ON d.id = f.dir_id JOIN roots r ON r.id = d.root_id WHERE r.enabled AND f.flags & ?", (EXIST,)):
                    kind = (int(source or 0), str(model or ""))
                    if kind not in engines:
                        engines[kind] = engine_of(*kind)
                    tags = bytes(tags or b"")
                    if alias and tags:
                        tags = array("I", [alias.get(number, number) for number in array("I", tags)]).tobytes()
                    path = os.path.join(root, *Path(rel).parts, name)
                    found[os.path.normcase(os.path.abspath(path))] = Picture(
                        path, int(size), int(mtime), engines[kind], kind[1], int(width or 0), int(height or 0), seed, tags)
            self.indexed = True
        except sqlite3.Error:   # being rebuilt, or not an index: the CLI's own pictures are still there
            self.names = {}
            found.clear()

    def read(self, path: Path) -> Picture | None:
        """A picture outside the index: only its header is read."""
        from core.agent_image import KEY
        from core.output_index.head_reader import read_head
        from core.output_index.scanner import metadata_fields
        from utils.image_info import parse_metadata_texts
        try:
            stat = path.stat()
            head = read_head(path)
            record = _json(head.texts.get(KEY))
            meta = parse_metadata_texts(head.texts, head.exif_user_comment, (head.width, head.height)) or {}
            fields = metadata_fields({key: value for key, value in meta.items() if key != KEY}, head.texts, head.exif_user_comment)
        except (OSError, ValueError):
            return None
        from core.output_index.tags import prompt_tags
        model = str(record.get("model") or fields["model"] or "")
        people = [str(row.get("prompt") or "") for row in record.get("characters") or [] if isinstance(row, dict)]
        words = {*fields["tags"], *prompt_tags(str(record.get("prompt") or ""), people)}
        numbers = sorted(self.names.setdefault(word.replace("\\", ""), max(self.names.values(), default=0) + 1) for word in words)
        engine = {"NAI": "NovelAI", "WEBUI": "WebUI"}.get(record.get("mode")) or engine_of(fields["source"], model)
        seed = record.get("seed") if record.get("seed") is not None else fields["seed"]
        return Picture(str(path), stat.st_size, stat.st_mtime_ns, engine, model, head.width, head.height, seed, array("I", numbers).tobytes())

    def find(self, conditions: list[dict[str, Any]]) -> list[int]:
        """Numbers of the pictures that meet all conditions, newest first."""
        rows: Iterable[int] = range(len(self.pictures))
        newest = None
        for wish in conditions:
            left_out = bool(wish.get("not"))
            if wish["kind"] == "newest":
                newest = min(wish["count"], newest or wish["count"])
                continue
            if wish["kind"] == "time":
                rows = [at for at in rows if (wish["from"] <= self.pictures[at].time < wish["to"]) != left_out]
            elif wish["kind"] == "engine":
                rows = [at for at in rows if (self.pictures[at].engine in wish["engines"]) != left_out]
            else:
                numbers = {self.names[tag] for tag in wish["tags"] if tag in self.names}
                rows = [at for at in rows if numbers.isdisjoint(array("I", self.pictures[at].tags)) == left_out]
        return list(rows)[:newest]


def _json(text: Any) -> dict[str, Any]:
    try:
        value = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        value = None
    return value if isinstance(value, dict) else {}


def unchanged(row: Picture) -> bool:
    try:
        stat = os.stat(row.path)
        return (stat.st_size, stat.st_mtime_ns) == (row.size, row.mtime_ns)
    except OSError:
        return False


# -- what the words mean --

_COUNT = {"한": 1, "하나": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "네": 4, "넷": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10,
          "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_N = r"(\d{1,4}|" + "|".join(sorted((word for word in _COUNT if not word.isascii()), key=len, reverse=True)) + ")"
_EN = r"(\d{1,4}|an?|one|two|three|four|five)"
_REFUSED = re.compile(r"(?i)지워|지우|삭제|\b(delete|remove|erase)\b")
_WIDEN = re.compile(r"(?i)아웃\s*페인\w*|(그림|이미지|사진|캔버스|배경|화면|바깥|[왼오른]+쪽|양옆|위|아래|옆)(을|를|만|으로|로|쪽|쪽으로)?\s*(그림을\s*|이미지를\s*|배경을\s*)?(좀\s*|더\s*|조금\s*)*(넓혀|넓히|확장\s*(해|시켜|하))\w*|\b(outpaint\w*|(widen|extend) (it|this|that|the \w+))\b")
_BIG = re.compile(r"(?i)업스케일(?!한|된|했)\w*|(더\s*)?크게\s*(좀\s*)?(해|만들|뽑|키)\w*|(더\s*)?(두|2)\s*배\s*(로|만큼)?\s*(크게|키|늘|확대)\w*|(더\s*)?키워\w*|확대\s*(해|시)\w*|고(화질|해상도)로\s*(바꿔|바꾸|해|만들)\w*"
                  r"|\b(upscale|enlarge)\b|\bmake (it|this|that|[\w ]*(picture|image|one)) (bigger|larger|twice)\b")
_FINE = re.compile(r"(?i)(전체적으로\s*)?(좀\s*)?(더\s*)?((깔끔|선명|또렷)하게\s*)?다듬(?!은|었)\w*|(깔끔|선명|또렷)하게\s*(해|만들|바꿔)\w*|(인핸스|인헨스)(?!한|된|했)\w*|\b(enhance|refine|sharpen)\b")
# "make the eyes larger", "only the hands neater" change a part, not the picture
_PART = re.compile(r"(?i)(?<!\S)(?!(?:이|그|저)?(?:그림|이미지|사진|거|것|걸|건|장)(?:을|를|만|은|는|도|이|가)?\s)(?!\d+\s*(?:번|장))\S*[가-힣](을|를|만|이|가)\s*(좀\s*|더\s*|조금\s*|살짝\s*)*"
                   r"(크게|키워|확대|깔끔하게|선명하게|또렷하게|다듬)")
_FIX = re.compile(r"(?i)(고쳐|고치|수정(?!한|된|했)|바꿔|바꾸|인페인|손봐)\w*|\b(inpaint\w*|edit|fix|change|repair|correct)\b")
_A_PICTURE = re.compile(r"(?i)(그림|이미지|사진|짤|거|것|꺼|걸|\d+\s*번(째)?|\d+\s*장)(에서|에|의|은|는|을|를|도)?(?=[\s,.]|$)|\b(picture|image|photo|pic|one)\b")
_THIS = re.compile(r"(?i)^(이|그|저|이거|그거|저거|이것|그것|지금|현재|the|this|that|it)?\s*(그림|이미지|사진|거|것|picture|image|photo|one)?(에서|에|의|은|는|을|를)?$")
_AGAIN = re.compile(r"(?i)(다시|또|한\s*번\s*더|똑같이|비슷하게|똑같은\s*(걸|거)로?)[^,.!?]{0,12}?\s*(만들|그려|그리|뽑|생성|돌려)\w*|(한|두|세|\d+)\s*장\s*(만\s*)?더|재생성\w*"
                    r"|다시(\s*(해|부탁)\w*(\s*(줘|주세요))?)?\s*[.!~]*$|\bagain\b|\bremake\b|\bregenerate\b|\bone more\b|\banother one\b")
_SAME = re.compile(r"(?i)똑같|같은\s*시드|그대로|\bsame seed\b|\bexactly\b|\bidentical\b")
_PARTS = {"새벽": (0, 6), "아침": (5, 12), "오전": (0, 12), "점심": (11, 15), "오후": (12, 24), "저녁": (17, 23), "밤": (18, 30),
          "morning": (5, 12), "afternoon": (12, 18), "evening": (17, 23), "night": (18, 30)}


def _number(text: str) -> int:
    return int(text) if text.isdecimal() else _COUNT[text.lower()]


def _day(when: datetime) -> datetime:
    return when.replace(hour=0, minute=0, second=0, microsecond=0)


def _month(when: datetime, back: int = 0) -> datetime:
    months = when.year * 12 + when.month - 1 - back
    return _day(when).replace(year=months // 12, month=months % 12 + 1, day=1)


def _date(now: datetime, month: str, day: str, year: str | None = None) -> tuple[datetime, datetime]:
    """That day; without a year the last one that is not in the future. ValueError: there is no such day."""
    start = _day(now).replace(year=int(year or now.year), month=int(month), day=int(day))
    if not year and start > now:
        start = start.replace(year=start.year - 1)
    return start, start + timedelta(days=1)


def _times(now: datetime) -> list[tuple[str, Callable[[re.Match], tuple[datetime, datetime]]]]:
    today, day = _day(now), timedelta(days=1)
    week = today - today.weekday() * day
    later = today + day

    def days(back: int, count: int = 1) -> Callable[[re.Match], tuple[datetime, datetime]]:
        return lambda _: (today - back * day, today - (back - count) * day)
    return [
        (r"(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})\s*일?", lambda at: _date(now, at[2], at[3], at[1])),
        (r"(\d{1,2})\s*월\s*(\d{1,2})\s*일", lambda at: _date(now, at[1], at[2])),
        (r"(?<![\d.])(\d{1,2})/(\d{1,2})(?![\d/])", lambda at: _date(now, at[1], at[2])),
        (r"어젯밤|간밤|\blast night\b", lambda _: (today - day + timedelta(hours=18), today + timedelta(hours=6))),
        (r"그끄저께", days(3)), (r"그저께|그제|엊그제|\bday before yesterday\b", days(2)), (r"어제|\byesterday\b", days(1)), (r"오늘|아까|\btoday\b", days(0)),
        (rf"(?:최근|지난|요\s*며칠|\b(?:last|past))\s*{_N}\s*(?:일|days?\b)(?:간|동안)?", lambda at: (today - (_number(at[1]) - 1) * day, later)),
        (r"사흘\s*전", days(3)), (r"이틀\s*전", days(2)), (r"하루\s*전", days(1)),
        (rf"{_N}\s*일\s*전", lambda at: days(_number(at[1]))(at)), (rf"(?i)\b{_EN}\s*days? ago\b", lambda at: days(_number(at[1]))(at)),
        (rf"{_N}\s*시간\s*전|(?i:\b{_EN}\s*hours? ago\b)", lambda at: (now - timedelta(hours=_number(at[1] or at[2]) + 1), now + day)),
        (r"일주일\s*전", days(9, 5)), (rf"{_N}\s*주(?:일)?\s*전", lambda at: days(_number(at[1]) * 7 + 2, 5)(at)),
        (r"지지난\s*주|저저번\s*주", lambda _: (week - 14 * day, week - 7 * day)), (r"(?:지난|저번)\s*주|\blast week\b", lambda _: (week - 7 * day, week)),
        (r"이번\s*주|금주|\bthis week\b", lambda _: (week, later)),
        (r"(?:지난|저번)\s*달|\blast month\b", lambda _: (_month(now, 1), _month(now))), (r"이번\s*달|\bthis month\b", lambda _: (_month(now), later)),
        (rf"{_N}\s*(?:달|개월)\s*전", lambda at: (_month(now, _number(at[1])), _month(now, _number(at[1]) - 1))),
        (r"작년|\blast year\b", lambda _: (_month(now).replace(year=now.year - 1, month=1), _month(now).replace(month=1))),
        (r"올해|\bthis year\b", lambda _: (_month(now).replace(month=1), later)),
        (r"(?<!\d)(\d{1,2})\s*월(?=에|의|달|[\s,.]|$)", lambda at: _of_month(now, int(at[1]))),
    ]


def _of_month(now: datetime, month: int) -> tuple[datetime, datetime]:
    start = _month(now).replace(month=month)
    start = start if start <= now else start.replace(year=start.year - 1)
    return start, _month(start, -1)


_ENGINES = [(r"노벨\s*(?:ai|에이아이)|\b(?:novel\s?ai|nai)(?![a-z])", ["NovelAI"]), (r"\banima(?![a-z])|아니마", ["ANIMA"]),
            (r"\bcomfy(?:\s?ui)?(?![a-z])|컴피(?:\s*ui)?", ["ComfyUI", "ANIMA"]), (r"\bweb\s?ui(?![a-z])", ["WebUI"])]
_FILLERS = re.compile(
    r"((그림|이미지|사진|짤|작품|결과물|파일|것|거|걸|게|건|캐릭터|태그)(들)?(을|를|이|가|은|는|도|만|의|로|으로|중에?서?|에서|요)?"
    r"|(그림|이미지|사진|거|것)(이었|였|인|이)[가-힣]*|어디(에|서|에서|있어|있지|있나요?)?|어떤|어느|무슨|뭐(가|였지|지|야)?|몇|장(이야|이에요|인가요?|이지|있어)?|왜|언제|둘|셋|지난번에?|저번에?|이랑|랑|오는|내리는|쓴|입은|신은|든|타는|탄|어땠[가-힣]*|(설명|소개|확인|정리)[가-힣]*|알려[가-힣]*|말해[가-힣]*"
    r"|(내가|제가|나의|내|제|우리|좀|한번|한|번|전부|모두|다|모든|목록|중에?서?|에서|이거|그거|저거|이|그|저|그것|이것|가장|제일|최근에?|요즘|예전에?|전에|옛날에?|있어|있던|있는|있었던"
    r"|있나|있을까|혹시|아무|거나|하고|랑|와|과|에|의|으로|로|들어간|들어가는|들어있는|나온|나오는|나왔던|했던|한거|관련|관련된|느낌|다시|또|더|해|나이아|naia|앨범|갤러리)"
    r"|(만든|만들었던|만들었|만들어|만들|그린|그렸던|그렸|그려|그리|뽑은|뽑았던|뽑아|생성한|생성했던|생성|생성해|찾아|찾|보여|보고|열어|띄워|골라|해|부탁)"
    r"(줘요?|주세요|주라|줄래요?|줄|수|봐|봐요|봐줘|보세요|봐주세요|볼래요?|고|싶어요?|싶은|던|놓은|둔|있어요?|있나요?|있는|달라고|해|해요|드려요|드립니다)*"
    r"|(줘|주세요|봐|볼래|볼까|보자|부탁해요?|싶어|싶은데|해줘|해주세요)"
    r"|(the|a|an|my|me|i|we|you|please|show|find|look|search|for|of|in|on|at|with|and|that|this|those|these|which|was|were|is|are|it|them|all|any|some|to|from|made|make|making|"
    r"created?|drew|drawn|draw|generated?|pictures?|images?|photos?|pics?|ones?|open|see|can|could|again|recent|recently|latest|have|had|did|there|where|what|album|gallery))")
_LEFT_OUT = re.compile(r"(빼고|제외|제외하고|제외한|말고|없는|없이|아닌)")
_TAILS = re.compile(r"(?<=[가-힣a-z0-9)])(이랑|하고|랑|이나|인)$")


class _Words:
    """Finds out which tags of the user's pictures a word means."""

    def __init__(self, context: Any, source: Any, mode: str, album: Album):
        self.context, self.source, self.mode, self.album = context, source, mode, album
        self.by_word: dict[str, set[str]] = defaultdict(set)
        for tag in album.names:
            for word in set(re.findall(r"[a-z0-9]+", tag)):
                self.by_word[word].add(tag)
        self._store: Any = None

    @cached_property
    def raw(self) -> dict[str, Any]:
        """The Korean dictionary; only now, because its first use in a NAIA folder takes long and "the last one again" needs none."""
        from core import agent_tags
        agent_tags.prepare(self.context, self.source)
        return self.context.kr_tags_raw or {}

    @property
    def people(self) -> Any:
        if self._store is None:
            from core.agent_pictures import CharacterThumbs
            self._store = CharacterThumbs(self.source, self.mode).service
        return self._store

    def like(self, tag: str) -> set[str]:
        """The tag as the user's prompts have it: also "red umbrella" for umbrella, and "name (work)" for the name or the work."""
        parts = re.findall(r"[a-z0-9]+", tag)
        near = set.intersection(*(self.by_word.get(part, set()) for part in parts)) if parts else set()
        return {other for other in near if other.endswith((" " + tag, "(" + tag + ")", ":" + tag)) or other.startswith(tag + " (")} | (
            {tag} if tag in self.album.names else set())

    def work(self, tag: str) -> set[str]:
        people = next((rows for work, rows in self.people.analysis().items() if self.people._norm_feature(work) == tag and isinstance(rows, dict)), {})
        names = {self.people._norm_feature(name) for name in people}
        return self.like(tag) | {name for name in names if name in self.album.names}

    def english(self, word: str) -> tuple[bool, set[str]]:
        """(whether this is a word at all, the tags). A word that is only part of a tag counts when nothing else fits: miku."""
        if found := self.like(word):
            return True, found
        parts = re.findall(r"[a-z0-9]+", word)
        found = set.intersection(*(self.by_word.get(part, set()) for part in parts)) if parts else set()
        if found:
            return True, found
        if word in self.people._work_counts():
            return True, self.work(word)
        return word in self.raw or word.replace(" ", "_") in self.raw, set()

    def korean(self, word: str) -> tuple[bool, set[str]]:
        from core.agent_characters import _korean
        works = {" ".join(str(name).split()): self.people._norm_feature(work) for work, name in self.people.group_ko().items()}
        if word in works:
            return True, self.work(works[word])
        raw, plain = self.raw, word.replace(" ", "")
        exact, part = [], []
        for rows in _korean(self.context, self.source, word, 30):
            for tag, posts in rows:
                entry = raw.get(tag) or raw.get(tag.replace("_", " ")) or {}
                names = [re.sub(r"[<>\[\]]", "", name).strip() for name in str(entry.get("_kw_lower") or entry.get("keywords_kr") or "").split(",")]
                if plain in {name.replace(" ", "") for name in names}:
                    exact.append((tag, posts))
                elif entry.get("_cat") == "character" and any(word in name.split() for name in names):   # 레이무 in 하쿠레이 레이무
                    part.append((tag, posts))
        for rows in (exact, part):
            tags = {tag.replace("_", " ").lower() for tag, _ in rows}
            if found := set().union(*(self.like(tag) for tag in tags)):
                return True, found
        return bool(exact or part), set()

    def spelled(self, word: str) -> Iterable[str]:
        from core.agent_compose import _bare
        yield word
        for shorter in (_TAILS.sub("", word), _bare(word)):
            if shorter != word and len(shorter) > 1 or len(shorter) == 1 and shorter != word and not shorter.isascii():
                yield shorter
        if len(word) > 2 and word.endswith(("는", "인", "은")):   # 우는 -> 울기 is beyond this; 앉아있는 -> 앉아있기
            yield word[:-1] + "기"

    def tags(self, words: list[str]) -> tuple[int, str, set[str]]:
        """(how many words this takes, what was meant, its tags); the longest group that means something."""
        nothing = (0, "", set())
        for end in range(min(len(words), 5), 0, -1):
            if any(_FILLERS.fullmatch(word) or _LEFT_OUT.fullmatch(word) for word in (words[0], words[end - 1])):
                continue
            for text in dict.fromkeys(self.spelled(" ".join(words[:end]))):
                known, found = self.english(text) if text.isascii() else self.korean(text)
                if found:
                    return end, text, found
                if known and not nothing[0]:
                    nothing = (end, text, set())
        return nothing


def kind_of(text: str) -> str:
    """What the words want done to a picture: "big" (upscale), "fine" (enhance), "part" (inpaint), or "" for finding one or making it again."""
    if not _PART.search(text):
        if _BIG.search(text):
            return "big"
        if _FINE.search(text):
            return "fine"
    return "part" if (_FIX.search(text) or _PART.search(text)) and not _AGAIN.search(text) else ""


def which(text: str) -> str:
    """Of "어제 만든 미쿠 그림 손 좀 고쳐줘" only the words that say which picture; empty: the one that is open."""
    if at := re.search(r"(?i)\b(?:in|of|on|from)\s+((?:the|my|that|this)?\b[^,.]*?\b(?:picture|image|photo|pic|one)\b.*)$", text):
        said = at[1]
    elif nouns := list(_A_PICTURE.finditer(text)):
        said = text[:nouns[-1].end()]
    elif at := re.search(r"(?i)방금|조금\s*전|마지막|\bjust now\b|\blast\b|(?:number|no\.?|#)\s*\d+", text):
        said = at[0]
    else:
        said = ""
    said = re.sub(r"(에서|에|의|은|는|을|를|도)$", "", " ".join(_FIX.sub(" ", _FINE.sub(" ", _BIG.sub(" ", said))).split()))
    return "" if _THIS.fullmatch(said) else said


def read(text: str, words: Any, *, now: datetime | None = None) -> dict[str, Any]:
    """The conditions in the user's words, and what they want. `words`: _Words, or anything with its `tags`."""
    now = now or datetime.now()
    if refused := _REFUSED.search(text):
        raise AlbumError("not_available", f"\"{refused[0]}\": this only finds the user's own pictures, makes one again, larger or neater, and changes a part. "
                                          "Pictures cannot be deleted here. Tell the user that this is done in the NAIA app")
    if wide := _WIDEN.search(text):
        raise AlbumError("not_available", f"\"{wide[0]}\": a picture cannot be widened (outpainting) here. Tell the user that the NAIA app can do it")
    left = re.sub(r"(?i)(?<=\w)['’]s\b", " ", " ".join(text.split()))
    out: dict[str, Any] = {"conditions": [], "unknown": [], "again": bool(_AGAIN.search(left)), "same": bool(_SAME.search(left)), "count": None, "number": None}
    wishes = out["conditions"]

    def take(pattern: str, use: Callable[[re.Match], Any]) -> None:
        nonlocal left
        while at := re.search(pattern, left, re.I):
            try:
                use(at)
            except (ValueError, OverflowError):
                out["unknown"].append(at[0].strip())
            left = left[:at.start()] + " , " + left[at.end():]
    left = re.sub(r"(?i)\bone more\b|\banother one\b|한\s*장\s*더|한\s*번\s*더", " ", left)
    if re.search(r"(?i)방금|조금\s*전|마지막|맨\s*끝|직전|\bjust now\b|\b(?:the )?last (?:one|image|picture|\d+)\b|\blatest\b|\bmost recent\b|가장\s*최근", left):
        newest = 1
        # "last 3 days" and "last week" are times, taken below
        left = re.sub(r"(?i)방금(?:\s*전)?|조금\s*전|마지막|맨\s*끝|직전|\bjust now\b|\blast (?=one|image|picture|\d+(?!\s*days?))|\blatest\b|\bmost recent\b|가장\s*최근", " ", left)
    else:
        newest = 0
    for pattern, span in _times(now):
        take(pattern, lambda at, span=span: wishes.append(
            {"kind": "time", "said": at[0].strip(), **dict(zip(("from", "to"), (when.timestamp() for when in span(at))))}))
    spans = [wish for wish in wishes if wish["kind"] == "time"]
    if len(spans) == 1 and spans[0]["to"] - spans[0]["from"] <= 90000:   # a part of that one day
        for name, (start, end) in _PARTS.items():
            if at := re.search(rf"(?i)(?<![\w]){name}(에|)(?!\w)", left):
                day = _day(datetime.fromtimestamp(spans[0]["from"])).timestamp()
                spans[0].update({"said": f"{spans[0]['said']} {name}", "from": day + start * 3600, "to": day + end * 3600})
                left = left[:at.start()] + " , " + left[at.end():]
                break
    take(rf"(?:\b(?:number|no\.?|#)\s*)(\d+)|(\d+)\s*번(?:째)?", lambda at: out.update(number=int(at[1] or at[2])))
    take(rf"{_N}\s*(?:장|개)(?:만|씩|을|를|의)?(?!\w)|(?i:\b{_EN}\s*(?=(?:\w+ )?(?:pictures?|images?|pics?)\b))", lambda at: out.update(count=_number(at[1] or at[2])))
    for pattern, engines in _ENGINES:
        take(pattern, lambda at, engines=engines: wishes.append({"kind": "engine", "said": at[0].strip(), "engines": engines}))
    left = re.sub(r"(?i)똑같이|똑같은|비슷하게|비슷한|같은\s*시드(로)?|그대로|재생성\w*|\bsame seed\b|\bexactly\b|\bidentical\b|\bremake\b|\bregenerate\b", " ", left)
    from core.output_index.tags import normalize_tag
    for part in re.split(r"[,.!?\"'“”‘’~]+(?=\s|$)|,", left):
        words_left = normalize_tag(part).split()
        turned = False
        while words_left:
            word = words_left[0]
            if word in {"without", "no", "not"}:
                turned, words_left = True, words_left[1:]
                continue
            size, meant, tags = words.tags(words_left)
            if size:
                wishes.append({"kind": "tags", "said": meant, "tags": sorted(tags), **({"not": True} if turned else {})})
            elif _LEFT_OUT.fullmatch(word):
                if wishes and wishes[-1]["kind"] == "tags":
                    wishes[-1]["not"] = True
            elif not _FILLERS.fullmatch(word):
                out["unknown"].append(word)
            turned, words_left = False, words_left[max(size, 1):]
    if newest or out["count"] and not out["again"]:
        newest = 1 if out["again"] else out["count"] or 1   # "the last one again, three pictures": three to make
        wishes.append({"kind": "newest", "count": newest, "said": f"최근 {newest}장"})
    out["count"] = min(out["count"] or 1, MOST) if out["again"] else 1
    return out


def ask(context: Any, source: Any, args: Any, session: Any) -> dict[str, Any]:
    """The answer of `image`. Its `album` is taken out again by the server, which makes the page of it."""
    from core import agent_cli
    if agent_cli.JOB is None:
        raise AlbumError("server_unavailable", "The user's pictures are shown on a page, which needs the CLI server")
    text = str(args.words or "").strip()
    if len(text) > 400:
        raise AlbumError("invalid_arguments", "Only what the user said about the picture, in their words")
    change, one = (" ".join(str(getattr(args, name, None) or "").split()) for name in ("change", "picture"))
    kind = kind_of(text)   # their words count, not a `change` that an agent adds to "make it larger"
    kind = kind if kind in {"big", "fine"} else "part" if change or one else kind
    if not kind or _REFUSED.search(text) or _WIDEN.search(text):
        album = Album(source, kept_elsewhere(session))
        return {"album": {**read(text, _Words(context, source, args.mode, album)), "folder": str(source.user_root), "words": text}}
    asked = {"kind": kind, "change": change if kind == "part" else ""}
    plan = {"conditions": [], "unknown": [], "again": False, "same": False, "count": 1, "number": None}
    said = which(text)
    if one:
        if session is not None and re.fullmatch(r"g\d+", one):
            asked["file"] = session.get("images", one)["file"]
        elif Path(one).suffix.lower() in {".png", ".webp"} and Path(one).is_file():   # one that the user gave in the chat
            asked["file"] = str(Path(one).resolve())
        else:
            raise AlbumError("invalid_arguments", "picture is an image of this conversation (g1, g2 ...) or a file the user gave you. For any other leave it out and pass the user's words")
    elif said:
        album = Album(source, kept_elsewhere(session))
        plan = {**read(said, _Words(context, source, args.mode, album)), "again": False, "same": False, "count": 1}
    return {"album": {**plan, "fix": asked, "folder": str(source.user_root), "words": text}}


def kept_elsewhere(session: Any) -> list[str]:
    """Pictures of this conversation that the user wanted in a place of their own."""
    return [row["file"] for row in (session.data["images"] if session is not None else []) if isinstance(row, dict) and row.get("file")]


# -- one picture --

def content(row: Picture) -> dict[str, Any]:
    """What is written in the picture's file. For the page only."""
    from core.agent_image import KEY
    from core.output_index.scanner import metadata_fields
    from utils.image_info import extract_embedded_metadata
    raw = Path(row.path).read_bytes()
    embedded = extract_embedded_metadata(raw)
    record = embedded.get(KEY)
    record = record if isinstance(record, dict) else _json(record)
    fields = metadata_fields(embedded, embedded)
    return {"embedded": embedded, "record": record, "prompt": str(record.get("prompt") or fields["prompt"] or ""),
            "negative": str(record.get("negative_prompt") or fields["negative"] or ""), "people": list(fields["chars"])}


def _registry(source: Any) -> Any:
    from core.nai_model_registry import NaiModelRegistry
    return NaiModelRegistry(SimpleNamespace(runtime_paths=source))


def recipe(source: Any, embedded: dict[str, Any], *, base: bool = False) -> dict[str, Any]:
    """The request that made this NovelAI picture, from what NovelAI wrote into it. AlbumError: it cannot be made again (Korean, for the user).
    `base`: the picture itself is there and a part of it is to be changed; then it does not matter that it was changed before."""
    from core.agent_image import KEY
    from core.nai_model_contract import nai_key_from_metadata
    from utils.image_info import character_prompts_from_embedded
    comment = embedded.get("Comment")
    sent = comment if isinstance(comment, dict) else _json(comment)
    if not sent or not isinstance(sent.get("prompt"), str) or sent.get("steps") is None:
        raise AlbumError("not_available", "이 그림에는 NovelAI의 생성 정보가 남아 있지 않아 다시 만들 수 없습니다.")
    kind = str(sent.get("request_type") or "").lower()
    changed = _json(embedded.get(KEY)) if isinstance(embedded.get(KEY), str) else embedded.get(KEY) or {}
    changed = changed.get("changed_part") if isinstance(changed, dict) and isinstance(changed.get("changed_part"), dict) else None
    if not base and (changed or any(word in kind for word in ("infill", "inpaint", "img2img", "imagetoimage", "image2image"))):
        raise AlbumError("not_available", "다른 그림을 고쳐서 만든 그림입니다. 바탕이 된 그림이 없어 여기서는 다시 만들 수 없습니다.")
    model = nai_key_from_metadata(sent.get("model") or sent.get("model_name"), f"{embedded.get('Source') or ''} {sent.get('model_hash') or ''}")
    if not model or not _registry(source).has_key(model):
        raise AlbumError("not_available", "어떤 NovelAI 모델로 만든 그림인지 알 수 없어 다시 만들 수 없습니다.")
    people = character_prompts_from_embedded(sent) if not changed else changed.get("characters") or []   # those of a cut-out are not all
    values: dict[str, Any] = {"model": model, "negative_prompt": str(sent.get("uc") or ""), "use_custom_api_params": False,
                              "SMEA": bool(sent.get("sm")), "DYN": bool(sent.get("sm_dyn")), "VAR+": sent.get("skip_cfg_above_sigma") is not None}
    for key, name, kinds in (("width", "width", int), ("height", "height", int), ("steps", "steps", int), ("seed", "seed", int), ("cfg_scale", "scale", float),
                             ("cfg_rescale", "cfg_rescale", float), ("sampler", "sampler", str), ("scheduler", "noise_schedule", str)):
        if sent.get(name) not in (None, ""):
            values[key] = kinds(sent[name])
    if people:
        values.update(characters=[row["prompt"] for row in people], uc=[row["uc"] for row in people], character_positions=[row["position"] for row in people])
    references = any(sent.get(key) for key in ("director_reference_strengths", "director_reference_strength_values", "director_reference_descriptions",
                                               "reference_strength_multiple", "reference_information_extracted_multiple"))
    return {"prompt": str(changed["before"]) if changed and changed.get("before") else sent["prompt"], "values": values, "references": references}


def price(source: Any, values: dict[str, Any]) -> dict[str, int]:
    """Anlas for one picture, and for one when the free use of the account is used up."""
    from core.nai_anlas_cost import estimate_anlas_cost
    registry = _registry(source)
    context = SimpleNamespace(_nai_model_registry=lambda: registry)
    return {"anlas": estimate_anlas_cost(context, values), "if_paid": estimate_anlas_cost(context, values, ignore_free=True)}


def repeat(source: Any, args: Any) -> dict[str, Any]:
    """generate --like FILE: the request is what the picture says; nothing of the app's settings or the preset is left in it."""
    from utils.image_info import extract_embedded_metadata
    if args.mode not in (None, "NAI"):
        raise AlbumError("invalid_arguments", "--like is for NovelAI pictures")
    if getattr(args, "fix", False):
        from core import agent_cli, agent_enlarge, agent_inpaint
        given = agent_cli.JOB.request.get("fix") if agent_cli.JOB is not None else None
        if given is None:
            raise AlbumError("invalid_arguments", "--fix is only for the page on which the user paints")
        try:
            (agent_enlarge if given["kind"] in agent_enlarge.TITLES else agent_inpaint).prepare(source, args, given)
        except OSError as exc:
            raise AlbumError("missing_data", "Image file does not exist") from exc
        return {}
    try:
        found = recipe(source, extract_embedded_metadata(Path(args.like).expanduser().read_bytes()))
    except OSError as exc:
        raise AlbumError("missing_data", "Image file does not exist") from exc
    values = dict(found["values"])
    seed = values.pop("seed", None)
    if args.same_seed:
        if seed is None or args.count != 1:
            raise AlbumError("invalid_arguments", "--same-seed makes one image, of a picture that has its seed")
        args.seed = seed
    args.mode, args.model, args.prompt, args.negative = "NAI", values["model"], found["prompt"], values["negative_prompt"]
    args.like_values = values
    return found
