"""Rechnungs-Ledger des Shops: Nummernkreis, XRechnung-XML, PDF, Snapshot.

Eine Rechnung entsteht genau einmal pro bezahlter Bestellung und ist danach
unveraenderlich. Fehlen Verkaeuferdaten oder die Kaeuferanschrift, wird
bewusst keine Rechnung ausgestellt; der Zahlungsvorgang laeuft trotzdem
weiter, im Panel steht dann ein Hinweis auf die fehlenden Angaben.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import event, text
from sqlalchemy.orm import Session

from models import (
    ShopCreditNoteSequence,
    ShopInvoice,
    ShopInvoiceLine,
    ShopInvoiceSequence,
    ShopOrder,
    ShopOrderItem,
)
from schemas.shop import (
    ShopInvoiceLineResponse,
    ShopInvoiceResponse,
    ShopInvoiceSummaryResponse,
)
from services import (
    shop_einvoice_toolchain_service,
    shop_invoice_pdf,
    shop_invoice_xml,
    shop_seller_settings_service,
)


class InvoiceError(ValueError):
    """Rechnung kann nicht ausgestellt werden."""


_log = logging.getLogger("msm.shop.invoice")
_BACKGROUND_MAIL_TASKS: set[asyncio.Task[object]] = set()


def _format_euro(cents: int, currency: str = "EUR") -> str:
    betrag = f"{cents / 100:.2f}".replace(".", ",")
    return f"{betrag} {currency or 'EUR'}"


def dispatch_invoice_email(invoice: ShopInvoice, order_number: str) -> None:
    """Verschickt das Rechnungs-PDF best-effort an den Kaeufer (ohne Zahlung zu blockieren)."""
    if not invoice.buyer_email or not invoice.pdf_bytes:
        return
    try:
        from services.email_service import EmailService

        gross_formatted = _format_euro(invoice.gross_cents, invoice.currency)
        kwargs = {
            "to": invoice.buyer_email,
            "buyer_name": invoice.buyer_name or "",
            "invoice_number": invoice.number,
            "order_number": order_number,
            "gross_formatted": gross_formatted,
            "pdf_bytes": invoice.pdf_bytes,
        }
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            asyncio.run(EmailService.send_shop_invoice_email(**kwargs))
        else:
            task = loop.create_task(EmailService.send_shop_invoice_email(**kwargs))
            _BACKGROUND_MAIL_TASKS.add(task)

            def _done(done_task: asyncio.Task[object]) -> None:
                _BACKGROUND_MAIL_TASKS.discard(done_task)
                if not done_task.cancelled():
                    exc = done_task.exception()
                    if exc is not None:
                        _log.warning("Rechnungs-Mail fuer %s fehlgeschlagen: %s", invoice.number, exc)

            task.add_done_callback(_done)
    except Exception as exc:
        _log.warning("Rechnungs-Mail fuer %s konnte nicht versendet werden: %s", invoice.number, exc)


def _now() -> datetime:
    return datetime.now(timezone.utc)


_SAFE_INVOICE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_SAFE_EXT_RE = re.compile(r"^[A-Za-z0-9]{1,8}$")


def _next_sequence_number(
    db: Session,
    *,
    table_name: str,
    model: type,
    jahr: int,
    praefix: str,
    err_msg: str,
) -> str:
    db.execute(
        text(
            f"INSERT INTO {table_name} (year, last_number) VALUES (:jahr, 0) "
            "ON CONFLICT (year) DO NOTHING"
        ),
        {"jahr": jahr},
    )
    reihe = db.query(model).filter(model.year == jahr).with_for_update().first()
    if reihe is None:
        raise InvoiceError(err_msg)
    reihe.last_number += 1
    db.flush()
    return f"{praefix}-{jahr}-{reihe.last_number:04d}"


def _naechste_nummer(db: Session, jahr: int, praefix: str) -> str:
    return _next_sequence_number(
        db,
        table_name="shop_invoice_sequences",
        model=ShopInvoiceSequence,
        jahr=jahr,
        praefix=praefix,
        err_msg="Nummernkreis konnte nicht gesperrt werden",
    )


def _naechste_gutschrift_nummer(db: Session, jahr: int) -> str:
    return _next_sequence_number(
        db,
        table_name="shop_credit_note_sequences",
        model=ShopCreditNoteSequence,
        jahr=jahr,
        praefix="GS",
        err_msg="Gutschrift-Nummernkreis konnte nicht gesperrt werden",
    )


def _buyer_complete(order: ShopOrder) -> bool:
    return all(
        wert
        for wert in (
            order.buyer_name,
            order.buyer_street,
            order.buyer_postal_code,
            order.buyer_city,
            order.buyer_country,
            order.buyer_email,
        )
    )


def _lines_from_order(
    db: Session, order: ShopOrder, *, small_business: bool = False
) -> list[ShopInvoiceLine]:
    artikel = (
        db.query(ShopOrderItem)
        .filter(ShopOrderItem.order_id == order.id)
        .order_by(ShopOrderItem.id.asc())
        .all()
    )
    order_days = getattr(order, "duration_days", None)
    zeilen: list[ShopInvoiceLine] = []
    target_net_total = order.gross_cents if small_business else order.net_cents
    for position, item in enumerate(artikel, start=1):
        satz = 0 if small_business else item.tax_rate_percent
        netto = (
            round(item.gross_cents * 100 / (100 + satz)) if satz else item.gross_cents
        )
        desc = item.name
        if order_days and f"{order_days} Tage" not in desc:
            desc = f"{desc} ({order_days} Tage Prepaid)"
        zeilen.append(
            ShopInvoiceLine(
                position=position,
                description=desc,
                quantity=item.quantity,
                unit_code="C62",
                unit_price_cents=round(netto / item.quantity),
                line_net_cents=netto,
                tax_rate_percent=satz,
                tax_category="E" if satz == 0 else "S",
            )
        )
    summe = sum(zeile.line_net_cents for zeile in zeilen)
    if zeilen and summe != target_net_total:
        # Rundungsrest dem letzten Posten zuordnen, damit die Belegsumme
        # exakt dem belasteten Betrag entspricht.
        letzte = zeilen[-1]
        letzte.line_net_cents += target_net_total - summe
    return zeilen


def _build_and_store_invoice(
    db: Session,
    *,
    order: ShopOrder,
    seller: dict,
    net_cents: int,
    tax_cents: int,
    gross_cents: int,
    zeilen: list[ShopInvoiceLine],
    stripe_invoice_id: str | None = None,
) -> ShopInvoice:
    jetzt = _now()
    tage = int(seller["payment_terms_days"])
    nummer = _naechste_nummer(db, jetzt.year, str(seller["invoice_prefix"]))
    small_business = bool(seller["small_business"])
    if small_business:
        net_cents = gross_cents
        tax_cents = 0

    rechnung = ShopInvoice(
        number=nummer,
        stripe_invoice_id=stripe_invoice_id,
        order_id=order.id,
        user_id=order.user_id,
        type="invoice",
        status="issued",
        issued_at=jetzt,
        due_date=(jetzt + timedelta(days=tage)).date(),
        currency=order.currency,
        buyer_reference=order.number,
        seller_name=str(seller["name"]),
        seller_street=str(seller["street"]),
        seller_postal_code=str(seller["postal_code"]),
        seller_city=str(seller["city"]),
        seller_country=str(seller["country"]),
        seller_email=str(seller["email"]),
        seller_phone=str(seller["phone"]) or None,
        seller_vat_id=str(seller["vat_id"]) or None,
        seller_tax_number=str(seller["tax_number"]) or None,
        seller_iban=str(seller["iban"]) or None,
        seller_bic=str(seller["bic"]) or None,
        small_business=small_business,
        buyer_name=order.buyer_name or "",
        buyer_street=order.buyer_street or "",
        buyer_postal_code=order.buyer_postal_code or "",
        buyer_city=order.buyer_city or "",
        buyer_country=order.buyer_country or "",
        buyer_email=order.buyer_email or "",
        net_cents=net_cents,
        tax_cents=tax_cents,
        gross_cents=gross_cents,
        xml_text="",
        xml_sha256="",
        pdf_bytes=b"",
        pdf_sha256="",
    )

    xml_text = shop_invoice_xml.build_xrechnung_xml(rechnung, zeilen)
    rechnung.xml_text = xml_text
    rechnung.xml_sha256 = _hash(xml_text.encode("utf-8"))

    pdf = _finalize_invoice_pdf(rechnung, zeilen, titel=f"Rechnung {rechnung.number}")
    rechnung.pdf_bytes = pdf
    rechnung.pdf_sha256 = _hash(pdf)

    db.add(rechnung)
    db.flush()
    for zeile in zeilen:
        zeile.invoice_id = rechnung.id
        db.add(zeile)
    db.flush()
    _queue_invoice_email_after_commit(db, rechnung, order.number)
    return rechnung


def ensure_invoice_for_order(db: Session, order: ShopOrder) -> ShopInvoice | None:
    """Stellt die Erstrechnung einmalig aus; None, wenn Angaben fehlen."""
    locked_order = (
        db.query(ShopOrder)
        .filter(ShopOrder.id == order.id)
        .with_for_update()
        .first()
    )
    if locked_order is not None:
        order = locked_order
    vorhanden = (
        db.query(ShopInvoice)
        .filter(
            ShopInvoice.order_id == order.id,
            ShopInvoice.type == "invoice",
            ShopInvoice.stripe_invoice_id.is_(None),
        )
        .first()
    )
    if vorhanden is not None:
        return vorhanden
    if not shop_seller_settings_service.is_complete(db=db):
        return None
    if not _buyer_complete(order):
        return None

    seller = shop_seller_settings_service.read(db=db)
    small_business = bool(seller["small_business"])
    zeilen = _lines_from_order(db, order, small_business=small_business)
    return _build_and_store_invoice(
        db,
        order=order,
        seller=seller,
        net_cents=order.net_cents,
        tax_cents=order.tax_cents,
        gross_cents=order.gross_cents,
        zeilen=zeilen,
    )


def ensure_renewal_invoice_for_stripe_invoice(
    db: Session, order: ShopOrder, stripe_invoice: dict
) -> ShopInvoice | None:
    """Stellt fuer eine bezahlte Stripe-Abo-Folgerechnung einmalig eine Rechnung aus."""
    stripe_inv_id = str(stripe_invoice.get("id") or "").strip()
    if not stripe_inv_id:
        return None
    vorhanden = (
        db.query(ShopInvoice)
        .filter(ShopInvoice.stripe_invoice_id == stripe_inv_id)
        .first()
    )
    if vorhanden is not None:
        return vorhanden
    if not shop_seller_settings_service.is_complete(db=db):
        return None
    if not _buyer_complete(order):
        return None

    raw_paid = stripe_invoice.get("amount_paid")
    if isinstance(raw_paid, int) and not isinstance(raw_paid, bool):
        gross_cents = raw_paid
    else:
        gross_cents = order.gross_cents
    if gross_cents <= 0:
        return None

    seller = shop_seller_settings_service.read(db=db)
    small_business = bool(seller["small_business"])
    item0 = (
        db.query(ShopOrderItem)
        .filter(ShopOrderItem.order_id == order.id)
        .order_by(ShopOrderItem.id.asc())
        .first()
    )
    tax_rate = 0 if small_business else (int(item0.tax_rate_percent) if item0 is not None else 19)
    net_cents = round(gross_cents * 100 / (100 + tax_rate)) if tax_rate else gross_cents
    tax_cents = gross_cents - net_cents
    desc = f"{item0.name} (Abo-Verlaengerung)" if item0 is not None else f"{order.number} (Abo-Verlaengerung)"
    zeilen = [
        ShopInvoiceLine(
            position=1,
            description=desc[:255],
            quantity=1,
            unit_code="C62",
            unit_price_cents=net_cents,
            line_net_cents=net_cents,
            tax_rate_percent=tax_rate,
            tax_category="E" if tax_rate == 0 else "S",
        )
    ]
    from sqlalchemy.exc import IntegrityError

    try:
        with db.begin_nested():
            return _build_and_store_invoice(
                db,
                order=order,
                seller=seller,
                net_cents=net_cents,
                tax_cents=tax_cents,
                gross_cents=gross_cents,
                zeilen=zeilen,
                stripe_invoice_id=stripe_inv_id[:128],
            )
    except IntegrityError:
        return (
            db.query(ShopInvoice)
            .filter(ShopInvoice.stripe_invoice_id == stripe_inv_id[:128])
            .first()
        )


def _queue_invoice_email_after_commit(
    db: Session, rechnung: ShopInvoice, order_number: str
) -> None:
    """Versendet die Rechnungs-Mail erst nach erfolgreichem Commit und verwirft bei Rollback."""
    pending: list[tuple[ShopInvoice, str]] = db.info.setdefault(
        "_pending_invoice_emails", []
    )
    pending.append((rechnung, order_number))
    if db.info.get("_invoice_mail_hooks_installed"):
        return
    db.info["_invoice_mail_hooks_installed"] = True

    def _on_after_commit(session: Session) -> None:
        queued = list(session.info.pop("_pending_invoice_emails", []))
        for inv, ord_num in queued:
            dispatch_invoice_email(inv, ord_num)

    def _on_after_rollback(session: Session) -> None:
        session.info.pop("_pending_invoice_emails", None)

    event.listen(db, "after_commit", _on_after_commit)
    event.listen(db, "after_rollback", _on_after_rollback)


def _hash(daten: bytes) -> str:
    return hashlib.sha256(daten).hexdigest()


def _finalize_invoice_pdf(
    invoice: ShopInvoice,
    lines: list[ShopInvoiceLine],
    *,
    titel: str,
    pdf_titel: str = "Rechnung",
    referenz: str | None = None,
    original_number: str | None = None,
) -> bytes:
    """Erzeugt das PDF und bettet Factur-X CII ein, wenn die Toolchain bereit ist."""
    plain_pdf = shop_invoice_pdf.build_invoice_pdf(
        invoice, lines, titel=pdf_titel, referenz=referenz
    )
    facturx_xml = shop_invoice_xml.build_facturx_cii_xml(
        invoice, lines, original_number=original_number
    )
    final_pdf, _pdfa3_ok = shop_einvoice_toolchain_service.build_facturx_pdfa3(
        plain_pdf,
        facturx_xml,
        title=titel,
        document_type="INVOICE",
    )
    return final_pdf


def credit_invoice(db: Session, invoice: ShopInvoice, reason: str) -> ShopInvoice:
    """Storniert eine Rechnung ueber eine Gutschrift mit Ursprungsbezug.

    Die Rechnung bleibt im Ledger (Status `void`), die Gutschrift traegt einen
    eigenen Nummernkreis. Rueckerstattung und Entzug von Anspruechen sind
    eigene Schritte und werden hier bewusst nicht automatisch ausgeloest.
    """
    if invoice.type != "invoice":
        raise InvoiceError("Nur Rechnungen koennen gutgeschrieben werden")
    locked_invoice = (
        db.query(ShopInvoice)
        .filter(ShopInvoice.id == invoice.id)
        .with_for_update()
        .first()
    )
    if locked_invoice is not None:
        invoice = locked_invoice
    if invoice.status == "void":
        raise InvoiceError("Rechnung ist bereits storniert")
    vorhanden = (
        db.query(ShopInvoice)
        .filter(
            ShopInvoice.reference_invoice_id == invoice.id,
            ShopInvoice.type == "credit_note",
        )
        .first()
    )
    if vorhanden is not None:
        raise InvoiceError("Gutschrift existiert bereits")

    jetzt = _now()
    gutschrift = ShopInvoice(
        number=_naechste_gutschrift_nummer(db, jetzt.year),
        order_id=invoice.order_id,
        user_id=invoice.user_id,
        type="credit_note",
        status="issued",
        issued_at=jetzt,
        due_date=jetzt.date(),
        currency=invoice.currency,
        buyer_reference=invoice.buyer_reference,
        seller_name=invoice.seller_name,
        seller_street=invoice.seller_street,
        seller_postal_code=invoice.seller_postal_code,
        seller_city=invoice.seller_city,
        seller_country=invoice.seller_country,
        seller_email=invoice.seller_email,
        seller_phone=invoice.seller_phone,
        seller_vat_id=invoice.seller_vat_id,
        seller_tax_number=invoice.seller_tax_number,
        seller_iban=invoice.seller_iban,
        seller_bic=invoice.seller_bic,
        small_business=invoice.small_business,
        buyer_name=invoice.buyer_name,
        buyer_street=invoice.buyer_street,
        buyer_postal_code=invoice.buyer_postal_code,
        buyer_city=invoice.buyer_city,
        buyer_country=invoice.buyer_country,
        buyer_email=invoice.buyer_email,
        buyer_vat_id=invoice.buyer_vat_id,
        net_cents=invoice.net_cents,
        tax_cents=invoice.tax_cents,
        gross_cents=invoice.gross_cents,
        reference_invoice_id=invoice.id,
        reason=reason,
        xml_text="",
        xml_sha256="",
        pdf_bytes=b"",
        pdf_sha256="",
    )

    original_zeilen = invoice_lines(db, invoice.id)
    kopien = [
        ShopInvoiceLine(
            position=zeile.position,
            description=zeile.description,
            quantity=zeile.quantity,
            unit_code=zeile.unit_code,
            unit_price_cents=zeile.unit_price_cents,
            line_net_cents=zeile.line_net_cents,
            tax_rate_percent=zeile.tax_rate_percent,
            tax_category=zeile.tax_category,
        )
        for zeile in original_zeilen
    ]

    xml_text = shop_invoice_xml.build_xrechnung_credit_note(
        gutschrift, kopien, invoice.number
    )
    gutschrift.xml_text = xml_text
    gutschrift.xml_sha256 = _hash(xml_text.encode("utf-8"))
    pdf = _finalize_invoice_pdf(
        gutschrift,
        kopien,
        titel=f"Gutschrift {gutschrift.number}",
        pdf_titel="Gutschrift",
        referenz=invoice.number,
        original_number=invoice.number,
    )
    gutschrift.pdf_bytes = pdf
    gutschrift.pdf_sha256 = _hash(pdf)

    invoice.status = "void"
    db.add(gutschrift)
    db.flush()
    for zeile in kopien:
        zeile.invoice_id = gutschrift.id
        db.add(zeile)
    db.flush()
    return gutschrift


def list_invoices(db: Session, user_id: int) -> list[ShopInvoice]:
    return (
        db.query(ShopInvoice)
        .filter(ShopInvoice.user_id == user_id)
        .order_by(ShopInvoice.issued_at.desc(), ShopInvoice.id.desc())
        .all()
    )


def get_invoice(db: Session, user_id: int, invoice_id: int) -> ShopInvoice | None:
    return (
        db.query(ShopInvoice)
        .filter(ShopInvoice.id == invoice_id, ShopInvoice.user_id == user_id)
        .first()
    )


def invoice_lines(db: Session, invoice_id: int) -> list[ShopInvoiceLine]:
    return (
        db.query(ShopInvoiceLine)
        .filter(ShopInvoiceLine.invoice_id == invoice_id)
        .order_by(ShopInvoiceLine.position.asc())
        .all()
    )


def _order_number(db: Session, order_id: int) -> str:
    order = db.query(ShopOrder).filter(ShopOrder.id == order_id).first()
    return order.number if order is not None else ""


def summary_response(db: Session, invoice: ShopInvoice) -> ShopInvoiceSummaryResponse:
    return ShopInvoiceSummaryResponse(
        id=invoice.id,
        number=invoice.number,
        order_id=invoice.order_id,
        order_number=_order_number(db, invoice.order_id),
        type=invoice.type,
        status=invoice.status,
        issued_at=invoice.issued_at,
        due_date=invoice.due_date,
        currency=invoice.currency,
        buyer_reference=invoice.buyer_reference,
        net_cents=invoice.net_cents,
        tax_cents=invoice.tax_cents,
        gross_cents=invoice.gross_cents,
        reference_invoice_id=invoice.reference_invoice_id,
        reason=invoice.reason,
    )


def detail_response(db: Session, invoice: ShopInvoice) -> ShopInvoiceResponse:
    basis = summary_response(db, invoice)
    return ShopInvoiceResponse(
        **basis.model_dump(),
        seller_name=invoice.seller_name,
        seller_vat_id=invoice.seller_vat_id,
        buyer_name=invoice.buyer_name,
        buyer_email=invoice.buyer_email,
        lines=[
            ShopInvoiceLineResponse(
                position=zeile.position,
                description=zeile.description,
                quantity=zeile.quantity,
                unit_code=zeile.unit_code,
                unit_price_cents=zeile.unit_price_cents,
                line_net_cents=zeile.line_net_cents,
                tax_rate_percent=zeile.tax_rate_percent,
                tax_category=zeile.tax_category,
            )
            for zeile in invoice_lines(db, invoice.id)
        ],
    )


def download_name(invoice: ShopInvoice, endung: str) -> str:
    safe_base = _SAFE_INVOICE_NAME_RE.sub("_", (invoice.number or "").strip()).strip("._")
    if not safe_base:
        safe_base = f"beleg_{invoice.id}"
    ext = endung.strip().lstrip(".")
    safe_ext = ext if _SAFE_EXT_RE.fullmatch(ext) else "bin"
    return f"{safe_base}.{safe_ext}"
