"""Anima LoRA 학습기 - 점검 · 설치 · 학습 · NAIA 가 연결할 학습 서버. 파이썬 3.10+ 기본 기능만 쓴다.

    python trainer.py check    --comfy <ComfyUI 폴더>            # 아무것도 바꾸지 않는다
    python trainer.py setup    --comfy <ComfyUI 폴더> [--download-models]
    python trainer.py selftest                                   # 만들어 낸 그림 4장으로 10스텝 - GPU 를 쓴다
    python trainer.py serve                                      # NAIA 가 연결하는 주소(기본 127.0.0.1:7299)
    python trainer.py train    --name <이름> --images <그림+txt 폴더>
    python trainer.py jobs | job <이름> | stop <이름>
    python trainer.py link     --ssh <사용자@서버>               # NAIA 가 있는 PC 에서: 원격 학습기에 연결
    python trainer.py open                                       # 진행 화면을 브라우저로 연다

모든 것은 한 폴더(home, 기본 ~/naia-lora-trainer)에만 만든다. ComfyUI 의 파이썬 패키지는 바꾸지 않는다.
결과는 표준 출력에 JSON 하나로 나온다. 순서와 갈림길은 GUIDE.txt, 손으로 하는 법은 MANUAL.txt.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

VERSION = "0.4.1"                                   # NAIA 가 이 번호를 보고 설치된 학습기를 새 판으로 바꾼다(refresh)
SERVICE = "naia-lora-trainer"
PORT = 7299
KIT = ("trainer.py", "launch.py", "monitor.html", "requirements_lock.txt", "GUIDE.txt", "MANUAL.txt")
SCRIPT = "anima_train_network.py"
SD_COMMIT = "88ff6b5391e89822d0463df8769591273d0d28b1"
SD_URL = "https://codeload.github.com/kohya-ss/sd-scripts/zip/" + SD_COMMIT
SD_SHA256 = "1b5226307ea8d42148e05dd804c33b8d46f2897be596e55ae59e966060a34302"
MODULES = ("accelerate", "bitsandbytes", "cv2", "diffusers", "einops", "ftfy", "huggingface_hub", "imagesize", "rich",
           "safetensors", "sentencepiece", "tokenizers", "toml", "transformers", "voluptuous")
MODELS = {
    # 학습 바탕은 Base 다. Turbo 나 섞은 모델로 학습하지 않는다 - 만든 LoRA 는 Turbo 에도 붙는다.
    "unet": {"dir": "diffusion_models", "file": "anima-base-v1.0.safetensors", "size": 4182218328,
             "sha256": "bd43b7cffe1ed1153d9c41e7beb2f18cb1273eafbaa3af3edd6a173dc90a006e",
             "url": "https://huggingface.co/circlestone-labs/Anima/resolve/f973fc41ec7545364ac9776c2440285f43ff2a30/"
                    "split_files/diffusion_models/anima-base-v1.0.safetensors", "license": "CircleStone (비상업)"},
    "text_encoder": {"dir": "text_encoders", "file": "qwen_3_06b_base.safetensors", "size": 1192135096,
                     "sha256": "cd2a512003e2f9f3cd3c32a9c3573f820bb28c940f73c57b1ddaa983d9223eba",
                     "url": "https://huggingface.co/circlestone-labs/Anima/resolve/f973fc41ec7545364ac9776c2440285f43ff2a30/"
                            "split_files/text_encoders/qwen_3_06b_base.safetensors", "license": "Apache-2.0"},
    "vae": {"dir": "vae", "file": "qwen_image_vae.safetensors", "size": 253806246,
            "sha256": "a70580f0213e67967ee9c95f05bb400e8fb08307e017a924bf3441223e023d1f",
            "url": "https://huggingface.co/Comfy-Org/Qwen-Image_ComfyUI/resolve/7beb7b647f04469fbe64ba8adc2bb0d7e5e9f73f/"
                   "split_files/vae/qwen_image_vae.safetensors", "license": "Apache-2.0"},
}
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
FILE = re.compile(r"[^\\/:*?\"<>|\x00-\x1f]{1,180}\.(png|jpg|jpeg|webp|txt)", re.IGNORECASE)
IMAGES = {".png", ".jpg", ".jpeg", ".webp"}
MAX_FILE = 64 * 1024 * 1024
MAX_IMAGES = 500
DEFAULTS = {"epochs": 12, "repeats": 5, "batch": 2, "learning_rate": 5e-5, "dim": 16, "alpha": 8, "save_every": 1, "seed": 42, "memory": "auto"}
LIMITS = {"epochs": (1, 30), "repeats": (1, 20), "batch": (1, 8), "dim": (1, 128), "alpha": (1, 128), "save_every": (1, 30), "seed": (0, 2 ** 32 - 1)}
LEARNING_RATE = (1e-6, 1e-3)
# 잰 값(RTX 4090 · Linux · 1024 · 배치 2): 절약 약 8.4GB, 빠름 20.2~22.7GB. 배치 3 이상은 재지 않았다 - 시작은 막지 않고 자동이면 절약으로 돈다
NEED_MB = {"save": 9500, "fast": 23000}
QUIET_SEC = 120
# 에폭마다 뽑는 예시 그림(학습 바탕인 Base 로 그린다). 씨앗과 크기를 고정해야 에폭끼리 견줄 수 있다
SAMPLE = {"width": 832, "height": 1216, "sample_steps": 24, "scale": 4.0, "seed": 42,
          "negative_prompt": "worst quality, low quality, blurry, jpeg artifacts, text, watermark"}
SAMPLE_NAME = re.compile(r"_(e?)(\d{6})_\d{2}_\d+(?:_\d+)?\.png")
IDLE_SEC = 600                   # --auto-off: 아무도 부르지 않으면 끄는 시간
AFTER_JOB_SEC = 60               # 학습이 끝난 뒤에는 이만큼만 더 기다린다
SSH_HOST = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@-]{0,200}")      # - 로 시작하면 ssh 옵션이 된다
REMOTE_PATH = re.compile(r"[A-Za-z0-9_./~+-]{1,300}")
DROP_ENV = ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE", "VIRTUAL_ENV", "PIP_TARGET", "PIP_PREFIX", "PIP_USER")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class TrainerError(Exception):
    def __init__(self, code, message, status=422):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


# ---- 파일 ----

def default_home():
    here = Path(__file__).resolve().parent
    if (here / "trainer.json").is_file():
        return here
    return Path(os.environ.get("NAIA_LORA_HOME") or Path.home() / "naia-lora-trainer")


def read_json(path, fallback=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback


def write_json(path, data, private=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
    # 토큰이 든 파일은 만들 때부터 본인만 읽게 한다(리눅스 · 맥). 윈도는 사용자 폴더의 권한을 따른다
    with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600 if private else 0o644), "w", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2)
    os.replace(temporary, path)


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        while chunk := source.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def note(text):
    try:
        print(text, file=sys.stderr, flush=True)
    except OSError:
        pass                       # SSH 가 끊겨 들을 곳이 없어도 하던 일은 계속한다


class Progress:
    """설치 진행 기록(setup --progress <폴더>). NAIA 가 state.json 을 읽고, 폴더에 cancel 파일을 만들면 멈춘다. 폴더가 없으면 아무 일도 하지 않는다."""

    def __init__(self, folder=None):
        self.folder, self.lock, self.over = Path(folder) if folder else None, threading.Lock(), threading.Event()
        self.data = {"state": "running", "stage": "check", "done": 0, "total": 0, "error": ""}
        if self.folder:
            self.write()
            threading.Thread(target=self.beat, daemon=True).start()

    def write(self, **changes):
        if not self.folder:
            return
        with self.lock:
            self.data.update(changes)
            try:
                write_json(self.folder / "state.json", {**self.data, "beat": time.time()})
            except OSError as exc:                     # 누가 읽는 순간일 수 있다 - 다음 번에 다시 적는다
                note(f"진행 기록을 쓰지 못했습니다: {exc}")

    def beat(self):
        while not self.over.wait(2):
            self.write()

    def end(self, state, error=""):
        self.over.set()
        for _ in range(20):                            # 마지막 기록은 꼭 남아야 한다
            self.write(state=state, error=error)
            if not self.folder or (read_json(self.folder / "state.json") or {}).get("state") == state:
                return
            time.sleep(0.1)

    def stage(self, key):
        self.check()
        self.write(stage=key, done=0, total=0)

    def count(self, done, total):
        self.check()
        self.data.update(done=done, total=total)       # 파일에는 beat 가 2초마다 적는다

    def check(self):
        if self.folder and (self.folder / "cancel").exists():
            raise TrainerError("canceled", "설치를 중단했습니다.")


PROGRESS = Progress()


def run_watched(command, seconds=None, **options):
    """subprocess.run 과 같다. 기다리는 동안 [설치 중단] 을 보고, 그러면 이 자식만 끝낸다."""
    process, end = subprocess.Popen(command, **options), time.monotonic() + (seconds or 10 ** 9)
    while True:
        try:
            out, err = process.communicate(timeout=0.5)
            return subprocess.CompletedProcess(command, process.returncode, out, err)
        except subprocess.TimeoutExpired:
            try:
                PROGRESS.check()
                if time.monotonic() > end:
                    raise TrainerError("timeout", "제때 끝나지 않아 멈췄습니다.")
            except TrainerError:
                process.kill()
                process.communicate()
                raise


def clean_env():
    env = {key: value for key, value in os.environ.items() if key not in DROP_ENV}
    env.update(PYTHONUTF8="1", OMP_NUM_THREADS="2", TOKENIZERS_PARALLELISM="false")
    return env


# ---- 점검 ----

PROBE = r"""
import importlib.util as u, json, sys
out = {"python": "%d.%d" % sys.version_info[:2], "have": [m for m in ("numpy", "PIL", "torchvision", "pip") if u.find_spec(m)]}
try:
    import torch
    out.update(torch=torch.__version__, cuda=torch.version.cuda, cuda_ok=torch.cuda.is_available())
    if out["cuda_ok"]:
        out["bf16"] = torch.cuda.is_bf16_supported()
except Exception as exc:
    out["torch_error"] = "%s: %s" % (type(exc).__name__, exc)
print("NAIA_PROBE" + json.dumps(out))
"""


def probe_python(python):
    try:
        done = subprocess.run([str(python), "-X", "utf8", "-c", PROBE], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=120, env=clean_env(), creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"error": str(exc)}
    line = next((row for row in done.stdout.splitlines() if row.startswith("NAIA_PROBE")), "")
    return json.loads(line[10:]) if line else {"error": (done.stderr or done.stdout)[-400:]}


def gpu_info():
    """[{name, total_mb, free_mb, driver}] - nvidia-smi 가 없으면 빈 목록."""
    try:
        done = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,memory.free,driver_version", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return []
    rows = []
    for line in done.stdout.splitlines() if done.returncode == 0 else []:
        cells = [cell.strip() for cell in line.split(",")]
        if len(cells) == 4 and cells[1].isdigit() and cells[2].isdigit():
            rows.append({"name": cells[0], "total_mb": int(cells[1]), "free_mb": int(cells[2]), "driver": cells[3]})
    return rows


def python_of(comfy):
    """ComfyUI 폴더 옆의 파이썬. conda 처럼 밖에 있으면 None - --python 으로 받는다."""
    comfy = Path(comfy)
    for place in (comfy.parent / "python_embeded" / "python.exe", *(folder / env / tail for folder in (comfy, comfy.parent) for env in (".venv", "venv")
                                                                  for tail in ("Scripts/python.exe", "bin/python"))):
        if place.is_file():
            return place
    return None


def find_model(spec, folders):
    for folder in folders:
        for place in (Path(folder) / spec["dir"] / spec["file"], Path(folder) / spec["file"]):
            if place.is_file() and place.stat().st_size == spec["size"]:
                return place
        for place in Path(folder).rglob(spec["file"]) if Path(folder).is_dir() else ():
            if place.stat().st_size == spec["size"]:
                return place
    return None


def left_bytes(keys, home):
    """없는 모델을 받는 데 더 필요한 자리. 받다 만 파일(.partial)은 이미 자리를 차지하고 있다."""
    left = 0
    for key in keys:
        spec = MODELS[key]
        partial = home / "models" / spec["dir"] / (spec["file"] + ".partial")
        have = partial.stat().st_size if partial.is_file() else 0
        left += spec["size"] - (have if have <= spec["size"] else 0)
    return left


def absolute(place):
    """서버와 학습은 다른 폴더에서 돈다. 링크는 풀지 않는다 - 풀면 venv 를 놓친다."""
    return os.path.abspath(os.path.expanduser(place)) if place else ""


def resolve(options, home):
    """옵션 + 지난 설정에서 쓸 것을 정한다."""
    saved = read_json(home / "trainer.json", {}) or {}
    comfy = Path(absolute(options.comfy)) if options.comfy else None
    if comfy and not (comfy / "main.py").is_file() and (comfy / "ComfyUI" / "main.py").is_file():
        comfy = comfy / "ComfyUI"                     # 포터블의 바깥 폴더를 준 경우
    if comfy and not (comfy / "main.py").is_file():
        raise TrainerError("comfy_not_found", f"ComfyUI 폴더가 아닙니다(main.py 없음): {comfy}")
    python = options.python or (comfy and python_of(comfy)) or saved.get("python")
    folders = [Path(absolute(p)) for p in options.models or ()] + ([comfy / "models"] if comfy else []) + [home / "models"]
    models = {key: find_model(spec, folders) or (Path(saved["models"][key]) if Path(saved.get("models", {}).get(key, "-")).is_file() else None)
              for key, spec in MODELS.items()}
    loras = options.loras or (comfy and comfy / "models" / "loras") or saved.get("loras_dir")
    kept = saved.get("sd_scripts") if saved.get("own_env") else None      # 전에 쓰던 것이 지워졌으면 새로 받는다
    scripts = options.sd_scripts or (kept if kept and (Path(kept) / SCRIPT).is_file() else None)
    return {"python": absolute(str(python) if Path(absolute(str(python))).is_file() else shutil.which(str(python)) or str(python)) if python else "", "models": {k: str(v) if v else "" for k, v in models.items()},
            "loras_dir": absolute(loras), "own_env": bool(scripts),
            "sd_scripts": absolute(scripts) if scripts else str(home / "sd-scripts"),
            "comfy_urls": options.comfy_url or saved.get("comfy_urls") or [], "saved": saved}


def check(options, home):
    rows = []

    def row(key, level, text, fix=""):
        rows.append({"id": key, "level": level, "text": text, **({"fix": fix} if fix else {})})

    want = resolve(options, home)
    if not want["python"]:
        row("python", "fail", "학습에 쓸 파이썬을 찾지 못했습니다.", "torch 가 깔린 파이썬(보통 ComfyUI 를 켜는 그 파이썬)을 --python 으로 주세요.")
        found = {}
    else:
        found = probe_python(want["python"])
        if found.get("error") or found.get("torch_error"):
            row("python", "fail", f"파이썬 또는 torch 를 실행하지 못했습니다: {found.get('error') or found['torch_error']}",
                "ComfyUI 를 켜는 파이썬이 맞는지 확인하세요.")
        else:
            level = "pass" if tuple(map(int, found["python"].split("."))) >= (3, 10) else "fail"
            row("python", level, f"Python {found['python']} · torch {found['torch']} · {want['python']}", "" if level == "pass" else "3.10 이상이 필요합니다.")
            missing = {"numpy", "PIL", "torchvision"} | (set() if want["own_env"] else {"pip"})
            missing -= set(found["have"])
            if missing:
                row("packages", "fail", f"이 파이썬에 없는 것: {', '.join(sorted(missing))}", "ComfyUI 를 켜는 파이썬을 쓰세요.")
            if not found.get("cuda_ok"):
                row("cuda", "fail", "torch 가 GPU 를 쓰지 못합니다.", "NVIDIA 드라이버와 CUDA 용 torch 를 확인하세요.")
            elif not found.get("bf16"):
                row("cuda", "fail", "이 GPU 는 bf16 을 쓰지 못합니다.", "RTX 30 계열 이상이 필요합니다.")
    gpus = gpu_info()
    if not gpus:
        row("gpu", "fail", "NVIDIA GPU 를 찾지 못했습니다(nvidia-smi).", "NVIDIA GPU 가 있는 컴퓨터에서 실행하세요.")
    else:
        gpu = gpus[0]
        text = f"{gpu['name']} · 전체 {gpu['total_mb'] / 1024:.0f}GB · 지금 비어 있는 것 {gpu['free_mb'] / 1024:.1f}GB"
        if gpu["total_mb"] < NEED_MB["save"]:
            row("gpu", "fail", text, "학습에는 비어 있는 메모리가 약 9.5GB 필요합니다.")
        elif gpu["total_mb"] < 15000:
            row("gpu", "warn", text, "절약 설정이 약 8.4GB 를 씁니다. 12GB 이하 카드에서는 아직 시험하지 못했습니다.")
        else:
            row("gpu", "pass", text)
        if len(gpus) > 1:
            row("gpus", "warn", f"GPU {len(gpus)}개 중 첫 번째만 씁니다.")
    missing = [key for key, place in want["models"].items() if not place]
    size = left_bytes(missing, home) / 1024 ** 3
    if missing:
        row("models", "warn", f"없는 모델: {', '.join(MODELS[key]['file'] for key in missing)}",
            f"다른 곳에 있으면 --models 로 폴더를 주세요. 받으려면 setup --download-models (약 {size:.1f}GB).")
    else:
        row("models", "pass", "학습에 쓸 모델 세 개를 모두 찾았습니다.")
    if not want["loras_dir"]:
        row("loras", "warn", "완성된 LoRA 를 넣을 폴더가 없습니다.", "ComfyUI 의 models/loras 폴더를 --loras 로 주세요.")
    probe = home
    while not probe.exists():
        probe = probe.parent
    free = shutil.disk_usage(probe).free / 1024 ** 3
    need = 4 + size
    row("disk", "pass" if free > need else "fail", f"{probe} 에 {free:.0f}GB 비어 있습니다(약 {need:.0f}GB 필요).", "" if free > need else "--home 으로 다른 드라이브를 주세요.")
    ready = installed(home)
    row("install", "pass" if ready else "warn", "학습 프로그램이 설치돼 있습니다." if ready else "학습 프로그램을 아직 설치하지 않았습니다.", "" if ready else "trainer.py setup")
    return {"ok": not any(r["level"] == "fail" for r in rows), "home": str(home), "checks": rows, "found": {k: want[k] for k in ("python", "models", "loras_dir", "sd_scripts")}}


# ---- 설치 ----

def installed(home):
    config = read_json(home / "trainer.json", {}) or {}
    return bool(config.get("verified")) and (Path(config["sd_scripts"]) / SCRIPT).is_file() and all(Path(p).is_file() for p in config["models"].values())


def swap(partial, final):
    """다 만든 것만 제자리에 끼운다 - 실패하면 전에 있던 것이 그대로 남는다."""
    old = final.with_name(final.name + ".old")
    if old.exists():
        shutil.rmtree(old, ignore_errors=True) if final.exists() else os.replace(old, final)
    if final.exists():
        os.replace(final, old)
    try:
        os.replace(partial, final)
    except OSError:
        if old.exists() and not final.exists():
            os.replace(old, final)
        raise
    shutil.rmtree(old, ignore_errors=True)


def download(url, place, size=0, sha256=""):
    """이어 받는다(.partial). 다 받은 뒤 해시가 맞아야 제자리에 둔다."""
    place.parent.mkdir(parents=True, exist_ok=True)
    partial = place.with_name(place.name + ".partial")
    have = partial.stat().st_size if partial.exists() else 0
    if size and have > size:
        partial.unlink()
        have = 0
    if not size or have < size:
        request = urllib.request.Request(url, headers={"User-Agent": "lora-trainer-setup", **({"Range": f"bytes={have}-"} if have else {})})
        with urllib.request.urlopen(request, timeout=60) as response:
            fresh = not have or response.status != 206
            done, said = 0 if fresh else have, time.monotonic()
            with open(partial, "wb" if fresh else "ab") as out:
                while chunk := response.read(1 << 20):
                    out.write(chunk)
                    done += len(chunk)
                    PROGRESS.count(done, size)
                    if time.monotonic() - said > 10:
                        said = time.monotonic()
                        note(f"  {place.name}: {done / 1024 ** 2:.0f}MB" + (f" / {size / 1024 ** 2:.0f}MB" if size else ""))
    got = sha256_of(partial)
    if got != sha256:
        partial.unlink()
        raise TrainerError("bad_download", f"받은 파일이 다릅니다(지웠습니다): {place.name}")
    os.replace(partial, place)


def unpack_scripts(home):
    archive, partial = home / "sd-scripts.zip", home / "sd-scripts.partial"
    note("kohya sd-scripts 를 받습니다.")
    download(SD_URL, archive, sha256=SD_SHA256)
    shutil.rmtree(partial, ignore_errors=True)
    with zipfile.ZipFile(archive) as source:
        for item in source.infolist():
            parts = item.filename.split("/")[1:]              # 맨 앞 sd-scripts-<커밋>/ 을 뗀다
            if item.is_dir() or not parts:
                continue
            if ".." in parts or any(":" in part or "\\" in part for part in parts):
                raise TrainerError("bad_archive", f"압축 안 경로가 이상합니다: {item.filename}")
            place = partial.joinpath(*parts)
            place.parent.mkdir(parents=True, exist_ok=True)
            with source.open(item) as src, open(place, "wb") as out:
                shutil.copyfileobj(src, out)
    (partial / ".commit").write_text(SD_COMMIT, encoding="ascii")
    swap(partial, home / "sd-scripts")
    archive.unlink()


def install_deps(home, python, version):
    partial = home / "deps.partial"
    shutil.rmtree(partial, ignore_errors=True)
    note("학습 패키지를 설치합니다(ComfyUI 의 패키지는 바꾸지 않습니다).")
    done = run_watched([python, "-X", "utf8", "-m", "pip", "install", "--no-deps", "--only-binary=:all:", "--no-input", "--disable-pip-version-check",
                           "--target", str(partial), "-r", str(home / "requirements_lock.txt")], stdout=sys.stderr, env=clean_env(), creationflags=NO_WINDOW)
    if done.returncode:
        raise TrainerError("pip_failed", "패키지 설치에 실패했습니다. 위의 pip 출력을 확인하세요.")
    write_json(partial / ".receipt.json", {"python": version, "lock": sha256_of(home / "requirements_lock.txt")})
    swap(partial, home / "deps")


def verify(config):
    """GPU 를 쓰지 않고 학습 스크립트가 켜지는지(패키지가 다 있는지) 본다."""
    done = run_watched([config["python"], "-X", "utf8", str(Path(config["home"]) / "launch.py"), "--verify", config["sd_scripts"], config["deps"] or "-", SCRIPT, "--help"], 300,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=clean_env(), creationflags=NO_WINDOW)
    if done.returncode or "--run_control" not in done.stdout:
        raise TrainerError("verify_failed", "학습 스크립트가 켜지지 않습니다:\n" + (done.stderr or done.stdout)[-1500:])


def setup_reported(options, home):
    """setup + 진행 기록. 어떻게 끝나든 state.json 에 남긴다."""
    global PROGRESS
    PROGRESS = Progress(getattr(options, "progress", None))
    try:
        result = setup(options, home)
    except TrainerError as exc:
        PROGRESS.end("canceled" if exc.code == "canceled" else "failed", exc.message)
        raise
    except Exception as exc:
        PROGRESS.end("failed", f"{type(exc).__name__}: {exc}")
        raise
    PROGRESS.end("done")
    return result


def setup(options, home):
    report = check(options, home)
    blocked = [row for row in report["checks"] if row["level"] == "fail"]
    if blocked:
        raise TrainerError("check_failed", " / ".join(f"{row['text']} {row.get('fix', '')}".strip() for row in blocked))
    want = resolve(options, home)
    saved = want.pop("saved")
    missing = [key for key, place in want["models"].items() if not place]
    if missing and not options.download_models:
        raise TrainerError("models_missing", "모델이 없습니다: " + ", ".join(
            f"{MODELS[key]['file']} ({MODELS[key]['size'] / 1024 ** 3:.1f}GB, {MODELS[key]['license']})" for key in missing)
            + ". 있는 폴더를 --models 로 주거나, 사용자에게 묻고 --download-models 를 붙이세요.")
    mark = home / ".naia-lora-trainer"                # 이 표식이 있는 폴더의 sd-scripts · deps 만 갈아 끼운다
    theirs = [name for name in ("sd-scripts", "deps") for name in (name, name + ".old", name + ".partial") if (home / name).exists()]
    if theirs and not mark.is_file() and not (home / "trainer.json").is_file():
        raise TrainerError("home_in_use", f"{home} 에 학습기가 만들지 않은 {theirs[0]} 폴더가 있습니다. --home 으로 빈 폴더를 주세요.")
    home.mkdir(parents=True, exist_ok=True)
    mark.touch()
    with locked(home / "setup.lock", 0, "이 폴더에 다른 설치가 진행 중입니다."):
        # 잠그기 전에 읽은 것은 다른 설치가 바꿨을 수 있다 - 연결 키를 새로 만들어 덮으면 이어 둔 NAIA 가 끊긴다
        return install(options, home, want, read_json(home / "trainer.json", {}) or saved, missing)


def install(options, home, want, saved, missing):
    here = Path(__file__).resolve().parent
    if here != home.resolve():
        for name in KIT:                              # NAIA 를 지우거나 업데이트해도 학습기는 남는다
            if (here / name).is_file():
                shutil.copyfile(here / name, home / name)
    config = {**want, "home": str(home.resolve()), "deps": "" if want["own_env"] else str(home.resolve() / "deps"),
              "host": options.host or saved.get("host") or "127.0.0.1", "port": options.port or saved.get("port") or PORT,
              "token": saved.get("token") or secrets.token_urlsafe(24), "verified": False}
    if want["own_env"]:
        if not (Path(want["sd_scripts"]) / SCRIPT).is_file():
            raise TrainerError("scripts_not_found", f"{SCRIPT} 가 없습니다: {want['sd_scripts']}")
    else:
        config["sd_scripts"] = str(home.resolve() / "sd-scripts")
        try:
            commit = (home / "sd-scripts" / ".commit").read_text(encoding="ascii")
        except OSError:
            commit = ""
        PROGRESS.stage("scripts")
        if commit != SD_COMMIT:
            unpack_scripts(home)
        PROGRESS.stage("packages")
        version = probe_python(want["python"])["python"]
        receipt = read_json(home / "deps" / ".receipt.json", {})
        if receipt != {"python": version, "lock": sha256_of(home / "requirements_lock.txt")}:
            install_deps(home, want["python"], version)
        absent = [name for name in MODULES if not ((home / "deps" / name).is_dir() or (home / "deps" / f"{name}.py").is_file())]
        if absent:
            raise TrainerError("deps_missing", f"설치했지만 없는 패키지: {', '.join(absent)}")
    for key in missing:
        spec = MODELS[key]
        PROGRESS.stage("models")
        note(f"{spec['file']} 을 받습니다({spec['size'] / 1024 ** 3:.1f}GB).")
        place = home / "models" / spec["dir"] / spec["file"]
        download(spec["url"], place, spec["size"], spec["sha256"])
        config["models"][key] = str(place.resolve())
    PROGRESS.stage("verify")
    verify(config)
    PROGRESS.check()                                  # 확인이 끝나는 순간에 누른 [설치 중단] 도 듣는다
    config["verified"] = True
    write_json(home / "trainer.json", config, private=True)
    if (read_json(home / "connection.json") or {}).get("kind") == "none":      # 연결을 종료한 뒤 새로 설치했다
        (home / "connection.json").unlink(missing_ok=True)
    write_starters(home, config)
    return {"ok": True, "home": config["home"], "python": config["python"], "url": f"http://{config['host']}:{config['port']}",
            "next": ["selftest (GPU 를 씁니다 - 사용자에게 먼저 묻기)", "link (NAIA 가 있는 PC 에서 - 이 PC 면 필요 없음)"]}


def write_starters(home, config):
    (home / "start.bat").write_bytes(f'@echo off\r\nchcp 65001 >nul\r\n"{config["python"]}" -X utf8 "%~dp0trainer.py" serve\r\npause\r\n'.encode())
    script = home / "start.sh"
    script.write_bytes(f'#!/bin/sh\nexec "{config["python"]}" "$(dirname "$0")/trainer.py" serve\n'.encode())
    script.chmod(0o755)


def load(home):
    config = read_json(home / "trainer.json")
    if not config or not config.get("verified"):
        raise TrainerError("not_installed", "아직 설치하지 않았습니다. trainer.py setup 을 먼저 실행하세요.", 409)
    return config


# ---- 데이터셋 ----

def valid_name(name):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise TrainerError("bad_name", "이름은 영문 · 숫자로 시작하고 영문 · 숫자 · _ · - 만 쓸 수 있습니다(64자까지).")
    return name


def pairs(folder):
    """[(그림, 캡션)] - 짝이 없는 것이 하나라도 있으면 학습하지 않는다."""
    images = sorted(p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in IMAGES) if Path(folder).is_dir() else []
    if not images:
        raise TrainerError("no_images", f"그림이 없습니다: {folder}")
    if len(images) > MAX_IMAGES:
        raise TrainerError("too_many", f"그림은 {MAX_IMAGES}장까지입니다(지금 {len(images)}장).")
    stems = [p.stem.lower() for p in images]
    twice = sorted({s for s in stems if stems.count(s) > 1})
    if twice:
        raise TrainerError("same_stem", f"이름이 같고 확장자만 다른 그림이 있습니다: {', '.join(twice[:5])}")
    bare = [p.name for p in images if not (p.with_suffix(".txt").is_file() and p.with_suffix(".txt").read_text(encoding="utf-8-sig").strip())]
    if bare:
        raise TrainerError("no_caption", f"캡션(.txt)이 없거나 빈 그림 {len(bare)}장: {', '.join(bare[:5])}")
    return [(p, p.with_suffix(".txt")) for p in images]


def put_file(home, dataset, filename, data):
    folder = home / "datasets" / valid_name(dataset)
    if not FILE.fullmatch(filename) or filename.startswith("."):
        raise TrainerError("bad_file", "그림(png · jpg · webp)과 txt 만 넣을 수 있습니다.")
    if any(job["dataset"].lower() == dataset.lower() and job["active"] for job in jobs(home)):      # 윈도는 대소문자를 가리지 않는다
        raise TrainerError("in_use", "지금 학습에 쓰고 있는 데이터셋입니다.", 409)
    folder.mkdir(parents=True, exist_ok=True)
    place = folder / filename
    if place.is_file() and place.stat().st_size == len(data) and place.read_bytes() == data:
        return {"ok": True, "same": True}
    temporary = folder / f".{secrets.token_hex(6)}.tmp"
    temporary.write_bytes(data)
    os.replace(temporary, place)
    # kohya 는 캐시가 있으면 고친 캡션 · 그림을 다시 읽지 않는다
    for suffix in ("_anima_te.npz",) if place.suffix.lower() == ".txt" else ("_anima.npz",):
        for cache in folder.glob("*" + suffix):
            if cache.name[:-len(suffix)] == place.stem or re.fullmatch(re.escape(place.stem) + r"_\d+x\d+", cache.name[:-len(suffix)]):
                cache.unlink(missing_ok=True)
    return {"ok": True, "same": False}


def drop_dataset(home, dataset):
    """보내다 만 그림을 치운다. 한 번이라도 학습에 쓴 것은 지우지 않는다."""
    folder = home / "datasets" / valid_name(dataset)
    if any(job["dataset"].lower() == dataset.lower() for job in jobs(home)):
        raise TrainerError("in_use", "학습에 쓴 데이터셋은 지우지 않습니다.", 409)
    if folder.is_dir():
        shutil.rmtree(folder)
    return {"ok": True}


def import_images(home, dataset, source):
    """원본 폴더는 읽기만 한다 - kohya 가 캐시를 그림 옆에 쓰므로 사본으로 학습한다."""
    if any(dataset.lower() in (job["dataset"].lower(), job["name"].lower()) for job in jobs(home)):
        raise TrainerError("name_exists", f"'{dataset}' 은 이미 쓴 이름입니다. 새 이름을 쓰세요.", 409)
    rows = pairs(source)
    folder = home / "datasets" / valid_name(dataset)
    extra = {p.stem.lower() for p in folder.iterdir() if p.suffix.lower() in IMAGES} - {image.stem.lower() for image, _ in rows} if folder.is_dir() else set()
    if extra:
        raise TrainerError("dataset_exists", f"'{dataset}' 데이터셋에 다른 그림이 이미 있습니다. 새 이름을 쓰세요.", 409)
    for image, caption in rows:
        put_file(home, dataset, image.name, image.read_bytes())
        put_file(home, dataset, image.stem + ".txt", caption.read_text(encoding="utf-8-sig").encode())
    return len(rows)


# ---- 학습 ----

START_LOCK = threading.Lock()


@contextmanager
def starting(home):
    """한 번에 하나만 시작한다. 파일 잠금은 명령으로 시작한 것과 서버를 함께 막고, 프로세스가 죽으면 저절로 풀린다."""
    with START_LOCK, locked(home / "start.lock", 60, "다른 학습을 시작하는 중입니다."):
        yield


@contextmanager
def locked(path, tries, busy):
    with open(path, "a+b") as lock:
        for left in range(tries, -1, -1):
            try:
                if os.name == "nt":
                    import msvcrt
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if not left:
                    raise TrainerError("busy", busy, 409) from exc
                time.sleep(0.5)
        try:
            yield
        finally:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def free_comfy(urls):
    """ComfyUI 가 올려 둔 모델만 내린다(서버는 끄지 않는다). setup --comfy-url 로 허락한 주소에만 보낸다."""
    for url in urls:
        try:
            urllib.request.urlopen(urllib.request.Request(url.rstrip("/") + "/free", data=b'{"unload_models":true,"free_memory":true}',
                                                          headers={"Content-Type": "application/json"}), timeout=10).close()
        except (OSError, ValueError) as exc:
            note(f"{url} 의 메모리를 비우지 못했습니다: {exc}")


def number(params, key, low, high):
    value = params.get(key, DEFAULTS.get(key))
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise TrainerError("bad_value", f"{key} 는 {low} ~ {high} 의 정수여야 합니다.")
    return value


def settings_of(params):
    """학습 인자. 안 준 것은 기본값."""
    rate = params.get("learning_rate", DEFAULTS["learning_rate"])
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not LEARNING_RATE[0] <= rate <= LEARNING_RATE[1]:
        raise TrainerError("bad_value", "learning_rate 는 1e-6 ~ 1e-3 이어야 합니다.")
    return {**{key: number(params, key, *limits) for key, limits in LIMITS.items()}, "learning_rate": rate}


def train_args(config, name, run, params, memory):
    out = [f"--pretrained_model_name_or_path={config['models']['unet']}", f"--qwen3={config['models']['text_encoder']}", f"--vae={config['models']['vae']}",
           f"--dataset_config={run / 'dataset.toml'}", f"--output_dir={run / 'output'}", f"--output_name={name}", "--save_model_as=safetensors",
           "--network_module=networks.lora_anima", f"--network_dim={params['dim']}", f"--network_alpha={params['alpha']}", "--network_train_unet_only",
           f"--learning_rate={params['learning_rate']}", "--optimizer_type=AdamW8bit", "--lr_scheduler=constant_with_warmup", "--lr_warmup_steps=40",
           "--timestep_sampling=sigmoid", "--discrete_flow_shift=1.0", f"--save_every_n_epochs={params['save_every']}", f"--seed={params['seed']}", "--mixed_precision=bf16",
           "--gradient_checkpointing", "--cache_latents", "--cache_latents_to_disk", "--qwen_image_vae_2d",
           "--cache_text_encoder_outputs", "--cache_text_encoder_outputs_to_disk", "--run_control", "--console_log_simple"]
    out.append(f"--max_train_steps={params['max_steps']}" if params.get("max_steps") else f"--max_train_epochs={params['epochs']}")
    # 윈도는 일꾼 프로세스를 새로 띄우는 방식(spawn)이라 데이터셋을 통째로 다시 읽는다 - 한 프로세스로 돈다
    out += ["--max_data_loader_n_workers=0"] if os.name == "nt" else ["--max_data_loader_n_workers=2", "--persistent_data_loader_workers"]
    if memory == "fast":
        out += ["--gradient_checkpointing_skip_blocks=12", "--compile", "--compile_cache_size_limit=32"]
    return out


def start_job(home, params):
    config = load(home)
    if not isinstance(params, dict) or set(params) - {"name", "dataset", "images", "max_steps", "publish", "sample", "open_folder", *DEFAULTS}:
        raise TrainerError("bad_request", "모르는 항목이 있습니다.")
    name = valid_name(params.get("name"))
    dataset = valid_name(params.get("dataset") or name)
    chosen = settings_of(params)
    if params.get("max_steps") is not None:
        chosen["max_steps"] = number(params, "max_steps", 1, 100000)
    sample = params.get("sample")                      # None = 첫 그림의 캡션 · "" = 뽑지 않는다
    if sample is not None and (not isinstance(sample, str) or len(sample) > 4000):
        raise TrainerError("bad_value", "예시 그림 프롬프트가 너무 깁니다.")
    memory = params.get("memory", DEFAULTS["memory"])
    if memory not in ("auto", "save", "fast"):
        raise TrainerError("bad_value", "memory 는 auto · save · fast 중 하나입니다.")
    # 윈도는 auto = 절약: 빠름(컴파일)은 그림 크기마다 처음에 1~2분씩 더 걸리고 메모리도 더 쓴다
    if memory == "auto" and (os.name == "nt" or chosen["batch"] > 2):
        memory = "save"
    with starting(home):
        busy = next((job["name"] for job in jobs(home) if job["active"]), None)
        if busy:
            raise TrainerError("busy", f"'{busy}' 학습이 진행 중입니다.", 409)
        rows = pairs(home / "datasets" / dataset)
        if params.get("images") not in (None, len(rows)):
            raise TrainerError("count_mismatch", f"보낸 그림 수({params['images']})와 받은 수({len(rows)})가 다릅니다.", 409)
        run = home / "runs" / name
        if run.exists():
            raise TrainerError("name_exists", f"'{name}' 은 이미 쓴 이름입니다. 새 이름을 쓰세요.", 409)
        publish = Path(config["loras_dir"]) / name if config["loras_dir"] and params.get("publish", True) else None
        if publish and publish.exists():
            raise TrainerError("name_exists", f"ComfyUI 의 loras 폴더에 '{name}' 이 이미 있습니다. 새 이름을 쓰세요.", 409)
        free_comfy(config["comfy_urls"])
        gpu = next(iter(gpu_info()), None)
        # /free 도, 방금 끝난 학습 프로세스도 메모리를 바로 돌려주지 않는다
        ended = max((p.stat().st_mtime for p in (home / "runs").glob("*/exit.json")), default=0)
        for _ in range(10 if config["comfy_urls"] or time.time() - ended < 30 else 0):
            if gpu and gpu["free_mb"] >= NEED_MB["save" if memory == "save" else "fast"]:
                break
            time.sleep(1)
            gpu = next(iter(gpu_info()), None)
        if not gpu:
            raise TrainerError("no_gpu", "GPU 를 찾지 못했습니다(nvidia-smi).", 409)
        if memory == "auto":
            memory = "fast" if gpu["free_mb"] >= NEED_MB["fast"] else "save"
        if gpu["free_mb"] < NEED_MB[memory]:
            raise TrainerError("vram", f"GPU 메모리가 부족합니다. 비어 있는 것 {gpu['free_mb'] / 1024:.1f}GB, 필요한 것 약 {NEED_MB[memory] / 1024:.1f}GB. "
                               "ComfyUI 등 GPU 를 쓰는 프로그램을 끄고 다시 시도하세요.", 409)
        (run / "output").mkdir(parents=True)
        folder = json.dumps(str((home / "datasets" / dataset).resolve()), ensure_ascii=False)
        (run / "dataset.toml").write_text(f"""[general]
shuffle_caption = false
caption_extension = ".txt"
keep_tokens = 0

[[datasets]]
resolution = 1024
batch_size = {chosen['batch']}
enable_bucket = true
min_bucket_reso = 640
max_bucket_reso = 1536
bucket_reso_steps = 64

  [[datasets.subsets]]
  image_dir = {folder}
  num_repeats = {chosen['repeats']}
""", encoding="utf-8", newline="\n")
        sample = " ".join((rows[0][1].read_text(encoding="utf-8") if sample is None else sample).split())
        if sample:
            write_json(run / "sample_prompts.json", [{"prompt": sample, **SAMPLE}])
        args = train_args(config, name, run.resolve(), chosen, memory)
        if sample:
            args += [f"--sample_prompts={run.resolve() / 'sample_prompts.json'}", "--sample_every_n_epochs=1", "--sample_at_first"]
        write_json(run / "job.json", {"name": name, "dataset": dataset, "images": len(rows), **chosen, "memory": memory, "sample": sample, "created": time.time(),
                                      "publish_dir": str(publish) if publish else "", "open_folder": params.get("open_folder") is True, "args": args})
        with open(run / "console.log", "wb") as log:
            subprocess.Popen([config["python"], "-X", "utf8", str(home.resolve() / "launch.py"), str(run.resolve()), config["sd_scripts"], config["deps"] or "-", SCRIPT, *args],
                             stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, env=clean_env(), cwd=str(run),
                             **({"creationflags": NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}))
    return job_state(home, name)


def log_tail(run, size=4000):
    try:
        with open(run / "console.log", "rb") as source:
            source.seek(max(0, source.seek(0, 2) - size))
            text = source.read().decode("utf-8", "replace")
    except OSError:
        return ""
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text.replace("\r\n", "\n"))      # 윈도는 줄 끝이 \r\n 이다
    return "\n".join(line.split("\r")[-1] for line in text.split("\n")).strip()


STAGES = (("start", "학습 프로그램 켜기"), ("convert", "그림과 캡션 변환"), ("model", "ANIMA 모델 불러오기"),
          ("sample", "학습 전 그림 뽑기"), ("train", "학습 시작"))
BAR = re.compile(rb"\b(\d{1,9})/(\d{1,9}) \[")


def prep_of(run, job):
    """준비 단계 [{key, label, sec, done, total}] - sec 는 끝난 단계가 걸린 시간 또는 지금 단계가 지난 시간. 아직이면 None."""
    seen = read_json(run / "stages.json")
    if not isinstance(seen, dict):                     # 예전 launch.py 로 시작한 학습
        return None
    try:
        with open(run / "console.log", "rb") as source:
            text = source.read(2 << 20)
        quiet = time.time() - (run / "console.log").stat().st_mtime
    except OSError:
        return None
    stages = [row for row in STAGES if row[0] != "sample" or job.get("sample")]
    times = {**seen, "start": job["created"]}
    now = max((index for index, (key, _) in enumerate(stages) if key in times), default=0)
    part = {"convert": (b"caching latents...", b"move vae to cpu"), "model": (b"Loading Anima DiT model", b"Anima DiT blocks"),
            "sample": (b"Generating sample images at step 0", b"steps:   0%|")}.get(stages[now][0])
    bars = BAR.findall(text.partition(part[0])[2].partition(part[1])[0]) if part else []
    rows = []
    for index, (key, label) in enumerate(stages):
        begun = times.get(key)
        ended = next((times[later] for later, _ in stages[index + 1:] if later in times), time.time())
        done, total = map(int, bars[-1]) if index == now and bars else (0, 0)
        rows.append({"key": key, "label": label, "sec": round(max(0, ended - begun)) if index <= now and begun else None,
                     "done": done, "total": total})
    return {"now": now, "stages": rows, "sec": round(max(0, time.time() - job["created"])), "quiet_sec": round(max(0, quiet))}


def read_status(run, name):
    """kohya 가 status.json 을 바꾸는 순간에는 못 읽을 수 있다. 파일이 있으면 이미 학습에 들어간 것이다 - 준비 중으로 보면 중지할 때 저장을 건너뛴다."""
    path = run / "output" / f"{name}_run" / "status.json"
    for _ in range(10):
        status = read_json(path)
        if isinstance(status, dict):
            return status
        if not path.exists():
            return {}
        time.sleep(0.03)
    return {"state": "running"}


def job_state(home, name):
    run = home / "runs" / valid_name(name)
    job = read_json(run / "job.json")
    if not job:
        raise TrainerError("not_found", "그 이름의 학습이 없습니다.", 404)
    ended = read_json(run / "exit.json")
    status = read_status(run, name)
    try:
        beat = (run / "alive").stat().st_mtime
    except OSError:
        beat = job["created"]
    error = ""
    if ended:
        # kohya 의 마지막 status 는 믿지 않는다 - 윈도에서 누가 읽고 있으면 못 바꾸고 넘어간다. 완성 파일은 끝까지 갔을 때만 생긴다
        whole = (run / "output" / f"{name}.safetensors").is_file()
        state = "stopped" if ended.get("killed") else "failed" if ended["code"] else "finished" if whole else "stopped"
        error = ended.get("error") or ""
        if state == "failed":
            error = (status.get("error") or {}).get("message") or error or log_tail(run, 1200)
            if "out of memory" in error.lower():
                error = "GPU 메모리가 부족해 멈췄습니다. 배치를 낮추거나 메모리를 절약으로 바꿔 새 이름으로 다시 시작해 주세요.\n" + error
    elif time.time() - beat > QUIET_SEC:
        state, error = "lost", "학습 프로세스가 사라졌습니다(재부팅 · 강제 종료 등). 기록을 확인하세요."
    else:
        state = "stopping" if (run / "stopping").exists() else "training" if status.get("state") in ("running", "paused") else "preparing"
    progress, speed = status.get("progress") or {}, status.get("speed") or {}
    waiting = state in ("preparing", "training") and not progress.get("global_step")
    return {"prep": prep_of(run, job) if waiting else None, "name": name, "dataset": job["dataset"], "images": job["images"], "epochs": job["epochs"], "memory": job["memory"], "created": job["created"],
            "state": state, "active": state in ("preparing", "training", "stopping"), "error": error,
            "step": progress.get("global_step") or 0, "steps": progress.get("max_train_steps") or 0, "epoch": progress.get("epoch") or 0,
            "eta_sec": time_left(run, status, progress) or speed.get("eta_sec"), "loss": (status.get("loss") or {}).get("average"),
            "files": [{"name": p.name, "size": p.stat().st_size} for p in sorted((run / "output").glob("*.safetensors"))],
            "settings": {key: job.get(key, value) for key, value in DEFAULTS.items()}, "sample": job.get("sample", ""), "samples": samples_of(run),
            "published": bool((ended or {}).get("published")),
            "seconds": round(ended["time"] - job["created"]) if state == "finished" and isinstance(ended.get("time"), (int, float)) else None}


def time_left(run, status, progress):
    """남은 초. 학습 전 그림을 뽑은 때부터 잰다 - kohya 의 값은 초반에 비어 있고 그림 뽑는 시간을 빼고 센다."""
    first = next((path for path in (run / "output" / "sample").glob("*.png") if "_e000000_" in path.name), None)
    step, steps = progress.get("global_step") or 0, progress.get("max_train_steps") or 0
    if not first or not step or not status.get("updated_at"):
        return None
    return round(max(0, status["updated_at"] - first.stat().st_mtime) / step * (steps - step))


def samples_of(run):
    """[{name, epoch}] - 에폭 0 = 학습 전."""
    rows = {}
    for path in sorted((run / "output" / "sample").glob("*.png")):
        found = SAMPLE_NAME.search(path.name)
        if found and (found[1] or int(found[2]) == 0):
            rows[int(found[2])] = path.name
    return [{"epoch": epoch, "name": rows[epoch]} for epoch in sorted(rows)]


def jobs(home):
    rows = [job_state(home, path.parent.name) for path in (home / "runs").glob("*/job.json") if NAME.fullmatch(path.parent.name)]
    return sorted(rows, key=lambda job: -job["created"])


def stop_job(home, name):
    """학습 중이면 kohya 의 stop(지금까지의 LoRA 를 남긴다). 준비 중이면 바로 끝낸다. PID 는 건드리지 않는다."""
    job = job_state(home, name)
    if not job["active"]:
        return job
    run = home / "runs" / name
    if job["state"] == "stopping":
        return job
    if job["state"] == "training":
        commands = run / "output" / f"{name}_run" / "commands"
        commands.mkdir(parents=True, exist_ok=True)
        place = commands / f"{time.time_ns()}_stop.json"
        place.with_name(place.name + ".tmp").write_text(json.dumps({"command": "stop", "save": True, "save_state": False}), encoding="utf-8")
        os.replace(place.with_name(place.name + ".tmp"), place)
        (run / "stopping").touch()
    else:
        (run / "stopping").touch()
        (run / "kill").touch()
    return job_state(home, name)


def fake_png(seed, size=768):
    import struct
    import zlib
    rows = b"".join(b"\0" + bytes(((x * (3 + seed) + c * 60 + y * 2) // 6) % 256 for x in range(size) for c in range(3)) for y in range(size))
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows, 1)) + chunk(b"IEND", b"")


def selftest(home, steps=10):
    load(home)
    name = time.strftime("selftest_%m%d_%H%M%S")
    for index in range(4):
        put_file(home, name, f"{index}.png", fake_png(index))
        put_file(home, name, f"{index}.txt", f"abstract, gradient, test {index}".encode())
    started = time.time()
    start_job(home, {"name": name, "max_steps": steps, "epochs": 1, "publish": False})
    job = wait_job(home, name)
    peak = max((row.get("peak_allocated_mb") or 0 for row in (read_json(home / "runs" / name / "output" / f"{name}_run" / "status.json", {}) or {}).get("vram") or [{}]), default=0)
    return {"ok": job["state"] == "finished" and bool(job["files"]), "seconds": round(time.time() - started), "peak_vram_mb": peak, "job": job,
            "log": "" if job["state"] == "finished" else log_tail(home / "runs" / name)}


def wait_job(home, name):
    said = 0.0
    while True:
        job = job_state(home, name)
        if not job["active"]:
            return job
        if time.monotonic() - said > 30:
            said = time.monotonic()
            note(f"{name}: {job['state']} {job['step']} / {job['steps'] or '?'}")
        time.sleep(1)


# ---- 서버 ----

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = SERVICE
    sys_version = ""
    timeout = 60

    def log_message(self, *_):
        pass

    def reply(self, code, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self, limit):
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            size = -1
        if not 0 <= size <= limit:
            self.close_connection = True
            raise TrainerError("too_large", "요청이 너무 크거나 길이가 없습니다.", 413)
        data = self.rfile.read(size)
        if len(data) != size:                          # 보내다 끊긴 것으로 멀쩡한 파일을 덮지 않는다
            self.close_connection = True
            raise TrainerError("cut_off", "전송이 중간에 끊겼습니다.")
        return data

    def handle_one(self):
        home, config = self.server.home, self.server.config
        url = urlsplit(self.path)
        parts = [unquote(part) for part in url.path.strip("/").split("/")]
        route = (self.command, parts[0], len(parts))
        if route == ("GET", "health", 1):
            return self.reply(200, {"service": SERVICE, "version": VERSION, "id": id_of(config["token"])})
        cookie = self.server.session
        if route == ("GET", "", 1):
            return self.page(parse_qs(url.query).get("ticket", [""])[0], cookie)
        given = self.headers.get("Authorization", "").encode("utf-8", "replace")
        if not hmac.compare_digest(given, f"Bearer {config['token']}".encode()) and not self.from_page(route, parts, cookie):
            self.close_connection = True               # 읽지 않은 본문이 다음 요청으로 읽히지 않게
            if (self.headers.get("Content-Length") or "0").isdecimal() and int(self.headers.get("Content-Length") or 0) <= 65536:
                self.rfile.read(int(self.headers.get("Content-Length") or 0))      # 읽지 않고 끊으면 윈도는 답까지 버린다
            return self.reply(401, {"ok": False, "code": "unauthorized", "error": "연결 키가 맞지 않습니다."})
        self.server.touched = time.monotonic()
        if route == ("POST", "ticket", 1):
            self.body(65536)
            now = time.monotonic()
            self.server.tickets = {key: until for key, until in self.server.tickets.items() if until > now}
            ticket = secrets.token_urlsafe(24)
            self.server.tickets[ticket] = now + 120
            return self.reply(200, {"ok": True, "path": f"/?ticket={ticket}"})
        if route == ("GET", "status", 1):
            gpu = next(iter(gpu_info()), None)
            rows = jobs(home)
            return self.reply(200, {"ok": True, "service": SERVICE, "version": VERSION, "gpu": gpu, "os": sys.platform, "publishes": bool(config["loras_dir"]), "frees": bool(config["comfy_urls"]),
                                    "auto_off": self.server.auto_off, "defaults": DEFAULTS, "active": next((job for job in rows if job["active"]), None),
                                    "disk_free_gb": round(shutil.disk_usage(home).free / 1024 ** 3)})
        if route == ("PUT", "datasets", 3):
            return self.reply(200, put_file(home, parts[1], parts[2], self.body(MAX_FILE)))
        if route == ("DELETE", "datasets", 2):
            return self.reply(200, drop_dataset(home, parts[1]))
        if route == ("GET", "jobs", 1):
            return self.reply(200, {"ok": True, "jobs": jobs(home)})
        if route == ("POST", "jobs", 1):
            try:
                params = json.loads(self.body(65536))
            except ValueError:
                raise TrainerError("bad_request", "JSON 이 아닙니다.")
            return self.reply(200, {"ok": True, "job": start_job(home, params)})
        if route == ("GET", "jobs", 2):
            return self.reply(200, {"ok": True, "job": job_state(home, parts[1])})
        if route == ("GET", "jobs", 3) and parts[2] == "log":
            job_state(home, parts[1])
            size = parse_qs(url.query).get("size", ["4000"])[0]
            return self.reply(200, {"ok": True, "log": log_tail(home / "runs" / parts[1], min(int(size), 200000) if size.isdigit() else 4000)})
        if route == ("POST", "jobs", 3) and parts[2] == "stop":
            self.body(65536)
            return self.reply(200, {"ok": True, "job": stop_job(home, parts[1])})
        if route == ("GET", "jobs", 4) and parts[2] in ("files", "samples"):
            return self.send_file(home, parts[1], parts[2], parts[3])
        self.close_connection = True
        raise TrainerError("not_found", "그런 주소가 없습니다.", 404)

    def from_page(self, route, parts, cookie):
        """진행 화면(쿠키)은 보기와 중지만 한다. 쿠키는 포트를 가리지 않으므로 중지는 이 주소에서 온 것만 받는다."""
        sent = dict(pair.strip().split("=", 1) for pair in self.headers.get("Cookie", "").split(";") if "=" in pair)
        if not hmac.compare_digest(sent.get("naia_lora", "").encode("utf-8", "replace"), cookie.encode()):
            return False
        if route[0] == "GET":
            return True
        return route == ("POST", "jobs", 3) and parts[2] == "stop" and self.headers.get("Origin") == f"http://{self.headers.get('Host')}"

    def page(self, ticket, cookie):
        """진행 화면. 한 번 쓰는 표로 들어오면 쿠키로 바꾼다 - 연결 키는 주소에도 화면에도 나오지 않는다."""
        if ticket and self.server.tickets.pop(ticket, 0) > time.monotonic():
            self.send_response(303)
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", f"naia_lora={cookie}; HttpOnly; SameSite=Strict; Path=/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = (Path(__file__).resolve().parent / "monitor.html").read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'none'; img-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, home, name, kind, filename):
        if filename not in {row["name"] for row in job_state(home, name)[kind]}:
            raise TrainerError("not_found", "그런 파일이 없습니다.", 404)
        with open(home / "runs" / name / "output" / ("sample" if kind == "samples" else "") / filename, "rb") as source:
            self.send_response(200)
            self.send_header("Content-Type", "image/png" if kind == "samples" else "application/octet-stream")
            self.send_header("Content-Length", str(os.fstat(source.fileno()).st_size))
            if kind == "samples":
                self.send_header("Cache-Control", "private, max-age=86400")
            self.end_headers()
            shutil.copyfileobj(source, self.wfile, 1 << 20)

    def do_GET(self):
        try:
            self.handle_one()
        except TrainerError as exc:
            self.reply(exc.status, {"ok": False, "code": exc.code, "error": exc.message})
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception as exc:
            note(f"{self.command} {self.path}: {type(exc).__name__}: {exc}")
            self.close_connection = True
            self.reply(500, {"ok": False, "code": "internal", "error": f"{type(exc).__name__}: {exc}"})

    do_POST = do_PUT = do_DELETE = do_GET


def make_server(home, host=None, port=None, auto_off=False):
    config = load(home)
    server = Server((host or config["host"], config["port"] if port is None else port), Handler)
    server.home, server.config, server.auto_off = home, config, auto_off
    server.tickets, server.touched, server.session = {}, time.monotonic(), secrets.token_urlsafe(24)
    return server


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"             # 윈도에서는 켜진 서버와 같은 포트를 둘이 쥐게 된다


def turn_off_when_done(server):
    """학습이 끝났거나 아무도 쓰지 않으면 서버를 끈다. 학습 중에는 절대 끄지 않는다.

    시각의 차이가 아니라 깨어 있던 시간을 센다 - 절전에서 깨면 학습의 생존 신호가 잠깐 낡아 보인다.
    """
    worked, idle, seen = False, 0, server.touched
    while True:
        time.sleep(2)
        try:
            active = any(job["active"] for job in jobs(server.home))
        except (OSError, ValueError, KeyError, TrainerError):
            continue
        idle = 0 if active or server.touched != seen else idle + 2
        worked, seen = worked or active, server.touched
        if idle > (AFTER_JOB_SEC if worked else IDLE_SEC):
            return server.shutdown()


# ---- 연결 (NAIA 가 있는 PC) ----

def call(url, path, token="", method="GET", data=None, timeout=15):
    """학습 서버에 묻는다. 거절은 TrainerError 로, 닿지 않으면 unreachable 로 - 프록시 설정은 쓰지 않는다."""
    request = urllib.request.Request(url.rstrip("/") + path, method=method, data=data, headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read())
        except (OSError, ValueError):
            body = {}
        raise TrainerError(body.get("code") or "refused", body.get("error") or f"학습 서버가 {exc.code} 로 답했습니다.", exc.code) from exc
    except (OSError, ValueError) as exc:
        raise TrainerError("unreachable", f"학습 서버에 닿지 않습니다: {getattr(exc, 'reason', exc)}", 503) from exc


def id_of(token):
    """학습기를 가리는 이름. 키를 보내기 전에 그 학습기가 맞는지 이것으로 확인한다."""
    return hmac.new(token.encode(), b"id", "sha256").hexdigest()[:16]


def who(url):
    try:
        found = call(url, "/health", timeout=3)
        return found.get("id") if found.get("service") == SERVICE else None
    except TrainerError:
        return None


def alive(url, token):
    return who(url) == id_of(token)


def detach(command, log):
    """이 프로세스가 끝나도 남는 프로세스. NAIA 는 이 파일을 한 번 거쳐 띄우므로 NAIA 를 꺼도(트리 종료) 같이 꺼지지 않는다."""
    with open(log, "wb") as out:
        return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=clean_env(), cwd=tempfile.gettempdir(),
                                **({"creationflags": NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}))


def wait_until(ready, process, log, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if ready():
            return
        if process.poll() is not None:
            break
        time.sleep(0.3)
    if ready():
        return
    text = Path(log).read_text(encoding="utf-8", errors="replace").strip()[-600:]
    if process.poll() is None:
        process.kill()
    raise TrainerError("not_started", "학습 서버를 켜지 못했습니다." + (f" {text}" if text else ""), 503)


def refresh(home):
    """이 파일이 설치된 것보다 새 판이면(NAIA 가 업데이트됐으면) 설치된 학습기를 바꾼다. 패키지는 건드리지 않는다. 서버가 꺼져 있을 때만 부른다."""
    here = Path(__file__).resolve().parent
    number = lambda text: tuple(map(int, re.search(r'^VERSION = "(\d+)\.(\d+)\.(\d+)"', text, re.M).groups()))
    try:
        if here == home.resolve() or number((home / "trainer.py").read_text(encoding="utf-8")) >= tuple(map(int, VERSION.split("."))):
            return
        # 판 번호가 든 trainer.py 가 도는 데 필요한 것 중 마지막 - 도중에 끊기면 다음에 다시 한다. 안내문은 열려 있어 못 바꿔도 된다
        for name in ("launch.py", "monitor.html", "trainer.py", "GUIDE.txt", "MANUAL.txt"):
            shutil.copyfile(here / name, home / (name + ".new"))
            os.replace(home / (name + ".new"), home / name)
    except (OSError, AttributeError) as exc:
        note(f"설치된 학습기를 새 판으로 바꾸지 못했습니다: {exc}")


def refresh_when_off(home):
    """서버가 꺼져 있을 때만 새 판으로 바꾼다. 서버는 이 PC 의 주소(127.0.0.1)가 아닌 곳에서 돌고 있을 수도 있다."""
    config = load(home)
    host = config.get("host") or "127.0.0.1"
    urls = [f"http://127.0.0.1:{config['port']}", f"http://{'127.0.0.1' if host == '0.0.0.0' else host}:{config['port']}", (read_json(home / "serving.json") or {}).get("url")]
    if not any(url and alive(url, config["token"]) for url in dict.fromkeys(urls)):
        refresh(home)


def up(home):
    """이 컴퓨터의 학습 서버를 켠다(이미 켜져 있으면 그대로)."""
    config = load(home)
    url = f"http://127.0.0.1:{config['port']}"
    if not alive(url, config["token"]):
        refresh_when_off(home)
        log = home / "serve.log"
        server = detach([config["python"], "-X", "utf8", str(home / "trainer.py"), "--home", str(home), "serve", "--auto-off"], log)
        wait_until(lambda: alive(url, config["token"]), server, log, 30)
    return url


def connection(home):
    """지금 연결 = connection.json. 없으면 이 PC 에 설치된 학습기. kind 가 none 이면 사용자가 NAIA 에서 연결을 종료한 것이다."""
    saved = read_json(home / "connection.json")
    if saved:
        return saved if saved.get("kind") != "none" else None
    config = read_json(home / "trainer.json") or {}
    return {"kind": "local", "token": config["token"]} if config.get("verified") else None


def free_port(first=0):
    import socket
    for port in (first, 0):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
                return probe.getsockname()[1]
            except OSError:
                continue
    raise TrainerError("no_port", "쓸 수 있는 포트가 없습니다.")


def connect(home, saved=None):
    """학습 서버에 닿게 한다 - 필요하면 서버와 SSH 터널을 켠다. 돌려주는 값에 키는 없다."""
    link = saved or connection(home)
    if not link:
        raise TrainerError("not_linked", "연결된 학습기가 없습니다.", 409)
    if link["kind"] == "local":
        url = up(home)
    elif link["kind"] == "url":
        url = link["url"]
    else:
        url = link.get("url") or ""
        if not url or not alive(url, link["token"]):
            # 전에 쓰던 포트를 다시 쓰면 열어 둔 진행 화면이 이어진다. 7299 는 이 PC 의 학습기 자리라 쓰지 않는다
            port, log = free_port(urlsplit(url).port if url else 0), home / "tunnel.log"
            url = f"http://127.0.0.1:{port}"
            home.mkdir(parents=True, exist_ok=True)
            # 터널 하나가 원격 서버를 켜고, 그 서버가 스스로 꺼지면(--wait 가 끝나면) 같이 끝난다
            tunnel = detach([*ssh_command(link["host"]), "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=6",
                             "-L", f"127.0.0.1:{port}:127.0.0.1:{link['port']}", link["host"], f"{link['python']} {link['home']}/trainer.py up --wait"], log)
            wait_until(lambda: alive(url, link["token"]), tunnel, log, 60)
    status = call(url, "/status", link["token"])
    if link["kind"] == "ssh" and link.get("url") != url:
        write_json(home / "connection.json", {**link, "url": url}, private=True)
    return {"ok": True, "kind": link["kind"], "url": url, "host": link.get("host", ""), "id": id_of(link["token"]), "status": status}


def ssh_command(host):
    if not SSH_HOST.fullmatch(host):
        raise TrainerError("bad_host", "SSH 주소 형식을 확인해 주세요(예: user@server).")
    return ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15"]


def link_ssh(home, host, remote_home="~/naia-lora-trainer", python="python3"):
    """원격에 설치된 학습기의 키를 받아 저장한다. 키는 화면에 나오지 않는다."""
    command = ssh_command(host)
    if not REMOTE_PATH.fullmatch(remote_home) or not REMOTE_PATH.fullmatch(python) or remote_home.startswith("-") or python.startswith("-"):
        raise TrainerError("bad_path", "원격 경로에는 영문 · 숫자 · _ . / ~ + - 만 쓸 수 있습니다.")
    try:
        done = subprocess.run([*command, host, f"{python} {remote_home}/trainer.py key"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=60, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except FileNotFoundError as exc:
        raise TrainerError("no_ssh", "이 PC 에 ssh 가 없습니다. Windows 설정에서 OpenSSH 클라이언트를 설치해 주세요.") from exc
    except subprocess.TimeoutExpired as exc:
        raise TrainerError("unreachable", f"{host} 이 답하지 않습니다.", 503) from exc
    try:
        key = json.loads(done.stdout)
        token, port = key["token"], int(key["port"])
    except (ValueError, KeyError, TypeError) as exc:
        told = (read_text_json(done.stdout).get("error") or done.stderr.strip()[-400:] or "원격 학습기가 답하지 않았습니다.")
        raise TrainerError("link_failed", f"{host}: {told}") from exc
    result = connect(home, {"kind": "ssh", "host": host, "home": remote_home, "python": python, "token": token, "port": port})
    return {**result, "saved": str(home / "connection.json")}


def read_text_json(text):
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def link_url(home, url, text):
    """늘 켜 두는 학습 서버에 주소와 키로 연결한다. 키는 표준 입력으로만 받는다 - 화면 · 대화 · 명령줄에 남지 않게."""
    text = text.strip("\ufeff \r\n")
    token = read_text_json(text).get("token") or text
    if not token or len(token.split()) != 1:
        raise TrainerError("no_token", "연결 키를 받지 못했습니다. GUIDE.txt 의 '연결' 을 보세요.")
    if urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).hostname:
        raise TrainerError("bad_url", "주소는 http:// 로 시작해야 합니다.")
    found = who(url)
    if not found:
        raise TrainerError("unreachable", f"{url} 에 학습 서버가 없습니다.", 503)
    if found != id_of(token):
        raise TrainerError("unauthorized", "연결 키가 이 학습기의 것이 아닙니다.", 401)
    result = connect(home, {"kind": "url", "url": url.rstrip("/"), "token": token})
    write_json(home / "connection.json", {"kind": "url", "url": url.rstrip("/"), "token": token}, private=True)
    return {**result, "saved": str(home / "connection.json")}


def link_local(home):
    """이 PC 의 학습기로 되돌린다."""
    result = connect(home, {"kind": "local", "token": load(home)["token"]})
    (home / "connection.json").unlink(missing_ok=True)
    return result


def monitor_url(home):
    """진행 화면 주소. 표는 한 번만 쓰인다."""
    url = connect(home)["url"]
    return url + call(url, "/ticket", connection(home)["token"], "POST", b"{}")["path"]


def parser():
    top = argparse.ArgumentParser(description="Anima LoRA trainer", formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    top.add_argument("--home", type=Path, default=None, help="학습기 폴더(기본 ~/naia-lora-trainer)")
    sub = top.add_subparsers(dest="command", required=True)
    for name in ("check", "setup"):
        p = sub.add_parser(name)
        p.add_argument("--comfy", help="ComfyUI 폴더 - 파이썬 · 모델 · loras 폴더를 여기서 찾는다")
        p.add_argument("--python", help="학습에 쓸 파이썬(torch 가 있는 것)")
        p.add_argument("--models", action="append", help="모델을 찾을 폴더(여러 번 가능)")
        p.add_argument("--loras", help="완성된 LoRA 를 넣을 폴더")
        p.add_argument("--sd-scripts", help="이미 돌고 있는 sd-scripts 를 쓴다(--python 도 그 환경의 것으로)")
        p.add_argument("--comfy-url", action="append", help="학습 전에 GPU 메모리를 비워도 되는 ComfyUI 주소(여러 번 가능)")
        p.add_argument("--host")
        p.add_argument("--port", type=int)
        if name == "setup":
            p.add_argument("--download-models", action="store_true")
            p.add_argument("--progress", type=Path, help="진행 기록을 남길 폴더(NAIA 가 쓴다)")
    p = sub.add_parser("serve")
    p.add_argument("--auto-off", action="store_true", help="학습이 끝나거나 아무도 쓰지 않으면 스스로 꺼진다")
    p.add_argument("--host")
    p.add_argument("--port", type=int)
    sub.add_parser("selftest").add_argument("--steps", type=int, default=10)
    p = sub.add_parser("train")
    p.add_argument("--name", required=True)
    p.add_argument("--images", required=True, help="그림과 같은 이름의 .txt 가 있는 폴더(읽기만 한다)")
    for key, (low, high) in LIMITS.items():
        p.add_argument("--" + key.replace("_", "-"), type=int, default=DEFAULTS[key], help=f"{low}~{high}, 기본 {DEFAULTS[key]}")
    p.add_argument("--learning-rate", type=float, default=DEFAULTS["learning_rate"], help="1e-6~1e-3, 기본 5e-5")
    p.add_argument("--memory", choices=("auto", "save", "fast"), default="auto")
    p.add_argument("--sample", help="에폭마다 뽑을 예시 그림의 프롬프트(기본: 첫 그림의 캡션, 빈 글이면 뽑지 않는다)")
    p.add_argument("--wait", action="store_true")
    sub.add_parser("jobs")
    for name in ("job", "stop"):
        sub.add_parser(name).add_argument("name")
    sub.add_parser("key", help="연결 키를 표준 출력으로 - link 로 이어 붙일 때만 쓴다")
    p = sub.add_parser("link", help="NAIA 가 있는 PC 에서: 어느 학습기에 연결할지")
    p.add_argument("--ssh", metavar="사용자@서버")
    p.add_argument("--remote-home", default="~/naia-lora-trainer")
    p.add_argument("--remote-python", default="python3")
    p.add_argument("--url", help="늘 켜 두는 서버의 주소(키는 표준 입력으로)")
    sub.add_parser("up", help="이 컴퓨터의 학습 서버를 켠다").add_argument("--wait", action="store_true")
    sub.add_parser("connect", help="연결된 학습기를 깨운다")
    sub.add_parser("open", help="진행 화면을 브라우저로 연다")
    return top


def run(options):
    home = (options.home or default_home()).expanduser().resolve()
    command = options.command
    if command == "check":
        return check(options, home)
    if command == "setup":
        return setup_reported(options, home)
    if command in ("selftest", "train"):
        refresh_when_off(home)
    if command == "selftest":
        return selftest(home, options.steps)
    if command == "train":
        count = import_images(home, options.name, options.images)
        job = start_job(home, {"name": options.name, "images": count, **{key: getattr(options, key) for key in DEFAULTS}, "sample": options.sample})
        return {"ok": True, "job": wait_job(home, options.name) if options.wait else job}
    if command == "jobs":
        return {"ok": True, "jobs": jobs(home)}
    if command == "job":
        return {"ok": True, "job": job_state(home, options.name), "log": log_tail(home / "runs" / options.name, 1500)}
    if command == "stop":
        return {"ok": True, "job": stop_job(home, options.name)}
    if command == "link":
        if options.ssh:
            return link_ssh(home, options.ssh, options.remote_home, options.remote_python)
        if not options.url:
            return link_local(home)
        if sys.stdin.isatty():
            raise TrainerError("no_token", "연결 키는 표준 입력으로 받습니다. GUIDE.txt 의 '연결' 을 보세요.")
        return link_url(home, options.url, sys.stdin.read())
    if command == "connect":
        return connect(home)
    if command == "open":
        import webbrowser
        return {"ok": webbrowser.open(monitor_url(home))}
    if command == "up":
        url, token = up(home), load(home)["token"]
        if not options.wait:
            return {"ok": True, "url": url}
        misses = 0                                    # 서버가 꺼질 때까지 붙어 있는다 - SSH 터널의 수명이 된다
        while misses < 3:
            time.sleep(3)
            misses = 0 if alive(url, token) else misses + 1
        return None
    if command == "key":
        if sys.stdout.isatty():
            raise TrainerError("not_shown", "연결 키는 화면에 보여 주지 않습니다. link 로 바로 넘기세요(GUIDE.txt 의 '연결').")
        config = load(home)
        print(json.dumps({"token": config["token"], "port": config["port"]}))
        return None
    server = make_server(home, options.host, options.port, options.auto_off)
    host, port = server.server_address[:2]
    write_json(home / "serving.json", {"url": f"http://{'127.0.0.1' if host == '0.0.0.0' else host}:{port}"})
    if options.auto_off:
        threading.Thread(target=turn_off_when_done, args=(server,), daemon=True).start()
    note(f"NAIA 학습 서버: http://{server.server_address[0]}:{server.server_address[1]}  (끄려면 Ctrl+C - 진행 중인 학습은 계속됩니다)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    server.server_close()
    return None


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        result = run(parser().parse_args(argv))
    except TrainerError as exc:
        result = {"ok": False, "code": exc.code, "error": exc.message}
    if result is not None:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
