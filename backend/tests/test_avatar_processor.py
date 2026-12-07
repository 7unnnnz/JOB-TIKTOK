import pytest
import sys
from pathlib import Path
from PIL import Image

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.media.avatar_processor import process_avatar_image

def test_avatar_processing_and_hash_change(tmp_path):
    # Create test original avatar
    src_img = tmp_path / "avatar_src.jpg"
    img = Image.new("RGB", (512, 512), color=(255, 100, 100))
    img.save(src_img, format="JPEG", quality=90)

    out_img = tmp_path / "avatar_out.jpg"
    orig_md5, proc_md5 = process_avatar_image(src_img, out_img, target_size=512)

    assert out_img.exists()
    assert orig_md5 != proc_md5
    assert len(proc_md5) == 32

    # Verify altered image opens cleanly
    with Image.open(out_img) as processed:
        w, h = processed.size
        assert 505 <= w <= 520
        assert 505 <= h <= 520
