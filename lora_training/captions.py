"""NAIA 가 만든 그림에서 학습용 캡션을 만든다. NAIA 폴더 안에서만 돈다(core/lora_trainer 의 태그 정제를 쓴다).

    python lora_training/captions.py <그림 폴더> <새 폴더> [--trigger 단어] [--dry]

그림에 적힌 프롬프트에서 Danbooru 일반 태그만 남긴다(작가 · 화질 · 캐릭터 이름 · 가중치는 뺀다). 그림과 .txt 를 새 폴더에 만들고
원본은 읽기만 한다. 같은 이름의 .txt 가 이미 있으면 그것을 그대로 쓴다. 결과는 표준 출력에 JSON 하나.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import agent_runtime  # noqa: E402

agent_runtime.prepare(ROOT)            # 포터블의 파이썬에는 패키지가 없다 - 앱이 깐 폴더를 붙인다

from core.lora_trainer import contract  # noqa: E402

IMAGES = {".png", ".jpg", ".jpeg", ".webp"}


def build(source, target, trigger="", dry=False):
    source, target = Path(source), Path(target)
    images = sorted(p for p in source.iterdir() if p.is_file() and p.suffix.lower() in IMAGES)
    if not images:
        raise ValueError(f"그림이 없습니다: {source}")
    if not dry and target.exists() and any(target.iterdir()):
        raise ValueError(f"새 폴더가 비어 있지 않습니다: {target}")
    stems = [p.stem.lower() for p in images]
    twice = sorted({p.name for p in images if stems.count(p.stem.lower()) > 1})
    if twice:
        raise ValueError(f"이름이 같고 확장자만 다른 그림이 있습니다: {', '.join(twice[:6])}")
    made, failed = [], []
    for image in images:
        ready = image.with_suffix(".txt")
        try:
            text = ready.read_text(encoding="utf-8-sig").strip() if ready.is_file() else contract.from_image(image.read_bytes())["caption"]
            if not text:
                raise contract.CaptionError("남은 태그가 없습니다.")
        except (contract.CaptionError, UnicodeDecodeError) as exc:
            failed.append({"file": image.name, "reason": str(exc)})
            continue
        made.append((image, f"{trigger}, {text}" if trigger else text))
    if not dry and not failed:                    # 하나라도 못 만들면 반쪽 폴더를 남기지 않는다
        target.mkdir(parents=True, exist_ok=True)
        for image, text in made:
            (target / image.name).write_bytes(image.read_bytes())
            (target / f"{image.stem}.txt").write_text(text, encoding="utf-8", newline="\n")
    return {"ok": not failed, "written": 0 if dry or failed else len(made), "failed": failed,
            "folder": str(target), "samples": [{"file": image.name, "caption": text} for image, text in made[:5]]}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source")
    p.add_argument("target")
    p.add_argument("--trigger", default="")
    p.add_argument("--dry", action="store_true")
    a = p.parse_args()
    try:
        result = build(a.source, a.target, a.trigger, a.dry)
    except (OSError, ValueError) as exc:
        result = {"ok": False, "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result["ok"] else 1)
