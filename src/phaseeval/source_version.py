"""Do not attribute an extracted source tree to an enclosing Git repository.

The functions moved to detrix_platform.review.source_version (detrix_xrd Slice 2B); PhaseEval keeps its own
identity, taken over this package's root.
"""
from pathlib import Path

from detrix_platform.review.source_version import git_output, source_identity  # noqa: F401

SOURCE_IDENTITY = source_identity(Path(__file__).resolve().parents[2])
