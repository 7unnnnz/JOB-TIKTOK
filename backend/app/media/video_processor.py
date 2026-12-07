import os
import re
import json
import shutil
import hashlib
import random
import subprocess
from pathlib import Path
from typing import Dict, Any, Tuple, Optional
from app.services.resource_guard import check_nvenc_available
from app.core.config import settings
from app.core.logging import logger


def compute_file_md5(file_path: Path) -> str:
    hasher = hashlib.md5()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


class VideoProcessor:
    """
    High-performance Anti-Shadowban & Full-HD Standardization Video Pipeline.
    Prioritizes NVIDIA RTX 5060 NVENC (h264_nvenc) with automatic fallback to libx264.

    Upgrades applied to defeat TikTok Visual Hash (pHash), Audio Fingerprint, MD5, AND Low-Quality checks:
    - Portrait videos (< 1080x1920 or >= 1080p): denoised (hqdn3d when upscaling) + Lanczos upscale/standardize
      to exact 1080x1920 (9:16), subtle micro-rotation (±0.45°–0.8°), edge-safe crop, adaptive unsharp, color grade,
      micro film grain, trim 0.15–0.3s start, speed 1.03x–1.055x.
    - Landscape videos (16:9): automatically framed into 1080x1920 with blurred background (no black letterbox bars).
    - Quality floor: ensures FPS >= 30, high visual fidelity (CQ 19–21, NVENC p5), AAC 192k audio, full metadata strip.
    """

    TARGET_W = 1080
    TARGET_H = 1920

    def __init__(self):
        self._ffmpeg_bin: Optional[str] = None
        self._ffprobe_bin: Optional[str] = None
        self._use_nvenc: Optional[bool] = None

    @property
    def ffmpeg_bin(self) -> str:
        if self._ffmpeg_bin is None:
            self._ffmpeg_bin = shutil.which("ffmpeg")
            if not self._ffmpeg_bin:
                raise RuntimeError("Không tìm thấy công cụ FFmpeg trên hệ thống Windows!")
        return self._ffmpeg_bin

    @property
    def ffprobe_bin(self) -> Optional[str]:
        if self._ffprobe_bin is None:
            self._ffprobe_bin = shutil.which("ffprobe")
        return self._ffprobe_bin

    @property
    def use_nvenc(self) -> bool:
        if self._use_nvenc is None:
            self._use_nvenc = bool(check_nvenc_available() and settings.FFMPEG_USE_NVENC)
        return self._use_nvenc

    @use_nvenc.setter
    def use_nvenc(self, value: bool) -> None:
        self._use_nvenc = bool(value)

    @staticmethod
    def _parse_fps(rate_str: Optional[str]) -> float:
        if not rate_str or rate_str in ("0/0", "N/A"):
            return 30.0
        try:
            if "/" in rate_str:
                num, den = rate_str.split("/", 1)
                den_f = float(den)
                return float(num) / den_f if den_f > 0 else 30.0
            return float(rate_str)
        except Exception:
            return 30.0

    def _probe_via_ffmpeg_stderr(self, input_path: Path) -> Tuple[float, bool, int, int, int, float]:
        """Fallback đọc thông tin video trực tiếp từ `ffmpeg -i` khi hệ thống không có `ffprobe`."""
        duration = 10.0
        has_audio = False
        sample_rate = 44100
        width, height = 1080, 1920
        fps = 30.0
        try:
            res = subprocess.run(
                [self.ffmpeg_bin, "-hide_banner", "-protocol_whitelist", "file,pipe", "-i", str(input_path.resolve())],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=10,
            )
            txt = res.stderr or ""

            m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", txt)
            if m_dur:
                duration = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))

            m_vid = re.search(r"Stream\s+#\d+:\d+.*?Video:[^\n]+", txt)
            if m_vid:
                vline = m_vid.group(0)
                m_res = re.search(r",\s*(\d{2,5})x(\d{2,5})\b", vline)
                if m_res:
                    width, height = int(m_res.group(1)), int(m_res.group(2))
                m_fps = re.search(r",\s*(\d+(?:\.\d+)?)\s*fps\b", vline)
                if m_fps:
                    fps = float(m_fps.group(1))
                # Kiểm tra xoay 90/270 độ từ điện thoại
                m_rot = re.search(r"(?:rotation of|rotate\s*:)\s*(-?\d+)", txt, re.I)
                if m_rot and (abs(int(m_rot.group(1))) % 180 == 90):
                    width, height = height, width

            m_aud = re.search(r"Stream\s+#\d+:\d+.*?Audio:[^\n]+", txt)
            if m_aud:
                has_audio = True
                m_sr = re.search(r"(\d{4,6})\s*Hz", m_aud.group(0))
                if m_sr:
                    sample_rate = int(m_sr.group(1))
        except Exception as e:
            logger.debug(f"Lỗi fallback probe via ffmpeg -i: {e}")
        return duration, has_audio, sample_rate, width, height, fps

    def _probe_media_info(self, input_path: Path) -> Tuple[float, bool, int, int, int, float]:
        """
        Inspects input video using ffprobe (with automatic fallback to `ffmpeg -i`).
        Returns (duration_sec, has_audio, audio_sample_rate, width, height, fps).
        """
        if not self.ffprobe_bin:
            return self._probe_via_ffmpeg_stderr(input_path)

        try:
            cmd = [
                self.ffprobe_bin,
                "-v", "quiet",
                "-print_format", "json",
                "-show_format",
                "-show_streams",
                str(input_path.resolve()),
            ]
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
            if res.returncode != 0:
                return 10.0, True, 44100, 1080, 1920, 30.0
            info = json.loads(res.stdout or "{}")
            duration = float(info.get("format", {}).get("duration", 10.0) or 10.0)
            has_audio = False
            sample_rate = 44100
            width = 1080
            height = 1920
            fps = 30.0

            for st in info.get("streams", []):
                ctype = st.get("codec_type")
                if ctype == "video":
                    w = int(st.get("width") or 1080)
                    h = int(st.get("height") or 1920)
                    # Xử lý rotation metadata trên video quay điện thoại (90 / -90 / 270)
                    rot = 0
                    tags = st.get("tags") or {}
                    if str(tags.get("rotate", "")).lstrip("-").isdigit():
                        rot = abs(int(tags["rotate"])) % 180
                    else:
                        for sd in st.get("side_data_list") or []:
                            if "rotation" in sd:
                                try:
                                    rot = abs(int(sd["rotation"])) % 180
                                except Exception:
                                    pass
                    if rot == 90:
                        width, height = h, w
                    else:
                        width, height = w, h
                    fps = self._parse_fps(st.get("avg_frame_rate") or st.get("r_frame_rate"))
                elif ctype == "audio" and not has_audio:
                    has_audio = True
                    sr = st.get("sample_rate")
                    if sr and str(sr).isdigit():
                        sample_rate = int(sr)

            return duration, has_audio, sample_rate, width, height, fps
        except Exception:
            return 10.0, True, 44100, 1080, 1920, 30.0

    def process_video_for_upload(
        self,
        input_path: Path,
        output_path: Path
    ) -> Dict[str, Any]:
        """
        Processes a video file into exact 1080x1920 Full HD with anti-shadowban visual/audio/metadata
        transformations via GPU NVENC (or CPU fallback).
        """
        if not input_path.exists():
            raise FileNotFoundError(f"Video file không tồn tại: {input_path}")

        original_md5 = compute_file_md5(input_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        duration, has_audio, sample_rate, src_w, src_h, src_fps = self._probe_media_info(input_path)
        is_landscape = src_w > src_h
        is_upscaled = (not is_landscape) and (src_w < self.TARGET_W or src_h < self.TARGET_H)
        force_30fps = src_fps < 29.5

        if src_w < 360 and src_h < 360:
            logger.warning(
                f"Video nguồn {input_path.name} có độ phân giải rất thấp ({src_w}x{src_h}). "
                f"Hệ thống vẫn upscale lên 1080x1920 nhưng nên ưu tiên tải nguồn >= 720p."
            )

        # 1. Temporal parameters
        trim_start = round(random.uniform(0.15, 0.30), 2) if duration > 4.0 else 0.0
        speed_factor = round(random.uniform(1.03, 1.055), 3)
        pts_factor = round(1.0 / speed_factor, 4)

        # 2. Geometric & Visual Hash Breaker parameters
        rot_angle = round(random.choice([-1, 1]) * random.uniform(0.008, 0.014), 4)  # ±0.45° to ±0.8°
        brightness = round(random.uniform(0.012, 0.025), 3)
        contrast = round(random.uniform(1.025, 1.055), 3)
        saturation = round(random.uniform(1.04, 1.11), 3)
        gamma = round(random.uniform(0.985, 1.025), 3)
        cq_val = str(random.randint(19, 21))

        vf: Optional[str] = None
        filter_complex: Optional[str] = None

        if is_landscape:
            # Clip ngang (16:9) -> lồng vào khung 1080x1920 có nền mờ blur (không viền đen dày)
            denoise_part = "hqdn3d=1.5:1.5:4:4," if src_w < 1080 else ""
            sharp_part = "unsharp=5:5:0.50:3:3:0.0" if src_w < 1080 else "unsharp=3:3:0.35:3:3:0.0"
            filter_complex = (
                f"[0:v]split=2[bg_raw][fg_raw];"
                f"[bg_raw]scale={self.TARGET_W}:{self.TARGET_H}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={self.TARGET_W}:{self.TARGET_H},boxblur=25:5,eq=brightness=-0.06:saturation=0.85[bg];"
                f"[fg_raw]{denoise_part}scale={self.TARGET_W}:-2:flags=lanczos,"
                f"eq=brightness={brightness}:contrast={contrast}:saturation={saturation}:gamma={gamma},"
                f"{sharp_part}[fg];"
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2,"
                f"noise=alls=2:allf=t+u,"
                f"setpts={pts_factor}*PTS[vout]"
            )
        else:
            # Clip dọc -> luôn chuẩn hóa chính xác 1080x1920 (scale dư 1.06x -> xoay -> crop sạch 1080x1920)
            pre_w = int(round(self.TARGET_W * 1.06 / 2) * 2)  # 1144
            pre_h = int(round(self.TARGET_H * 1.06 / 2) * 2)  # 2036
            denoise_part = "hqdn3d=1.5:1.5:4:4," if is_upscaled else ""
            sharp_part = "unsharp=5:5:0.55:3:3:0.0" if is_upscaled else "unsharp=3:3:0.35:3:3:0.0"
            vf = (
                f"{denoise_part}"
                f"scale={pre_w}:{pre_h}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={pre_w}:{pre_h},"
                f"rotate={rot_angle}:ow=iw:oh=ih:c=black,"
                f"crop={self.TARGET_W}:{self.TARGET_H},"
                f"eq=brightness={brightness}:contrast={contrast}:saturation={saturation}:gamma={gamma},"
                f"{sharp_part},"
                f"noise=alls=2:allf=t+u,"
                f"setpts={pts_factor}*PTS"
            )

        # 3. Audio Fingerprint Breaker parameters (bù tempo để giữ đúng tốc độ sau khi dịch pitch)
        af = None
        if has_audio:
            pitch_factor = round(random.choice([random.uniform(0.982, 0.988), random.uniform(1.012, 1.018)]), 4)
            atempo_comp = round(speed_factor / pitch_factor, 4)
            vol_factor = round(random.uniform(1.01, 1.04), 2)
            af = (
                f"asetrate={sample_rate}*{pitch_factor},"
                f"aresample={sample_rate},"
                f"atempo={atempo_comp},"
                f"highpass=f=40,lowpass=f=16000,"
                f"volume={vol_factor}"
            )

        cmd = self._build_ffmpeg_cmd(
            input_path=input_path,
            output_path=output_path,
            vf=vf,
            filter_complex=filter_complex,
            af=af,
            trim_start=trim_start,
            cq_val=cq_val,
            force_30fps=force_30fps,
            use_nvenc=self.use_nvenc,
        )

        mode_tag = "Landscape Blur-Frame 1080x1920" if is_landscape else ("Upscale 1080x1920" if is_upscaled else "FullHD 1080x1920")
        if self.use_nvenc:
            logger.info(
                f"Đang render [{mode_tag}] bằng GPU RTX 5060 (h264_nvenc): {input_path.name} "
                f"({src_w}x{src_h}@{src_fps:.1f}fps -> 1080x1920, CQ={cq_val}, speed={speed_factor}x)"
            )
        else:
            logger.info(
                f"Đang render [{mode_tag}] bằng CPU libx264: {input_path.name} "
                f"({src_w}x{src_h}@{src_fps:.1f}fps -> 1080x1920, CRF={cq_val})"
            )

        def _cleanup_partial_output() -> None:
            try:
                if output_path.exists():
                    output_path.unlink()
            except Exception:
                pass

        try:
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=300)
        except subprocess.TimeoutExpired:
            _cleanup_partial_output()
            raise RuntimeError(f"FFmpeg render timeout (>300s) cho file {input_path.name}")

        encoder_used = "h264_nvenc" if self.use_nvenc else "libx264"
        if res.returncode != 0:
            logger.error(f"FFmpeg error: {res.stderr[-400:]}")
            if self.use_nvenc:
                logger.warning("NVENC thất bại, tự động fallback sang CPU libx264...")
                fb_cmd = self._build_ffmpeg_cmd(
                    input_path=input_path,
                    output_path=output_path,
                    vf=vf,
                    filter_complex=filter_complex,
                    af=af,
                    trim_start=trim_start,
                    cq_val="20",
                    force_30fps=force_30fps,
                    use_nvenc=False,
                )
                try:
                    fb_res = subprocess.run(fb_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=300)
                except subprocess.TimeoutExpired:
                    _cleanup_partial_output()
                    raise RuntimeError(f"FFmpeg CPU fallback timeout (>300s) cho file {input_path.name}")
                if fb_res.returncode != 0:
                    _cleanup_partial_output()
                    raise RuntimeError(f"FFmpeg CPU fallback error: {fb_res.stderr[:200]}")
                encoder_used = "libx264_fallback"
            else:
                _cleanup_partial_output()
                raise RuntimeError(f"FFmpeg rendering failed: {res.stderr[:200]}")

        processed_md5 = compute_file_md5(output_path)
        return {
            "success": True,
            "encoder": encoder_used,
            "original_md5": original_md5,
            "processed_md5": processed_md5,
            "output_path": str(output_path),
            "hash_changed": (original_md5 != processed_md5),
            "original_resolution": f"{src_w}x{src_h}",
            "output_resolution": f"{self.TARGET_W}x{self.TARGET_H}",
            "upscaled": is_upscaled,
            "landscape_blur_framed": is_landscape,
            "transforms": {
                "speed": speed_factor,
                "rotate_rad": rot_angle,
                "trim_start": trim_start,
                "cq": cq_val,
                "audio_bitrate": "192k" if af else None,
                "fps_enforced_30": force_30fps,
                "has_audio_fingerprint_shift": bool(af),
            },
        }

    def _build_ffmpeg_cmd(
        self,
        input_path: Path,
        output_path: Path,
        vf: Optional[str],
        filter_complex: Optional[str],
        af: Optional[str],
        trim_start: float,
        cq_val: str,
        force_30fps: bool,
        use_nvenc: bool,
    ) -> list[str]:
        cmd = [self.ffmpeg_bin, "-y", "-protocol_whitelist", "file,pipe"]
        if trim_start > 0:
            cmd.extend(["-ss", str(trim_start)])
        cmd.extend([
            "-i", str(input_path.resolve()),
            "-map_metadata", "-1",
            "-fflags", "+bitexact",
        ])

        if filter_complex:
            cmd.extend(["-filter_complex", filter_complex, "-map", "[vout]"])
            if af:
                cmd.extend(["-map", "0:a:0?", "-af", af])
        else:
            if vf:
                cmd.extend(["-vf", vf])
            if af:
                cmd.extend(["-af", af])

        if force_30fps:
            cmd.extend(["-r", "30"])

        if use_nvenc:
            cmd.extend([
                "-c:v", "h264_nvenc",
                "-preset", "p5",
                "-rc", "vbr",
                "-cq", cq_val,
                "-b:v", "0",
                "-maxrate", "12M",
                "-bufsize", "24M",
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
            ])
        else:
            cmd.extend([
                "-c:v", "libx264",
                "-preset", "fast",
                "-crf", cq_val,
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
            ])

        if af:
            cmd.extend(["-c:a", "aac", "-b:a", "192k"])
        else:
            cmd.append("-an")

        cmd.append(str(output_path.resolve()))
        return cmd


video_processor = VideoProcessor()
