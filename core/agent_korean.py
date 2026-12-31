"""Offline CLI readings. Keep literal tags, English prompt phrases and dictionary explanations separate."""
from __future__ import annotations

from functools import lru_cache
import re
import threading
from typing import Any

from core import assist_korean, assist_slang

# Vocabulary checks, not a runtime dependency. These English scene mappings are NAIA's own.
# https://github.com/open-korean-text/open-korean-text/tree/74cc4ae7d3dab232747cd5ddb723e4b73c476e4f/src/main/resources/org/openkoreantext/processor/util
# https://github.com/jeongwonhyeong38-ux/K-Text-Normalizer/tree/6c65e0614801f37858e35b315734a0cfaa74620c
# Exact entries only. Do not replace parts of character names or quoted text.
_SCENES = {
    "공놀이": ("ball", "playing with a ball"),
    "공을 주고받는": ("ball", "passing the ball to each other"),
    "우산 쓰고": ("umbrella", "holding umbrella"),
    "빗속": ("rain",), "빗속에서": ("rain",), "독서하는": ("reading",), "독서하고": ("reading",),
    "열공": ("studying",), "버정": ("bus stop",), "치맥": ("fried chicken", "beer"),
    "눙물": ("tears",), "롬곡": ("tears",), "오운완": ("after exercise",), "킹받네": ("annoyed",),
    "귀척": ("acting cute",), "짱귀": ("very cute",), "존예": ("very beautiful",), "존잘": ("very handsome",),
}
# Assist's handwritten entries predate per-sense ratings. Only reviewed entries are public by default.
_GENERAL = {"모가지", "대가리", "주둥이", "아가리", "불멍", "테토녀", "테토남", "에겐녀", "에겐남", "벽쿵"}
_LOCK = threading.Lock()


@lru_cache(maxsize=1)
def _rules() -> dict[str, Any]:
    try:
        return assist_korean.load_rules()
    except (OSError, ValueError):
        return assist_korean.EMPTY_RULES


@lru_cache(maxsize=1)
def _kiwi():
    """Optional, process-local. No install, character dictionary build, network or model server."""
    try:
        from kiwipiepy import Kiwi
        return Kiwi(num_workers=1, load_multi_dict=False)
    except (ImportError, OSError, RuntimeError, TypeError, ValueError):
        return None


def _tokens(text: str) -> list[tuple[str, str]]:
    with _LOCK:
        kiwi = _kiwi()
        if kiwi is None:
            return []
        try:
            return [(t.form, t.tag) for t in kiwi.tokenize(text, normalize_coda=True, typos="lengthening")]
        except (TypeError, ValueError, RuntimeError, OSError):
            return []


# Common inflections of the stems in the Assist rules. Do not match arbitrary prefixes (기다리는, 기차).
_CONTRACTED = {
    "엎드리": ("엎드려", "엎드린"), "기": ("기어", "기어서"), "기어가": ("기어가", "기어간"),
    "기어다니": ("기어다녀", "기어다닌"), "기어오": ("기어와", "기어온"),
    "웅크리": ("웅크려", "웅크린"), "말": ("말아", "만"), "헥헥거리": ("헥헥거려", "헥헥거린"),
    "헥헥대": ("헥헥대", "헥헥댄"), "헐떡이": ("헐떡여", "헐떡인"),
}


def _matches(verb: str, stem: str) -> bool:
    if verb.startswith(stem) and verb[len(stem):] in {"다", "기", "고", "는", "며", "면서", "는중"}:
        return True
    forms = _CONTRACTED.get(stem)
    return bool(forms and verb in (forms[1], forms[0], forms[0] + "서", forms[0] + "있는", forms[0] + "있다"))


@lru_cache(maxsize=1)
def _simile() -> re.Pattern:
    particles = "|".join(map(re.escape, _rules()["simile_particles"]))
    return re.compile(r"(?<!\S)([가-힣]{1,10}?)\s*(" + particles + r")\s*"
                      r"(?:(?:몸을|몸을 둥글게|바닥을|바닥에|땅을|땅에)\s+)?([가-힣ㄱ-ㅎ]{1,24})(?:\s+있는)?(?!\S)")


def _idiom(match: re.Match) -> tuple[str, ...]:
    vehicle, _, verb = match.groups()
    rules = _rules()["idioms"]
    for rule in rules:
        if vehicle in rule["vehicles"] and any(_matches(verb, stem) for stem in rule["verbs"]):
            return tuple(rule["tags"])
    # Unusual inflection or a drawn-out syllable. Restrict Kiwi to plausible vehicle + action pairs.
    if not any(vehicle.startswith(v[0]) and any(verb.startswith(s[:2] if s != "기" else "기어") or _matches(verb, s)
                                              for s in rule["verbs"])
               for rule in rules for v in rule["vehicles"]):
        return ()
    tokens = _tokens(match[0])
    if len(tokens) < 3 or tokens[0][1] not in assist_korean.NOUN_TAGS or tokens[1][0] not in _rules()["simile_particles"]:
        return ()
    stems = assist_korean._stems(tokens[2:])
    for rule in rules:
        if tokens[0][0] in rule["vehicles"] and set(stems).intersection(rule["verbs"]):
            return tuple(rule["tags"])
    return ()


# Worn things: the noun says it all. "편지 쓴" and "상처 입은" mean something else, "모자 안 쓴" the opposite.
_WORN = (r"(?P<worn>[가-힣]*(?:모자|안경|선글라스|고글|마스크|가면|헬멧|투구|왕관|티아라|베레모|비니|두건|복면|베일|면사포|후드|헤드폰|가발|갓)"
         r"(?=(?:을|를)?\s*쓴|(?:을|를)?\s*쓰고)"
         r"|(?!(?:상처|부상|화상|피해|손상|안|못)(?:을|를)?\s)[가-힣]+?(?<!에)(?=(?:을|를)?\s+(?:입은|입고|신은|신고|멘|메고)(?:\s|$)))"
         r"(?:을|를)?\s*(?:쓴|쓰고|입은|입고|신은|신고|멘|메고)(?:\s+있는|\s+채로?)?(?=\s|$)")
_SCENE_PART = re.compile(
    r"(?<!\S)(?P<flight>(?:배구공|비치볼|공)(?:이|은)?\s+(?:사이(?:에|에서|로)?\s+)?"
    r"(?:공중|하늘|네트\s*위)(?:에|에서)?\s*(?:떠\s*(?:있(?:는|음|고|다)?|오른|있는)|뜬|날아가는))(?=\s|$)"
    r"|(?<!\S)(?P<ball>공놀이(?:를)?(?:\s*하(?:는|고|며|기))?)"
    r"(?!\S)|(?<!\S)(?P<pass_ball>공(?:을)?\s*주고\s*받(?:는|고|으며|기))(?=\s|$)"
    r"|(?<!\S)(?P<umbrella>우산(?:을)?\s*(?:쓰(?:고|며|는)|쓴(?:\s+채로?)?))(?=\s|$)"
    r"|(?<!\S)" + _WORN +
    r"|(?<!\S)(?P<between>사이(?:에|에서|로)?)(?=\s|$)"
    r"|(?<!\S)(?:빗속(?:에서)?|독서하[는고])(?!\S)")


def _scene_words(text: str):
    start = 0
    for match in _SCENE_PART.finditer(text):
        if match.lastgroup == "between" and text == "사이":
            continue  # a standalone dictionary query can also mean the weapon
        if match.lastgroup == "worn":   # with the words before it: "빨간 모자 쓴 소녀" is a red hat
            yield text[start:match.end("worn")].strip(), ()
            start = match.end()
            continue
        if before := text[start:match.start()].strip():
            yield before, _SCENES.get(before, ())
        name = match[0]
        if match.lastgroup == "flight":
            # 공이 can also denote a pestle. Keep the moving object and its position together.
            tag = "volleyball (object)" if name.startswith("배구공") else "beachball" if name.startswith("비치볼") else "ball"
            place = "above the net" if "네트" in name else "in midair"
            yield name, (tag, "ball " + place + (" between them" if "사이" in name else ""))
        elif match.lastgroup == "between":
            yield name, ("between them",)
        else:
            key = {"ball": "공놀이", "pass_ball": "공을 주고받는", "umbrella": "우산 쓰고"}.get(match.lastgroup, name)
            yield name, _SCENES[key]
        start = match.end()
    if tail := text[start:].strip():
        yield tail, _SCENES.get(tail, ())


def segments(text: str):
    """Keep the rest of the wish. Two tags in an idiom are joint requirements, not alternatives."""
    start = 0
    for match in _simile().finditer(text):
        tags = _idiom(match)
        if tags:
            if before := text[start:match.start()].strip():
                yield from _scene_words(before)
            yield match[0], tags
            start = match.end()
    if tail := text[start:].strip():
        yield from _scene_words(tail)


def hints(text: str, ratings: str = "g") -> dict[str, str]:
    """Assist's sense selection. An ambiguous short word in a sentence requires POS evidence."""
    adult = bool(ratings) and set(ratings) <= {"q", "e"}
    hand = {key: value for key, value in _rules().get("slang_glossary", {}).items() if adult or key in _GENERAL}
    entries = assist_slang.load_glossary()
    tokens = []
    if text in entries and len(text) >= 2 and entries[text]["kind"] == "noun":
        # An isolated dictionary headword, including when Kiwi is not installed.
        tokens = [(text, "NNG")]
    elif any(key.endswith("-") and key[:-1] in text for key in hand) or any(
        len(key) <= 2 and key in text and (len(key) == 1 or entry["kind"] != "verb")
        and (len(key) > 1 or re.search(r"(?<![가-힣])" + re.escape(key), text))  # 슴 inside 가슴
        and any(adult or not sense.get("sexual") for sense in entry["senses"])
        for entry in entries.values() if (key := entry["key"])
    ):
        tokens = _tokens(text)
    result = dict(assist_slang.hints(text, "e" if adult else "g", hand=hand, tokens=tokens, entries=entries))
    if re.search(r"(?<!\S)개\s*같이", text):
        result["개같이"] = "intensifier or comparison depending on the action, not a request for a dog"
    return result


def literal(text: str, meanings: dict[str, str]) -> str:
    """Only a whole, single meaning may become a tag. Never write usage notes or alternatives into a prompt."""
    gloss = meanings.get(text, "")
    if not gloss:
        return ""
    if text in _rules().get("slang_glossary", {}):
        return gloss.partition(" (")[0]
    plain = re.sub(r"^\((slang|vulgar)\) ", "", gloss)
    return plain if re.fullmatch("[a-z]+( [a-z]+){0,3}", plain) else ""
