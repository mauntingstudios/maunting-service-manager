"""Bestand der Shop-Freischaltungen lesen (Schritt 4).

Ohne Argumente zaehlt das Skript nur und aendert nichts. Mit ``--apply`` werden
danach **nur Erhoehungen** gesetzt: Server, deren gebuchte Platte groesser ist
als die angekommene. Nichts wird geloescht. Verkleinert wird hier nie.

Welche Add-ons "unklar" sind, entscheidet bewusst nicht dieses Skript, sondern
``shop_addon_service.legacy_review_list``: dieselbe Liste, die der Betreiber im
Admin sieht. So zeigen Bericht und Legacy-Liste immer denselben Bestand.

    python -m scripts.shop_inventory_report
    python -m scripts.shop_inventory_report --apply --json
"""

from __future__ import annotations

import argparse
import json

from sqlalchemy.orm import Session

from database import SessionLocal
from models import ShopAddon, ShopEntitlement, ShopOrder


def bericht(db: Session) -> dict:
    """Zaehlt den Bestand, ohne ihn zu aendern."""
    from services import shop_addon_service

    addons = db.query(ShopAddon).all()
    freischaltungen = db.query(ShopEntitlement).all()
    bestellungen = db.query(ShopOrder).count()

    bekannt = {a.id: a for a in addons}
    # Eine Definition fuer Bericht und Admin-Liste (`scope IS NULL`, also die
    # alte `storage`-Kategorie ohne Umfang).
    unklare_addons = shop_addon_service.legacy_review_list(db)
    # Aktive Freischaltungen, deren Add-on es nicht mehr gibt oder aus ist.
    # Nur die koennen beim Umstieg etwas verlieren.
    ohne_verkauf = sorted(
        {
            e.addon_id
            for e in freischaltungen
            if e.status == "active"
            and e.addon_id is not None
            and (e.addon_id not in bekannt or not bekannt[e.addon_id].active)
        }
    )

    servergebunden = [e for e in freischaltungen if e.addon_id is not None and e.server_id]
    # Nur aktive Zeilen sind offen; gesperrte oder widerrufene Zeilen warten
    # auf keine Platte mehr.
    offene_platte = [
        e
        for e in servergebunden
        if e.status == "active" and (e.provisioning_error or "").startswith("disk_")
    ]
    pause_je_vertrag = sorted(
        (
            {
                "entitlement_id": e.id,
                "server_id": e.server_id,
                "paused_at": e.paused_at.isoformat() if e.paused_at else None,
                "pause_days_used": int(getattr(e, "pause_days_used", 0) or 0),
            }
            for e in freischaltungen
            if e.kind == "server" and getattr(e, "paused_at", None) is not None
        ),
        key=lambda row: row["entitlement_id"],
    )

    return {
        "addons_gesamt": len(addons),
        "addons_unklar_legacy": [
            {"id": a.id, "slug": a.slug, "kategorie": a.category} for a in unklare_addons
        ],
        "freischaltungen_gesamt": len(freischaltungen),
        "freischaltungen_aktiv": sum(1 for e in freischaltungen if e.status == "active"),
        "bestellungen_gesamt": bestellungen,
        "servergebunden": len(servergebunden),
        "offene_platte": len(offene_platte),
        "pausierte_vertraege": len(pause_je_vertrag),
        "pause_je_vertrag": pause_je_vertrag,
        "aktive_ohne_verkauf": ohne_verkauf,
        "koennte_verloren_gehen": len(ohne_verkauf),
    }


def anwenden(db: Session) -> dict:
    """Setzt nur Erhoehungen. Verkleinert und loescht nichts."""
    from services import shop_server_apply_service

    server_ids = sorted(
        {
            int(e.server_id)
            for e in db.query(ShopEntitlement).all()
            if e.addon_id is not None and e.server_id is not None
        }
    )
    versucht = 0
    erledigt = 0
    for server_id in server_ids:
        gebucht, bereits = shop_server_apply_service.disk_totals(db, server_id)
        if gebucht <= bereits:
            continue
        versucht += 1
        result = shop_server_apply_service.reconcile_server(db, server_id)
        if result.get("changed"):
            erledigt += 1
    return {"server_versucht": versucht, "server_ok": erledigt}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="offene Platten erneut setzen")
    parser.add_argument("--json", action="store_true", help="Bericht als JSON")
    args = parser.parse_args(argv)

    db = SessionLocal()
    try:
        daten = bericht(db)
        if args.apply:
            daten["angewendet"] = anwenden(db)
    finally:
        db.close()

    if args.json:
        print(json.dumps(daten, indent=2, ensure_ascii=False))
    else:
        print(f"Add-ons: {daten['addons_gesamt']}")
        print(f"Freischaltungen: {daten['freischaltungen_gesamt']} "
              f"({daten['freischaltungen_aktiv']} aktiv)")
        print(f"Bestellungen: {daten['bestellungen_gesamt']}")
        print(f"Servergebunden: {daten['servergebunden']}")
        print(f"Offene Platte: {daten['offene_platte']}")
        print(f"Pausierte Vertraege: {daten['pausierte_vertraege']}")
        for row in daten["pause_je_vertrag"]:
            print(
                f"  - Freischaltung {row['entitlement_id']} (Server {row['server_id']}), "
                f"pausiert seit {row['paused_at']}, {row['pause_days_used']} Tage genutzt"
            )
        print(f"Unklare Add-ons (Legacy, Maik entscheidet): {len(daten['addons_unklar_legacy'])}")
        for row in daten["addons_unklar_legacy"]:
            print(f"  - {row['slug']} ({row['kategorie']})")
        print(f"Aktive Zeilen ohne verkaufbares Add-on: {daten['koennte_verloren_gehen']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
