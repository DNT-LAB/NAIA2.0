"""[이 PC에 설치] - NAIA 의 ANIMA 엔진(또는 사용자가 고른 ComfyUI)을 빌려 학습기를 설치한다.

실제 설치는 lora_training/trainer.py setup 이 별도 프로세스에서 한다. 엔진과 ComfyUI 에는 아무것도 쓰지 않는다.
진행 기록은 user-data 의 lora_install/ 에 남는다: state.json(진행) · cancel(중단 요청) · install.log.
"""
from __future__ import annotations

import shutil
import sys
import threading
import time
from pathlib import Path

from core.anima_engine import manifest
from core.anima_engine.install import standard_roots
from core.anima_engine.integration import save_root_of
from core.anima_engine.settings import AnimaSettings, load_settings, quick_receipt
from core.lora_trainer import remote
from lora_training import trainer

STAGES = ("check", "scripts", "packages", "models", "verify")
BASE_GB = 4                       # 학습 프로그램과 패키지, 학습 결과가 쌓일 자리(trainer.check 와 같다)
STALE_SEC = 30                    # 설치 프로세스는 2초마다 적는다
_START = threading.Lock()


def _folder(context) -> Path:
    return Path(save_root_of(context)) / "lora_install"


def engine(context) -> dict | None:
    """설치를 마친 ANIMA 엔진에서 학습에 빌려 쓸 것. 설정에 자리가 없으면 표준 자리를 본다(적지는 않는다)."""
    settings = load_settings(save_root_of(context))
    places = [settings] if settings.engine_root else [AnimaSettings({"engine_root": str(root)}) for root in standard_roots()]
    for place in places:
        receipt = quick_receipt(place)
        if not receipt:
            continue
        root = Path(place.engine_root)
        # 이미 있던 모델을 가리키는 설치도 있다 - 영수증에 적힌 자리도 찾는다
        found = [str(Path(entry["path"]).parent) for entry in receipt["models"].values()]
        return {"comfy": str(root / "runtime" / manifest.RUNTIME_ID / "ComfyUI_windows_portable" / "ComfyUI"), "loras": str(root / "models" / "loras"),
                "models": list(dict.fromkeys([str(root / "models"), *found, *(settings.model_dirs or []), *(settings.unet_dirs or [])]))}
    return None


def _source(context, comfy: str) -> dict | None:
    if not comfy:
        return engine(context)
    folder = Path(trainer.absolute(comfy.strip().strip('"')))
    if not (folder / "main.py").is_file() and (folder / "ComfyUI" / "main.py").is_file():
        folder = folder / "ComfyUI"
    if not (folder / "main.py").is_file():
        raise remote.Error("comfy_not_found", "ComfyUI 폴더가 아닙니다. main.py가 있는 폴더를 적어 주세요.")
    return {"comfy": str(folder), "loras": str(folder / "models" / "loras"), "models": [str(folder / "models")]}


def ready() -> bool:
    """이 PC 의 학습기를 지금 켤 수 있는가. 엔진을 새 판으로 바꾸거나 지우면 빌려 쓰던 파이썬이 없어진다."""
    home = remote.home()
    config = trainer.read_json(home / "trainer.json") or {}
    try:
        return trainer.installed(home) and Path(config["python"]).is_file()
    except (KeyError, TypeError):
        return False


def plan(context, comfy: str = "") -> dict:
    """설치하기 전에 보여 줄 것. 아무것도 바꾸지 않고, GPU 도 쓰지 않는다(nvidia-smi 만 읽는다)."""
    source, home = _source(context, comfy), remote.home()
    gpu = next(iter(trainer.gpu_info()), None)
    absent, missing, problems = {}, [], []
    if source:
        folders = [Path(place) for place in source["models"]] + [home / "models"]
        absent = {key: spec for key, spec in trainer.MODELS.items() if not trainer.find_model(spec, folders)}
        missing = [{"name": spec["file"], "gb": round(spec["size"] / 1024 ** 3, 1), "license": spec["license"]}
                   for spec in absent.values()]
        if not trainer.python_of(source["comfy"]):
            problems.append("python")
    if not gpu:
        problems.append("no_gpu")
    elif gpu["total_mb"] < trainer.NEED_MB["save"]:
        problems.append("small_gpu")
    place = home
    while not place.exists() and place != place.parent:
        place = place.parent
    free, need = shutil.disk_usage(place).free / 1024 ** 3, BASE_GB + trainer.left_bytes(absent, home) / 1024 ** 3
    if free <= need:
        problems.append("disk")
    return {"source": ("comfy" if comfy else "engine") if source else "", "comfy": source["comfy"] if source else "", "gpu": gpu, "missing": missing,
            "problems": problems, "need_gb": round(need), "free_gb": round(free), "home": str(home), "ready": ready()}


def _alive() -> bool:
    """설치 프로세스가 살아 있는가. PC 가 잠들었다 깨면 기록은 멈춰 있어도 설치는 이어진다 - 잠금을 쥐고 있는지로 가른다."""
    lock = remote.home() / "setup.lock"
    if not lock.is_file():
        return False
    try:
        with trainer.locked(lock, 0, ""):
            return False
    except (remote.Error, OSError):
        return True


def status(context) -> dict:
    """{state: none · running · done · failed · canceled · lost, stage, done, total, error}."""
    folder = _folder(context)
    data = trainer.read_json(folder / "state.json")
    if not isinstance(data, dict):
        return {"state": "none", "stages": STAGES}
    state = data.get("state")
    if state == "running" and time.time() - (data.get("beat") or 0) > STALE_SEC and not _alive():
        state = "lost"
    return {"state": state, "stage": data.get("stage"), "done": data.get("done") or 0, "total": data.get("total") or 0,
            "error": data.get("error") or "", "log": str(folder / "install.log"), "stages": STAGES}


def start(context, comfy: str = "", license_ok: bool = False) -> dict:
    with _START:
        if status(context)["state"] == "running":
            raise remote.Error("busy", "이미 설치하고 있습니다.", 409)
        source = _source(context, comfy)
        if not source:
            raise remote.Error("no_engine", "ANIMA 엔진을 먼저 설치하거나 ComfyUI 폴더를 골라 주세요.", 409)
        if plan(context, comfy)["missing"] and not license_ok:
            raise remote.Error("license", "모델의 라이선스를 확인해 주세요.", 409)
        folder = _folder(context)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "cancel").unlink(missing_ok=True)
        # 프로세스가 첫 줄을 적기 전에 물어도 '설치 중' 으로 보이게 먼저 적는다
        trainer.write_json(folder / "state.json", {"state": "running", "stage": "check", "done": 0, "total": 0, "error": "", "beat": time.time()})
        command = [sys.executable, "-X", "utf8", str(remote.SCRIPT), "--home", str(remote.home()), "setup", "--comfy", source["comfy"],
                   "--loras", source["loras"], "--progress", str(folder)]
        for place in source["models"]:
            command += ["--models", place]
        if license_ok:
            command.append("--download-models")
        try:
            trainer.detach(command, folder / "install.log")
        except OSError as exc:
            trainer.write_json(folder / "state.json", {"state": "failed", "stage": "check", "error": str(exc)})
            raise remote.Error("not_started", f"설치를 시작하지 못했습니다: {exc}", 500) from exc
        return status(context)


def cancel(context) -> dict:
    if status(context)["state"] == "running":
        (_folder(context) / "cancel").touch()
    return status(context)
