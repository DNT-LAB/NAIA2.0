"""LoRA 학습 기능 - 최소 진입로(2026-12-05).

NAIA 는 학습을 직접 돌리지 않는다. 사용자가 자기 ComfyUI 에 커스텀 노드(comfyui_node/naia_lora_trainer)를
설치하고, NAIA 는 그 ComfyUI 주소를 받아 요구사항을 점검한다(entry_check).
"""
