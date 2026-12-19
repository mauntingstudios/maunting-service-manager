"""Umfassende Positiv-, Grenzfall-, Sicherheits- und Integrationstests für den Kosmetik-Katalog."""

from __future__ import annotations

import io
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
import pytest
from sqlalchemy.orm import Session

from models import (
    CosmeticItem,
    PassPlan,
    Role,
    RolePermission,
    ShopCoupon,
    ShopInvoice,
    ShopOrderItem,
    ShopSubscription,
    User,
    UserCosmetic,
)
from services import cosmetic_service, pass_entitlement_service, pass_service, role_service, shop_order_service, shop_seller_settings_service
from services.auth_service import AuthService
from services.media_gallery_service import MediaValidationError


def _login(client: TestClient, username: str, password: str) -> tuple[dict, str]:
    resp = client.post(
        "/api/auth/login",
        json={"username": username, "password": password, "otp_code": None},
    )
    assert resp.status_code == 200
    cookies = dict(resp.cookies)
    return cookies, cookies.get("__Secure-csrf_token") or ""


def _make_user(
    db: Session,
    *,
    perms: tuple[str, ...] = ("passes.use", "messenger.use"),
    social_privacy: str = "public",
) -> tuple[User, str]:
    uname = f"cosu_{uuid4().hex[:6]}"
    pw = "CosmeticTest123!"
    user = AuthService.create_user(db, uname, f"{uname}@test.de", pw)
    user.email_verified = True
    user.social_privacy = social_privacy
    if perms:
        role = Role(name=f"rc-{uuid4().hex[:6]}", is_system=False)
        db.add(role)
        db.flush()
        for key in perms:
            db.add(RolePermission(role_id=role.id, permission_key=key))
        db.flush()
        role_service.set_user_roles(db, user, [role.id])
    db.commit()
    db.refresh(user)
    return user, pw


def _make_frame_png(*, width: int = 512, height: int = 512, opaque_center: bool = False, has_alpha: bool = True) -> bytes:
    mode = "RGBA" if has_alpha else "RGB"
    bg = (10, 20, 30, 255) if opaque_center else ((0, 0, 0, 0) if has_alpha else (10, 20, 30))
    img = Image.new(mode, (width, height), bg)
    draw = ImageDraw.Draw(img)
    if has_alpha:
        draw.ellipse([10, 10, width - 11, height - 11], outline=(255, 0, 128, 255), width=24)
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def _make_rect_image(width: int, height: int, *, fmt: str = "PNG") -> bytes:
    mode = "RGB" if fmt == "JPEG" else "RGBA"
    img = Image.new(mode, (width, height), (25, 45, 90))
    out = io.BytesIO()
    img.save(out, format=fmt)
    return out.getvalue()


def _make_animated_webp(width: int, height: int, *, frames: int, transparent_center: bool = False) -> bytes:
    seq: list[Image.Image] = []
    for idx in range(frames):
        if transparent_center:
            img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            color = (255, (idx * 30) % 255, 100, 255)
            draw.ellipse([8, 8, width - 9, height - 9], outline=color, width=20)
        else:
            img = Image.new("RGBA", (width, height), ((idx * 40) % 255, 50, 120, 255))
        seq.append(img)
    out = io.BytesIO()
    seq[0].save(
        out,
        format="WEBP",
        save_all=True,
        append_images=seq[1:],
        loop=0,
        duration=80,
    )
    return out.getvalue()


def _make_animated_gif(width: int, height: int, *, frames: int) -> bytes:
    seq: list[Image.Image] = []
    for idx in range(frames):
        img = Image.new("RGB", (width, height), ((idx * 50) % 255, 80, 140))
        seq.append(img)
    out = io.BytesIO()
    seq[0].save(
        out,
        format="GIF",
        save_all=True,
        append_images=seq[1:],
        loop=0,
        duration=90,
    )
    return out.getvalue()


def _configure_seller() -> None:
    shop_seller_settings_service.update(
        {
            "name": "MauntingStudios GmbH",
            "street": "Testweg 1",
            "postal_code": "10115",
            "city": "Berlin",
            "country": "DE",
            "email": "billing@example.test",
            "phone": "+493012345",
            "vat_id": "DE123456789",
            "tax_number": "30/123/12345",
            "iban": "DE89370400440532013000",
            "bic": "COBADEFFXXX",
            "small_business": False,
            "invoice_prefix": "RE",
            "payment_terms_days": 14,
        }
    )


def test_cosmetic_templates_and_admin_uploads_and_assets(
    client: TestClient, db: Session, owner_user: User, owner_cookies: dict
):
    csrf = owner_cookies.get("__Secure-csrf_token") or ""

    # 1. Templates in exakten Maßen (und Frame-Template selbst validierbar!)
    for kind, expected_size in (
        ("avatar_frame", (512, 512)),
        ("profile_banner", (1200, 320)),
        ("profile_background", (1920, 1080)),
    ):
        tpl = client.get(f"/api/cosmetics/templates/{kind}", cookies=owner_cookies)
        assert tpl.status_code == 200
        assert tpl.headers["content-type"] == "image/png"
        assert tpl.headers["x-content-type-options"] == "nosniff"
        with Image.open(io.BytesIO(tpl.content)) as im:
            assert im.size == expected_size
            if kind == "avatar_frame":
                cosmetic_service._check_avatar_frame_transparency(im)

    # 2. Statischer Upload aller 3 Typen
    frame_res = client.post(
        "/api/cosmetics/admin",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
        data={"title": "Neon Ring", "kind": "avatar_frame", "shop_enabled": "true", "price_cents": "299"},
        files={"file": ("frame.png", _make_frame_png(), "image/png")},
    )
    assert frame_res.status_code == 201, frame_res.text
    frame_data = frame_res.json()
    assert frame_data["width"] == 512
    assert frame_data["height"] == 512
    assert frame_data["is_animated"] is False

    banner_res = client.post(
        "/api/cosmetics/admin",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
        data={"title": "Galaxie Banner", "kind": "profile_banner", "shop_enabled": "false"},
        files={"file": ("banner.jpg", _make_rect_image(1200, 320, fmt="JPEG"), "image/jpeg")},
    )
    assert banner_res.status_code == 201

    bg_res = client.post(
        "/api/cosmetics/admin",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
        data={"title": "Nebel Hintergrund", "kind": "profile_background"},
        files={"file": ("bg.jpg", _make_rect_image(1920, 1080, fmt="JPEG"), "image/jpeg")},
    )
    assert bg_res.status_code == 201

    # 3. Animiertes WebP (Rahmen) & animiertes GIF (Banner) -> is_animated=True + ?static=1
    anim_frame_res = client.post(
        "/api/cosmetics/admin",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
        data={"title": "Animierter Ring", "kind": "avatar_frame"},
        files={"file": ("anim.webp", _make_animated_webp(512, 512, frames=4, transparent_center=True), "image/webp")},
    )
    assert anim_frame_res.status_code == 201
    anim_frame = anim_frame_res.json()
    assert anim_frame["is_animated"] is True

    anim_asset = client.get(anim_frame["asset_url"])
    assert anim_asset.status_code == 200
    assert anim_asset.headers["content-type"] == "image/webp"
    assert anim_asset.headers["x-content-type-options"] == "nosniff"
    with Image.open(io.BytesIO(anim_asset.content)) as im:
        assert getattr(im, "n_frames", 1) == 4

    static_asset = client.get(anim_frame["static_asset_url"])
    assert static_asset.status_code == 200
    with Image.open(io.BytesIO(static_asset.content)) as im:
        assert getattr(im, "n_frames", 1) == 1

    anim_gif_banner = client.post(
        "/api/cosmetics/admin",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
        data={"title": "GIF Banner", "kind": "profile_banner"},
        files={"file": ("anim.gif", _make_animated_gif(1200, 320, frames=3), "image/gif")},
    )
    assert anim_gif_banner.status_code == 201
    assert anim_gif_banner.json()["is_animated"] is True

    # Deaktiviertes Asset liefert 404
    patch_res = client.patch(
        f"/api/cosmetics/admin/{frame_data['id']}",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
        json={"active": False},
    )
    assert patch_res.status_code == 200
    assert client.get(frame_data["asset_url"]).status_code == 404


def test_cosmetic_upload_validation_and_security_negatives(
    client: TestClient, db: Session, owner_cookies: dict
):
    csrf = owner_cookies.get("__Secure-csrf_token") or ""
    regular_user, pw = _make_user(db, perms=("passes.use",))
    u_cookies, u_csrf = _login(client, regular_user.username, pw)

    # Vorlagen stehen jedem angemeldeten Benutzer offen, Admin-Endpunkte bleiben geschützt -> 403
    assert client.get("/api/cosmetics/templates/avatar_frame").status_code == 401
    assert client.get("/api/cosmetics/templates/avatar_frame", cookies=u_cookies).status_code == 200
    assert client.get("/api/cosmetics/admin", cookies=u_cookies).status_code == 403
    assert (
        client.post(
            "/api/cosmetics/admin",
            cookies=u_cookies,
            headers={"X-CSRF-Token": u_csrf},
            data={"title": "Nope", "kind": "avatar_frame"},
            files={"file": ("frame.png", _make_frame_png(), "image/png")},
        ).status_code
        == 403
    )

    # SVG-/HTML-Upload -> 400
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    html = b"<html><body><script>alert(1)</script></body></html>"
    for bad_name, payload in (("evil.svg", svg), ("evil.html", html)):
        res = client.post(
            "/api/cosmetics/admin",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf},
            data={"title": "XSS", "kind": "profile_banner"},
            files={"file": (bad_name, payload, "image/svg+xml")},
        )
        assert res.status_code == 400

    # Falsche Pixelmaße -> 400
    assert (
        client.post(
            "/api/cosmetics/admin",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf},
            data={"title": "Wrong Size Frame", "kind": "avatar_frame"},
            files={"file": ("w.png", _make_frame_png(width=511, height=512), "image/png")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/cosmetics/admin",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf},
            data={"title": "Wrong Size Banner", "kind": "profile_banner"},
            files={"file": ("w.png", _make_rect_image(1000, 320), "image/png")},
        ).status_code
        == 400
    )

    # Rahmen ohne transparenten Innenkreis / RGB ohne Alpha / JPEG als Rahmen -> 400
    assert (
        client.post(
            "/api/cosmetics/admin",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf},
            data={"title": "Opaque RGBA", "kind": "avatar_frame"},
            files={"file": ("op.png", _make_frame_png(opaque_center=True, has_alpha=True), "image/png")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/cosmetics/admin",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf},
            data={"title": "No Alpha", "kind": "avatar_frame"},
            files={"file": ("noa.png", _make_frame_png(opaque_center=True, has_alpha=False), "image/png")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/cosmetics/admin",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf},
            data={"title": "JPEG Frame", "kind": "avatar_frame"},
            files={"file": ("f.jpg", _make_rect_image(512, 512, fmt="JPEG"), "image/jpeg")},
        ).status_code
        == 400
    )

    # Animation > MAX_COSMETIC_FRAMES Frames -> 400
    too_many = _make_animated_webp(
        512,
        512,
        frames=cosmetic_service.MAX_COSMETIC_FRAMES + 1,
        transparent_center=True,
    )
    assert (
        client.post(
            "/api/cosmetics/admin",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf},
            data={"title": "Too Many Frames", "kind": "avatar_frame"},
            files={"file": ("many.webp", too_many, "image/webp")},
        ).status_code
        == 400
    )

    # Zu breites/falsches Seitenverhältnis bleibt abgelehnt
    assert (
        client.post(
            "/api/cosmetics/admin",
            cookies=owner_cookies,
            headers={"X-CSRF-Token": csrf},
            data={"title": "Wrong Ratio Background", "kind": "profile_background"},
            files={"file": ("ratio.png", _make_rect_image(2000, 2000), "image/png")},
        ).status_code
        == 400
    )

    # Path-Traversal-Schutz im Dateizugriff
    from services.media_gallery_service import read_scoped_file_bytes, resolve_scoped_dir

    with pytest.raises(MediaValidationError):
        resolve_scoped_dir(cosmetic_service.cosmetics_dir(), "../../etc/passwd")
    assert read_scoped_file_bytes(cosmetic_service.cosmetics_dir(), "../../etc/passwd") is None


def test_pass_cosmetic_catalog_equip_social_visibility_and_downgrade(
    client: TestClient, db: Session, owner_user: User, owner_cookies: dict
):
    csrf = owner_cookies.get("__Secure-csrf_token") or ""
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    pro_plan = db.query(PassPlan).filter(PassPlan.slug == "pro").one()

    frame_res = client.post(
        "/api/cosmetics/admin",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
        data={"title": "Pro-Katalog-Rahmen", "kind": "avatar_frame"},
        files={"file": ("frame.png", _make_frame_png(), "image/png")},
    )
    banner_res = client.post(
        "/api/cosmetics/admin",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
        data={"title": "Inaktives Banner", "kind": "profile_banner", "active": "false"},
        files={"file": ("banner.png", _make_rect_image(1200, 320), "image/png")},
    )
    frame_id = frame_res.json()["id"]
    banner_id = banner_res.json()["id"]

    # Nutzer auf Free vs. Pro: Free darf Katalog-Rahmen nicht ausrüsten -> 403
    buyer, pw = _make_user(
        db,
        perms=("passes.use", "messenger.use", "cosmetics.use"),
        social_privacy="public",
    )
    viewer, v_pw = _make_user(db, perms=("passes.use", "messenger.use"), social_privacy="public")
    b_cookies, b_csrf = _login(client, buyer.username, pw)
    v_cookies, _ = _login(client, viewer.username, v_pw)

    assert (
        client.patch(
            "/api/cosmetics/me/equip",
            cookies=b_cookies,
            headers={"X-CSRF-Token": b_csrf},
            json={"frame_id": frame_id},
        ).status_code
        == 403
    )

    # Pro zuweisen -> Katalog-Rahmen erscheint in /api/cosmetics/me und lässt sich ausrüsten
    pass_service.assign_plan_admin(db, owner_user, username=buyer.username, plan_id=pro_plan.id)

    me_cos = client.get("/api/cosmetics/me", cookies=b_cookies)
    assert me_cos.status_code == 200
    assert any(item["cosmetic_id"] == frame_id for item in me_cos.json()["items"])
    assert me_cos.json()["rights"]["includes_catalog_cosmetics"] is True

    # Negativ: nicht besessenen inaktiven Banner / falschen Slot -> 403 / 400
    assert (
        client.patch(
            "/api/cosmetics/me/equip",
            cookies=b_cookies,
            headers={"X-CSRF-Token": b_csrf},
            json={"banner_id": banner_id},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            "/api/cosmetics/me/equip",
            cookies=b_cookies,
            headers={"X-CSRF-Token": b_csrf},
            json={"frame_id": banner_id},
        ).status_code
        == 400
    )

    equip = client.patch(
        "/api/cosmetics/me/equip",
        cookies=b_cookies,
        headers={"X-CSRF-Token": b_csrf},
        json={"frame_id": frame_id},
    )
    assert equip.status_code == 200
    assert equip.json()["equipped"]["avatar_frame_url"] == f"/api/cosmetics/{frame_id}/asset"

    me = client.get("/api/auth/me", cookies=b_cookies)
    assert me.status_code == 200
    assert me.json()["avatar_frame_url"] == f"/api/cosmetics/{frame_id}/asset"

    from models import UserFriend
    db.add(UserFriend(user_id=buyer.id, friend_id=viewer.id, status="accepted"))
    db.commit()
    friends_res = client.get("/api/social/friends", cookies=v_cookies)
    assert friends_res.status_code == 200
    buyer_friend = next(f for f in friends_res.json() if f["user_id"] == buyer.id)
    assert buyer_friend["avatar_frame_url"] == f"/api/cosmetics/{frame_id}/asset"

    pub_prof = client.get(f"/api/social/profile/public/{buyer.username}", cookies=v_cookies)
    assert pub_prof.status_code == 200
    assert pub_prof.json()["avatar_frame_url"] == f"/api/cosmetics/{frame_id}/asset"

    # Bei eingeschränktem Profil fail-closed: HTTP 404 am Router & None im Service
    from services.social_service import SocialService

    buyer.social_privacy = "private"
    db.commit()
    assert client.get(f"/api/social/profile/public/{buyer.username}", cookies=v_cookies).status_code == 404
    priv_prof = SocialService.get_profile(db, viewer.id, buyer)
    assert priv_prof["restricted"] is True
    assert priv_prof["avatar_frame_url"] is None

    # Pass-Entzug / Downgrade auf Free legt unbesessene Katalog-Kosmetik automatisch ab
    buyer.social_privacy = "public"
    db.commit()
    pass_service.revoke_plan_admin(db, owner_user, username=buyer.username, reason="Downgrade-Test")

    me_after = client.get("/api/auth/me", cookies=b_cookies)
    assert me_after.json()["avatar_frame_url"] is None
    assert (
        client.get(f"/api/social/profile/public/{buyer.username}", cookies=v_cookies).json()[
            "avatar_frame_url"
        ]
        is None
    )


def test_custom_cosmetic_uploads_gating_isolation_and_downgrade(
    client: TestClient, db: Session, owner_user: User, owner_cookies: dict
):
    pass_entitlement_service.ensure_default_pass_plans(db)
    db.commit()
    plus_plan = db.query(PassPlan).filter(PassPlan.slug == "plus").one()
    plus_plan.max_custom_cosmetics = 1
    db.commit()

    user, pw = _make_user(
        db, perms=("passes.use", "cosmetics.use", "cosmetics.custom.upload")
    )
    u_cookies, u_csrf = _login(client, user.username, pw)

    # Free-Stufe: eigener Upload verboten -> 403
    res_free = client.post(
        "/api/cosmetics/me/custom",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        data={"title": "Mein Rahmen", "kind": "avatar_frame"},
        files={"file": ("frame.png", _make_frame_png(), "image/png")},
    )
    assert res_free.status_code == 403

    # Plus aktivieren -> statischer Upload funktioniert, nicht-transparenter Rahmen scheitert mit 400
    pass_service.assign_plan_admin(db, owner_user, username=user.username, plan_id=plus_plan.id)

    bad_frame = client.post(
        "/api/cosmetics/me/custom",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        data={"title": "Opak", "kind": "avatar_frame"},
        files={"file": ("op.png", _make_frame_png(opaque_center=True, has_alpha=True), "image/png")},
    )
    assert bad_frame.status_code == 400

    ok_custom = client.post(
        "/api/cosmetics/me/custom",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        data={"title": "Eigenes Design", "kind": "avatar_frame"},
        files={"file": ("custom.png", _make_frame_png(), "image/png")},
    )
    assert ok_custom.status_code == 201, ok_custom.text
    custom_cosmetic_id = ok_custom.json()["cosmetic_id"]
    assert ok_custom.json()["is_custom"] is True

    # Zweiter Upload überschreitet Limit (max_custom_cosmetics = 1) -> 403
    limit_res = client.post(
        "/api/cosmetics/me/custom",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        data={"title": "Zu viel", "kind": "profile_banner"},
        files={"file": ("banner.png", _make_rect_image(1200, 320), "image/png")},
    )
    assert limit_res.status_code == 403

    # Isolation: privater Upload taucht NIEMALS im Shop oder Admin-Katalog auf
    shop_ids = [item["id"] for item in client.get("/api/cosmetics/shop", cookies=u_cookies).json()["items"]]
    admin_ids = [item["id"] for item in client.get("/api/cosmetics/admin", cookies=owner_cookies).json()]
    assert custom_cosmetic_id not in shop_ids
    assert custom_cosmetic_id not in admin_ids

    # Ausrüsten + Downgrade auf Free: privater Upload bleibt erhalten und ausgerüstet, neuer Upload -> 403
    assert (
        client.patch(
            "/api/cosmetics/me/equip",
            cookies=u_cookies,
            headers={"X-CSRF-Token": u_csrf},
            json={"frame_id": custom_cosmetic_id},
        ).status_code
        == 200
    )
    pass_service.revoke_plan_admin(db, owner_user, username=user.username, reason="Downgrade")
    me_after = client.get("/api/cosmetics/me", cookies=u_cookies).json()
    assert any(item["cosmetic_id"] == custom_cosmetic_id for item in me_after["items"])
    assert me_after["equipped"]["frame_id"] == custom_cosmetic_id

    # Animierter Upload bleibt bei can_use_animated_cosmetics=False blockiert (403)
    free_anim = client.post(
        "/api/cosmetics/me/custom",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
        data={"title": "Animiert", "kind": "avatar_frame"},
        files={"file": ("anim.webp", _make_animated_webp(512, 512, frames=3, transparent_center=True), "image/webp")},
    )
    assert free_anim.status_code == 403

    # Eigentümer kann eigenes Design jederzeit löschen -> 204 & ausgerüsteter Slot wird geleert
    del_custom = client.delete(
        f"/api/cosmetics/me/custom/{custom_cosmetic_id}",
        cookies=u_cookies,
        headers={"X-CSRF-Token": u_csrf},
    )
    assert del_custom.status_code == 204
    assert client.get("/api/auth/me", cookies=u_cookies).json()["avatar_frame_url"] is None


def test_shop_cosmetic_checkout_invoice_coupon_duplicate_and_refund(
    client: TestClient, db: Session, owner_user: User, owner_cookies: dict, monkeypatch
):
    monkeypatch.setattr("services.cosmetic_service.settings.debug", True, raising=False)
    monkeypatch.setattr("services.stripe_settings_service.configured", lambda: False)
    _configure_seller()

    csrf = owner_cookies.get("__Secure-csrf_token") or ""
    bg_res = client.post(
        "/api/cosmetics/admin",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
        data={
            "title": "Sternenhimmel",
            "kind": "profile_background",
            "shop_enabled": "true",
            "price_cents": "500",
        },
        files={"file": ("bg.png", _make_rect_image(1920, 1080), "image/png")},
    )
    assert bg_res.status_code == 201
    cos_id = bg_res.json()["id"]

    coupon = ShopCoupon(
        code="COS20",
        name="Kosmetik 20%",
        discount_type="percent",
        discount_value=20,
        scope="all",
        active=True,
    )
    db.add(coupon)
    db.commit()

    buyer, pw = _make_user(
        db, perms=("passes.use", "shop.read", "messenger.use", "cosmetics.use")
    )
    b_cookies, b_csrf = _login(client, buyer.username, pw)

    shop_before = client.get("/api/cosmetics/shop", cookies=b_cookies)
    assert shop_before.status_code == 200
    assert shop_before.json()["items"][0]["owned"] is False

    checkout = client.post(
        f"/api/cosmetics/{cos_id}/checkout",
        cookies=b_cookies,
        headers={"X-CSRF-Token": b_csrf},
        json={
            "use_demo": True,
            "coupon_code": "cos20",
            "buyer_name": "Klara Muster",
            "buyer_street": "Hauptweg 2",
            "buyer_postal_code": "10115",
            "buyer_city": "Berlin",
            "buyer_country": "DE",
            "buyer_email": "klara@example.test",
            "confirm_immediate_execution": True,
            "confirm_withdrawal_loss": True,
        },
    )
    assert checkout.status_code == 200, checkout.text
    cjson = checkout.json()
    assert cjson["status"] == "paid"
    assert cjson["gross_cents"] == 400
    order_id = cjson["order_id"]

    order_item = db.query(ShopOrderItem).filter_by(order_id=order_id).one()
    assert order_item.kind == "cosmetic"
    assert order_item.cosmetic_id == cos_id
    assert db.query(ShopSubscription).filter_by(order_id=order_id).count() == 0

    invoice = db.query(ShopInvoice).filter_by(order_id=order_id).one()
    assert invoice.gross_cents == 400

    # Bereits besessenes Item nicht doppelt kaufbar -> 409
    dup = client.post(
        f"/api/cosmetics/{cos_id}/checkout",
        cookies=b_cookies,
        headers={"X-CSRF-Token": b_csrf},
        json={
            "use_demo": True,
            "confirm_immediate_execution": True,
            "confirm_withdrawal_loss": True,
        },
    )
    assert dup.status_code == 409

    # Ausrüsten + sichtbar in /auth/me
    equip = client.patch(
        "/api/cosmetics/me/equip",
        cookies=b_cookies,
        headers={"X-CSRF-Token": b_csrf},
        json={"background_id": cos_id},
    )
    assert equip.status_code == 200
    assert client.get("/api/auth/me", cookies=b_cookies).json()["profile_background_url"] == f"/api/cosmetics/{cos_id}/asset"

    # Refund entzieht Besitz & legt Hintergrund automatisch ab
    from models import ShopOrder

    order_obj = db.query(ShopOrder).filter_by(id=order_id).one()
    shop_order_service.refund_order(db, order_obj, actor_user_id=owner_user.id, reason="Widerruf")
    db.commit()
    assert client.get("/api/auth/me", cookies=b_cookies).json()["profile_background_url"] is None
    assert client.get("/api/cosmetics/shop", cookies=b_cookies).json()["items"][0]["owned"] is False

    # Multi-Quelle: Admin-Gewährung + Shop-Kauf -> Erstattung entzieht Shop, lässt Item aber über Admin aktiv
    cosmetic_service.grant_cosmetic(db, user_id=buyer.id, cosmetic_id=cos_id, source="admin")
    db.commit()
    order2 = client.post(
        f"/api/cosmetics/{cos_id}/checkout",
        cookies=b_cookies,
        headers={"X-CSRF-Token": b_csrf},
        json={
            "use_demo": True,
            "confirm_immediate_execution": True,
            "confirm_withdrawal_loss": True,
        },
    )
    assert order2.status_code == 409  # bereits via Admin besessen -> blockiert Doppelkauf

    client.patch(
        "/api/cosmetics/me/equip",
        cookies=b_cookies,
        headers={"X-CSRF-Token": b_csrf},
        json={"background_id": cos_id},
    )
    assert client.get("/api/auth/me", cookies=b_cookies).json()["profile_background_url"] == f"/api/cosmetics/{cos_id}/asset"
    cosmetic_service.revoke_cosmetic_for_source(
        db, user_id=buyer.id, cosmetic_id=cos_id, source="admin", reason="Admin-Ende"
    )
    db.commit()
    assert client.get("/api/auth/me", cookies=b_cookies).json()["profile_background_url"] is None

    # Asset DELETE räumt DB und User-Slots auf
    del_res = client.delete(
        f"/api/cosmetics/admin/{cos_id}",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
    )
    assert del_res.status_code == 204
    assert db.query(CosmeticItem).filter_by(id=cos_id).first() is None


def test_cosmetic_auto_resize_higher_limits_and_shop_permissions(
    client: TestClient, db: Session, owner_cookies: dict
):
    from middleware.body_limit import resolve_body_limit

    assert cosmetic_service.COSMETIC_SPECS["avatar_frame"]["max_bytes"] == 10 * 1024 * 1024
    assert cosmetic_service.COSMETIC_SPECS["profile_banner"]["max_bytes"] == 15 * 1024 * 1024
    assert cosmetic_service.COSMETIC_SPECS["profile_background"]["max_bytes"] == 25 * 1024 * 1024
    assert resolve_body_limit("/api/cosmetics/admin") == 30 * 1024 * 1024

    csrf = owner_cookies.get("__Secure-csrf_token") or ""

    # 1. Größere PNG/WebP mit passendem Seitenverhältnis werden automatisch auf Zielmaß skaliert
    hi_frame = client.post(
        "/api/cosmetics/admin",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
        data={"title": "HiRes Frame", "kind": "avatar_frame"},
        files={"file": ("hires.png", _make_frame_png(width=1024, height=1024), "image/png")},
    )
    assert hi_frame.status_code == 201, hi_frame.text
    assert hi_frame.json()["width"] == 512
    assert hi_frame.json()["height"] == 512

    anim_hi_frame = client.post(
        "/api/cosmetics/admin",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
        data={"title": "Anim HiRes Frame", "kind": "avatar_frame"},
        files={"file": ("anim-hi.webp", _make_animated_webp(1024, 1024, frames=3, transparent_center=True), "image/webp")},
    )
    assert anim_hi_frame.status_code == 201, anim_hi_frame.text
    assert anim_hi_frame.json()["width"] == 512
    assert anim_hi_frame.json()["height"] == 512
    assert anim_hi_frame.json()["is_animated"] is True

    hi_bg = client.post(
        "/api/cosmetics/admin",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
        data={"title": "WQHD Background", "kind": "profile_background"},
        files={"file": ("wqhd.png", _make_rect_image(2560, 1440), "image/png")},
    )
    assert hi_bg.status_code == 201, hi_bg.text
    assert hi_bg.json()["width"] == 1920
    assert hi_bg.json()["height"] == 1080

    # 2. Shop-Admin (shop.read + shop.write, ohne passes.manage) darf Sortiment-Kosmetik verwalten
    shop_admin, pw = _make_user(db, perms=("shop.read", "shop.write"))
    s_cookies, s_csrf = _login(client, shop_admin.username, pw)

    assert client.get("/api/cosmetics/templates/profile_banner", cookies=s_cookies).status_code == 200
    assert client.get("/api/cosmetics/admin", cookies=s_cookies).status_code == 200

    created = client.post(
        "/api/cosmetics/admin",
        cookies=s_cookies,
        headers={"X-CSRF-Token": s_csrf},
        data={"title": "Shop Banner", "kind": "profile_banner", "shop_enabled": "true", "price_cents": "499"},
        files={"file": ("banner.png", _make_rect_image(1200, 320), "image/png")},
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]

    updated = client.patch(
        f"/api/cosmetics/admin/{cid}",
        cookies=s_cookies,
        headers={"X-CSRF-Token": s_csrf},
        json={"price_cents": 699, "title": "Shop Banner Deluxe"},
    )
    assert updated.status_code == 200
    assert updated.json()["price_cents"] == 699
    assert updated.json()["title"] == "Shop Banner Deluxe"

    assert (
        client.delete(
            f"/api/cosmetics/admin/{cid}",
            cookies=s_cookies,
            headers={"X-CSRF-Token": s_csrf},
        ).status_code
        == 204
    )

    # Read-only Shop-Recht darf keine Schreiboperation
    ro_shop, ro_pw = _make_user(db, perms=("shop.read",))
    ro_cookies, ro_csrf = _login(client, ro_shop.username, ro_pw)
    assert client.get("/api/cosmetics/admin", cookies=ro_cookies).status_code == 200
    assert (
        client.post(
            "/api/cosmetics/admin",
            cookies=ro_cookies,
            headers={"X-CSRF-Token": ro_csrf},
            data={"title": "Forbidden", "kind": "profile_banner"},
            files={"file": ("banner.png", _make_rect_image(1200, 320), "image/png")},
        ).status_code
        == 403
    )


def test_cosmetic_permissions_and_pass_off_role_quotas(
    client: TestClient, db: Session, owner_user: User, owner_cookies: dict
):
    from models import RoleResourceQuota
    from services.panel_settings_service import PanelSettingsService

    pass_entitlement_service.ensure_default_pass_plans(db)
    pro_plan = db.query(PassPlan).filter(PassPlan.slug == "pro").one()
    pro_plan.max_custom_cosmetics = None  # unbegrenzt
    db.commit()

    csrf = owner_cookies.get("__Secure-csrf_token") or ""
    frame_res = client.post(
        "/api/cosmetics/admin",
        cookies=owner_cookies,
        headers={"X-CSRF-Token": csrf},
        data={"title": "Test-Rahmen", "kind": "avatar_frame"},
        files={"file": ("frame.png", _make_frame_png(), "image/png")},
    )
    frame_id = frame_res.json()["id"]

    # 1. Pass AN: ohne `cosmetics.use` und `cosmetics.custom.upload` greift Rollensperre trotz Pro
    no_perm, pw1 = _make_user(db, perms=("passes.use",))
    pass_service.assign_plan_admin(db, owner_user, username=no_perm.username, plan_id=pro_plan.id)
    np_cookies, np_csrf = _login(client, no_perm.username, pw1)
    assert (
        client.patch(
            "/api/cosmetics/me/equip",
            cookies=np_cookies,
            headers={"X-CSRF-Token": np_csrf},
            json={"frame_id": frame_id},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/cosmetics/me/custom",
            cookies=np_cookies,
            headers={"X-CSRF-Token": np_csrf},
            data={"title": "Ohne Recht", "kind": "avatar_frame"},
            files={"file": ("c.png", _make_frame_png(), "image/png")},
        ).status_code
        == 403
    )

    # Mit `cosmetics.use` + `cosmetics.custom.upload` (ohne `cosmetics.animated.use`):
    # Statischer Upload ist dank `max_custom_cosmetics=None` unbegrenzt, animierter bleibt 403.
    static_user, pw2 = _make_user(
        db, perms=("passes.use", "cosmetics.use", "cosmetics.custom.upload")
    )
    pass_service.assign_plan_admin(db, owner_user, username=static_user.username, plan_id=pro_plan.id)
    st_cookies, st_csrf = _login(client, static_user.username, pw2)
    assert (
        client.post(
            "/api/cosmetics/me/custom",
            cookies=st_cookies,
            headers={"X-CSRF-Token": st_csrf},
            data={"title": "Static 1", "kind": "avatar_frame"},
            files={"file": ("s1.png", _make_frame_png(), "image/png")},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/cosmetics/me/custom",
            cookies=st_cookies,
            headers={"X-CSRF-Token": st_csrf},
            data={"title": "Animiert verboten", "kind": "avatar_frame"},
            files={"file": ("a.webp", _make_animated_webp(512, 512, frames=3, transparent_center=True), "image/webp")},
        ).status_code
        == 403
    )

    # 2. Pass AUS: Rollenrecht + RoleResourceQuota bestimmen Upload-Limit (0 = gesperrt, 1 = Limit 1)
    PanelSettingsService.set("passes_enabled", "false", db=db)
    db.commit()
    PanelSettingsService.invalidate_cache()
    try:
        role = Role(name=f"cos-quota-{uuid4().hex[:6]}", is_system=False)
        db.add(role)
        db.flush()
        for k in ("cosmetics.use", "cosmetics.custom.upload"):
            db.add(RolePermission(role_id=role.id, permission_key=k))
        db.add(RoleResourceQuota(role_id=role.id, max_custom_cosmetics=1))
        off_user = AuthService.create_user(db, f"offcos_{uuid4().hex[:5]}", f"off_{uuid4().hex[:5]}@test.de", "OffCosmetic123!")
        off_user.email_verified = True
        db.flush()
        role_service.set_user_roles(db, off_user, [role.id])
        db.commit()

        oc, o_csrf = _login(client, off_user.username, "OffCosmetic123!")
        assert (
            client.post(
                "/api/cosmetics/me/custom",
                cookies=oc,
                headers={"X-CSRF-Token": o_csrf},
                data={"title": "Rolle 1", "kind": "avatar_frame"},
                files={"file": ("r1.png", _make_frame_png(), "image/png")},
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/cosmetics/me/custom",
                cookies=oc,
                headers={"X-CSRF-Token": o_csrf},
                data={"title": "Rolle 2", "kind": "avatar_frame"},
                files={"file": ("r2.png", _make_frame_png(), "image/png")},
            ).status_code
            == 403
        )
    finally:
        PanelSettingsService.set("passes_enabled", "true", db=db)
        db.commit()
        PanelSettingsService.invalidate_cache()
