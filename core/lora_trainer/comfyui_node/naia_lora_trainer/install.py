"""NAIA LoRA trainer 설치 - ComfyUI 를 켜는 **그 파이썬**으로 한 번 실행한다.

    윈도 포터블:  python_embeded\\python.exe ComfyUI\\custom_nodes\\naia_lora_trainer\\install.py
    그 밖:        <ComfyUI 의 python> custom_nodes/naia_lora_trainer/install.py

하는 일(ComfyUI 의 패키지는 하나도 바꾸지 않는다):
  1. sd-scripts 를 고정 커밋의 압축본으로 받아(git 불필요 · sha256 확인) sd-scripts/ 에 푼다.
  2. 학습 패키지를 requirements_lock.txt 그대로 _deps/ 에 따로 깐다
     (pip --no-deps --only-binary=:all: --target - venv · ensurepip · PYTHONPATH 가 없는 윈도 포터블에서도 된다).
     torch · numpy 는 깔지 않고 ComfyUI 의 것을 빌린다.
  3. install_receipt.json 을 남긴다 - ComfyUI 안의 health 는 이것과 파일만 본다.

새로 받은 것은 *.partial 에 먼저 만들고 다 된 뒤에 바꿔 끼운다 - 중간에 실패해도 전에 깔린 것은 그대로다.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

NODE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, NODE_DIR)
import node_contract as C  # noqa: E402  (설치는 패키지 밖에서 단독 실행된다)

sys.path.remove(NODE_DIR)


def pip_command(python_exe, target, lock):
    return [python_exe, "-m", "pip", "install", "--no-deps", "--only-binary=:all:", "--no-input",
            "--disable-pip-version-check", "--target", target, "-r", lock]


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def http_download(url, dest):
    with urllib.request.urlopen(url, timeout=60) as res, open(dest, "wb") as out:
        shutil.copyfileobj(res, out)


def read_receipt(node_dir):
    try:
        with open(os.path.join(node_dir, C.RECEIPT_NAME), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def recover_old(final):
    """바꿔 끼우는 도중에 꺼져 final 은 없고 final.old 만 남았으면 되살린다(지우지 않는다)."""
    old = final + ".old"
    if os.path.exists(old):
        if os.path.exists(final):
            shutil.rmtree(old, ignore_errors=True)      # 바꿔 끼우기는 끝났고 치우기만 못 한 것
        else:
            os.replace(old, final)


def _replace_dir(partial, final):
    """partial 을 final 자리에 끼운다. 끼우다 실패하면(윈도 파일 잠금 등) 옛 final 을 되돌려 놓는다."""
    recover_old(final)
    old = final + ".old"
    had_old = os.path.exists(final)
    if had_old:
        os.replace(final, old)
    try:
        os.replace(partial, final)
    except BaseException:
        if had_old and not os.path.exists(final):
            os.replace(old, final)
        raise
    if had_old:
        shutil.rmtree(old, ignore_errors=True)


def missing_modules(deps_dir):
    return [m for m in C.REQUIRED_MODULES
            if not (os.path.isdir(os.path.join(deps_dir, m)) or os.path.isfile(os.path.join(deps_dir, m + ".py")))]


def install_sd_scripts(node_dir, *, download=http_download, log=print):
    final = os.path.join(node_dir, C.SD_SCRIPTS_DIR)
    partial = final + ".partial"
    if os.path.exists(partial):
        shutil.rmtree(partial)
    # 받은 압축본은 노드 폴더 안 임시 파일 - 성공 · 실패 모두 지운다
    fd, zip_path = tempfile.mkstemp(prefix="sd-scripts-", suffix=".zip", dir=node_dir)
    os.close(fd)
    try:
        log("sd-scripts %s 받는 중..." % C.SD_SCRIPTS_COMMIT[:7])
        download(C.SD_SCRIPTS_ZIP_URL, zip_path)
        got = sha256_file(zip_path)
        if got != C.SD_SCRIPTS_ZIP_SHA256:
            raise RuntimeError("sd-scripts 압축본 해시가 다릅니다: %s" % got)
        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
            root = names[0].split("/", 1)[0] + "/"
            os.makedirs(partial)
            for name in names:
                if not name.startswith(root) or name == root:
                    continue
                rel = name[len(root):]
                if rel.startswith("/") or ".." in rel.split("/"):
                    raise RuntimeError("압축본 경로가 이상합니다: %s" % name)
                dest = os.path.join(partial, *rel.split("/"))
                if name.endswith("/"):
                    os.makedirs(dest, exist_ok=True)
                else:
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    with zf.open(name) as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out)
        if not os.path.isfile(os.path.join(partial, C.SD_SCRIPTS_MARKER)):
            raise RuntimeError("압축본에 %s 가 없습니다" % C.SD_SCRIPTS_MARKER)
        _replace_dir(partial, final)
    finally:
        if os.path.exists(zip_path):
            os.remove(zip_path)
        if os.path.exists(partial):
            shutil.rmtree(partial, ignore_errors=True)


def install_deps(node_dir, *, python_exe=sys.executable, run=subprocess.run, log=print):
    final = os.path.join(node_dir, C.DEPS_DIR)
    partial = final + ".partial"
    if os.path.exists(partial):
        shutil.rmtree(partial)
    lock = os.path.join(node_dir, C.LOCK_NAME)
    log("학습 패키지 설치 중(_deps)...")
    try:
        result = run(pip_command(python_exe, partial, lock))
        if getattr(result, "returncode", 1) != 0:
            raise RuntimeError("pip 설치 실패(코드 %s)" % getattr(result, "returncode", "?"))
        missing = missing_modules(partial)
        if missing:
            raise RuntimeError("설치 뒤에도 없는 모듈: %s" % ", ".join(missing))
        _replace_dir(partial, final)
    finally:
        if os.path.exists(partial):
            shutil.rmtree(partial, ignore_errors=True)


def install(node_dir=NODE_DIR, *, download=http_download, run=subprocess.run, python_exe=sys.executable,
            python_version=None, log=print, force=False):
    if python_version is None:
        if sys.version_info[:2] < (3, 10):
            raise RuntimeError("Python 3.10 이상이 필요합니다")
        python_version = "%d.%d" % sys.version_info[:2]
    recover_old(os.path.join(node_dir, C.SD_SCRIPTS_DIR))
    recover_old(os.path.join(node_dir, C.DEPS_DIR))
    receipt = read_receipt(node_dir)
    have_sd = os.path.isfile(os.path.join(node_dir, C.SD_SCRIPTS_DIR, C.SD_SCRIPTS_MARKER))
    if force or not have_sd or receipt.get("sd_scripts_commit") != C.SD_SCRIPTS_COMMIT:
        install_sd_scripts(node_dir, download=download, log=log)
    lock_sha = sha256_file(os.path.join(node_dir, C.LOCK_NAME))
    deps_dir = os.path.join(node_dir, C.DEPS_DIR)
    if force or receipt.get("python") != python_version or receipt.get("lock_sha256") != lock_sha \
            or not os.path.isdir(deps_dir) or missing_modules(deps_dir):
        install_deps(node_dir, python_exe=python_exe, run=run, log=log)
    new = {"contract_version": C.CONTRACT_VERSION, "node_version": C.NODE_VERSION, "python": python_version,
           "sd_scripts_commit": C.SD_SCRIPTS_COMMIT, "lock_sha256": lock_sha,
           "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    tmp = os.path.join(node_dir, C.RECEIPT_NAME + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(new, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, os.path.join(node_dir, C.RECEIPT_NAME))
    log("설치 끝 - ComfyUI 를 다시 켜고 NAIA 에서 다시 점검하세요.")
    return new


if __name__ == "__main__":
    try:
        install(force="--force" in sys.argv[1:])
    except Exception as exc:  # 사용자에게는 한 줄로
        print("설치 실패: %s" % exc, file=sys.stderr)
        sys.exit(1)
