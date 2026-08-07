"""
rupyz lead-scoring package.

``lead_scoring_schema.json`` is the single source of truth for all scoring
logic.  ``scoring_engine`` loads, validates, and applies that schema.
"""

from .scoring_engine import (  # noqa: F401
    ScoringEngine,
    ScoreResult,
    SchemaValidationError,
    get_engine,
    score_company,
    clear_cache,
    DEFAULT_SCHEMA_PATH,
)

__all__ = [
    "ScoringEngine",
    "ScoreResult",
    "SchemaValidationError",
    "get_engine",
    "score_company",
    "clear_cache",
    "DEFAULT_SCHEMA_PATH",
]
