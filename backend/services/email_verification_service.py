import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from models import EmailVerification

MAX_VERIFICATION_ATTEMPTS = 5


class EmailVerificationService:
    @staticmethod
    def _hash_code(code: str) -> str:
        return hashlib.sha256(code.encode()).hexdigest()

    @staticmethod
    def _email_hash(email: str) -> str:
        from config import settings
        return hashlib.sha256((email + settings.secret_key).encode()).hexdigest()

    @staticmethod
    def generate_code() -> str:
        """Generiert einen 6-stelligen numerischen Code."""
        return secrets.randbelow(900000) + 100000  # 100000 - 999999

    @staticmethod
    def create_verification(db: Session, email: str, purpose: str) -> str:
        """Erstellt einen neuen Verifikations-Code. Loescht vorherige Codes fuer dieselbe Email+Purpose."""
        # Alte Codes loeschen
        email_h = EmailVerificationService._email_hash(email)
        db.query(EmailVerification).filter(
            EmailVerification.email_hash == email_h,
            EmailVerification.purpose == purpose,
        ).delete(synchronize_session=False)

        plain_code = str(EmailVerificationService.generate_code())
        code_hash = EmailVerificationService._hash_code(plain_code)

        ev = EmailVerification(
            email_hash=email_h,
            code_hash=code_hash,
            purpose=purpose,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        )
        db.add(ev)
        db.commit()
        return plain_code

    @staticmethod
    def create_verification_if_needed(db: Session, email: str, purpose: str) -> str | None:
        """Erstellt nur dann einen Code, wenn kein gueltiger unverbrauchter Code existiert."""
        if EmailVerificationService.has_active_verification(db, email, [purpose]):
            return None

        return EmailVerificationService.create_verification(db, email, purpose)

    @staticmethod
    def has_active_verification(db: Session, email: str, purposes: list[str]) -> bool:
        """Prueft, ob fuer eine E-Mail ein gueltiger unverbrauchter Code existiert."""
        email_h = EmailVerificationService._email_hash(email)
        return db.query(EmailVerification).filter(
            EmailVerification.email_hash == email_h,
            EmailVerification.purpose.in_(purposes),
            EmailVerification.verified == False,
            EmailVerification.attempts < MAX_VERIFICATION_ATTEMPTS,
            EmailVerification.expires_at > datetime.now(timezone.utc),
        ).first() is not None

    @staticmethod
    def verify_code_for_purposes(db: Session, email: str, purposes: list[str], code: str) -> bool:
        """Prueft einen Code atomar mit Fehlversuchslimit ueber einen oder mehrere Zwecke."""
        if not purposes:
            return False
        now = datetime.now(timezone.utc)
        code_hash = EmailVerificationService._hash_code(code)
        email_h = EmailVerificationService._email_hash(email)

        rows = (
            db.query(EmailVerification)
            .filter(
                EmailVerification.email_hash == email_h,
                EmailVerification.purpose.in_(purposes),
                EmailVerification.verified == False,
                EmailVerification.attempts < MAX_VERIFICATION_ATTEMPTS,
                EmailVerification.expires_at > now,
            )
            .order_by(EmailVerification.created_at.desc(), EmailVerification.id.desc())
            .all()
        )
        if not rows:
            return False

        # Erst atomar einen Versuch auf dem aktiven Datensatz belegen (Schutz gegen Parallel-Bruteforce).
        target = rows[0]
        claimed = (
            db.query(EmailVerification)
            .filter(
                EmailVerification.id == target.id,
                EmailVerification.verified == False,
                EmailVerification.attempts < MAX_VERIFICATION_ATTEMPTS,
                EmailVerification.expires_at > now,
            )
            .update({EmailVerification.attempts: EmailVerification.attempts + 1}, synchronize_session=False)
        )
        if claimed != 1:
            db.rollback()
            return False

        matched = next(
            (ev for ev in rows if hmac.compare_digest(ev.code_hash, code_hash)),
            None,
        )
        if matched is None:
            db.commit()
            return False

        done = (
            db.query(EmailVerification)
            .filter(
                EmailVerification.id == matched.id,
                EmailVerification.verified == False,
            )
            .update({EmailVerification.verified: True}, synchronize_session=False)
        )
        if done != 1:
            db.rollback()
            return False
        db.commit()
        return True

    @staticmethod
    def verify_code(db: Session, email: str, purpose: str, code: str) -> bool:
        """Prueft einen Verifikations-Code. Gibt True zurueck wenn gueltig."""
        return EmailVerificationService.verify_code_for_purposes(db, email, [purpose], code)

    @staticmethod
    def cleanup_expired(db: Session) -> int:
        """Entfernt abgelaufene Verifikations-Codes. Gibt Anzahl geloeschter zurueck."""
        result = db.query(EmailVerification).filter(
            EmailVerification.expires_at < datetime.now(timezone.utc),
        ).delete(synchronize_session=False)
        db.commit()
        return result
