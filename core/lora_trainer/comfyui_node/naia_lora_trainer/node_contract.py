"""NAIA 와 맞춘 계약 값 - NAIA 쪽 원본은 core/lora_trainer/contract.py(시험이 둘이 같은지 지킨다).

이 폴더는 사용자의 ComfyUI/custom_nodes 로 통째 옮겨 설치한다. NAIA 모듈을 import 하지 않는다.
"""

CONTRACT = "naia.lora_train"
CONTRACT_VERSION = 1
NODE_VERSION = "0.1.0"
HEALTH_PATH = "/naia/lora-train/health"

SD_SCRIPTS_REPO = "kohya-ss/sd-scripts"
SD_SCRIPTS_COMMIT = "88ff6b5391e89822d0463df8769591273d0d28b1"
SD_SCRIPTS_ZIP_URL = "https://codeload.github.com/kohya-ss/sd-scripts/zip/" + SD_SCRIPTS_COMMIT
SD_SCRIPTS_ZIP_SHA256 = "1b5226307ea8d42148e05dd804c33b8d46f2897be596e55ae59e966060a34302"   # 2026-12-05 받은 값
SD_SCRIPTS_MARKER = "anima_train_network.py"

RECEIPT_NAME = "install_receipt.json"
DEPS_DIR = "_deps"
SD_SCRIPTS_DIR = "sd-scripts"
LOCK_NAME = "requirements_lock.txt"

# _deps 에 있어야 학습이 시작되는 import 이름(폴더 또는 .py). 전부는 아니고 빠지면 바로 죽는 것들.
REQUIRED_MODULES = (
    "accelerate", "bitsandbytes", "cv2", "diffusers", "einops", "ftfy", "huggingface_hub", "imagesize",
    "rich", "safetensors", "sentencepiece", "tensorboard", "tokenizers", "toml", "transformers", "voluptuous",
)
