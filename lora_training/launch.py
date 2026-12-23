"""학습 프로세스의 껍데기. trainer.py 가 학습용 파이썬으로 띄운다(직접 실행하지 않는다).

    <python> launch.py <run 폴더> <sd-scripts 폴더> <deps 폴더 또는 -> anima_train_network.py [인자...]
    <python> launch.py --verify <sd-scripts 폴더> <deps 폴더 또는 -> anima_train_network.py --help

- deps 와 sd-scripts 를 sys.path 맨 앞에 넣는다. PYTHONPATH 는 윈도 포터블 파이썬(python3xx._pth)이 무시하므로 쓰지 않는다.
- run 폴더의 alive 를 2초마다 갱신하고, kill 파일이 생기면 곧바로 끝낸다. 끝나면 exit.json 을 남긴다.
  다른 프로세스가 PID 를 추측해 끄는 일이 없게 하려는 것이다.
- 정상으로 끝나면 만든 LoRA 를 job.json 의 publish_dir(ComfyUI 의 loras/<이름>)에 넣는다. 있는 파일은 덮어쓰지 않는다.
- job.json 의 open_folder 가 참이면(NAIA 와 같은 PC 에서 학습할 때만) 끝까지 간 뒤 결과 폴더를 연다. NAIA 가 꺼져 있어도 열린다.
"""
import json
import os
import runpy
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path


def write_json(path, data):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


# console.log 에 이 글이 나오면 그 준비 단계에 들어간 것이다(sd-scripts 의 출력 그대로)
MARKS = (("convert", b"Loading Qwen3 text encoder"), ("model", b"Loading Anima DiT model"),
         ("sample", b"Generating sample images at step 0"), ("train", b"steps:   0%|"))


def mark_stages(run, seen):
    """준비 단계에 들어간 때를 stages.json 에 적는다 - 진행 화면이 무엇을 하는 중인지 보여 준다."""
    if "train" in seen:
        return
    with open(run / "console.log", "rb") as source:
        text = source.read(2 << 20)
    fresh = {key: time.time() for key, mark in MARKS if key not in seen and mark in text}
    if fresh or not (run / "stages.json").exists():
        write_json(run / "stages.json", {**seen, **fresh})
        seen.update(fresh)


def watch(run):
    alive, kill = run / "alive", run / "kill"
    seen = {}
    while True:
        try:
            alive.write_text(str(time.time()), encoding="ascii")
            if kill.exists():
                write_json(run / "exit.json", {"code": 137, "killed": True, "time": time.time()})
                os._exit(137)
            mark_stages(run, seen)
        except OSError:
            pass                       # 디스크가 잠깐 막혀도 학습은 이어 간다
        time.sleep(2)


def publish(run):
    job = json.loads((run / "job.json").read_text(encoding="utf-8"))
    if not job.get("publish_dir"):
        return []
    target = Path(job["publish_dir"])
    target.mkdir(parents=True, exist_ok=True)
    done = []
    for source in sorted((run / "output").glob("*.safetensors")):
        place = target / source.name
        if not place.exists():
            partial = place.with_name(place.name + ".partial")
            shutil.copyfile(source, partial)
            os.replace(partial, place)
            done.append(place.name)
    return done


def result_dir(run):
    """결과가 있는 폴더 - ComfyUI 에 넣었으면 그 폴더, 아니면 학습기의 output."""
    job = json.loads((run / "job.json").read_text(encoding="utf-8"))
    target = Path(job["publish_dir"]) if job.get("publish_dir") else None
    return target if target and any(target.glob("*.safetensors")) else run / "output"


def open_folder(folder):
    if os.name == "nt":
        os.startfile(folder)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def open_when_done(run):
    """중지한 학습은 열지 않는다 - 번호 없는 파일은 끝까지 갔을 때만 생긴다."""
    job = json.loads((run / "job.json").read_text(encoding="utf-8"))
    if job.get("open_folder") and (run / "output" / (job["name"] + ".safetensors")).is_file():
        open_folder(result_dir(run))


def main(argv):
    verify = argv[0] == "--verify"
    run = None if verify else Path(argv[0])
    scripts, deps, name, rest = Path(argv[1]).resolve(), argv[2], argv[3], argv[4:]
    if name != "anima_train_network.py":
        raise SystemExit("anima_train_network.py 만 실행할 수 있습니다")
    front = ([] if deps == "-" else [str(Path(deps).resolve())]) + [str(scripts)]
    here = os.path.normcase(os.path.dirname(os.path.abspath(__file__)))
    sys.path[:] = front + [p for p in sys.path if os.path.normcase(os.path.abspath(p or ".")) != here]
    os.chdir(scripts)
    sys.argv = [str(scripts / name)] + rest
    if verify:
        runpy.run_path(sys.argv[0], run_name="__main__")
        return
    threading.Thread(target=watch, args=(run,), daemon=True).start()
    code, error = 1, ""
    published = []
    try:
        try:
            runpy.run_path(sys.argv[0], run_name="__main__")
            code = 0
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
            error = "" if isinstance(exc.code, (int, type(None))) else str(exc.code)
        if code == 0:
            try:
                published = publish(run)
            except OSError as exc:
                error = "LoRA 를 ComfyUI 폴더에 넣지 못했습니다: %s" % exc
    except BaseException as exc:
        error = "%s: %s" % (type(exc).__name__, exc)
        raise
    finally:
        write_json(run / "exit.json", {"code": code, "error": error, "published": published, "time": time.time()})
    if code == 0:
        try:
            open_when_done(run)
        except (OSError, ValueError) as exc:
            print("결과 폴더를 열지 못했습니다: %s" % exc, flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
