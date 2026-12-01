"""Static principal authentication and case-scoped authorization.

Moved to detrix_platform.review.auth (detrix_xrd Slice 2B). This module keeps PhaseEval's import path.
"""

from detrix_platform.review.auth import (  # noqa: F401
    CASE_SCOPED_OPERATIONS,
    LABEL_MODE_ROLES,
    AuthenticationError,
    AuthorizationError,
    CaseOperation,
    Principal,
    PrincipalAuthenticator,
    PrincipalType,
    authorize_case_operation,
)
