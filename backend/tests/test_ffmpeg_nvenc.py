import pytest
import sys
import shutil
import subprocess
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.media.video_processor import video_processor, compute_file_md5

def test_video_processing_with_nvenc_or_fallback(tmp_path):
    ffmpeg_bin = shutil.which("ffmpeg")
    assert ffmpeg_bin is not None

    sample_video = tmp_path / "sample.mp4"
    cmd = [
        ffmpeg_bin, "-y",
        "-f", "lavfi", "-i", "testsrc=duration=1:size=640x360:rate=30",
        "-f", "lavfi", "-i", "sine=frequency=1000:duration=1",
        "-c:v", "libx264", "-c:a", "aac",
        str(sample_video)
    ]
    subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)

    output_video = tmp_path / "processed_video.mp4"
    result = video_processor.process_video_for_upload(sample_video, output_video)

    assert result["success"] is True
    assert output_video.exists()
    assert result["hash_changed"] is True
    assert result["original_md5"] != result["processed_md5"]
    assert result["encoder"] in ["h264_nvenc", "libx264", "libx264_fallback"]
