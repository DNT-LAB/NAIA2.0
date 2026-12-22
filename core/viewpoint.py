"""Viewpoint -> weighted composition tags: the app's viewpoint window for code that has no browser.

A port of app/web/remote/js/features/viewpointWeights.mjs and viewpointGaze.mjs. Those files are the source: the reasons
behind every number are written there. When they change, change this one too; tools/test_agent_extras.py compares both
over a grid of viewpoints and fails on any difference.
"""
from __future__ import annotations

import math
from typing import Any

VERSION = "viewpoint-v13"
MIN_RADIUS, MAX_RADIUS = 2.4, 7.0
MIN_WEIGHT, MAX_WEIGHT = 0.2, 1.5
WIDE_GAIN = WIDE_MAX = 2.0   # high angles and `from side`

EXTRAS = {"dutch angle": "기울임", "perspective": "원근감", "foreshortening": "역동감",
          "upside-down": "뒤집기", "sideways": "90도", "pov": "1인칭(POV)"}
# One of each line, as in the window.
GAZE = {
    "direction": {"looking ahead": "앞", "looking up": "위", "looking down": "아래", "looking to the side": "옆",
                  "looking away": "외면", "looking back": "뒤돌아봄", "looking afar": "먼 곳", "sideways glance": "곁눈질"},
    "target": {"looking at viewer": "관객(카메라)", "eye contact": "눈 맞춤", "looking at another": "다른 사람",
               "looking at self": "자기 자신", "looking at mirror": "거울", "looking at object": "물건", "looking at phone": "휴대폰"},
    "body": {"looking at breasts": "가슴", "looking at ass": "엉덩이", "looking at belly": "배", "looking at penis": "성기(남)",
             "looking at pussy": "성기(여)", "looking at bulge": "불룩한 곳", "looking at anus": "항문"},
}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _weight(value: float, most: float = MAX_WEIGHT) -> float:
    """In steps of 0.05; 0 (no tag) below 0.2."""
    weight = math.floor(min(abs(value), most) * 20 + 0.5) / 20
    return 0.0 if weight < MIN_WEIGHT - 1e-9 else math.copysign(weight, value)


def convert(rear: bool, yaw: float, pitch: float, radius: float) -> dict[str, Any]:
    """yaw -90..90 within the front or rear half, pitch -90 (below) .. 90 (above), radius 2.4 (near) .. 7 (far)."""
    yaw, pitch, radius = _clamp(yaw, -90, 90), _clamp(pitch, -90, 90), _clamp(radius, MIN_RADIUS, MAX_RADIUS)
    around, tags = abs(yaw), []

    def add(tag: str, value: float, most: float = MAX_WEIGHT) -> None:
        if weight := _weight(value, most):
            tags.append((tag, weight))

    facing = _clamp((90 - around) / 75, 0, 1)
    quarter = 0 if around <= 15 else (around - 15) / 30 if around <= 45 else (90 - around) / 45
    side = max(0.0, 2 * (around / 90) - 1)
    if rear:
        behind = (1 if around <= 15 else 1 - ((around - 15) / 30) / 3 if around <= 45
                  else 2 / 3 if around <= 70 else (2 / 3) * (90 - around) / 20)
        add("rear view, from behind", 1.5 * behind)
        add("looking away", behind)
        add("looking at viewer", -1.3 * behind)
    else:
        add("from behind", -0.65 * facing * math.cos(math.radians(pitch)))
    add("three-quarter view", quarter)
    add("from side", WIDE_GAIN * side, WIDE_MAX)
    add("side view", side)
    up = 1 if pitch <= 0 else pitch / 90 if pitch <= 45 else min(1, 0.5 + ((pitch - 45) / 25) * 0.5)
    level = _clamp((abs(pitch) - 15) / 15, 0, 1)
    for center, tag in ((-90, "worm's-eye view"), (-45, "low-angle view"), (45, "high-angle view"), (90, "bird's-eye view")):
        share = level * up * max(0, 1 - abs(pitch - center) / 45)
        add(tag, WIDE_GAIN * share, WIDE_MAX) if center > 0 else add(tag, share)
    add("from above", WIDE_GAIN * level * up * _clamp(pitch / 45, 0, 1) * 0.5, WIDE_MAX)
    add("from below", level * _clamp(-pitch / 45, 0, 1) * 0.5)
    depth = (radius - 4) / (1.6 if radius < 4 else 3)
    near, far = max(0.0, -depth), max(0.0, depth)
    add("close-up", near)
    add("wide shot", far)
    add("wide shot", -0.75 * near)
    add("close-up", -0.75 * far)
    return {"tags": tags, "summary": summarize(rear, yaw, pitch, radius)}


def summarize(rear: bool, yaw: float, pitch: float, radius: float) -> str:
    around, tilt = abs(yaw), abs(pitch)
    names = ("뒷모습", "뒤 3/4", "옆(뒤)") if rear else ("정면", "3/4", "옆")
    horizontal = names[0 if around < 15 else 1 if around < 67.5 else 2]
    if tilt < 20:
        vertical = "수평"
    else:
        steps = ("약한 부감", "부감", "바로 위(한계)") if pitch > 0 else ("약한 앙각", "앙각", "발아래")
        vertical = steps[0 if tilt < 45 else 1 if tilt < 80 else 2]
    framing = "근접" if radius < 3.2 else "원경(약함)" if radius > 5.5 else "중간"
    return f"{horizontal} · {vertical} · {framing}"


def format_tags(tags: list[tuple[str, float]], mode: str) -> str:
    """NAI writes `0.65::tag ::`; the others `(tag:0.65)`, which has no negative weight, so suppressed tags are left out."""
    nai = mode.upper() == "NAI"
    return ", ".join(tag if weight == 1 else f"{weight:g}::{tag} ::" if nai else f"({tag}:{weight:g})"
                     for tag, weight in tags if nai or weight > 0)


def split_azimuth(azimuth: float) -> tuple[bool, float]:
    """0 = front, 90 = side, 180 = straight behind -> (rear half, yaw within it)."""
    angle = ((azimuth + 180) % 360 + 360) % 360 - 180
    angle = 180.0 if angle == -180 else angle
    if abs(angle) <= 90:
        return False, angle
    return True, math.copysign(180 - abs(angle), angle)
