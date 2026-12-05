"""sd-scripts 실행기 - ComfyUI 의 파이썬으로, ComfyUI 와 **다른 프로세스**에서 돈다.

    <ComfyUI 의 python> launch.py anima_train_network.py --dataset_config ... (sd-scripts 인자 그대로)

_deps 와 sd-scripts 를 sys.path 맨 앞에 넣고 스크립트를 __main__ 으로 돌린다. PYTHONPATH 는 쓰지 않는다
(윈도 포터블의 python313._pth 가 무시한다). torch 는 ComfyUI 의 site-packages 에서 그대로 온다.
"""
import os
import runpy
import sys

NODE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, NODE_DIR)
import node_contract as C  # noqa: E402

sys.path.remove(NODE_DIR)

ALLOWED_SCRIPTS = ("anima_train_network.py",)


def build_sys_path(node_dir, current):
    front = [os.path.join(node_dir, C.DEPS_DIR), os.path.join(node_dir, C.SD_SCRIPTS_DIR)]
    norm = {os.path.normcase(os.path.abspath(p)) for p in front}
    return front + [p for p in current if os.path.normcase(os.path.abspath(p or ".")) not in norm]


def resolve_script(node_dir, name):
    if name not in ALLOWED_SCRIPTS:
        raise SystemExit("허용되지 않은 스크립트: %s" % name)
    return os.path.join(node_dir, C.SD_SCRIPTS_DIR, name)


def main(argv, node_dir=NODE_DIR, run=runpy.run_path):
    if not argv:
        raise SystemExit("사용법: launch.py anima_train_network.py [인자...]")
    script = resolve_script(node_dir, argv[0])
    sys.path[:] = build_sys_path(node_dir, sys.path)
    os.chdir(os.path.dirname(script))
    sys.argv = [script] + list(argv[1:])
    return run(script, run_name="__main__")


if __name__ == "__main__":
    main(sys.argv[1:])
