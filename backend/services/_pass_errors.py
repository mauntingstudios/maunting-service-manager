"""Gemeinsame Domain-Ausnahmen fuer das Pass-System."""

from __future__ import annotations


class PassServiceError(ValueError):
    """Basisfehler fuer Pass-Operationen."""

    status_code = 400
    code = "pass_error"


class PassNotFoundError(PassServiceError):
    status_code = 404
    code = "pass_not_found"


class PassForbiddenError(PassServiceError):
    status_code = 403
    code = "pass_forbidden"


class PassConflictError(PassServiceError):
    status_code = 409
    code = "pass_conflict"


class PassValidationError(PassServiceError):
    status_code = 422
    code = "pass_validation_error"


class PassRateLimitError(PassServiceError):
    status_code = 429
    code = "pass_rate_limited"
