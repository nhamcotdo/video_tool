"""Sales prompt helpers for Grok affiliate/product videos."""
from __future__ import annotations

import re
from pathlib import Path

import config


SALES_PRESETS = {
    "TikTok Shop": {
        "tone": "fast, bright, UGC-style social commerce, scroll-stopping but believable",
        "structure": (
            "0-2s product-visible hook, 2-6s product-in-use demo, "
            "6-9s benefit proof or reaction, final second call-to-action gesture"
        ),
    },
    "UGC Review": {
        "tone": "natural handheld creator review, authentic, friendly",
        "structure": (
            "creator notices the product, tests it naturally, shows a real reaction, "
            "then recommends it with a confident gesture"
        ),
    },
    "Product Hero": {
        "tone": "premium studio product commercial, clean, cinematic",
        "structure": (
            "macro product reveal, elegant camera orbit, usage/detail shot, "
            "hero beauty shot with clear product visibility"
        ),
    },
    "Problem-Solution": {
        "tone": "relatable pain point, clear transformation, practical",
        "structure": (
            "show the problem visually in the opening frame, introduce the product as the solution, "
            "demonstrate use, show relief/result"
        ),
    },
    "Flash Sale": {
        "tone": "urgent, energetic, promotional but realistic",
        "structure": (
            "fast hook, product reveal, deal/limited-time energy through acting, "
            "strong final call-to-action"
        ),
    },
}

SALES_GOALS = (
    "Chốt đơn",
    "Tăng tin tưởng",
    "Giới thiệu sản phẩm",
    "Demo công dụng",
    "Flash sale",
)

DEFAULT_CTA = "Bấm link bên dưới để nhận ưu đãi"


def sales_preset_names() -> list[str]:
    return list(SALES_PRESETS.keys())


def sales_goal_names() -> list[str]:
    return list(SALES_GOALS)


def product_name_from_path(path: str) -> str:
    stem = Path(path).stem if path else "san pham"
    stem = re.sub(r"[_-]+", " ", stem)
    stem = re.sub(r"\b\d{5,}\b", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip()
    return stem or "san pham"


def _clean(value: str, fallback: str = "") -> str:
    value = " ".join((value or "").split())
    return value or fallback


def build_default_sales_prompt(
    product_image_path: str = "",
    preset: str = "TikTok Shop",
    goal: str = "Chốt đơn",
    audience: str = "",
    offer: str = "",
    cta: str = DEFAULT_CTA,
) -> str:
    """Prompt ngắn người dùng có thể sửa trong UI."""
    product_name = product_name_from_path(product_image_path)
    preset_data = SALES_PRESETS.get(preset) or SALES_PRESETS["TikTok Shop"]
    audience = _clean(audience, "người mua online trên TikTok/Facebook")
    offer = _clean(offer, "ưu đãi hấp dẫn hôm nay")
    cta = _clean(cta, DEFAULT_CTA)
    return (
        f"Sản phẩm: {product_name}. "
        f"Mục tiêu: {goal}. "
        f"Tệp khách: {audience}. "
        f"Ưu đãi/điểm nhấn: {offer}. "
        "Logic cảnh: hook 0-2s có sản phẩm trong khung hình, demo công dụng ở giữa, "
        "phản ứng/kết quả rõ ràng, kết thúc bằng CTA mua hàng. "
        f"Phong cách: {preset} - {preset_data['tone']}. "
        f"CTA: {cta}."
    )


def build_grok_sales_prompt(
    user_prompt: str,
    *,
    has_character: bool,
    has_product: bool,
    product_image_path: str = "",
    preset: str = "TikTok Shop",
    goal: str = "Chốt đơn",
    audience: str = "",
    offer: str = "",
    cta: str = DEFAULT_CTA,
    duration: int = 10,
    aspect_ratio: str = "9:16",
) -> str:
    """Prompt đầy đủ gửi vào Grok cho một clip bán hàng."""
    preset_data = SALES_PRESETS.get(preset) or SALES_PRESETS["TikTok Shop"]
    product_name = product_name_from_path(product_image_path)
    user_prompt = _clean(
        user_prompt,
        build_default_sales_prompt(product_image_path, preset, goal, audience, offer, cta),
    )
    audience = _clean(audience, "online shoppers")
    offer = _clean(offer, "the key product benefit or offer")
    cta = _clean(cta, DEFAULT_CTA)

    if has_character and has_product:
        reference_block = (
            "Image 1 is the recurring human presenter. Image 2 is the product. "
            "Keep the presenter identical to image 1 and represent the product from image 2 accurately."
        )
    elif has_character:
        reference_block = (
            "The attached image is the human presenter reference. Keep face, hairstyle, outfit, "
            "skin tone, and body proportions consistent."
        )
    elif has_product:
        reference_block = (
            "The attached image is the product reference. Recreate the product accurately: "
            "shape, color, material, logo/packaging layout, and key visible details."
        )
    else:
        reference_block = "No reference image. Generate the product scene from the product brief only."

    template = config.get_prompt("sales_prompt_framework")
    values = {
        "duration": int(duration or 10),
        "aspect_ratio": aspect_ratio or "9:16",
        "reference_block": reference_block,
        "product_name": product_name,
        "product_prompt": user_prompt,
        "preset": preset,
        "preset_tone": preset_data["tone"],
        "shot_structure": preset_data["structure"],
        "goal": goal,
        "audience": audience,
        "offer": offer,
        "cta": cta,
    }
    try:
        return template.format(**values)
    except Exception:
        return (
            f"Create one {values['duration']}-second vertical {values['aspect_ratio']} sales video.\n\n"
            f"REFERENCE: {reference_block}\n\n"
            f"PRODUCT: {product_name}\n"
            f"BRIEF: {user_prompt}\n"
            f"GOAL: {goal}\n"
            f"AUDIENCE: {audience}\n"
            f"OFFER: {offer}\n"
            f"STYLE: {preset} - {preset_data['tone']}\n"
            f"STRUCTURE: {preset_data['structure']}\n"
            f"CTA: {cta}\n\n"
            "Rules: show the product clearly in the first 2 seconds, keep it accurate, "
            "use realistic human hands or presenter action when helpful, no subtitles, "
            "no text overlays, no watermarks, smooth motion, commercial lighting."
        )
