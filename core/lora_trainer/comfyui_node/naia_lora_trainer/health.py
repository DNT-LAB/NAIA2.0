"""학습 노드 상태 - 파일만 본다.

⚠️ ComfyUI 프로세스 안에서 돈다. sd-scripts · _deps 를 import 하지 않는다(transformers 5.17 이 ComfyUI 의
4.55 를 밀어내면 사용자 ComfyUI 가 깨진다). git 도 부르지 않는다(윈도 포터블엔 없을 수 있다) - 커밋은
install.py 가 남긴 영수증에서 읽는다. 절대 경로 · 사용자 이름은 내보내지 않는다.
"""
import hashlib
import json
import os
import shutil
import sys

from .node_contract import (CONTRACT, CONTRACT_VERSION, DEPS_DIR, LOCK_NAME, NODE_VERSION, RECEIPT_NAME,
                            REQUIRED_MODULES, SD_SCRIPTS_DIR, SD_SCRIPTS_MARKER)


def _read_receipt(node_dir):
    try:
        with open(os.path.join(node_dir, RECEIPT_NAME), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def lock_sha256(node_dir):
    """고정 목록 파일의 해시(작은 파일). 없으면 None."""
    try:
        with open(os.path.join(node_dir, LOCK_NAME), "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


def _has_module(deps_dir, name):
    return (os.path.isdir(os.path.join(deps_dir, name))
            or os.path.isfile(os.path.join(deps_dir, name + ".py")))


def build_health(node_dir, *, python_version=None, disk_usage=shutil.disk_usage):
    node_dir = str(node_dir)
    python_version = python_version or "%d.%d" % sys.version_info[:2]
    receipt = _read_receipt(node_dir)

    sd_present = os.path.isfile(os.path.join(node_dir, SD_SCRIPTS_DIR, SD_SCRIPTS_MARKER))
    commit = receipt.get("sd_scripts_commit") if receipt else None
    sd_scripts = {"present": sd_present, "commit": commit if sd_present and isinstance(commit, str) else None}

    deps_dir = os.path.join(node_dir, DEPS_DIR)
    missing = [m for m in REQUIRED_MODULES if not _has_module(deps_dir, m)] if os.path.isdir(deps_dir) else list(REQUIRED_MODULES)
    reason = ""
    if receipt is None:
        reason = "설치 영수증 없음"
    elif receipt.get("python") != python_version:
        # 휠은 cp312 / cp313 처럼 파이썬 판에 묶인다 - ComfyUI 파이썬이 바뀌면 다시 깔아야 한다
        reason = "python %s -> %s (다시 설치)" % (receipt.get("python"), python_version)
    elif receipt.get("lock_sha256") != lock_sha256(node_dir):
        # 노드를 새 판으로 바꿔 고정 목록이 달라졌는데 _deps 는 옛것
        reason = "패키지 목록이 바뀜 (다시 설치)"
    deps = {"present": not missing and not reason, "missing": missing, "reason": reason}

    if sd_scripts["present"] and deps["present"] and sd_scripts["commit"]:
        state = "installed"
    elif sd_present or os.path.isdir(deps_dir) or receipt is not None:
        state = "partial"
    else:
        state = "not_installed"

    try:
        free = int(disk_usage(node_dir).free)
    except (OSError, ValueError, AttributeError, TypeError):
        free = None

    return {
        "contract": CONTRACT,
        "contract_version": CONTRACT_VERSION,
        "node_version": NODE_VERSION,
        "python": python_version,
        "install": {"state": state},
        "sd_scripts": sd_scripts,
        "deps": deps,
        "disk": {"free_bytes": free},
    }
