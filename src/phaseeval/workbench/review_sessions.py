"""Review sessions: the latest cumulative ReviewTiming per principal and review_id.

Moved to detrix_platform.review.review_sessions (detrix_xrd Slice 2B), where the session kind is a string
the domain registers. PhaseEval registers its four kinds here and keeps this import path.
"""

from detrix_platform.review.review_sessions import (  # noqa: F401
    FUTURE_SKEW_SECONDS,
    MAX_SEGMENTS,
    SEGMENT_ROUNDING_SECONDS,
    ActiveSegment,
    ReviewSegments,
    ReviewSession,
    SessionKind,
    checkpoint,
    principals,
    register_kinds,
    segments,
    sessions,
)

KINDS = ("pxrd", "giwaxs", "case_review", "gixrd")
register_kinds(*KINDS)
