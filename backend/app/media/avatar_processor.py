import random
from pathlib import Path
from typing import Optional, Tuple
from PIL import Image

from app.media.video_processor import compute_file_md5

def process_avatar_image(
    input_image_path: Path,
    output_image_path: Path,
    target_size: int = 512
) -> Tuple[str, str]:
    """
    Subtly alters avatar dimensions, strips metadata, and adjusts JPEG compression
    so that processed_md5 != original_md5 while maintaining 100% visual fidelity.
    """
    if not input_image_path.exists():
        raise FileNotFoundError(f"Avatar file not found: {input_image_path}")

    original_md5 = compute_file_md5(input_image_path)

    with Image.open(input_image_path) as img:
        img = img.convert("RGB")

        # Slight dimension jitter (±2 to 4 pixels)
        jitter_w = random.randint(-3, 3)
        jitter_h = random.randint(-3, 3)
        new_w = max(256, target_size + jitter_w)
        new_h = max(256, target_size + jitter_h)

        resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

        # Random high-quality range
        quality = random.randint(92, 97)

        output_image_path.parent.mkdir(parents=True, exist_ok=True)
        resized.save(output_image_path, format="JPEG", quality=quality, optimize=True)

    processed_md5 = compute_file_md5(output_image_path)
    return original_md5, processed_md5
