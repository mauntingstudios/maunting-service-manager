import pytest
from sqlalchemy.orm import Session
from database import SessionLocal
from services.email_verification_service import EmailVerificationService
from models import EmailVerification


def test_email_verification_lifecycle():
    db = SessionLocal()
    email = "verify-test@maunting.de"
    purpose = "register"

    try:
        # 1. Erstellen des Codes
        code = EmailVerificationService.create_verification(db, email, purpose)
        assert len(code) == 6
        assert code.isdigit()

        # 2. In DB überprüfen, ob E-Mail-Adresse gehasht ist und NICHT im Klartext vorliegt
        email_h = EmailVerificationService._email_hash(email)
        records = db.query(EmailVerification).all()
        for r in records:
            assert r.email_hash == email_h
            # Klartext darf nicht vorkommen
            assert "verify-test" not in str(r.__dict__)

        # 3. Code überprüfen
        assert EmailVerificationService.has_active_verification(db, email, [purpose]) is True
        
        # Falscher Code schlägt fehl
        assert EmailVerificationService.verify_code(db, email, purpose, "000000") is False

        # Richtiger Code funktioniert
        assert EmailVerificationService.verify_code(db, email, purpose, code) is True

        # Mehrmaliges Verifizieren schlägt fehl (da verbraucht)
        assert EmailVerificationService.verify_code(db, email, purpose, code) is False
        assert EmailVerificationService.has_active_verification(db, email, [purpose]) is False

    finally:
        db.close()


def test_email_verification_locks_after_five_failed_attempts():
    db = SessionLocal()
    email = "attempts-limit@maunting.de"
    try:
        # 4 Fehlversuche lassen den 5. korrekten Versuch durch
        code1 = EmailVerificationService.create_verification(db, email, "register")
        for _ in range(4):
            assert EmailVerificationService.verify_code(db, email, "register", "000000") is False
        assert EmailVerificationService.has_active_verification(db, email, ["register"]) is True
        assert EmailVerificationService.verify_code(db, email, "register", code1) is True

        # Nach 5 Fehlversuchen ist selbst der echte Code dauerhaft gesperrt
        code2 = EmailVerificationService.create_verification(db, email, "register")
        for _ in range(5):
            assert EmailVerificationService.verify_code(db, email, "register", "000000") is False
        assert EmailVerificationService.has_active_verification(db, email, ["register"]) is False
        assert EmailVerificationService.verify_code(db, email, "register", code2) is False
    finally:
        db.close()


def test_verify_code_for_purposes_counts_single_attempt_and_blocks_wrong_purpose():
    db = SessionLocal()
    email = "multi-purpose@maunting.de"
    try:
        code = EmailVerificationService.create_verification(db, email, "login")
        # Falscher Purpose darf nicht verifizieren
        assert EmailVerificationService.verify_code(db, email, "setup", code) is False

        # Multi-Purpose ("register", "login") zaehlt bei Fehlversuch genau 1x
        assert EmailVerificationService.verify_code_for_purposes(
            db, email, ["register", "login"], "000000"
        ) is False
        email_h = EmailVerificationService._email_hash(email)
        row = (
            db.query(EmailVerification)
            .filter(EmailVerification.email_hash == email_h, EmailVerification.purpose == "login")
            .first()
        )
        assert row is not None
        assert row.attempts == 1

        assert EmailVerificationService.verify_code_for_purposes(
            db, email, ["register", "login"], code
        ) is True
    finally:
        db.close()


def test_concurrent_verification_attempts_respect_cap():
    db1 = SessionLocal()
    db2 = SessionLocal()
    email = "concurrent-limit@maunting.de"
    try:
        code = EmailVerificationService.create_verification(db1, email, "register")
        for idx in range(5):
            target_db = db1 if idx % 2 == 0 else db2
            assert EmailVerificationService.verify_code(target_db, email, "register", "999999") is False
        assert EmailVerificationService.verify_code(db1, email, "register", code) is False
    finally:
        db1.close()
        db2.close()
