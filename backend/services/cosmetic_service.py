"""Geschäftslogik für den Kosmetik-Katalog (Stufe 3b — Teil 1).

Verwaltet 1:1-Vorlagen, strikte Upload-Sanitisierung (Pillow -> WebP + _static.webp),
Besitz/Widerruf, sicheres Ausrüsten sowie Pass- und Shop-Einmalkäufe.
"""

from __future__ import annotations

import io
import logging
import math
import re
import secrets
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import func
from sqlalchemy.orm import Session

from config import settings
from models import (
    COSMETIC_KINDS,
    COSMETIC_SOURCES,
    CosmeticItem,
    ShopOrder,
    ShopOrderItem,
    User,
    UserCosmetic,
)
from services import _billing_helpers, audit_service, shop_order_service
from services.media_gallery_service import (
    MIN_MEDIA_BYTES,
    WEBP_QUALITY,
    MediaValidationError,
    magic_ok,
    read_scoped_file_bytes,
    resolve_scoped_dir,
    unlink_scoped_file,
)


_log = logging.getLogger("msm.cosmetics")

MAX_COSMETIC_FRAMES = 180
_SAFE_FILE_NAME_RE = re.compile(r"^[a-f0-9]{32}(?:_static)?\.webp$")
_SLUG_INVALID_RE = re.compile(r"[^a-z0-9-]+")
_CIRCULAR_TRANSPARENCY_RATIO = 0.95
_CIRCULAR_RADIUS_RATIO = 0.32
_ALPHA_TRANSPARENT_THRESHOLD = 10
_MAX_ASPECT_RATIO_DRIFT = 0.10

COSMETIC_SPECS: dict[str, dict[str, Any]] = {
    "avatar_frame": {
        "width": 512,
        "height": 512,
        "max_bytes": 10 * 1024 * 1024,
        "allows_jpeg": False,
        "require_transparent_center": True,
    },
    "profile_banner": {
        "width": 1200,
        "height": 320,
        "max_bytes": 15 * 1024 * 1024,
        "allows_jpeg": True,
        "require_transparent_center": False,
    },
    "profile_background": {
        "width": 1920,
        "height": 1080,
        "max_bytes": 25 * 1024 * 1024,
        "allows_jpeg": True,
        "require_transparent_center": False,
    },
}

# (request_field, kind, user_column, response_url_field)
_SLOT_DEFS: tuple[tuple[str, str, str, str], ...] = (
    ("frame_id", "avatar_frame", "equipped_frame_id", "avatar_frame_url"),
    ("banner_id", "profile_banner", "equipped_banner_id", "profile_banner_url"),
    ("background_id", "profile_background", "equipped_background_id", "profile_background_url"),
)


class CosmeticError(Exception):
    """Basisfehler im Kosmetik-System."""


class CosmeticNotFoundError(CosmeticError):
    """Gesuchter Kosmetik-Artikel existiert nicht (HTTP 404)."""


class CosmeticValidationError(CosmeticError):
    """Ungültige Eingaben oder falsches Slot-Format (HTTP 400/422)."""


class CosmeticConflictError(CosmeticError):
    """Konflikt wie Doppelkauf oder doppelter Slug (HTTP 409)."""


class CosmeticForbiddenError(CosmeticError):
    """Fehlender Besitz oder deaktiviertes Objekt (HTTP 403)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def cosmetics_dir() -> Path:
    basis = settings.panel_config_dir if settings.panel_config_dir else "."
    directory = Path(basis) / "data" / "cosmetics"
    directory.mkdir(parents=True, exist_ok=True)
    return directory.resolve()


def build_asset_url(cosmetic_id: int, *, static: bool = False) -> str:
    suffix = "?static=1" if static else ""
    return f"/api/cosmetics/{cosmetic_id}/asset{suffix}"


def _normalize_slug(raw_slug: str | None, fallback_title: str) -> str:
    base = (raw_slug or fallback_title or "").strip().lower()
    base = _SLUG_INVALID_RE.sub("-", base).strip("-")
    if len(base) < 2:
        base = f"cosmetic-{uuid4().hex[:8]}"
    return base[:80]


def _check_avatar_frame_transparency(frame: Any) -> None:
    width, height = frame.size
    if "A" not in frame.getbands() and frame.info.get("transparency") is None:
        raise MediaValidationError(
            "Avatar-Rahmen erfordert einen Alpha-Kanal mit transparentem Innenkreis."
        )
    rgba = frame.convert("RGBA")
    alpha_bytes = rgba.getchannel("A").tobytes()
    cx = (width - 1) / 2.0
    cy = (height - 1) / 2.0
    r_sq = (_CIRCULAR_RADIUS_RATIO * width) ** 2

    total_pixels = 0
    transparent_pixels = 0
    for y in range(height):
        dy = y - cy
        dy_sq = dy * dy
        if dy_sq > r_sq:
            continue
        max_dx = math.sqrt(r_sq - dy_sq)
        x_start = max(0, int(math.floor(cx - max_dx)))
        x_end = min(width - 1, int(math.ceil(cx + max_dx)))
        row_offset = y * width
        for x in range(x_start, x_end + 1):
            dx = x - cx
            if dx * dx + dy_sq <= r_sq:
                total_pixels += 1
                if alpha_bytes[row_offset + x] <= _ALPHA_TRANSPARENT_THRESHOLD:
                    transparent_pixels += 1

    if total_pixels == 0 or (transparent_pixels / total_pixels) < _CIRCULAR_TRANSPARENCY_RATIO:
        raise MediaValidationError(
            "Avatar-Rahmen muss im Innenkreis (Radius 32 %) zu mindestens 95 % transparent sein."
        )


def sanitize_cosmetic_upload(
    raw_bytes: bytes,
    kind: str,
) -> tuple[bytes, bytes, bool, int, int]:
    """Prüft Upload-Bytes gegen 1:1-Specs und kodiert sicher zu WebP + _static.webp."""
    if kind not in COSMETIC_SPECS:
        raise MediaValidationError("Ungültiger Kosmetik-Typ.")
    spec = COSMETIC_SPECS[kind]
    max_bytes = int(spec["max_bytes"])
    expected_w = int(spec["width"])
    expected_h = int(spec["height"])

    if not raw_bytes or len(raw_bytes) < MIN_MEDIA_BYTES or len(raw_bytes) > max_bytes:
        max_mb = max(1, max_bytes // (1024 * 1024))
        raise MediaValidationError(f"Ungültige Dateigröße (erlaubt bis max. {max_mb} MB).")

    if not magic_ok(raw_bytes, allow_gif=True):
        raise MediaValidationError(
            "Ungültiges Dateiformat. Erlaubt sind nur Rasterbilder (PNG, APNG, WebP, GIF"
            + (", JPEG)." if spec["allows_jpeg"] else ").")
        )
    if not spec["allows_jpeg"] and raw_bytes.startswith(b"\xff\xd8\xff"):
        raise MediaValidationError(
            "JPEG wird für Avatar-Rahmen wegen fehlender Transparenz nicht unterstützt."
        )

    try:
        from PIL import Image, ImageOps, ImageSequence
    except ImportError as exc:
        raise MediaValidationError("Bildverarbeitung (Pillow) ist nicht verfügbar.") from exc

    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            probe.verify()

        with Image.open(io.BytesIO(raw_bytes)) as img:
            allowed_formats = (
                {"PNG", "WEBP", "GIF", "JPEG", "MPO"}
                if spec["allows_jpeg"]
                else {"PNG", "WEBP", "GIF"}
            )
            if (img.format or "").upper() not in allowed_formats:
                raise MediaValidationError("Nicht unterstütztes Bildformat.")

            n_frames = int(getattr(img, "n_frames", 1) or 1)
            if n_frames > MAX_COSMETIC_FRAMES:
                raise MediaValidationError(
                    f"Animation darf maximal {MAX_COSMETIC_FRAMES} Frames umfassen."
                )

            container_has_transparency = img.info.get("transparency") is not None
            first_frame_has_alpha = (
                "A" in img.getbands()
                or container_has_transparency
                or bool(spec["require_transparent_center"])
            )
            expected_ratio = expected_w / expected_h

            sanitized_frames: list[Any] = []
            durations: list[int] = []
            for idx, frame in enumerate(ImageSequence.Iterator(img)):
                if idx >= MAX_COSMETIC_FRAMES:
                    raise MediaValidationError(
                        f"Animation darf maximal {MAX_COSMETIC_FRAMES} Frames umfassen."
                    )
                frame_w, frame_h = frame.size
                if frame_w < expected_w or frame_h < expected_h:
                    raise MediaValidationError(
                        f"Das Bild ist zu klein. Mindestens {expected_w} × {expected_h} px erforderlich (aktuell {frame_w} × {frame_h} px)."
                    )
                actual_ratio = frame_w / max(frame_h, 1)
                if abs(actual_ratio - expected_ratio) / expected_ratio > _MAX_ASPECT_RATIO_DRIFT:
                    raise MediaValidationError(
                        f"Das Seitenverhältnis passt nicht. Benötigt wird das Format der Vorlage ({expected_w} × {expected_h} px)."
                    )

                if (
                    idx == 0
                    and spec["require_transparent_center"]
                    and "A" not in frame.getbands()
                    and frame.info.get("transparency") is None
                    and not container_has_transparency
                ):
                    raise MediaValidationError(
                        "Avatar-Rahmen erfordert einen Alpha-Kanal mit transparentem Innenkreis."
                    )

                working_frame = frame
                if container_has_transparency and working_frame.info.get("transparency") is None:
                    working_frame = working_frame.copy()
                    working_frame.info["transparency"] = img.info["transparency"]

                frame_alpha = (
                    first_frame_has_alpha
                    or "A" in working_frame.getbands()
                    or working_frame.info.get("transparency") is not None
                    or container_has_transparency
                )
                target_mode = "RGBA" if frame_alpha else "RGB"
                converted = working_frame.convert(target_mode)
                if converted.size != (expected_w, expected_h):
                    converted = ImageOps.fit(
                        converted,
                        (expected_w, expected_h),
                        method=Image.Resampling.LANCZOS,
                    )

                if idx == 0 and spec["require_transparent_center"]:
                    _check_avatar_frame_transparency(converted)

                # Frische Pixelkopie ohne EXIF-, ICC- oder Text-Metadaten
                clean = Image.frombytes(target_mode, converted.size, converted.tobytes())
                sanitized_frames.append(clean)
                raw_dur = frame.info.get("duration") or img.info.get("duration") or 100
                durations.append(max(20, min(10_000, int(raw_dur))))

            if not sanitized_frames:
                raise MediaValidationError("Bilddatei enthält keine lesbaren Frames.")

            if any(f.mode == "RGBA" for f in sanitized_frames):
                sanitized_frames = [
                    f if f.mode == "RGBA" else f.convert("RGBA")
                    for f in sanitized_frames
                ]

            static_buf = io.BytesIO()
            sanitized_frames[0].save(
                static_buf,
                format="WEBP",
                quality=WEBP_QUALITY,
                method=6,
            )
            static_bytes = static_buf.getvalue()

            is_animated = len(sanitized_frames) > 1
            if is_animated:
                anim_buf = io.BytesIO()
                sanitized_frames[0].save(
                    anim_buf,
                    format="WEBP",
                    save_all=True,
                    append_images=sanitized_frames[1:],
                    loop=0,
                    duration=durations,
                    quality=WEBP_QUALITY,
                    method=4,
                )
                main_bytes = anim_buf.getvalue()
            else:
                main_bytes = static_bytes

            return main_bytes, static_bytes, is_animated, expected_w, expected_h
    except MediaValidationError:
        raise
    except Exception as exc:
        raise MediaValidationError("Bilddatei beschädigt oder nicht lesbar.") from exc


def _load_template_font(size: int):
    from PIL import ImageFont

    candidates = (
        "DejaVuSans-Bold.ttf",
        "DejaVuSans.ttf",
        "arialbd.ttf",
        "arial.ttf",
        "segoeui.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _draw_label(
    draw: Any,
    xy: tuple[int, int],
    text: str,
    *,
    font: Any,
    text_color: tuple[int, int, int, int] = (248, 250, 252, 255),
    bg_color: tuple[int, int, int, int] | None = (15, 23, 42, 210),
    border_color: tuple[int, int, int, int] | None = None,
    anchor: str = "mm",
    pad_x: int = 10,
    pad_y: int = 5,
) -> None:
    bbox = draw.textbbox(xy, text, font=font, anchor=anchor)
    if bg_color is not None:
        rect = [bbox[0] - pad_x, bbox[1] - pad_y, bbox[2] + pad_x, bbox[3] + pad_y]
        draw.rounded_rectangle(rect, radius=6, fill=bg_color, outline=border_color, width=2 if border_color else 0)
    draw.text(xy, text, font=font, fill=text_color, anchor=anchor)


@lru_cache(maxsize=8)
def generate_template_png(kind: str) -> bytes:
    """Erzeugt klar beschriftete Vorlagen-PNGs mit Zonen-Farbschema (Rot/Grün/Gelb)."""
    if kind not in COSMETIC_SPECS:
        raise CosmeticValidationError("Ungültiger Vorlagen-Typ.")

    from PIL import Image, ImageDraw

    spec = COSMETIC_SPECS[kind]
    width = int(spec["width"])
    height = int(spec["height"])

    red_fill = (239, 68, 68, 68)
    red_line = (248, 113, 113, 240)
    green_fill = (16, 185, 129, 54)
    green_line = (52, 211, 153, 240)
    amber_fill = (245, 158, 11, 56)
    amber_line = (251, 191, 36, 235)

    if kind == "avatar_frame":
        img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        cx, cy = width // 2, height // 2
        inner_r = int(math.ceil(_CIRCULAR_RADIUS_RATIO * width))  # 164 px (64% Ø)

        # Gelbe Ecken (außerhalb des runden Avatars: Deko darf leicht überstehen)
        draw.rectangle([0, 0, width - 1, height - 1], fill=amber_fill, outline=amber_line, width=3)
        # Grüne Haupt-Rahmenzone zwischen r=164 und r=256 (mit leicht überstehendem Kreis bis Rand)
        draw.ellipse([0, 0, width - 1, height - 1], fill=green_fill, outline=green_line, width=5)
        # Roter Kreisbogen direkt außen an der 64-%-Grenze (Innenkreis <= r=164 px bleibt >95% transparent!)
        draw.ellipse(
            [cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r],
            fill=(0, 0, 0, 0),
        )
        draw.ellipse(
            [cx - inner_r - 4, cy - inner_r - 4, cx + inner_r + 4, cy + inner_r + 4],
            outline=red_line,
            width=4,
        )
        # Zusätzliche Orientierung bei Ø 100% des runden Profilbild-Rands
        draw.ellipse([16, 16, width - 17, height - 17], outline=green_line, width=2)

        font_title = _load_template_font(16)
        font_sub = _load_template_font(13)
        # Kompakter roter Text in der Mitte (<2% Flächenanteil -> Template besteht selbst den Alpha-Validator!)
        draw.text((cx, cy - 11), "PROFILBILD (TABU)", font=font_title, fill=(252, 165, 165, 255), anchor="mm")
        draw.text((cx, cy + 11), "Muss transparent bleiben!", font=font_sub, fill=(254, 202, 202, 255), anchor="mm")

        _draw_label(
            draw,
            (cx, 54),
            "GRUEN = RAHMEN-ZONE",
            font=font_title,
            border_color=green_line,
        )
        _draw_label(
            draw,
            (cx, height - 48),
            "512 x 512 px · Vorlage ausblenden",
            font=font_sub,
            border_color=green_line,
        )
        _draw_label(
            draw,
            (72, 24),
            "GELB: ECKEN",
            font=font_sub,
            border_color=amber_line,
            pad_x=6,
            pad_y=3,
        )
        img = overlay

    elif kind == "profile_banner":
        img = Image.new("RGBA", (width, height), (15, 23, 42, 255))
        overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        # Gelber Desktop-Beschnitt oben & unten + Handy-Beschnitt links & rechts
        draw.rectangle([0, 0, width - 1, 55], fill=amber_fill, outline=amber_line, width=2)
        draw.rectangle([0, 265, width - 1, height - 1], fill=amber_fill, outline=amber_line, width=2)
        draw.rectangle([0, 56, 130, 264], fill=amber_fill, outline=amber_line, width=2)
        draw.rectangle([1070, 56, width - 1, 264], fill=amber_fill, outline=amber_line, width=2)

        # Grüne sichere Hauptmotiv-Zone
        draw.rectangle([220, 65, 950, 245], fill=green_fill, outline=green_line, width=4)

        # Rote verdeckte UI-Zonen: Avatar unten links + Bearbeiten-Button oben rechts
        draw.rectangle([20, 190, 210, height - 1], fill=red_fill, outline=red_line, width=4)
        draw.rectangle([960, 12, 1185, 68], fill=red_fill, outline=red_line, width=4)

        font_title = _load_template_font(20)
        font_sub = _load_template_font(15)
        _draw_label(
            draw,
            (585, 145),
            "GRUEN = HAUPTMOTIV (auf Handy & Desktop voll sichtbar)",
            font=font_title,
            border_color=green_line,
        )
        _draw_label(
            draw,
            (585, 180),
            "1200 x 320 px · Gruen = sicher · Gelb = Beschnitt · Rot = verdeckt",
            font=font_sub,
            border_color=green_line,
        )
        _draw_label(draw, (115, 255), "ROT: PROFILBILD", font=font_sub, border_color=red_line)
        _draw_label(draw, (1072, 40), "ROT: BUTTON", font=font_sub, border_color=red_line)
        _draw_label(draw, (480, 28), "GELB = DESKTOP-BESCHNITT (oben/unten evtl. abgeschnitten)", font=font_sub, border_color=amber_line)
        _draw_label(draw, (65, 130), "HANDY", font=font_sub, border_color=amber_line, pad_x=6, pad_y=3)
        _draw_label(draw, (1135, 130), "HANDY", font=font_sub, border_color=amber_line, pad_x=6, pad_y=3)
        img = Image.alpha_composite(img, overlay)

    else:
        # profile_background (1920 x 1080)
        img = Image.new("RGBA", (width, height), (15, 23, 42, 255))
        overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        # Grüne Seitenflügel (links & rechts der 896-px-Profilkarte im sichtbaren Bereich y=60..600)
        draw.rectangle([0, 60, 511, 599], fill=green_fill, outline=green_line, width=4)
        draw.rectangle([1409, 60, width - 1, 599], fill=green_fill, outline=green_line, width=4)

        # Gelber Auslauf-Bereich unterhalb y=600 (sanfter Gradient nach unten)
        draw.rectangle([0, 600, 511, height - 1], fill=amber_fill, outline=amber_line, width=2)
        draw.rectangle([1409, 600, width - 1, height - 1], fill=amber_fill, outline=amber_line, width=2)

        # Rote verdeckte Mitte (Profilkarte max-w-4xl = 896 px breit: x=512..1408)
        draw.rectangle([512, 60, 1408, height - 1], fill=red_fill, outline=red_line, width=4)

        # Obere Legende
        draw.rectangle([0, 0, width - 1, 59], fill=(15, 23, 42, 240), outline=(99, 102, 241, 220), width=2)

        font_lg = _load_template_font(28)
        font_md = _load_template_font(22)
        font_sm = _load_template_font(18)

        _draw_label(
            draw,
            (width // 2, 30),
            "1920 x 1080 px · GRUEN = sichtbar · ROT = Profilkarte · GELB = Auslauf · Vorlage vor Export ausblenden!",
            font=font_md,
            bg_color=None,
        )
        _draw_label(draw, (256, 305), "GRUEN: HAUPTSICHTBAR", font=font_md, border_color=green_line)
        _draw_label(draw, (256, 350), "(Desktop linker Rand)", font=font_sm, border_color=green_line)
        _draw_label(draw, (1664, 305), "GRUEN: HAUPTSICHTBAR", font=font_md, border_color=green_line)
        _draw_label(draw, (1664, 350), "(Desktop rechter Rand)", font=font_sm, border_color=green_line)
        _draw_label(draw, (960, 440), "ROT: VERDECKT DURCH PROFILKARTE", font=font_lg, border_color=red_line)
        _draw_label(draw, (960, 490), "Mitte ruhig halten — hier liegt Inhalt auf Handy & Desktop", font=font_sm, border_color=red_line)
        _draw_label(draw, (256, 820), "GELB: AUSLAUF AB 600 PX", font=font_sm, border_color=amber_line)
        _draw_label(draw, (1664, 820), "GELB: AUSLAUF AB 600 PX", font=font_sm, border_color=amber_line)
        img = Image.alpha_composite(img, overlay)

    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def serialize_cosmetic_item(item: CosmeticItem) -> dict[str, Any]:
    return {
        "id": item.id,
        "slug": item.slug,
        "title": item.title,
        "description": item.description,
        "kind": item.kind,
        "is_animated": bool(item.is_animated),
        "width": int(item.width),
        "height": int(item.height),
        "asset_url": build_asset_url(item.id, static=False),
        "static_asset_url": build_asset_url(item.id, static=True),
        "shop_enabled": bool(item.shop_enabled),
        "price_cents": int(item.price_cents),
        "currency": item.currency or "EUR",
        "active": bool(item.active),
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


def _invalidate_user_cache(user: User) -> None:
    user.__dict__.pop("_resolved_cosmetics_pair", None)


def grant_cosmetic(
    db: Session,
    *,
    user_id: int,
    cosmetic_id: int,
    source: str,
    source_ref_id: int | None = None,
) -> UserCosmetic:
    if source not in COSMETIC_SOURCES:
        raise CosmeticValidationError("Ungültige Herkunft für Kosmetik-Freischaltung.")
    cosmetic = db.query(CosmeticItem).filter(CosmeticItem.id == cosmetic_id).first()
    if cosmetic is None:
        raise CosmeticNotFoundError("Kosmetik-Artikel nicht gefunden.")

    existing = (
        db.query(UserCosmetic)
        .filter(
            UserCosmetic.user_id == user_id,
            UserCosmetic.cosmetic_id == cosmetic_id,
            UserCosmetic.source == source,
            UserCosmetic.source_ref_id == source_ref_id
            if source_ref_id is not None
            else UserCosmetic.source_ref_id.is_(None),
            UserCosmetic.revoked_at.is_(None),
        )
        .first()
    )
    if existing is not None:
        return existing

    row = UserCosmetic(
        user_id=user_id,
        cosmetic_id=cosmetic_id,
        source=source,
        source_ref_id=source_ref_id,
        granted_at=_now(),
    )
    db.add(row)
    db.flush()
    user = db.query(User).filter(User.id == user_id).first()
    if user is not None:
        _invalidate_user_cache(user)
    return row


def revoke_cosmetic_for_source(
    db: Session,
    *,
    user_id: int,
    cosmetic_id: int,
    source: str,
    source_ref_id: int | None = None,
    actor_user_id: int | None = None,
    reason: str = "Widerrufen",
) -> int:
    query = db.query(UserCosmetic).filter(
        UserCosmetic.user_id == user_id,
        UserCosmetic.cosmetic_id == cosmetic_id,
        UserCosmetic.source == source,
        UserCosmetic.revoked_at.is_(None),
    )
    if source_ref_id is not None:
        query = query.filter(UserCosmetic.source_ref_id == source_ref_id)

    rows = query.with_for_update().all()
    if not rows:
        return 0

    now = _now()
    clean_reason = (reason or "Widerrufen").strip()[:500]
    for row in rows:
        row.revoked_at = now
        row.revoked_by = actor_user_id
        row.revoked_reason = clean_reason
    db.flush()

    still_owned = (
        db.query(UserCosmetic.id)
        .filter(
            UserCosmetic.user_id == user_id,
            UserCosmetic.cosmetic_id == cosmetic_id,
            UserCosmetic.revoked_at.is_(None),
        )
        .first()
        is not None
    )
    if not still_owned:
        user = db.query(User).filter(User.id == user_id).first()
        if user is not None:
            for _field, _expected_kind, col_name, _url_key in _SLOT_DEFS:
                if getattr(user, col_name, None) == cosmetic_id:
                    setattr(user, col_name, None)
            _invalidate_user_cache(user)
    return len(rows)


def resolve_users_cosmetic_urls(
    db: Session, users: list[User]
) -> dict[int, dict[str, str | None]]:
    """Löst ausgerüstete Kosmetik-URLs fail-closed im Batch für viele Benutzer auf."""
    empty = {
        "avatar_frame_url": None,
        "profile_banner_url": None,
        "profile_background_url": None,
    }
    if not users:
        return {}

    result: dict[int, dict[str, str | None]] = {u.id: dict(empty) for u in users}
    requested_ids: set[int] = set()
    user_ids: list[int] = []
    for u in users:
        has_any = False
        for cid in (
            getattr(u, "equipped_frame_id", None),
            getattr(u, "equipped_banner_id", None),
            getattr(u, "equipped_background_id", None),
        ):
            if cid is not None:
                requested_ids.add(int(cid))
                has_any = True
        if has_any:
            user_ids.append(u.id)

    if not requested_ids:
        return result

    active_items = {
        item.id: item
        for item in (
            db.query(CosmeticItem)
            .filter(CosmeticItem.id.in_(requested_ids), CosmeticItem.active.is_(True))
            .all()
        )
    }
    if not active_items:
        return result

    owned_pairs = set(
        db.query(UserCosmetic.user_id, UserCosmetic.cosmetic_id)
        .filter(
            UserCosmetic.user_id.in_(user_ids),
            UserCosmetic.cosmetic_id.in_(list(active_items.keys())),
            UserCosmetic.revoked_at.is_(None),
        )
        .all()
    )

    from services.pass_entitlement_service import resolve_cosmetic_rights_for_user

    rights_cache: dict[int, dict[str, Any]] = {}
    for u in users:
        urls = result[u.id]
        has_equipped = any(
            getattr(u, col_name, None) is not None
            for _f, _ek, col_name, _ok in _SLOT_DEFS
        )
        if not has_equipped:
            continue
        rights = rights_cache.setdefault(
            u.id, resolve_cosmetic_rights_for_user(db, u)
        )
        if not rights.get("can_use_cosmetics", True):
            continue
        for _field, expected_kind, col_name, out_key in _SLOT_DEFS:
            cid = getattr(u, col_name, None)
            if cid is None:
                continue
            item = active_items.get(int(cid))
            if item is None or item.kind != expected_kind:
                continue
            if item.is_animated and not rights["can_use_animated_cosmetics"]:
                continue
            allowed = (
                item.owner_user_id == u.id
                or (item.owner_user_id is None and (u.id, item.id) in owned_pairs)
                or (item.owner_user_id is None and bool(rights["includes_catalog_cosmetics"]))
            )
            if allowed:
                urls[out_key] = build_asset_url(item.id, static=False)
    return result


def resolve_user_cosmetic_urls(db: Session, user: User) -> dict[str, str | None]:
    return resolve_users_cosmetic_urls(db, [user]).get(
        user.id,
        {
            "avatar_frame_url": None,
            "profile_banner_url": None,
            "profile_background_url": None,
        },
    )


def attach_users_cosmetic_urls(db: Session, users: list[User]) -> None:
    """Befüllt das User-Cache-Attribut im Batch (vermeidet N+1 bei Listen)."""
    if not users:
        return
    resolved = resolve_users_cosmetic_urls(db, users)
    for u in users:
        key = (
            getattr(u, "equipped_frame_id", None),
            getattr(u, "equipped_banner_id", None),
            getattr(u, "equipped_background_id", None),
        )
        u.__dict__["_resolved_cosmetics_pair"] = (key, resolved[u.id])


def resolve_users_frame_urls(db: Session, user_ids: list[int]) -> dict[int, str | None]:
    clean_ids = sorted({int(uid) for uid in user_ids if uid})
    if not clean_ids:
        return {}
    rows = db.query(User).filter(User.id.in_(clean_ids)).all()
    resolved = resolve_users_cosmetic_urls(db, rows)
    return {uid: resolved.get(uid, {}).get("avatar_frame_url") for uid in clean_ids}


def equip_cosmetics(
    db: Session,
    user: User,
    *,
    fields_set: set[str],
    frame_id: int | None = None,
    banner_id: int | None = None,
    background_id: int | None = None,
) -> dict[str, Any]:
    from services.pass_entitlement_service import resolve_cosmetic_rights_for_user

    rights = resolve_cosmetic_rights_for_user(db, user)
    requested = {
        "frame_id": frame_id,
        "banner_id": banner_id,
        "background_id": background_id,
    }
    updates: dict[str, int | None] = {}
    for field_name, expected_kind, col_name, _url_key in _SLOT_DEFS:
        if field_name not in fields_set:
            continue
        cid = requested[field_name]
        if cid is None:
            updates[col_name] = None
            continue
        if not rights.get("can_use_cosmetics", True):
            raise CosmeticForbiddenError(
                "Dir fehlt die Berechtigung zum Anpassen von Profil-Cosmetics."
            )
        item = db.query(CosmeticItem).filter(CosmeticItem.id == cid).first()
        if item is None:
            raise CosmeticNotFoundError("Kosmetik-Artikel nicht gefunden.")
        if item.owner_user_id is not None and item.owner_user_id != user.id:
            raise CosmeticForbiddenError("Du besitzt diesen Kosmetik-Artikel nicht.")
        if item.kind != expected_kind:
            raise CosmeticValidationError("Dieser Artikel passt nicht zu diesem Profilbereich.")
        if not item.active:
            raise CosmeticForbiddenError("Dieser Artikel ist derzeit deaktiviert.")
        if item.is_animated and not rights["can_use_animated_cosmetics"]:
            raise CosmeticForbiddenError(
                "Animierte Cosmetics erfordern die entsprechende Rollen-Berechtigung."
            )
        owned = (
            item.owner_user_id == user.id
            or (
                db.query(UserCosmetic.id)
                .filter(
                    UserCosmetic.user_id == user.id,
                    UserCosmetic.cosmetic_id == item.id,
                    UserCosmetic.revoked_at.is_(None),
                )
                .first()
                is not None
            )
            or (item.owner_user_id is None and bool(rights["includes_catalog_cosmetics"]))
        )
        if not owned:
            raise CosmeticForbiddenError("Du besitzt diesen Kosmetik-Artikel nicht.")
        updates[col_name] = item.id

    for col_name, value in updates.items():
        setattr(user, col_name, value)
    _invalidate_user_cache(user)
    db.commit()
    db.refresh(user)
    _invalidate_user_cache(user)
    return get_user_cosmetics_me(db, user)


def get_user_cosmetics_me(db: Session, user: User) -> dict[str, Any]:
    from services.pass_entitlement_service import resolve_cosmetic_rights_for_user

    rights = resolve_cosmetic_rights_for_user(db, user)
    rows = (
        db.query(UserCosmetic, CosmeticItem)
        .join(CosmeticItem, CosmeticItem.id == UserCosmetic.cosmetic_id)
        .filter(
            UserCosmetic.user_id == user.id,
            UserCosmetic.revoked_at.is_(None),
            (CosmeticItem.owner_user_id.is_(None))
            | (CosmeticItem.owner_user_id == user.id),
        )
        .order_by(UserCosmetic.granted_at.desc(), UserCosmetic.id.desc())
        .all()
    )

    urls = resolve_user_cosmetic_urls(db, user)
    equipped_ids = {
        "avatar_frame": user.equipped_frame_id if urls["avatar_frame_url"] else None,
        "profile_banner": user.equipped_banner_id if urls["profile_banner_url"] else None,
        "profile_background": (
            user.equipped_background_id if urls["profile_background_url"] else None
        ),
    }

    seen_cosmetics: set[int] = set()
    items_out: list[dict[str, Any]] = []
    custom_count = 0
    for uc, item in rows:
        if item.id in seen_cosmetics:
            continue
        seen_cosmetics.add(item.id)
        is_custom = item.owner_user_id == user.id
        if is_custom:
            custom_count += 1
        items_out.append(
            {
                "id": uc.id,
                "cosmetic_id": item.id,
                "slug": item.slug,
                "title": item.title,
                "description": item.description,
                "kind": item.kind,
                "is_animated": bool(item.is_animated),
                "width": int(item.width),
                "height": int(item.height),
                "asset_url": build_asset_url(item.id, static=False),
                "static_asset_url": build_asset_url(item.id, static=True),
                "active": bool(item.active),
                "source": "custom" if is_custom else uc.source,
                "source_ref_id": uc.source_ref_id,
                "granted_at": uc.granted_at,
                "equipped": equipped_ids.get(item.kind) == item.id,
                "is_custom": is_custom,
            }
        )

    if rights["includes_catalog_cosmetics"]:
        catalog_rows = (
            db.query(CosmeticItem)
            .filter(
                CosmeticItem.owner_user_id.is_(None),
                CosmeticItem.active.is_(True),
            )
            .order_by(CosmeticItem.kind.asc(), CosmeticItem.id.asc())
            .all()
        )
        for item in catalog_rows:
            if item.id in seen_cosmetics:
                continue
            seen_cosmetics.add(item.id)
            items_out.append(
                {
                    "id": -item.id,
                    "cosmetic_id": item.id,
                    "slug": item.slug,
                    "title": item.title,
                    "description": item.description,
                    "kind": item.kind,
                    "is_animated": bool(item.is_animated),
                    "width": int(item.width),
                    "height": int(item.height),
                    "asset_url": build_asset_url(item.id, static=False),
                    "static_asset_url": build_asset_url(item.id, static=True),
                    "active": bool(item.active),
                    "source": "pass",
                    "source_ref_id": None,
                    "granted_at": item.created_at,
                    "equipped": equipped_ids.get(item.kind) == item.id,
                    "is_custom": False,
                }
            )

    return {
        "items": items_out,
        "equipped": {
            "frame_id": equipped_ids["avatar_frame"],
            "banner_id": equipped_ids["profile_banner"],
            "background_id": equipped_ids["profile_background"],
            **urls,
        },
        "rights": {
            **rights,
            "custom_count": custom_count,
        },
    }


def get_cosmetics_shop(db: Session, user: User | None) -> dict[str, Any]:
    rows = (
        db.query(CosmeticItem)
        .filter(
            CosmeticItem.owner_user_id.is_(None),
            CosmeticItem.active.is_(True),
            CosmeticItem.shop_enabled.is_(True),
        )
        .order_by(CosmeticItem.kind.asc(), CosmeticItem.price_cents.asc(), CosmeticItem.id.desc())
        .all()
    )
    owned_ids: set[int] = set()
    if user is not None and rows:
        owned_ids = {
            cid
            for (cid,) in (
                db.query(UserCosmetic.cosmetic_id)
                .filter(
                    UserCosmetic.user_id == user.id,
                    UserCosmetic.cosmetic_id.in_([r.id for r in rows]),
                    UserCosmetic.revoked_at.is_(None),
                )
                .all()
            )
        }

    return {
        "items": [
            {
                **serialize_cosmetic_item(row),
                "owned": row.id in owned_ids,
            }
            for row in rows
        ],
        "payment_mode": _billing_helpers.resolve_payment_mode(
            debug_mode=bool(settings.debug)
        ),
        "billing_defaults": (
            _billing_helpers.load_billing_defaults(db, user) if user is not None else None
        ),
    }


def list_cosmetics_admin(db: Session) -> list[dict[str, Any]]:
    rows = (
        db.query(CosmeticItem)
        .filter(CosmeticItem.owner_user_id.is_(None))
        .order_by(CosmeticItem.created_at.desc(), CosmeticItem.id.desc())
        .all()
    )
    return [serialize_cosmetic_item(row) for row in rows]


def create_cosmetic_admin(
    db: Session,
    actor: User,
    *,
    title: str,
    kind: str,
    raw_bytes: bytes,
    slug: str | None = None,
    description: str | None = None,
    shop_enabled: bool = False,
    price_cents: int = 0,
    currency: str = "EUR",
    active: bool = True,
) -> dict[str, Any]:
    clean_title = (title or "").strip()
    if not clean_title or len(clean_title) > 160:
        raise CosmeticValidationError("Titel muss zwischen 1 und 160 Zeichen lang sein.")
    if kind not in COSMETIC_KINDS:
        raise CosmeticValidationError("Ungültiger Kosmetik-Typ.")
    if price_cents < 0 or price_cents > 1_000_000:
        raise CosmeticValidationError("Ungültiger Preis.")

    clean_slug = _normalize_slug(slug, clean_title)
    if (
        db.query(CosmeticItem.id)
        .filter(func.lower(CosmeticItem.slug) == clean_slug.lower())
        .first()
        is not None
    ):
        raise CosmeticConflictError("Ein Kosmetik-Artikel mit diesem Slug existiert bereits.")

    main_bytes, static_bytes, is_animated, width, height = sanitize_cosmetic_upload(
        raw_bytes, kind
    )

    base_id = uuid4().hex
    file_name = f"{base_id}.webp"
    static_file_name = f"{base_id}_static.webp"
    target_dir = cosmetics_dir()
    main_path = resolve_scoped_dir(target_dir, file_name)
    static_path = resolve_scoped_dir(target_dir, static_file_name)
    main_path.write_bytes(main_bytes)
    static_path.write_bytes(static_bytes)

    now = _now()
    item = CosmeticItem(
        slug=clean_slug,
        title=clean_title,
        description=(description or "").strip() or None,
        kind=kind,
        file_name=file_name,
        static_file_name=static_file_name,
        is_animated=is_animated,
        width=width,
        height=height,
        shop_enabled=bool(shop_enabled),
        price_cents=int(price_cents),
        currency=(currency or "EUR").strip().upper()[:8] or "EUR",
        active=bool(active),
        created_by=actor.id,
        created_at=now,
        updated_at=now,
    )
    try:
        db.add(item)
        db.flush()
    except Exception:
        unlink_scoped_file(target_dir, file_name)
        unlink_scoped_file(target_dir, static_file_name)
        db.rollback()
        raise

    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="cosmetics.item.created",
        target_type="cosmetic_item",
        target_id=item.id,
        details={"slug": item.slug, "kind": item.kind, "is_animated": item.is_animated},
    )
    db.commit()
    db.refresh(item)
    return serialize_cosmetic_item(item)


def update_cosmetic_admin(
    db: Session,
    actor: User,
    cosmetic_id: int,
    *,
    fields_set: set[str],
    title: str | None = None,
    description: str | None = None,
    shop_enabled: bool | None = None,
    price_cents: int | None = None,
    currency: str | None = None,
    active: bool | None = None,
) -> dict[str, Any]:
    item = (
        db.query(CosmeticItem)
        .filter(CosmeticItem.id == cosmetic_id, CosmeticItem.owner_user_id.is_(None))
        .first()
    )
    if item is None:
        raise CosmeticNotFoundError("Kosmetik-Artikel nicht gefunden.")

    if "title" in fields_set and title is not None:
        clean_title = title.strip()
        if not clean_title:
            raise CosmeticValidationError("Titel darf nicht leer sein.")
        item.title = clean_title
    if "description" in fields_set:
        item.description = (description or "").strip() or None
    if "shop_enabled" in fields_set and shop_enabled is not None:
        item.shop_enabled = bool(shop_enabled)
    if "price_cents" in fields_set and price_cents is not None:
        if price_cents < 0:
            raise CosmeticValidationError("Preis darf nicht negativ sein.")
        item.price_cents = int(price_cents)
    if "currency" in fields_set and currency is not None:
        item.currency = currency.strip().upper()[:8] or "EUR"
    if "active" in fields_set and active is not None:
        item.active = bool(active)

    item.updated_at = _now()
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="cosmetics.item.updated",
        target_type="cosmetic_item",
        target_id=item.id,
        details={"active": item.active, "shop_enabled": item.shop_enabled},
    )
    db.commit()
    db.refresh(item)
    return serialize_cosmetic_item(item)


def delete_cosmetic_admin(
    db: Session,
    actor: User,
    cosmetic_id: int,
) -> None:
    item = (
        db.query(CosmeticItem)
        .filter(CosmeticItem.id == cosmetic_id, CosmeticItem.owner_user_id.is_(None))
        .first()
    )
    if item is None:
        raise CosmeticNotFoundError("Kosmetik-Artikel nicht gefunden.")

    file_name = item.file_name
    static_file_name = item.static_file_name
    slug = item.slug

    for col in (
        User.equipped_frame_id,
        User.equipped_banner_id,
        User.equipped_background_id,
    ):
        db.query(User).filter(col == item.id).update({col: None}, synchronize_session=False)

    db.delete(item)
    audit_service.record_privileged_action(
        db,
        user_id=actor.id,
        action="cosmetics.item.deleted",
        target_type="cosmetic_item",
        target_id=cosmetic_id,
        details={"slug": slug},
    )
    db.commit()

    target_dir = cosmetics_dir()
    unlink_scoped_file(target_dir, file_name)
    unlink_scoped_file(target_dir, static_file_name)


def get_cosmetic_asset_bytes(
    db: Session, cosmetic_id: int, *, static: bool = False
) -> tuple[bytes, str]:
    item = (
        db.query(CosmeticItem)
        .filter(CosmeticItem.id == cosmetic_id, CosmeticItem.active.is_(True))
        .first()
    )
    if item is None:
        raise CosmeticNotFoundError("Kosmetik-Artikel nicht gefunden.")

    chosen_name = item.static_file_name if (static or not item.is_animated) else item.file_name
    if not _SAFE_FILE_NAME_RE.match(chosen_name):
        raise CosmeticNotFoundError("Asset-Datei ungültig.")

    raw = read_scoped_file_bytes(cosmetics_dir(), chosen_name)
    if raw is None:
        raise CosmeticNotFoundError("Asset-Datei nicht gefunden.")

    etag = f'"{item.id}-{"s" if static else "a"}-{chosen_name}"'
    return raw, etag


def create_custom_cosmetic(
    db: Session,
    user: User,
    *,
    title: str,
    kind: str,
    raw_bytes: bytes,
) -> dict[str, Any]:
    """Ermöglicht berechtigten Pass-Nutzern eigene Rahmen/Banner/Hintergründe über die 1:1-Vorlage."""
    from services.pass_entitlement_service import resolve_cosmetic_rights_for_user

    rights = resolve_cosmetic_rights_for_user(db, user)
    if not rights["can_upload_custom_cosmetics"]:
        raise CosmeticForbiddenError(
            "Eigene Kosmetik-Uploads erfordern die entsprechende Rollen-Berechtigung."
        )
    max_custom = rights["max_custom_cosmetics"]
    if max_custom is not None:
        if max_custom <= 0:
            raise CosmeticForbiddenError(
                "Dein aktuelles Kontingent enthält keine eigenen Kosmetik-Uploads."
            )
        current_custom = int(
            db.query(func.count(CosmeticItem.id))
            .filter(CosmeticItem.owner_user_id == user.id)
            .scalar()
            or 0
        )
        if current_custom >= max_custom:
            raise CosmeticForbiddenError(
                f"Upload-Limit erreicht ({current_custom}/{max_custom} eigene Designs)."
            )

    clean_title = (title or "").strip()
    if not clean_title or len(clean_title) > 160:
        raise CosmeticValidationError("Titel muss zwischen 1 und 160 Zeichen lang sein.")
    if kind not in COSMETIC_KINDS:
        raise CosmeticValidationError("Ungültiger Kosmetik-Typ.")

    main_bytes, static_bytes, is_animated, width, height = sanitize_cosmetic_upload(
        raw_bytes, kind
    )
    if is_animated and not rights["can_use_animated_cosmetics"]:
        raise CosmeticForbiddenError(
            "Animierte Grafiken erfordern die entsprechende Rollen-Berechtigung."
        )

    base_id = uuid4().hex
    file_name = f"{base_id}.webp"
    static_file_name = f"{base_id}_static.webp"
    target_dir = cosmetics_dir()
    main_path = resolve_scoped_dir(target_dir, file_name)
    static_path = resolve_scoped_dir(target_dir, static_file_name)
    main_path.write_bytes(main_bytes)
    static_path.write_bytes(static_bytes)

    now = _now()
    item = CosmeticItem(
        slug=f"custom-{user.id}-{base_id[:12]}",
        title=clean_title,
        description=None,
        kind=kind,
        file_name=file_name,
        static_file_name=static_file_name,
        is_animated=is_animated,
        width=width,
        height=height,
        shop_enabled=False,
        price_cents=0,
        currency="EUR",
        active=True,
        created_by=user.id,
        owner_user_id=user.id,
        created_at=now,
        updated_at=now,
    )
    try:
        db.add(item)
        db.flush()
        uc = UserCosmetic(
            user_id=user.id,
            cosmetic_id=item.id,
            source="custom",
            source_ref_id=None,
            granted_at=now,
        )
        db.add(uc)
        db.flush()
    except Exception:
        unlink_scoped_file(target_dir, file_name)
        unlink_scoped_file(target_dir, static_file_name)
        db.rollback()
        raise

    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="cosmetics.custom.uploaded",
        target_type="cosmetic_item",
        target_id=item.id,
        details={"kind": kind, "is_animated": is_animated},
    )
    db.commit()
    db.refresh(item)
    return {
        "id": uc.id,
        "cosmetic_id": item.id,
        "slug": item.slug,
        "title": item.title,
        "description": item.description,
        "kind": item.kind,
        "is_animated": bool(item.is_animated),
        "width": int(item.width),
        "height": int(item.height),
        "asset_url": build_asset_url(item.id, static=False),
        "static_asset_url": build_asset_url(item.id, static=True),
        "active": bool(item.active),
        "source": "custom",
        "source_ref_id": None,
        "granted_at": uc.granted_at,
        "equipped": False,
        "is_custom": True,
    }


def delete_custom_cosmetic(db: Session, user: User, cosmetic_id: int) -> None:
    item = (
        db.query(CosmeticItem)
        .filter(
            CosmeticItem.id == cosmetic_id,
            CosmeticItem.owner_user_id == user.id,
        )
        .first()
    )
    if item is None:
        raise CosmeticNotFoundError("Eigenes Kosmetik-Design nicht gefunden.")

    file_name = item.file_name
    static_file_name = item.static_file_name
    for _f, _k, col_name, _uk in _SLOT_DEFS:
        if getattr(user, col_name, None) == item.id:
            setattr(user, col_name, None)
    _invalidate_user_cache(user)
    db.delete(item)
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="cosmetics.custom.deleted",
        target_type="cosmetic_item",
        target_id=cosmetic_id,
        details={"kind": item.kind},
    )
    db.commit()
    target_dir = cosmetics_dir()
    unlink_scoped_file(target_dir, file_name)
    unlink_scoped_file(target_dir, static_file_name)


def create_cosmetic_checkout(
    db: Session,
    user: User,
    cosmetic_id: int,
    *,
    use_demo: bool = False,
    coupon_code: str | None = None,
    buyer_name: str | None = None,
    buyer_street: str | None = None,
    buyer_postal_code: str | None = None,
    buyer_city: str | None = None,
    buyer_country: str | None = None,
    buyer_email: str | None = None,
    return_url: str | None = None,
    cancel_url: str | None = None,
    confirm_immediate_execution: bool = False,
    confirm_withdrawal_loss: bool = False,
) -> dict[str, Any]:
    try:
        consent_at, consent_version = _billing_helpers.record_withdrawal_consent(
            confirm_immediate_execution=confirm_immediate_execution,
            confirm_withdrawal_loss=confirm_withdrawal_loss,
        )
    except _billing_helpers.BillingValidationError as exc:
        raise CosmeticValidationError(str(exc)) from exc
    cosmetic = (
        db.query(CosmeticItem)
        .filter(CosmeticItem.id == cosmetic_id, CosmeticItem.owner_user_id.is_(None))
        .first()
    )
    if cosmetic is None:
        raise CosmeticNotFoundError("Kosmetik-Artikel nicht gefunden.")
    if not cosmetic.active or not cosmetic.shop_enabled:
        raise CosmeticConflictError("Dieser Kosmetik-Artikel ist im Shop nicht verfügbar.")

    already_owned = (
        db.query(UserCosmetic.id)
        .filter(
            UserCosmetic.user_id == user.id,
            UserCosmetic.cosmetic_id == cosmetic.id,
            UserCosmetic.revoked_at.is_(None),
        )
        .first()
        is not None
    )
    if already_owned:
        raise CosmeticConflictError("Dieser Kosmetik-Artikel befindet sich bereits in deinem Besitz.")

    try:
        buyer = _billing_helpers.normalize_buyer_fields(
            buyer_name=buyer_name,
            buyer_street=buyer_street,
            buyer_postal_code=buyer_postal_code,
            buyer_city=buyer_city,
            buyer_country=buyer_country,
            buyer_email=buyer_email,
        )
        (
            coupon,
            clean_coupon_code,
            coupon_discount_cents,
            gross_cents,
            resolved_return_url,
            resolved_cancel_url,
        ) = _billing_helpers.validate_coupon_and_urls(
            db,
            coupon_code=coupon_code,
            kind="cosmetic",
            gross_before_coupon_cents=int(cosmetic.price_cents),
            use_demo=use_demo,
            debug_mode=bool(settings.debug),
            return_url=return_url,
            cancel_url=cancel_url,
        )
    except _billing_helpers.BillingConflictError as exc:
        raise CosmeticConflictError(str(exc)) from exc
    except _billing_helpers.BillingValidationError as exc:
        raise CosmeticValidationError(str(exc)) from exc

    tax_rate, net_cents, tax_cents = _billing_helpers.compute_tax_breakdown(gross_cents)

    order = ShopOrder(
        number=f"COSM-TMP-{secrets.token_hex(6).upper()}",
        user_id=user.id,
        status="pending_payment",
        currency=cosmetic.currency or "EUR",
        billing_interval="month",
        billing_mode="prepaid",
        months=1,
        discount_percent=0,
        coupon_code=clean_coupon_code,
        coupon_discount_cents=coupon_discount_cents,
        buyer_name=buyer["buyer_name"],
        buyer_street=buyer["buyer_street"],
        buyer_postal_code=buyer["buyer_postal_code"],
        buyer_city=buyer["buyer_city"],
        buyer_country=buyer["buyer_country"],
        buyer_email=buyer["buyer_email"],
        net_cents=net_cents,
        tax_cents=tax_cents,
        gross_cents=gross_cents,
        payment_provider="demo" if use_demo else ("coupon" if gross_cents == 0 else "stripe"),
        withdrawal_immediate_consent_at=consent_at,
        withdrawal_consent_text_version=consent_version,
    )
    db.add(order)
    db.flush()
    order.number = shop_order_service.next_order_number(order)

    order_item = ShopOrderItem(
        order_id=order.id,
        kind="cosmetic",
        plan_id=None,
        addon_id=None,
        cosmetic_id=cosmetic.id,
        game_type="kosmetik",
        name=cosmetic.title[:255],
        quantity=1,
        unit_price_cents=int(cosmetic.price_cents),
        tax_rate_percent=tax_rate,
        net_cents=net_cents,
        tax_cents=tax_cents,
        gross_cents=gross_cents,
    )
    db.add(order_item)
    db.flush()

    try:
        paid_or_pending_order, checkout_url = _billing_helpers.finalize_one_time_order_checkout(
            db,
            order=order,
            order_item=order_item,
            user=user,
            coupon=coupon,
            use_demo=use_demo,
            resolved_return_url=resolved_return_url,
            resolved_cancel_url=resolved_cancel_url or "/shop?checkout=abgebrochen",
            idempotency_prefix="cosmetic-checkout",
        )
    except _billing_helpers.BillingConflictError as exc:
        raise CosmeticConflictError(str(exc)) from exc
    except _billing_helpers.BillingServiceError as exc:
        raise CosmeticError(str(exc)) from exc

    return {
        "order_id": paid_or_pending_order.id,
        "order_number": paid_or_pending_order.number,
        "status": paid_or_pending_order.status,
        "cosmetic_id": cosmetic.id,
        "gross_cents": paid_or_pending_order.gross_cents,
        "currency": paid_or_pending_order.currency,
        "checkout_url": checkout_url,
    }


def on_order_paid(db: Session, order: ShopOrder) -> None:
    """Gewährt gekaufte Kosmetik-Artikel idempotent bei Zahlungseingang."""
    items = (
        db.query(ShopOrderItem)
        .filter(
            ShopOrderItem.order_id == order.id,
            ShopOrderItem.kind == "cosmetic",
            ShopOrderItem.cosmetic_id.isnot(None),
        )
        .all()
    )
    for item in items:
        if item.cosmetic_id is None:
            continue
        if db.query(CosmeticItem.id).filter(CosmeticItem.id == item.cosmetic_id).first() is None:
            continue
        grant_cosmetic(
            db,
            user_id=order.user_id,
            cosmetic_id=int(item.cosmetic_id),
            source="shop",
            source_ref_id=order.id,
        )


def on_order_refunded(db: Session, order: ShopOrder) -> None:
    """Widerruft gekaufte Kosmetik-Artikel bei Erstattung/Chargeback fail-closed."""
    items = (
        db.query(ShopOrderItem)
        .filter(
            ShopOrderItem.order_id == order.id,
            ShopOrderItem.kind == "cosmetic",
            ShopOrderItem.cosmetic_id.isnot(None),
        )
        .all()
    )
    for item in items:
        if item.cosmetic_id is None:
            continue
        revoke_cosmetic_for_source(
            db,
            user_id=order.user_id,
            cosmetic_id=int(item.cosmetic_id),
            source="shop",
            source_ref_id=order.id,
            reason="Shop-Bestellung erstattet",
        )
