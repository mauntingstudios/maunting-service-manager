"""Speicherung, Sanitisierung und Auslieferung personalisierter Pass-Stufen-Icons.

Wiederverwendet die zentrale Medien-Pipeline (`media_gallery_service.py`) und das
Mehrframe-WebP-Muster aus `cosmetic_service.py` (animiertes WebP + `_static.webp`
für `prefers-reduced-motion: reduce`).
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import uuid
from pathlib import Path
from typing import Any

from config import settings
from services.media_gallery_service import (
    MIN_MEDIA_BYTES,
    WEBP_QUALITY,
    MediaValidationError,
    magic_ok,
    read_scoped_file_bytes,
    resolve_scoped_dir,
    unlink_scoped_file,
)

MAX_PASS_ICON_BYTES = 5 * 1024 * 1024  # 5 MB
PASS_ICON_SIZE = 256
MAX_PASS_ICON_FRAMES = 120
_ALLOWED_FORMATS = {"PNG", "WEBP", "GIF", "JPEG", "MPO"}
DATEINAME_MUSTER = re.compile(r"^[a-zA-Z0-9_\-\.]+$")


def pass_icons_dir() -> Path:
    basis = settings.panel_config_dir if settings.panel_config_dir else "."
    verzeichnis = Path(os.path.join(basis, "data", "pass_icons"))
    verzeichnis.mkdir(parents=True, exist_ok=True)
    return verzeichnis


def sanitize_pass_icon_upload(raw_bytes: bytes) -> tuple[bytes, bytes, bool, str]:
    """Prüft Upload-Bytes und kodiert sie EXIF-frei zu WebP + `_static.webp`.

    Gibt `(main_bytes, static_bytes, is_animated, version_hash)` zurück.
    """
    if not raw_bytes or len(raw_bytes) < MIN_MEDIA_BYTES or len(raw_bytes) > MAX_PASS_ICON_BYTES:
        max_mb = max(1, MAX_PASS_ICON_BYTES // (1024 * 1024))
        raise MediaValidationError(f"Ungültige Dateigröße (erlaubt bis max. {max_mb} MB).")

    if not magic_ok(raw_bytes, allow_gif=True):
        raise MediaValidationError(
            "Ungültiges Dateiformat. Erlaubt sind nur PNG, JPEG, WebP und GIF."
        )

    try:
        from PIL import Image, ImageOps, ImageSequence
    except ImportError as exc:
        raise MediaValidationError("Bildverarbeitung (Pillow) ist nicht verfügbar.") from exc

    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            probe.verify()

        with Image.open(io.BytesIO(raw_bytes)) as img:
            if (img.format or "").upper() not in _ALLOWED_FORMATS:
                raise MediaValidationError("Nicht unterstütztes Bildformat.")

            n_frames = int(getattr(img, "n_frames", 1) or 1)
            if n_frames > MAX_PASS_ICON_FRAMES:
                raise MediaValidationError(
                    f"Animation darf maximal {MAX_PASS_ICON_FRAMES} Frames umfassen."
                )

            container_has_transparency = img.info.get("transparency") is not None
            sanitized_frames: list[Any] = []
            durations: list[int] = []

            for idx, frame in enumerate(ImageSequence.Iterator(img)):
                if idx >= MAX_PASS_ICON_FRAMES:
                    raise MediaValidationError(
                        f"Animation darf maximal {MAX_PASS_ICON_FRAMES} Frames umfassen."
                    )

                working_frame = frame
                if container_has_transparency and working_frame.info.get("transparency") is None:
                    working_frame = working_frame.copy()
                    working_frame.info["transparency"] = img.info["transparency"]

                converted = working_frame.convert("RGBA")
                if converted.size != (PASS_ICON_SIZE, PASS_ICON_SIZE):
                    converted = ImageOps.pad(
                        converted,
                        (PASS_ICON_SIZE, PASS_ICON_SIZE),
                        method=Image.Resampling.LANCZOS,
                        color=(0, 0, 0, 0),
                    )

                # Frische Pixelkopie ohne EXIF-, ICC- oder Text-Metadaten
                clean = Image.frombytes("RGBA", converted.size, converted.tobytes())
                sanitized_frames.append(clean)
                raw_dur = frame.info.get("duration") or img.info.get("duration") or 100
                durations.append(max(20, min(10_000, int(raw_dur))))

            if not sanitized_frames:
                raise MediaValidationError("Bilddatei enthält keine lesbaren Frames.")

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

            version = hashlib.sha256(main_bytes).hexdigest()[:16]
            return main_bytes, static_bytes, is_animated, version
    except MediaValidationError:
        raise
    except Exception as exc:
        raise MediaValidationError("Bilddatei beschädigt oder nicht lesbar.") from exc


def save_pass_icon(plan_id: int, raw_bytes: bytes) -> tuple[str, str, bool, str]:
    """Desinfiziert und speichert ein Stufen-Icon als WebP + `_static.webp`."""
    main_bytes, static_bytes, is_animated, version = sanitize_pass_icon_upload(raw_bytes)
    token = uuid.uuid4().hex[:12]
    main_name = f"pass_plan_{plan_id}_{token}.webp"
    static_name = f"pass_plan_{plan_id}_{token}_static.webp"
    scope = pass_icons_dir()
    resolve_scoped_dir(scope, main_name).write_bytes(main_bytes)
    if is_animated:
        resolve_scoped_dir(scope, static_name).write_bytes(static_bytes)
        return main_name, static_name, True, version
    return main_name, main_name, False, version


def delete_pass_icon_files(
    icon_filename: str | None,
    icon_static_filename: str | None,
) -> None:
    """Entfernt gespeicherte Icon-Dateien tolerant (ohne Fehler bei fehlender Datei)."""
    scope = pass_icons_dir()
    seen: set[str] = set()
    for name in (icon_filename, icon_static_filename):
        if not name or name in seen or not DATEINAME_MUSTER.match(name):
            continue
        seen.add(name)
        unlink_scoped_file(scope, name)


def build_pass_icon_urls(plan: Any) -> dict[str, Any]:
    """Liefert öffentliche Icon-Metadaten ohne interne Dateinamen."""
    icon_filename = getattr(plan, "icon_filename", None)
    icon_version = getattr(plan, "icon_version", None)
    if not icon_filename:
        return {
            "icon_url": None,
            "icon_static_url": None,
            "icon_is_animated": False,
            "icon_version": None,
        }
    base = f"/api/passes/plans/{plan.id}/icon"
    if icon_version:
        icon_url = f"{base}?v={icon_version}"
        static_url = f"{base}?v={icon_version}&static=1"
    else:
        icon_url = base
        static_url = f"{base}?static=1"
    return {
        "icon_url": icon_url,
        "icon_static_url": static_url,
        "icon_is_animated": bool(getattr(plan, "icon_is_animated", False)),
        "icon_version": icon_version,
    }


def read_pass_icon_bytes(plan: Any, *, static: bool = False) -> tuple[bytes, str] | None:
    """Liest die WebP-Bytes eines Stufen-Icons samt ETag aus dem sicheren Speicherordner."""
    icon_filename = getattr(plan, "icon_filename", None)
    static_filename = getattr(plan, "icon_static_filename", None)
    chosen = (static_filename if static and static_filename else icon_filename)
    if not chosen or not DATEINAME_MUSTER.match(chosen):
        return None
    scope = pass_icons_dir()
    data = read_scoped_file_bytes(scope, chosen)
    if data is None and static and icon_filename and icon_filename != chosen:
        if DATEINAME_MUSTER.match(icon_filename):
            data = read_scoped_file_bytes(scope, icon_filename)
    if data is None:
        return None
    version = getattr(plan, "icon_version", None) or hashlib.sha256(data).hexdigest()[:16]
    suffix = "s" if static else "m"
    etag = f'"pass-icon-{plan.id}-{version}-{suffix}"'
    return data, etag
