"""NAIA LoRA trainer - ComfyUI 커스텀 노드(최소 진입로 v1).

지금은 노드를 하나도 등록하지 않고, NAIA 가 점검할 상태 주소 하나만 연다:

    GET /naia/lora-train/health   → health.build_health() (파일만 본다)

설치: 이 폴더를 ComfyUI/custom_nodes/ 에 넣고, ComfyUI 를 켜는 그 파이썬으로 install.py 를 한 번 실행한 뒤
ComfyUI 를 다시 켠다.
"""
import asyncio
import os

from .health import build_health
from .node_contract import HEALTH_PATH

NODE_CLASS_MAPPINGS = {}
NODE_DISPLAY_NAME_MAPPINGS = {}
NODE_DIR = os.path.dirname(os.path.abspath(__file__))

try:                                    # ComfyUI 밖(시험 · NAIA)에서 읽어도 깨지지 않게
    from aiohttp import web
    from server import PromptServer
except ImportError:
    PromptServer = None

if PromptServer is not None and getattr(PromptServer, "instance", None) is not None:
    @PromptServer.instance.routes.get(HEALTH_PATH)
    async def naia_lora_train_health(request):
        # 파일 조회 · 디스크 용량은 느린 드라이브에서 멈출 수 있다 - ComfyUI 의 이벤트 루프 밖에서
        return web.json_response(await asyncio.to_thread(build_health, NODE_DIR))

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]
