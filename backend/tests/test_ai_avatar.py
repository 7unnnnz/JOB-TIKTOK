import io
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from PIL import Image

from app.services.ai_avatar_service import AiAvatarService, NO_FACE_GUARD


def _make_fake_png_bytes(size=(256, 256)) -> bytes:
    import os
    buf = io.BytesIO()
    img = Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_build_prompt_enforces_no_face_guard():
    p1 = AiAvatarService.build_prompt(None)
    assert NO_FACE_GUARD in p1
    assert "no human face" in p1

    p2 = AiAvatarService.build_prompt("minimalist neon lotus")
    assert p2.startswith("minimalist neon lotus,")
    assert NO_FACE_GUARD in p2


@pytest.mark.asyncio
async def test_generate_avatar_saves_to_ai_generated_dir(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.ai_avatar_service.AI_AVATARS_DIR", tmp_path)
    fake_bytes = _make_fake_png_bytes()

    with patch.object(AiAvatarService, "_get_ai_keys", AsyncMock(return_value={"openai_api_key": "", "gemini_api_key": ""})), \
         patch.object(AiAvatarService, "_generate_via_pollinations", AsyncMock(return_value=fake_bytes)):
        out = await AiAvatarService.generate_avatar(account_id=10)

    assert out.exists()
    assert out.parent == tmp_path
    assert out.name.startswith("ai_avt_acc10_")
    assert out.suffix == ".jpg"
    with Image.open(out) as saved:
        assert saved.format == "JPEG"


@pytest.mark.asyncio
async def test_generate_avatar_raises_on_invalid_image_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.ai_avatar_service.AI_AVATARS_DIR", tmp_path)

    with patch.object(AiAvatarService, "_get_ai_keys", AsyncMock(return_value={"openai_api_key": "", "gemini_api_key": ""})), \
         patch.object(AiAvatarService, "_generate_via_pollinations", AsyncMock(return_value=b"not-an-image")):
        with pytest.raises(RuntimeError):
            await AiAvatarService.generate_avatar(account_id=10)


@pytest.mark.asyncio
async def test_generate_avatar_via_gemini_native_image_model(tmp_path, monkeypatch):
    import base64
    from unittest.mock import MagicMock

    monkeypatch.setattr("app.services.ai_avatar_service.AI_AVATARS_DIR", tmp_path)
    fake_bytes = _make_fake_png_bytes()
    b64_str = base64.b64encode(fake_bytes).decode("ascii")

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "image/png", "data": b64_str}}]}}]
    }

    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(return_value=mock_resp)

    with patch.object(AiAvatarService, "_get_ai_keys", AsyncMock(return_value={"openai_api_key": "", "gemini_api_key": "fake-key"})), \
         patch("app.services.ai_avatar_service.httpx.AsyncClient", return_value=mock_client):
        out = await AiAvatarService.generate_avatar(account_id=9)

    assert out.exists()
    assert out.name.startswith("ai_avt_acc9_")


@pytest.mark.asyncio
async def test_generate_avatar_fallbacks_to_aihorde_when_pollinations_402(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.ai_avatar_service.AI_AVATARS_DIR", tmp_path)
    fake_bytes = _make_fake_png_bytes()

    with patch.object(AiAvatarService, "_get_ai_keys", AsyncMock(return_value={"openai_api_key": "", "gemini_api_key": ""})), \
         patch.object(AiAvatarService, "_generate_via_pollinations", AsyncMock(side_effect=RuntimeError("Pollinations.ai trả về HTTP 402"))), \
         patch.object(AiAvatarService, "_generate_via_aihorde", AsyncMock(return_value=fake_bytes)):
        out = await AiAvatarService.generate_avatar(account_id=2)

    assert out.exists()
    assert out.name.startswith("ai_avt_acc2_")


@pytest.mark.asyncio
async def test_generate_avatar_fallbacks_to_pollinations_when_gemini_fails(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.ai_avatar_service.AI_AVATARS_DIR", tmp_path)
    fake_bytes = _make_fake_png_bytes()

    with patch.object(AiAvatarService, "_get_ai_keys", AsyncMock(return_value={"openai_api_key": "", "gemini_api_key": "no-billing-key"})), \
         patch.object(AiAvatarService, "_generate_via_gemini", AsyncMock(side_effect=RuntimeError("403 free tier not available"))), \
         patch.object(AiAvatarService, "_generate_via_pollinations", AsyncMock(return_value=fake_bytes)):
        out = await AiAvatarService.generate_avatar(account_id=9)

    assert out.exists()
    assert out.name.startswith("ai_avt_acc9_")


@pytest.mark.asyncio
async def test_generate_avatar_fallbacks_to_aihorde_when_pollinations_402(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.ai_avatar_service.AI_AVATARS_DIR", tmp_path)
    fake_bytes = _make_fake_png_bytes()

    with patch.object(AiAvatarService, "_get_ai_keys", AsyncMock(return_value={"openai_api_key": "", "gemini_api_key": ""})), \
         patch.object(AiAvatarService, "_generate_via_pollinations", AsyncMock(side_effect=RuntimeError("Pollinations.ai trả về HTTP 402"))), \
         patch.object(AiAvatarService, "_generate_via_aihorde", AsyncMock(return_value=fake_bytes)):
        out = await AiAvatarService.generate_avatar(account_id=2)

    assert out.exists()
    assert out.name.startswith("ai_avt_acc2_")
