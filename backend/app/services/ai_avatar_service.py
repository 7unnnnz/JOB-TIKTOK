import asyncio
import base64
import io
import logging
import random
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Optional

import httpx
from PIL import Image
from sqlalchemy import select

from app.core.config import DATA_DIR
from app.core.logging import logger
from app.core.security import decrypt_setting_secret, validate_outbound_url
from app.db.models.app_setting import AppSetting
from app.db.session import AsyncSessionLocal

MAX_AI_IMAGE_BYTES = 15 * 1024 * 1024

AI_AVATARS_DIR = DATA_DIR / "avatars" / "ai_generated"
AI_FREE_GEN_LOCK = asyncio.Lock()

# Kho prompt Aesthetic / Anime / Trừu tượng (Tuyệt đối không có mặt người)
AESTHETIC_ANIME_PROMPTS = [
    "lo-fi anime cozy bedroom window overlooking a rainy neon city at night, warm lamp light, studio ghibli vibe, aesthetic wallpaper",
    "minimalist pastel gradient floating glass spheres, soft studio lighting, dreamy 3d abstract art, clean modern aesthetic",
    "anime style cherry blossom street at golden hour sunset, glowing petals falling, serene sky, makoto shinkai inspired, no characters",
    "cute sleeping orange cat curled up on a windowsill with potted plants, warm sunlight, soft anime illustration style",
    "abstract fluid wave art in deep ocean blue and cyan gold, glossy minimalist texture, modern digital artwork",
    "serene japanese torii gate by a misty mountain lake at dawn, anime background art, peaceful reflections, soft colors",
    "aesthetic vintage iced coffee glass on wooden cafe table with morning sunbeams and shadows, warm film photography style, no people",
    "dreamy purple and pink aurora sky over snowy pine silhouettes, starry cosmos, minimalist digital illustration",
    "cyberpunk neon alleyway in rain with glowing lanterns and reflections on wet pavement, anime background art, empty street",
    "minimalist botanical eucalyptus leaves casting soft shadows on warm beige textured wall, calm aesthetic",
    "cute pastel astronaut helmet floating among glowing crescent moons and stars, kawaii vector aesthetic, dark space background",
    "retro cassette tape and vinyl record glowing in vaporwave neon sunset grid, 80s synthwave aesthetic",
    "cozy campfire under a massive milky way galaxy in quiet forest clearing, anime scenery style, warm vs cool contrast",
    "abstract geometric bauhaus composition with terracotta, cream, and sage green shapes, clean graphic design",
    "calm ocean waves glowing with bioluminescent blue light under a starry night sky, dreamy fantasy landscape",
    "aesthetic ceramic vase with dried pampas grass by a sunlit arch window, minimalist interior art",
]

NO_FACE_GUARD = "no human face, no person, no realistic human portrait, high quality, square avatar composition"


class AiAvatarService:
    """
    Sinh ảnh đại diện bằng AI theo phong cách Aesthetic / Anime / Trừu tượng (không mặt người).
    Hỗ trợ tự động theo cấu hình:
    1. OpenAI Images API (nếu có openai_api_key trong Settings)
    2. Gemini Imagen API (nếu có gemini_api_key trong Settings)
    3. Pollinations.ai miễn phí không cần API key (mặc định)
    """

    @staticmethod
    def build_prompt(custom_prompt: Optional[str] = None) -> str:
        base = (custom_prompt or "").strip()
        if not base:
            base = random.choice(AESTHETIC_ANIME_PROMPTS)
        return f"{base}, {NO_FACE_GUARD}"

    @staticmethod
    async def _get_ai_keys() -> dict:
        keys = {"openai_api_key": "", "gemini_api_key": ""}
        try:
            async with AsyncSessionLocal() as db:
                res = await db.execute(
                    select(AppSetting).where(AppSetting.key.in_(["openai_api_key", "gemini_api_key"]))
                )
                for item in res.scalars().all():
                    keys[item.key] = decrypt_setting_secret(item.value).strip()
        except Exception as e:
            logger.debug(f"Không thể đọc AI API key từ DB: {e}")
        return keys

    @staticmethod
    def _validate_and_save_jpeg(raw_bytes: bytes, output_path: Path) -> Path:
        if not raw_bytes or len(raw_bytes) < 2048:
            raise RuntimeError("Dữ liệu ảnh trả về từ AI quá nhỏ hoặc rỗng.")
        with Image.open(io.BytesIO(raw_bytes)) as img:
            rgb_img = img.convert("RGB")
            output_path.parent.mkdir(parents=True, exist_ok=True)
            rgb_img.save(output_path, format="JPEG", quality=95, optimize=True)
        return output_path

    @classmethod
    async def _generate_via_openai(cls, prompt: str, api_key: str) -> bytes:
        url = "https://api.openai.com/v1/images/generations"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        payload = {
            "model": "dall-e-3",
            "prompt": prompt,
            "n": 1,
            "size": "1024x1024",
            "response_format": "b64_json",
        }
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code != 200:
                raise RuntimeError(f"OpenAI API lỗi ({resp.status_code}): {resp.text[:200]}")
            data = resp.json()
            b64 = data["data"][0]["b64_json"]
            return base64.b64decode(b64)

    @classmethod
    async def _generate_via_gemini(cls, prompt: str, api_key: str) -> bytes:
        # Ưu tiên các model Gemini Native Image Generation (:generateContent)
        candidate_models = [
            "gemini-2.5-flash-image",
            "gemini-3.1-flash-lite-image",
            "gemini-3.1-flash-image",
            "gemini-3-pro-image",
        ]
        payload = {
            "contents": [{"parts": [{"text": f"Generate a square avatar image: {prompt}"}]}],
            "generationConfig": {"responseModalities": ["IMAGE"]},
        }
        last_err = ""
        headers = {"x-goog-api-key": api_key}
        async with httpx.AsyncClient(timeout=60.0) as client:
            for model_id in candidate_models:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent"
                resp = await client.post(url, json=payload, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    for cand in data.get("candidates") or []:
                        for part in (cand.get("content") or {}).get("parts") or []:
                            inline = part.get("inlineData") or part.get("inline_data")
                            if inline and inline.get("data"):
                                return base64.b64decode(inline["data"])
                    last_err = f"{model_id} trả về 200 nhưng không có dữ liệu ảnh."
                    continue
                if resp.status_code == 404:
                    last_err = f"{model_id}: 404"
                    continue
                raise RuntimeError(f"Gemini Image API ({model_id}) lỗi ({resp.status_code}): {resp.text[:250]}")

            # Fallback: thử gọi endpoint :predict của Imagen nếu key hỗ trợ Imagen 4
            imagen_url = "https://generativelanguage.googleapis.com/v1beta/models/imagen-4.0-generate-001:predict"
            resp = await client.post(
                imagen_url,
                headers=headers,
                json={"instances": [{"prompt": prompt}], "parameters": {"sampleCount": 1, "aspectRatio": "1:1"}},
            )
            if resp.status_code == 200:
                preds = resp.json().get("predictions") or []
                if preds and preds[0].get("bytesBase64Encoded"):
                    return base64.b64decode(preds[0]["bytesBase64Encoded"])

            raise RuntimeError(f"Không tìm thấy model tạo ảnh khả dụng trên Gemini API key ({last_err}).")

    @classmethod
    async def _generate_via_pollinations(cls, prompt: str) -> bytes:
        encoded = urllib.parse.quote(prompt, safe="")
        last_err: Optional[Exception] = None
        async with AI_FREE_GEN_LOCK:
            async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
                for attempt in range(3):
                    if attempt > 0:
                        await asyncio.sleep(1.8 * attempt)
                    seed = random.randint(100000, 99999999)
                    url = (
                        f"https://image.pollinations.ai/prompt/{encoded}"
                        f"?width=512&height=512&seed={seed}&nologo=true"
                    )
                    try:
                        resp = await client.get(url)
                        content_type = (resp.headers.get("content-type") or "").lower()
                        if resp.status_code == 200 and ("image/" in content_type or len(resp.content) > 5000):
                            await asyncio.sleep(1.2)
                            return resp.content
                        last_err = RuntimeError(
                            f"Pollinations.ai trả về HTTP {resp.status_code} ({content_type})"
                        )
                    except Exception as e:
                        last_err = e
                    logger.warning(f"Pollinations.ai lần {attempt + 1} lỗi ({last_err})")
        raise RuntimeError(f"Không thể tạo ảnh qua Pollinations.ai: {last_err}")

    @classmethod
    async def _generate_via_aihorde(cls, prompt: str) -> bytes:
        headers = {"apikey": "0000000000", "Content-Type": "application/json"}
        payload = {
            "prompt": prompt,
            "params": {"width": 512, "height": 512, "steps": 20, "n": 1},
            "nsfw": False,
        }
        async with httpx.AsyncClient(timeout=60.0) as client:
            init_resp = await client.post("https://aihorde.net/api/v2/generate/async", headers=headers, json=payload)
            if init_resp.status_code not in (200, 202):
                raise RuntimeError(f"AI Horde init lỗi ({init_resp.status_code})")
            job_id = init_resp.json().get("id")
            if not job_id:
                raise RuntimeError("AI Horde không trả về job id")

            for _ in range(25):
                await asyncio.sleep(2.5)
                chk = await client.get(f"https://aihorde.net/api/v2/generate/status/{job_id}")
                if chk.status_code == 200:
                    data = chk.json()
                    if data.get("done") and data.get("generations"):
                        img_url = data["generations"][0].get("img")
                        if img_url:
                            safe_img_url = validate_outbound_url(str(img_url), allow_private=False)
                            buf = bytearray()
                            async with client.stream("GET", safe_img_url, follow_redirects=False) as img_resp:
                                if img_resp.status_code == 200:
                                    async for chunk in img_resp.aiter_bytes(65536):
                                        buf.extend(chunk)
                                        if len(buf) > MAX_AI_IMAGE_BYTES:
                                            raise RuntimeError("Ảnh tải về từ AI Horde vượt quá 15 MB.")
                                    if len(buf) > 2048:
                                        return bytes(buf)
            raise RuntimeError("AI Horde hết thời gian chờ tạo ảnh.")

    @classmethod
    async def generate_avatar(
        cls,
        account_id: int,
        custom_prompt: Optional[str] = None,
    ) -> Path:
        prompt = cls.build_prompt(custom_prompt)
        keys = await cls._get_ai_keys()

        raw_bytes: Optional[bytes] = None
        provider_used = "Pollinations.ai"

        if keys.get("openai_api_key"):
            try:
                provider_used = "OpenAI DALL-E"
                raw_bytes = await cls._generate_via_openai(prompt, keys["openai_api_key"])
            except Exception as e:
                logger.warning(f"Acc #{account_id}: OpenAI API thất bại ({e}), tự động chuyển sang Pollinations.ai miễn phí...")

        if raw_bytes is None and keys.get("gemini_api_key"):
            try:
                provider_used = "Gemini Imagen"
                raw_bytes = await cls._generate_via_gemini(prompt, keys["gemini_api_key"])
            except Exception as e:
                logger.warning(f"Acc #{account_id}: Gemini API thất bại ({e}), tự động chuyển sang Pollinations.ai miễn phí...")

        if raw_bytes is None:
            try:
                provider_used = "Pollinations.ai"
                raw_bytes = await cls._generate_via_pollinations(prompt)
            except Exception as p_err:
                logger.warning(f"Acc #{account_id}: Pollinations.ai thất bại ({p_err}), thử chuyển sang AI Horde miễn phí...")
                provider_used = "AI Horde"
                raw_bytes = await cls._generate_via_aihorde(prompt)

        filename = f"ai_avt_acc{account_id}_{int(time.time())}_{uuid.uuid4().hex[:6]}.jpg"
        output_path = AI_AVATARS_DIR / filename
        cls._validate_and_save_jpeg(raw_bytes, output_path)
        logger.info(f"Acc #{account_id}: Đã tạo xong Avatar AI ({provider_used}) -> {output_path}")
        return output_path
