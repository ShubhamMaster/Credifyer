"""SQLAlchemy models.

Imported for their registration side effect: `Base.metadata.create_all` only
sees models that have been imported, so `database.init_db()` imports this
package rather than each module individually.
"""

from app.models.organization import OrganizationCache
from app.models.user import User, UserRole
from app.models.verification import (
    Verification,
    VerificationCheck,
    VerificationStatus,
)

__all__ = [
    "OrganizationCache",
    "User",
    "UserRole",
    "Verification",
    "VerificationCheck",
    "VerificationStatus",
]
