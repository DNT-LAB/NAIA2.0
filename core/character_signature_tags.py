"""캐릭터 줄의 **대표 특징** 고르기 - [주요 특징만 넣기](사용자 결정 2026-12-29 · 로컬 전용).

사전의 색 · 특징 전부 대신, 그 캐릭터를 알아보게 하는 태그만 남긴다. 문장으로 바꾸지 않는다 - 태그 낱말 그대로다.
근거 = 10장 비교(docs/character_nl_prompt_20261229 · 특징만 고른 태그가 틀린 특징이 가장 적었다).

  35% 미만은 쓰지 않는다 · 35~70% 는 눈 · 머리(색 · 길이 · 대표 모양)만, 나머지 보조 특징은 50% 부터 ·
  70% 이상은 서로 어긋나지 않으면 모두 남긴다 · 넓은 태그는 구체적인 것이 있으면 뺀다(tail + fox tail -> fox tail).

⚠️ `heterochromia` 는 색 둘이 있어도 남긴다 - 이 낱말이 없던 그림 8장은 모두 오드아이를 잃었다.
게시물 비율은 사전 항목에만 있다 - 이미 만든 줄(손으로 쓴 슬롯)은 여기로 고칠 수 없다.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Mapping

FLOOR, MIDDLE, STRONG = 35, 50, 70

# 몸매 · 나이 - 대표 특징이 아니다. 성인 부위는 카탈로그의 부품 이름(`nsfw_`)으로 뺀다.
_NOT_SIGNATURE = frozenset({
    "flat chest", "small breasts", "medium breasts", "large breasts", "huge breasts", "gigantic breasts",
    "young female", "loli", "mature female", "old woman", "old man", "mature male", "child", "aged down",
    "oppai loli", "shota", "otoko no ko", "mole on breast",
})
_COLOR = r"(?:(?:light|dark) )?(?:aqua|black|blonde|blue|brown|green|grey|orange|pink|purple|red|silver|white|yellow)"
_EYE_COLOR = re.compile(_COLOR + " eyes")
_HAIR_COLOR = re.compile(_COLOR + " hair")
# 한 묶음 안에서는 앞이 더 구체적이다.
_LENGTHS = (("absurdly long hair", "very long hair", "long hair"), ("very short hair", "short hair"), ("medium hair",))
_PATTERN_DETAILS = ("streaked hair", "gradient hair", "colored inner hair")
_PATTERNS = ("split-color hair", "two-tone hair", "multicolored hair", *_PATTERN_DETAILS)
_STYLES = ("hair bun", "twintails", "ponytail", "braid", "two side up", "one side up", "bob cut", "drill hair",
           "hime cut", "wavy hair", "straight hair", "curly hair", "messy hair", "spiked hair", "half updo")
_FRINGE = ("hair over one eye", "hair over eyes", "hair between eyes", "blunt bangs", "parted bangs", "sidelocks",
           "ahoge", "hair intakes")
_STYLE_ROOTS = ("twintails", "hair bun", "ponytail", "braid", "ahoge", "sidelocks")
# (넓은 태그, 구체적인 것의 부품). 부품이 같고 이름이 다르면 구체적인 것이다.
_BODY_ROOTS = (("animal ears", "ears"), ("tail", "tail"), ("horns", "horns"), ("wings", "wings"))
_MARK_ROOTS = ("scar", "mole")
_OTHER_EARS = frozenset({"animal ears", "pointy ears", "extra ears", "long pointy ears", "colored inner animal ears"})
_DARK_SKIN = ("very dark skin", "dark skin", "dark-skinned female", "dark-skinned male")
# (구체적인 것, 넓은 것) - 둘 다 골랐으면 넓은 것을 뺀다.
_NARROWER = (("dark elf", "elf"), ("moth antennae", "antennae"), ("long pointy ears", "pointy ears"),
             ("long beard", "beard"), ("full beard", "beard"), ("long hair between eyes", "hair between eyes"),
             ("black sclera", "colored sclera"), ("humanoid robot", "robot"), ("double bun", "hair bun"),
             ("low twin braids", "twin braids"), ("low twin braids", "braid"), ("twin braids", "braid"),
             ("two tails", "multiple tails"), ("two tails", "tail"), ("multiple tails", "tail"), ("burn scar", "scar"))
_ORDER = ("hair_style", "bangs", "hair_pattern", "ears", "horns", "tail", "wings")


@lru_cache(maxsize=1)
def _app_catalog() -> Mapping[str, tuple[str, str]]:
    """{태그: (블록, 부품)}. 부를 때마다 폴더 경로를 다시 풀면 1만 8천 명에 5초가 걸린다 - 한 번만."""
    from core.character_outfit_filter import _vocabulary

    return _vocabulary()["catalog"]


def signature_tags(shares: Mapping[str, float], gender: str = "girl", work: str = "",
                   catalog: Mapping[str, tuple[str, str]] | None = None) -> list[str]:
    """{태그: 게시물 비율} -> 대표 특징(눈 · 머리 · 나머지 차례). `catalog` 를 안 주면 앱의 부품 카탈로그."""
    if catalog is None:
        catalog = _app_catalog()

    def part(tag: str) -> str:
        return catalog.get(tag, ("", ""))[1]

    def usable(tag: str) -> bool:
        if shares[tag] < FLOOR or tag in _NOT_SIGNATURE or part(tag).startswith("nsfw_"):
            return False
        if tag.endswith(" (creature)") and tag.removesuffix(" (creature)") not in work.lower():
            return False                                    # 다른 작품의 생물 이름
        # 비인간에게 사람 머리 · `~ girl` 은 의인화 그림에서 온 값이다.
        return gender != "other" or not (part(tag).startswith("hair_") or part(tag) == "bangs"
                                         or tag.endswith((" girl", " boy", " hair")))

    ranked = sorted((tag for tag in shares if usable(tag)), key=lambda tag: -shares[tag])
    settled: set[str] = set()                               # 이미 정했다(담았거나 겨루다 졌다)

    def first(group, floor: float = FLOOR) -> str:
        return next((tag for tag in ranked if tag in group and shares[tag] >= floor), "")

    def colors(pattern: re.Pattern, paired: bool) -> list[str]:
        # 색이 여럿인데 오드아이 · 무늬 표시가 없으면 그림마다 다르게 그려진 것이다 - 가장 많은 하나만.
        pool = [tag for tag in ranked if pattern.fullmatch(tag)]
        settled.update(pool)
        return pool[:2 if paired else 1]

    hetero = first(("heterochromia",))
    lead = [hetero, *colors(_EYE_COLOR, bool(hetero)), first(("glowing eyes",))]

    longest = first(sum(_LENGTHS, ()))
    for family in _LENGTHS:
        settled.update(family)
        if longest in family:
            lead.append(next(tag for tag in family if tag in ranked))

    hair = colors(_HAIR_COLOR, bool(first(_PATTERNS)))
    split = first(("split-color hair",)) or first(("two-tone hair",))
    lead += [split or first(("multicolored hair",)), *hair, first(_PATTERN_DETAILS)]
    if split:
        settled.update(("split-color hair", "two-tone hair", "multicolored hair"))
    lead = [tag for tag in lead if tag]
    settled.update(lead)

    picked = {tag for tag in ranked if shares[tag] >= STRONG}
    style = first(_STYLES)
    picked.add(style)
    if not picked.intersection(_STYLES):
        picked.add(first(_FRINGE, MIDDLE))
    for root, kind in _BODY_ROOTS:
        picked.add(first((root,), MIDDLE))
        picked.add(first([tag for tag in ranked if part(tag) == kind and tag != root], MIDDLE))
    for root in _MARK_ROOTS:
        picked.add(first([tag for tag in ranked if part(tag) == "face_parts" and root in tag.split()], MIDDLE))
    picked.update((first(("glasses",)), first(("halo",), MIDDLE), first(("dark skin",), MIDDLE)))
    if any(tag == "tail" or tag.endswith(" tail") for tag in picked):
        picked.add(first(("multiple tails", "two tails"), MIDDLE))
        picked.add(first([tag for tag in ranked if tag.endswith(" tail")], MIDDLE))
    if "double bun" in picked:
        picked.add(first(("cone hair bun",), MIDDLE))
    if picked & {"braid", "twin braids"}:
        picked.add(first(("low twin braids",), MIDDLE) or first(("twin braids",), MIDDLE))
    for root in _STYLE_ROOTS:                               # hair bun -> cone hair bun · 넓은 태그가 안 뽑혔어도 본다
        if not (root == "hair bun" and "double bun" in picked):
            picked.add(first([tag for tag in ranked if tag.endswith(" " + root) and part(tag) == "hair_style"], MIDDLE))
    picked -= settled | {""}

    # 구체적인 것이 있으면 넓은 것을 뺀다.
    wide = {broad for narrow, broad in _NARROWER if narrow in picked}
    wide.update(root for root in _STYLE_ROOTS if any(tag.endswith(" " + root) for tag in picked))
    if any(tag.endswith(" ears") and tag not in _OTHER_EARS for tag in picked):
        wide.add("animal ears")
    wide.update(root for root in ("tail", "horns", "wings")
                if any(tag.endswith(" " + root) and tag != "head wings" for tag in picked))
    wide.update(root for root in _MARK_ROOTS if any(tag.startswith(root + " ") for tag in picked))
    if any(part(tag) == "skin_color" and tag != "colored skin" for tag in picked):
        wide.add("colored skin")
    dark = next((tag for tag in _DARK_SKIN if tag in picked), "")
    wide.update(tag for tag in _DARK_SKIN if tag != dark)
    rest = [tag for tag in ranked if tag in picked - wide]
    rest.sort(key=lambda tag: _ORDER.index(part(tag)) if part(tag) in _ORDER else len(_ORDER))
    return lead + rest


# ── 문장으로(자동완성 카드의 [Copy All (자연어 기반)] · 사용자 지시 2026-12-29) ──
# 고른 태그를 그대로 문장에 앉힌다 - 없는 뜻을 지어내지 않는다. 풀어 쓸 줄 모르는 태그는 맨 끝에 낱말로 둔다.
_PRONOUN = {"boy": "he", "other": "it"}
_ADJECTIVES = frozenset({"furry", "androgynous", "petite", "one-eyed", "hairy", "albino", "bald"})
_KINDS = frozenset({"species", "species_male", "mech"})
_KIND_TAGS = frozenset({"magical girl", "muscular male", "fat man", "giant", "tomboy"})
_HAS_KINDS = frozenset({
    "hair_style", "bangs", "hair_pattern", "face_eyes", "eye_pattern", "face_male", "face_mark", "face_parts",
    "body_nonhuman", "body_feature", "marking", "skin", "skin_color", "ears", "horns", "tail", "wings", "cloth_headwear",
    "cloth_hairacc", "cloth_accessory",
})
_HAS_WORDS = frozenset({"horns", "wings", "sclera", "lips", "fur", "halo", "skin", "eyes", "pupils", "ears", "tail", "abs", "rings"})
_SINGLE = frozenset({
    "bun", "braid", "ponytail", "cut", "updo", "tail", "ahoge", "halo", "horn", "wing", "scar", "mole", "fang", "beard",
    "goatee", "mustache", "tattoo", "mark", "streak", "ear", "nose", "tongue", "ornament", "bow", "ribbon", "hairband",
    "mask", "helmet", "ring", "head",
})
_WHERE = (("under eye", "under one eye"), ("above eye", "above one eye"), ("across eye", "across one eye"),
          ("under mouth", "under the mouth"), ("above mouth", "above the mouth"))


def _listed(items: list[str]) -> str:
    return " and ".join(items)


def _noun(tag: str) -> str:
    if tag == "third eye" or tag.startswith(("mole ", "scar ")) or tag.rsplit(" ", 1)[-1] in _SINGLE:
        for short, full in _WHERE:
            tag = tag.replace(short, full) if tag.endswith(short) else tag
        tag = re.sub(r"\bon (?=(?:face|nose|cheek|forehead|mouth|chest|shoulder)$)", "on the ", tag)
        return ("an " if tag[0] in "aeiou" else "a ") + tag
    return tag


def signature_sentence(name: str, tags: list[str], gender: str = "girl",
                       catalog: Mapping[str, tuple[str, str]] | None = None) -> str:
    """`signature_tags` 가 고른 것 -> `tenko shibuki, she has … . She has a fox tail`. 고른 것이 없으면 ''."""
    if not tags:
        return ""
    catalog = _app_catalog() if catalog is None else catalog
    left = list(tags)

    def take(*wanted: str) -> list[str]:
        found = [tag for tag in left if tag in wanted]
        left[:] = [tag for tag in left if tag not in found]
        return found

    eyes = take(*[tag for tag in left if _EYE_COLOR.fullmatch(tag)])
    glow = take("glowing eyes") if eyes else []
    eye = _listed(eyes)
    if glow:
        eye = "glowing " + eye
    hetero = take("heterochromia")
    if hetero:
        eye = "heterochromia" + (f" with {eye}" if eye else "")

    length = [tag.removesuffix(" hair") for tag in take(*sum(_LENGTHS, ()))]
    hues = [tag.removesuffix(" hair") for tag in take(*[tag for tag in left if _HAIR_COLOR.fullmatch(tag)])]
    kind = take("split-color hair", "two-tone hair", "multicolored hair")
    detail = take(*_PATTERN_DETAILS)
    if len(hues) == 1 and kind and kind != ["multicolored hair"]:
        detail, kind = kind + detail, []                    # 한 색만 알면 어느 쪽이 그 색인지 모른다
    words = [*("medium-length" if word == "medium" else word for word in length),
             *(tag.removesuffix(" hair") for tag in kind), _listed(hues)]
    hair = " ".join(word for word in words if word)
    hair = f"{hair} hair" if hair else ""
    if detail:
        hair = f"{hair} with {_listed(detail)}" if hair else _listed(detail)

    tails = [tag for tag in left if tag.endswith(" tail")]
    many = [tag for tag in left if tag in ("two tails", "multiple tails")]
    if len(tails) == 1 and many:                            # multiple tails + fox tail -> multiple fox tails
        take(many[0], tails[0])
        many = [f"{many[0].split()[0]} {tails[0]}s"]
    else:
        many = []

    has, is_a, loose = [], [], []
    for tag in left:
        part = catalog.get(tag, ("", ""))[1]
        if "(" in tag:
            loose.append(tag)
        elif tag == "glasses":
            is_a.append("wears glasses")
        elif tag in _ADJECTIVES:
            is_a.append(f"is {tag}")
        elif part in _KINDS or tag in _KIND_TAGS:
            is_a.append(f"is {'an' if tag[0] in 'aeiou' else 'a'} {tag}")
        elif part in _HAS_KINDS or tag.rsplit(" ", 1)[-1] in _HAS_WORDS:
            has.append(_noun(tag))
        else:
            loose.append(tag)
    has += many

    clauses = []
    if eye and hair and not hetero:
        first_clause = f"{eye} with {hair}"
    else:
        first_clause = hair or eye
        if eye and hair:
            clauses.append(f"has {eye}")
    if first_clause and hair and not detail and has:
        first_clause += f" and {has.pop(0)}"
    if first_clause:
        clauses.append(f"has {first_clause}")
    clauses += [f"has {_listed(has[at:at + 2])}" for at in range(0, len(has), 2)]
    clauses += is_a
    who = _PRONOUN.get(gender, "she")
    lines = [f"{who if not at else who.capitalize()} {clause}" for at, clause in enumerate(clauses)]
    return f"{name}, " + ". ".join([*lines, *loose])
