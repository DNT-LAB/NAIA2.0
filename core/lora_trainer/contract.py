"""LoRA 학습 최소 진입로 계약 - NAIA 와 ComfyUI 커스텀 노드가 함께 지키는 값.

⚠️ 노드 쪽 사본 = comfyui_node/naia_lora_trainer/node_contract.py. 노드는 NAIA 를 import 하지 않으므로
값을 두 곳에 적고, 시험(tests/lora_trainer/test_node_health.py)이 둘이 같은지 지킨다.

수치의 근거(원격 RTX 4090 · 2026-12-03~05 실측):
- 학습 VRAM ≈ 8.4GB(batch 2 · 1024 · gradient checkpointing) → 카드 12GB 미만은 막고, 여유 10GB 미만은 경고만.
- 50장 한 번 학습 ≈ 데이터 225MB + 16에폭 출력 1.4GB → 2GB 미만은 막고, 5GB 미만은 경고.
- sd-scripts 88ff6b5 + torch 2.11 에서만 끝까지 돌려 봤다 → 다른 torch(2.4 이상)는 '미검증' 경고.
"""
from __future__ import annotations

import copy
from pathlib import Path

NODE_CONTRACT = "naia.lora_train"
NODE_CONTRACT_VERSION = 1
NODE_FOLDER = "naia_lora_trainer"
HEALTH_PATH = "/naia/lora-train/health"
SD_SCRIPTS_COMMIT = "88ff6b5391e89822d0463df8769591273d0d28b1"
NODE_SOURCE_DIR = Path(__file__).resolve().parent / "comfyui_node" / NODE_FOLDER

GIB = 1024 ** 3
VRAM_TOTAL_MIN_GB = 12
VRAM_FREE_WARN_GB = 10
DISK_FAIL_GB = 2
DISK_WARN_GB = 5
PYTHON_MIN = (3, 10)
TORCH_MIN = (2, 4)                 # bitsandbytes(AdamW8bit) 가 요구
TORCH_VERIFIED = ((2, 11),)        # 실제로 학습을 끝까지 돌려 본 판

MODELS = {
    "model_dit": {"loader": "UNETLoader", "field": "unet_name", "filename": "anima-base-v1.0.safetensors",
                  "folder": "models/diffusion_models"},
    "model_te": {"loader": "CLIPLoader", "field": "clip_name", "filename": "qwen_3_06b_base.safetensors",
                 "folder": "models/text_encoders"},
    "model_vae": {"loader": "VAELoader", "field": "vae_name", "filename": "qwen_image_vae.safetensors",
                  "folder": "models/vae"},
}

_INSTALL = "ComfyUI 를 켠 파이썬으로 custom_nodes/naia_lora_trainer/install.py 를 한 번 실행하세요."

# 화면은 이 표를 그대로 그린다 - 글을 화면에서 짓지 않는다. hint 는 상태별(fail/warn).
REQUIREMENTS = [
    {"id": "comfyui", "group": "ComfyUI", "label": "ComfyUI 연결", "need": "주소가 열려 있고 /system_stats 가 답한다",
     "hint": {"fail": "ComfyUI 가 켜져 있는지, 주소 · 포트가 맞는지 확인하세요. 원격이면 터널 · 방화벽도 확인하세요."}},
    {"id": "gpu", "group": "GPU", "label": "NVIDIA GPU", "need": "CUDA 로 도는 NVIDIA 그래픽카드",
     "hint": {"fail": "CUDA 를 쓰는 NVIDIA 카드에서만 학습할 수 있습니다(CPU · AMD · Apple 은 안 됨)."}},
    {"id": "vram", "group": "GPU", "label": "VRAM",
     "need": f"카드 {VRAM_TOTAL_MIN_GB}GB 이상 · 학습 중 여유 {VRAM_FREE_WARN_GB}GB",
     "hint": {"fail": f"학습에 약 8.4GB 가 듭니다 - {VRAM_TOTAL_MIN_GB}GB 미만 카드는 지원하지 않습니다.",
              "warn": "지금 다른 작업이 VRAM 을 쥐고 있습니다. 학습 전에 생성 · 다른 ComfyUI 를 멈추세요."}},
    {"id": "python", "group": "ComfyUI", "label": "Python", "need": "3.10 이상",
     "hint": {"fail": "sd-scripts 는 Python 3.10 이상이 필요합니다. 최신 ComfyUI 로 바꾸세요."}},
    {"id": "torch", "group": "ComfyUI", "label": "PyTorch", "need": "CUDA 판 2.4 이상 (검증한 판: 2.11)",
     "hint": {"fail": "CUDA 판 PyTorch 2.4 이상이 필요합니다(AdamW8bit · bitsandbytes).",
              "warn": "이 판에서는 아직 학습을 끝까지 돌려 보지 않았습니다 - 돌 가능성이 높지만 확인되지 않았습니다."}},
    {"id": "model_dit", "group": "모델", "label": "학습 기준 모델",
     "need": f"{MODELS['model_dit']['filename']} → {MODELS['model_dit']['folder']}",
     "hint": {"fail": "Hugging Face circlestone-labs/Anima 에서 받아 diffusion_models 에 넣으세요(비상업 라이선스)."}},
    {"id": "model_te", "group": "모델", "label": "텍스트 인코더",
     "need": f"{MODELS['model_te']['filename']} → {MODELS['model_te']['folder']}",
     "hint": {"fail": "ANIMA 생성에 쓰는 것과 같은 파일입니다. text_encoders 에 넣으세요."}},
    {"id": "model_vae", "group": "모델", "label": "VAE",
     "need": f"{MODELS['model_vae']['filename']} → {MODELS['model_vae']['folder']}",
     "hint": {"fail": "ANIMA 생성에 쓰는 것과 같은 파일입니다. vae 에 넣으세요."}},
    {"id": "node", "group": "학습 노드", "label": "NAIA 학습 노드",
     "need": f"custom_nodes/{NODE_FOLDER} (계약 v{NODE_CONTRACT_VERSION})",
     "hint": {"fail": f"{NODE_FOLDER} 폴더를 ComfyUI/custom_nodes 에 넣고 ComfyUI 를 다시 켜세요."}},
    {"id": "sd_scripts", "group": "학습 노드", "label": "sd-scripts", "need": f"커밋 {SD_SCRIPTS_COMMIT[:7]} 고정",
     "hint": {"fail": _INSTALL}},
    {"id": "deps", "group": "학습 노드", "label": "학습 패키지",
     "need": "노드의 _deps 에 따로 설치(ComfyUI 패키지는 건드리지 않음)",
     "hint": {"fail": _INSTALL}},
    {"id": "disk", "group": "학습 노드", "label": "디스크 여유", "need": f"{DISK_WARN_GB}GB 이상 (한 번 학습 ≈ 1.6GB)",
     "hint": {"fail": f"노드가 있는 드라이브에 {DISK_FAIL_GB}GB 도 남지 않았습니다.",
              "warn": f"{DISK_WARN_GB}GB 미만 - 한두 번 학습하면 찹니다."}},
]


def requirements() -> list[dict]:
    """상태 없이 요구사항 줄만(점검 전 화면 · 안내용)."""
    out = []
    for row in REQUIREMENTS:
        item = {k: v for k, v in row.items() if k != "hint"}
        out.append(copy.deepcopy(item))
    return out


def contract_summary() -> dict:
    return {
        "node_contract": NODE_CONTRACT,
        "node_contract_version": NODE_CONTRACT_VERSION,
        "node_folder": NODE_FOLDER,
        "health_path": HEALTH_PATH,
        "sd_scripts_commit": SD_SCRIPTS_COMMIT,
    }
