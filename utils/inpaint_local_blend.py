"""인페인트 결과를 원본 위에 붙인다 - NAI 웹이 브라우저에서 하는 합성과 같은 순서.

NAI 웹은 ``add_original_image: false`` 로 받은 그림을 스스로 원본에 붙인다(웹 번들 실독 2026-12-02):

    1/8 마스크 -> 4칸 넓힘(9x9 최댓값 = 원본 기준 32px) -> 8배 확대(최근접) -> 상자 블러(반경 20) 두 번 -> 그 값을 알파로
    out = 생성 * a + 원본 * (1 - a)

경계가 마스크 밖 32px 지점에서 반반이 되고 약 72px 밖에서 원본만 남는다. 서버의 ``add_original_image: true`` 와
달리 **마스크 밖 가장자리 한 띠는 생성된 그림이 섞인다** - 이음매를 흐리는 대신 그 띠의 원본은 조금 바뀐다.
"""

from __future__ import annotations

import io
from typing import Any

from PIL import Image, ImageFilter

MASK_SCALE = 8            # NAI 마스크 한 칸 = 8px
DILATE_CELLS = 4          # 1/8 격자에서 넓히는 칸 수(웹: dilate(4))
BLUR_RADIUS = 20          # 원본 크기에서의 상자 블러 반경(웹: blur(20, 2))
BLUR_PASSES = 2
MASK_THRESHOLD = 128      # api_service._process_mask_data 와 같은 문턱 - **보낸 마스크와 같은 칸**을 쓴다


def _open(image: Any) -> Image.Image:
    if isinstance(image, Image.Image):
        return image
    opened = Image.open(io.BytesIO(bytes(image)))
    opened.load()
    return opened


def blend_alpha(mask: Any, size: tuple[int, int]) -> Image.Image:
    """보낸 마스크(1/8 격자 · 흰색 = 다시 그림)에서 합성용 알파(L · ``size``)를 만든다."""
    width, height = int(size[0]), int(size[1])
    small = _open(mask).convert("L").point(lambda value: 255 if value > MASK_THRESHOLD else 0)
    cells = (max(1, round(width / MASK_SCALE)), max(1, round(height / MASK_SCALE)))
    if small.size != cells:
        # 1/8 격자가 아닌 마스크(다른 호출자)도 같은 격자로 맞춘 뒤 넓힌다.
        small = small.resize(cells, Image.NEAREST)
    small = small.filter(ImageFilter.MaxFilter(DILATE_CELLS * 2 + 1))
    alpha = small.resize((width, height), Image.NEAREST)
    for _ in range(BLUR_PASSES):
        alpha = alpha.filter(ImageFilter.BoxBlur(BLUR_RADIUS))
    return alpha


def blend_over_original(generated: Any, original: Any, mask: Any) -> Image.Image:
    """생성 결과를 원본 위에 붙인 그림. 결과가 RGBA 면 알파(NAI 스텔스 메타데이터)는 결과 것을 그대로 둔다.

    원본 크기가 결과와 다르면 결과 크기로 맞춘다(서버도 보낸 그림을 요청 해상도로 맞춰 쓴다).
    """
    result = _open(generated)
    base = _open(original).convert("RGB")
    if base.size != result.size:
        base = base.resize(result.size, Image.LANCZOS)
    alpha = blend_alpha(mask, result.size)
    blended = Image.composite(result.convert("RGB"), base, alpha)
    if result.mode == "RGBA":
        blended.putalpha(result.getchannel("A"))
    return blended
