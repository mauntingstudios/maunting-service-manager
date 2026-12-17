"""Monitoring-Grundlagen: effektives Kontingent und Modulschalter (Phase 4.1).

Die beiden Modulschalter selbst werden ueber das bestehende
``GET/PUT /api/settings`` gelesen und geschrieben. Dieser Router liefert den
aufgeloesten Kontingentstand des angemeldeten Kontos (Pass-Stufe + Add-ons
bzw. Rollen-Fallback) fuer die folgenden Phasen und die UI.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from database import get_db
from dependencies import get_current_user
from models import User
from services import monitoring_quota_service
from services.panel_settings_service import (
    monitoring_customer_enabled,
    monitoring_operator_enabled,
    passes_enabled,
)

router = APIRouter(prefix="/api/monitoring", tags=["monitoring"])


@router.get("/quota")
def get_monitoring_quota(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Effektive Monitoring-Grenzen des Kontos samt Schalterstellung."""
    return {
        "passes_enabled": passes_enabled(db=db),
        "monitoring_operator_enabled": monitoring_operator_enabled(db=db),
        "monitoring_customer_enabled": monitoring_customer_enabled(db=db),
        "quota": monitoring_quota_service.resolve(db, user).as_dict(),
    }
