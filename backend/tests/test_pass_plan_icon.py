"""Tests für personalisierbare (inkl. animierte GIF/WebP) Pass-Stufen-Icons."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image

from config import settings
from models import PassPlan
from services import pass_entitlement_service, pass_icon_service, pass_service
from services.media_gallery_service import MediaValidationError


def _make_png_bytes(size: tuple[int, int] = (128, 64), color=(16, 185, 129, 255)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGBA", size, color)
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_animated_gif_bytes(frames: int = 2, size: tuple[int, int] = (64, 64)) -> bytes:
    imgs = [
        Image.new("RGBA", size, (16 + i * 20, 120, 200, 255))
        for i in range(frames)
    ]
    buf = io.BytesIO()
    imgs[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=imgs[1:],
        duration=80,
        loop=0,
    )
    return buf.getvalue()


def test_sanitize_static_png_pads_to_square_webp() -> None:
    raw = _make_png_bytes(size=(160, 80))
    main_bytes, static_bytes, is_animated, version = (
        pass_icon_service.sanitize_pass_icon_upload(raw)
    )
    assert is_animated is False
    assert main_bytes == static_bytes
    assert len(version) == 16

    with Image.open(io.BytesIO(main_bytes)) as img:
        assert img.format == "WEBP"
        assert img.size == (pass_icon_service.PASS_ICON_SIZE, pass_icon_service.PASS_ICON_SIZE)


def test_sanitize_animated_gif_produces_animated_and_static_webp() -> None:
    raw = _make_animated_gif_bytes(frames=3)
    main_bytes, static_bytes, is_animated, version = (
        pass_icon_service.sanitize_pass_icon_upload(raw)
    )
    assert is_animated is True
    assert len(version) == 16

    with Image.open(io.BytesIO(main_bytes)) as anim:
        assert anim.format == "WEBP"
        assert getattr(anim, "n_frames", 1) == 3

    with Image.open(io.BytesIO(static_bytes)) as static:
        assert static.format == "WEBP"
        assert getattr(static, "n_frames", 1) == 1


def test_sanitize_rejects_svg_and_too_many_frames() -> None:
    svg = b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"
    with pytest.raises(MediaValidationError):
        pass_icon_service.sanitize_pass_icon_upload(svg)

    too_many = _make_animated_gif_bytes(frames=pass_icon_service.MAX_PASS_ICON_FRAMES + 1)
    with pytest.raises(MediaValidationError):
        pass_icon_service.sanitize_pass_icon_upload(too_many)


def test_upload_replace_serve_and_delete_plan_icon(db_session, test_user, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "panel_config_dir", str(tmp_path))
    monkeypatch.setattr(pass_service, "passes_enabled", lambda db=None: True)

    plans = pass_entitlement_service.ensure_default_pass_plans(db_session)
    db_session.commit()
    target = next(p for p in plans if p.slug == "pro")

    # 1. Animiertes GIF hochladen
    uploaded = pass_service.upload_plan_icon_admin(
        db_session, test_user, target.id, _make_animated_gif_bytes(frames=2)
    )
    assert uploaded["icon_is_animated"] is True
    assert uploaded["icon_version"]
    assert uploaded["icon_url"] == f"/api/passes/plans/{target.id}/icon?v={uploaded['icon_version']}"
    assert uploaded["icon_static_url"] == f"/api/passes/plans/{target.id}/icon?v={uploaded['icon_version']}&static=1"
    # Keine internen Dateinamen in der API-Antwort
    assert "icon_filename" not in uploaded
    assert "icon_static_filename" not in uploaded

    db_session.refresh(target)
    old_main = Path(pass_icon_service.pass_icons_dir(), target.icon_filename)
    old_static = Path(pass_icon_service.pass_icons_dir(), target.icon_static_filename)
    assert old_main.exists()
    assert old_static.exists()

    # 2. Abruf (versioniert & static)
    raw_anim, etag_anim, is_ver = pass_service.get_plan_icon_asset(
        db_session, target.id, static=False, version=uploaded["icon_version"]
    )
    assert is_ver is True
    assert etag_anim.startswith('"pass-icon-')
    with Image.open(io.BytesIO(raw_anim)) as img:
        assert getattr(img, "n_frames", 1) == 2

    raw_static, _, is_ver_wrong = pass_service.get_plan_icon_asset(
        db_session, target.id, static=True, version="wrong"
    )
    assert is_ver_wrong is False
    with Image.open(io.BytesIO(raw_static)) as img:
        assert getattr(img, "n_frames", 1) == 1

    # 3. Ersetzen durch statisches PNG räumt alte Dateien auf
    replaced = pass_service.upload_plan_icon_admin(
        db_session, test_user, target.id, _make_png_bytes()
    )
    assert replaced["icon_is_animated"] is False
    assert replaced["icon_version"] != uploaded["icon_version"]
    assert not old_main.exists()
    assert not old_static.exists()

    db_session.refresh(target)
    new_main = Path(pass_icon_service.pass_icons_dir(), target.icon_filename)
    assert new_main.exists()

    # 4. Profil-Zusammenfassung enthält Icon-URL, aber keinen Dateinamen
    summary = pass_service.get_profile_pass_summary(db_session, test_user.id)
    assert summary is not None
    assert "icon_url" in summary
    assert "icon_filename" not in summary

    # 5. Entfernen räumt Dateien auf und setzt Felder zurück
    cleared = pass_service.delete_plan_icon_admin(db_session, test_user, target.id)
    assert cleared["icon_url"] is None
    assert cleared["icon_static_url"] is None
    assert cleared["icon_is_animated"] is False
    assert cleared["icon_version"] is None
    assert not new_main.exists()
