"""
scoring_engine.py
=================
Schema-driven lead-scoring engine for the rupyz AI Outreach Agent.

``lead_scoring_schema.json`` is the **single source of truth**.  Every
dimension, signal, point value, threshold, disqualification rule, ICP-category
modifier, persona mapping, and score-modifier is read from that file at load
time — there is no hard-coded scoring table in this module.

Public API
----------
* ``get_engine(path=None)``      -> cached, validated :class:`ScoringEngine`
* ``score_company(company, ...)``-> :class:`ScoreResult`
* ``ScoringEngine.from_file(...)``-> build/validate from a schema path
* ``ScoringEngine.score(...)``   -> score a single company
* ``clear_cache()``              -> drop the engine cache (tests / reloads)

What the engine implements (per the requirements)
-------------------------------------------------
1. Dynamic loading of *all* rules from the JSON schema.
2. Every scoring category (``dimensions``) and weighted points exactly as
   specified (a signal contributes its full ``points`` when detected; each
   dimension is capped at its ``max``; the total is capped at ``max_score``).
3. Disqualification rules (``disqualification_signals`` +
   ``scoring_rules.auto_disqualify_on``).
4. Score modifiers (``scoring_rules``: enrollment / outreach minimums,
   ``auto_upgrade_to_hot_on``).
5. Category modifiers (``icp_categories[].fit_modifier`` applied to fit).
6. Persona mapping (``persona_mapping`` keyed by company-size band).
7. Confidence scoring (heuristic: share of the 100 possible points the engine
   actually had evidence to assess — see :meth:`ScoringEngine.score`).
8. Score explanations (structured breakdown + human-readable text).

Detection model
---------------
A signal is evaluated against two evidence sources:

* **keyword signals** — any signal that declares a non-empty ``keywords`` (or
  ``detection_keywords``) list is matched against the supplied ``text`` using a
  single pre-compiled, whole-token, case-insensitive regex.  This covers the
  bulk of fit/pain/timing automatically and is fully schema-driven.
* **evidence signals** — signals with *no* keywords (pure ``api``/``manual``
  signals such as "verified work email found") are resolved from an explicit
  ``evidence`` mapping ``{signal_id: bool}`` supplied by the caller.  Signals
  for which no evidence is supplied are left *unassessed* (0 points) and lower
  the confidence score, which is the honest outcome when the platform lacks the
  external data the schema defers to APIs/manual review.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger(__name__)

# scoring/ lives directly under the project root.
_THIS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = _THIS_DIR.parent
DEFAULT_SCHEMA_PATH = _THIS_DIR / "lead_scoring_schema.json"

_VALID_METHODS = {"keyword", "api", "manual"}


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
class SchemaValidationError(ValueError):
    """Raised when a scoring schema is structurally invalid."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__(
            "Invalid lead_scoring_schema.json:\n  - " + "\n  - ".join(errors)
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _slugify(text: str) -> str:
    """Deterministic id for a signal/category label (lowercase snake_case)."""
    slug = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return re.sub(r"_+", "_", slug)


def _compile_keywords(keywords: Iterable[str]) -> re.Pattern[str] | None:
    """
    Compile a whole-token, case-insensitive alternation for *keywords*.

    Longer phrases are placed first so that, e.g., "super stockist" is reported
    in preference to "stockist".  Alphanumeric look-arounds (rather than ``\\b``)
    are used so keywords containing punctuation (``c&fa``, ``Tally.ERP 9``) match
    cleanly.
    """
    kws = [k for k in (kw.strip() for kw in keywords) if k]
    if not kws:
        return None
    kws = sorted(set(kws), key=lambda k: (-len(k), k))
    alts = "|".join(re.escape(k) for k in kws)
    return re.compile(rf"(?<![A-Za-z0-9])(?:{alts})(?![A-Za-z0-9])", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Compiled schema objects
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Signal:
    id: str
    label: str
    points: int
    method: str
    keywords: tuple[str, ...]
    pattern: re.Pattern[str] | None

    @property
    def is_keyword(self) -> bool:
        return self.pattern is not None


@dataclass(frozen=True)
class Dimension:
    key: str
    max: int
    description: str
    signals: tuple[Signal, ...]


@dataclass(frozen=True)
class Category:
    name: str
    fit_modifier: float
    examples: tuple[str, ...]
    pattern: re.Pattern[str] | None
    notes: str = ""


# ---------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------
@dataclass
class DimensionScore:
    key: str
    raw: int               # points before modifiers, capped at max
    score: int             # points after modifiers (== raw unless modified)
    max: int
    matched: list[dict[str, Any]] = field(default_factory=list)
    unassessed: list[dict[str, Any]] = field(default_factory=list)
    assessed_points: int = 0      # possible points the engine could evaluate

    def matched_keywords(self) -> list[str]:
        out: list[str] = []
        for m in self.matched:
            out.extend(m.get("matched_keywords", []))
        # de-dup preserving order
        return list(dict.fromkeys(out))


@dataclass
class ScoreResult:
    total_score: int
    effective_total: int               # 0 when disqualified (for filtering)
    classification: str
    recommended_action: str
    confidence: float
    confidence_label: str
    disqualified: bool
    disqualification_reasons: list[str]
    assigned_persona: str | None
    persona_detail: dict[str, Any]
    matched_category: str | None
    category_modifier: float
    modifiers_applied: list[str]
    dimensions: dict[str, DimensionScore]
    schema_version: str

    # convenience accessors used by the pipeline integration -----------------
    def dimension_value(self, key: str) -> int:
        dim = self.dimensions.get(key)
        return dim.score if dim else 0

    def matched_keywords(self, key: str) -> list[str]:
        dim = self.dimensions.get(key)
        return dim.matched_keywords() if dim else []

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "total_score": self.total_score,
            "effective_total": self.effective_total,
            "classification": self.classification,
            "recommended_action": self.recommended_action,
            "confidence": self.confidence,
            "confidence_label": self.confidence_label,
            "disqualified": self.disqualified,
            "disqualification_reasons": self.disqualification_reasons,
            "assigned_persona": self.assigned_persona,
            "persona_detail": self.persona_detail,
            "matched_category": self.matched_category,
            "category_modifier": self.category_modifier,
            "modifiers_applied": self.modifiers_applied,
            "dimensions": {
                k: {
                    "raw": d.raw,
                    "score": d.score,
                    "max": d.max,
                    "assessed_points": d.assessed_points,
                    "matched_signals": d.matched,
                    "unassessed_signals": d.unassessed,
                }
                for k, d in self.dimensions.items()
            },
        }

    def explain(self) -> str:
        """Human-readable, multi-line explanation of the score."""
        lines: list[str] = []
        head = f"Lead score: {self.effective_total}/100 → {self.classification.upper()}"
        if self.disqualified:
            head += "  (DISQUALIFIED)"
        lines.append(head)
        lines.append(
            f"Confidence: {self.confidence:.0%} ({self.confidence_label})"
        )
        if self.assigned_persona:
            lines.append(f"Persona: {self.assigned_persona}")
        if self.matched_category:
            lines.append(
                f"ICP category: {self.matched_category} "
                f"(fit modifier ×{self.category_modifier})"
            )
        if self.disqualified:
            for r in self.disqualification_reasons:
                lines.append(f"  ✗ Disqualifier: {r}")
        for key, d in self.dimensions.items():
            tag = f"{d.score}/{d.max}"
            if d.score != d.raw:
                tag = f"{d.score}/{d.max} (raw {d.raw})"
            lines.append(f"\n{key}: {tag}")
            for m in d.matched:
                kw = m.get("matched_keywords")
                via = f"  [{', '.join(kw)}]" if kw else ""
                lines.append(f"  ✓ +{m['points']}  {m['signal']}{via}")
            for u in d.unassessed:
                lines.append(f"  · (0)  {u['signal']} — {u['reason']}")
        if self.modifiers_applied:
            lines.append("\nModifiers: " + "; ".join(self.modifiers_applied))
        lines.append(f"\nAction: {self.recommended_action}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------
class ScoringEngine:
    """Loads, validates and applies a lead-scoring schema."""

    def __init__(self, schema: dict[str, Any], *, source: str | None = None):
        self._validate(schema)
        self.source = source
        self.schema = schema
        self.version = str(schema.get("version", "unknown"))
        self.max_score = int(schema["max_score"])

        # Dimensions / signals (compiled once) ------------------------------
        self.dimensions: list[Dimension] = []
        self._signal_by_id: dict[str, Signal] = {}
        for key, dim in schema["dimensions"].items():
            signals: list[Signal] = []
            for raw in dim.get("signals", []):
                label = raw["signal"]
                kws = tuple(raw.get("keywords") or raw.get("detection_keywords") or ())
                sig = Signal(
                    id=_slugify(label),
                    label=label,
                    points=int(raw.get("points", 0)),
                    method=str(raw.get("detection_method", "keyword")),
                    keywords=kws,
                    pattern=_compile_keywords(kws),
                )
                signals.append(sig)
                self._signal_by_id[sig.id] = sig
            self.dimensions.append(
                Dimension(
                    key=key,
                    max=int(dim.get("max", 0)),
                    description=str(dim.get("description", "")),
                    signals=tuple(signals),
                )
            )

        # Thresholds (sorted high → low, excluding the disqualify sentinel) --
        self.thresholds: dict[str, dict[str, Any]] = schema.get("thresholds", {})
        self._ranked_thresholds = sorted(
            (
                (name, int(t.get("min_score", 0)), t)
                for name, t in self.thresholds.items()
                if name != "disqualify"
            ),
            key=lambda x: x[1],
            reverse=True,
        )

        # ICP categories (compiled once) ------------------------------------
        self.categories: list[Category] = []
        for cat in schema.get("icp_categories", []):
            examples = tuple(cat.get("examples") or ())
            self.categories.append(
                Category(
                    name=cat["category"],
                    fit_modifier=float(cat.get("fit_modifier", 1.0)),
                    examples=examples,
                    pattern=_compile_keywords(examples),
                    notes=str(cat.get("notes", "")),
                )
            )

        # Disqualification signals (compiled once) --------------------------
        self.disqualifiers: list[dict[str, Any]] = []
        for d in schema.get("disqualification_signals", []):
            kws = d.get("detection_keywords") or ()
            self.disqualifiers.append(
                {
                    "id": _slugify(d["signal"]),
                    "label": d["signal"],
                    "pattern": _compile_keywords(kws),
                    "action": d.get("action", "Disqualify"),
                }
            )

        # Persona size-bands ------------------------------------------------
        self._persona_bands: list[tuple[int, int, str, dict[str, Any]]] = []
        for band_key, mapping in (schema.get("persona_mapping") or {}).items():
            m = re.match(r"company_size_(\d+)_(\d+)", band_key)
            if m:
                lo, hi = int(m.group(1)), int(m.group(2))
                self._persona_bands.append((lo, hi, band_key, mapping))
        self._persona_bands.sort(key=lambda x: x[0])

        # Score-modifier rules ----------------------------------------------
        rules = schema.get("scoring_rules") or {}
        self.min_fit_for_outreach = int(rules.get("minimum_fit_score_for_outreach", 0))
        self.min_total_for_sequence = int(
            rules.get("minimum_total_for_sequence_enrollment", 0)
        )
        self.auto_upgrade_to_hot_on = set(rules.get("auto_upgrade_to_hot_on") or [])
        self.auto_disqualify_on = set(rules.get("auto_disqualify_on") or [])
        self.rules = rules

    # ------------------------------------------------------------------ #
    # Validation
    # ------------------------------------------------------------------ #
    @staticmethod
    def _validate(schema: Any) -> None:
        errors: list[str] = []

        if not isinstance(schema, dict):
            raise SchemaValidationError([f"schema must be a JSON object, got {type(schema).__name__}"])

        # max_score
        max_score = schema.get("max_score")
        if not isinstance(max_score, int) or max_score <= 0:
            errors.append(f"'max_score' must be a positive integer (got {max_score!r})")

        # dimensions
        dims = schema.get("dimensions")
        if not isinstance(dims, dict) or not dims:
            errors.append("'dimensions' must be a non-empty object")
            # Cannot validate further without dimensions
            raise SchemaValidationError(errors)

        dim_max_sum = 0
        for key, dim in dims.items():
            if not isinstance(dim, dict):
                errors.append(f"dimension '{key}' must be an object")
                continue
            dmax = dim.get("max")
            if not isinstance(dmax, (int, float)) or dmax < 0:
                errors.append(f"dimension '{key}'.max must be a non-negative number")
                dmax = 0
            dim_max_sum += int(dmax)

            signals = dim.get("signals")
            if not isinstance(signals, list) or not signals:
                errors.append(f"dimension '{key}'.signals must be a non-empty list")
                continue

            points_sum = 0
            for i, sig in enumerate(signals):
                where = f"dimension '{key}'.signals[{i}]"
                if not isinstance(sig, dict):
                    errors.append(f"{where} must be an object")
                    continue
                if not sig.get("signal") or not isinstance(sig.get("signal"), str):
                    errors.append(f"{where} is missing a non-empty 'signal' label")
                pts = sig.get("points", 0)
                if not isinstance(pts, (int, float)) or pts < 0:
                    errors.append(f"{where}.points must be a non-negative number (got {pts!r})")
                    pts = 0
                points_sum += pts
                method = sig.get("detection_method")
                if method is not None and method not in _VALID_METHODS:
                    # Soft issue — warn but don't fail.
                    logger.warning("%s has unknown detection_method %r", where, method)
                kw = sig.get("keywords")
                if kw is not None and not (isinstance(kw, list) and all(isinstance(k, str) for k in kw)):
                    errors.append(f"{where}.keywords must be a list of strings")

            if points_sum > int(dmax):
                errors.append(
                    f"dimension '{key}': signal points sum to {points_sum} "
                    f"which exceeds its max of {int(dmax)}"
                )

        if isinstance(max_score, int) and dim_max_sum != max_score:
            errors.append(
                f"sum of dimension maxes ({dim_max_sum}) must equal max_score ({max_score})"
            )

        # thresholds
        thresholds = schema.get("thresholds")
        if not isinstance(thresholds, dict) or not thresholds:
            errors.append("'thresholds' must be a non-empty object")
        else:
            for name, t in thresholds.items():
                if not isinstance(t, dict) or not isinstance(t.get("min_score"), (int, float)):
                    errors.append(f"threshold '{name}' must define a numeric 'min_score'")

        # icp_categories (optional)
        for i, cat in enumerate(schema.get("icp_categories") or []):
            if not isinstance(cat, dict) or not cat.get("category"):
                errors.append(f"icp_categories[{i}] must have a 'category' name")
            elif not isinstance(cat.get("fit_modifier", 1.0), (int, float)):
                errors.append(f"icp_categories[{i}].fit_modifier must be numeric")

        # disqualification_signals (optional)
        for i, d in enumerate(schema.get("disqualification_signals") or []):
            if not isinstance(d, dict) or not d.get("signal"):
                errors.append(f"disqualification_signals[{i}] must have a 'signal'")
            elif not d.get("detection_keywords") and not d.get("detection_method"):
                errors.append(
                    f"disqualification_signals[{i}] needs 'detection_keywords' or 'detection_method'"
                )

        # persona_mapping (optional)
        for band, mapping in (schema.get("persona_mapping") or {}).items():
            if not isinstance(mapping, dict) or not mapping.get("primary_persona"):
                errors.append(f"persona_mapping['{band}'] must define a 'primary_persona'")

        if errors:
            raise SchemaValidationError(errors)

    # ------------------------------------------------------------------ #
    # Loading / caching
    # ------------------------------------------------------------------ #
    @classmethod
    def from_file(cls, path: str | Path | None = None) -> "ScoringEngine":
        path = Path(path) if path else _resolve_schema_path()
        if not path.exists():
            raise FileNotFoundError(f"Scoring schema not found: {path}")
        try:
            with path.open(encoding="utf-8") as fh:
                schema = json.load(fh)
        except json.JSONDecodeError as exc:
            raise SchemaValidationError([f"{path} is not valid JSON: {exc}"]) from exc
        return cls(schema, source=str(path))

    # ------------------------------------------------------------------ #
    # Scoring
    # ------------------------------------------------------------------ #
    def score(
        self,
        company: dict[str, Any] | None = None,
        *,
        text: str = "",
        evidence: dict[str, bool] | None = None,
    ) -> ScoreResult:
        """
        Score a single company.

        Parameters
        ----------
        company : dict | None
            Structured fields used for category detection and persona mapping
            (e.g. ``category``, ``employee_count``).
        text : str
            Free-text evidence (website + LinkedIn + jobs + news) for keyword
            signals.  Lower-cased internally.
        evidence : dict[str, bool] | None
            Explicit verdicts for non-keyword (api/manual) signals, keyed by
            signal id (see :meth:`signal_ids`).  May also carry
            ``auto_disqualify_on`` / ``auto_upgrade_to_hot_on`` tokens.
        """
        company = company or {}
        evidence = {k: bool(v) for k, v in (evidence or {}).items()}
        hay = (text or "").lower()
        has_text = bool(hay.strip())

        # --- per-dimension signal evaluation -------------------------------
        dim_scores: dict[str, DimensionScore] = {}
        total_assessed = 0
        for dim in self.dimensions:
            raw = 0
            matched: list[dict[str, Any]] = []
            unassessed: list[dict[str, Any]] = []
            assessed_points = 0
            for sig in dim.signals:
                detected, hits, assessable, reason = self._evaluate_signal(
                    sig, hay, has_text, evidence
                )
                if assessable:
                    assessed_points += sig.points
                if detected:
                    raw += sig.points
                    matched.append(
                        {"id": sig.id, "signal": sig.label, "points": sig.points,
                         "matched_keywords": hits}
                    )
                elif not assessable:
                    unassessed.append(
                        {"id": sig.id, "signal": sig.label, "points": sig.points,
                         "reason": reason}
                    )
            raw = min(raw, dim.max)
            total_assessed += assessed_points
            dim_scores[dim.key] = DimensionScore(
                key=dim.key, raw=raw, score=raw, max=dim.max,
                matched=matched, unassessed=unassessed, assessed_points=assessed_points,
            )

        modifiers_applied: list[str] = []

        # --- category modifier (applied to the fit dimension) --------------
        matched_category, category_modifier = self._match_category(company, hay)
        fit_key = self._fit_dimension_key()
        if matched_category and fit_key and category_modifier != 1.0:
            fit = dim_scores[fit_key]
            modified = int(round(fit.raw * category_modifier))
            modified = max(0, min(modified, fit.max))
            if modified != fit.raw:
                modifiers_applied.append(
                    f"category '{matched_category}' ×{category_modifier} on {fit_key} "
                    f"({fit.raw}→{modified})"
                )
            fit.score = modified

        # --- total ---------------------------------------------------------
        total = sum(d.score for d in dim_scores.values())
        total = max(0, min(total, self.max_score))

        # --- disqualification ---------------------------------------------
        disq_reasons = self._disqualifiers_hit(hay, evidence)
        disqualified = bool(disq_reasons)

        # --- classification ------------------------------------------------
        if disqualified:
            classification = "disqualify"
        else:
            classification = self._classify(total)
            # score modifier: auto-upgrade to hot on trigger events
            upgrade = self.auto_upgrade_to_hot_on & {k for k, v in evidence.items() if v}
            if upgrade and "hot" in self.thresholds and classification != "hot":
                modifiers_applied.append(
                    "auto-upgraded to HOT via " + ", ".join(sorted(upgrade))
                )
                classification = "hot"

        recommended_action = (self.thresholds.get(classification, {}) or {}).get(
            "recommended_action", ""
        )

        # --- score-modifier advisories (do not change the number) ----------
        fit_score_val = dim_scores[fit_key].score if fit_key else 0
        if self.min_fit_for_outreach and fit_score_val < self.min_fit_for_outreach:
            modifiers_applied.append(
                f"below minimum fit for outreach ({fit_score_val} < {self.min_fit_for_outreach})"
            )
        if self.min_total_for_sequence and total < self.min_total_for_sequence:
            modifiers_applied.append(
                f"below sequence-enrollment minimum ({total} < {self.min_total_for_sequence})"
            )

        # --- confidence ----------------------------------------------------
        confidence = round(total_assessed / self.max_score, 3) if self.max_score else 0.0
        confidence = max(0.0, min(confidence, 1.0))
        confidence_label = (
            "high" if confidence >= 0.66 else "medium" if confidence >= 0.34 else "low"
        )

        # --- persona -------------------------------------------------------
        persona, persona_detail = self._assign_persona(company)

        effective_total = 0 if disqualified else total

        return ScoreResult(
            total_score=total,
            effective_total=effective_total,
            classification=classification,
            recommended_action=recommended_action,
            confidence=confidence,
            confidence_label=confidence_label,
            disqualified=disqualified,
            disqualification_reasons=disq_reasons,
            assigned_persona=persona,
            persona_detail=persona_detail,
            matched_category=matched_category,
            category_modifier=category_modifier,
            modifiers_applied=modifiers_applied,
            dimensions=dim_scores,
            schema_version=self.version,
        )

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #
    def _evaluate_signal(
        self, sig: Signal, hay: str, has_text: bool, evidence: dict[str, bool]
    ) -> tuple[bool, list[str], bool, str]:
        """Return (detected, matched_keywords, assessable, reason_if_unassessed)."""
        if sig.is_keyword:
            if not has_text:
                return False, [], False, "no text evidence available"
            hits = list(dict.fromkeys(m.lower() for m in sig.pattern.findall(hay)))
            return bool(hits), hits, True, ""
        # Non-keyword (api/manual) signal -> needs explicit evidence.
        if sig.id in evidence:
            return evidence[sig.id], [], True, ""
        return False, [], False, f"{sig.method} signal — no evidence supplied"

    def _match_category(
        self, company: dict[str, Any], hay: str
    ) -> tuple[str | None, float]:
        if not self.categories:
            return None, 1.0
        probe = ((company.get("category") or "") + " " + hay).lower()
        if not probe.strip():
            return None, 1.0
        best: tuple[int, float, str] | None = None
        for cat in self.categories:
            if not cat.pattern:
                continue
            hits = len(set(cat.pattern.findall(probe)))
            if hits:
                cand = (hits, cat.fit_modifier, cat.name)
                if best is None or cand > best:
                    best = cand
        if best is None:
            return None, 1.0
        return best[2], best[1]

    def _disqualifiers_hit(self, hay: str, evidence: dict[str, bool]) -> list[str]:
        reasons: list[str] = []
        truthy = {k for k, v in evidence.items() if v}
        for d in self.disqualifiers:
            pat = d["pattern"]
            if pat is not None and hay and pat.search(hay):
                reasons.append(d["label"])
            elif d["id"] in truthy:
                reasons.append(d["label"])
        # auto_disqualify_on event flags supplied via evidence
        for token in sorted(self.auto_disqualify_on & truthy):
            reasons.append(f"auto-disqualify: {token}")
        return list(dict.fromkeys(reasons))

    def _classify(self, total: int) -> str:
        for name, min_score, _ in self._ranked_thresholds:
            if total >= min_score:
                return name
        # Fall back to the lowest-min threshold if nothing matched.
        return self._ranked_thresholds[-1][0] if self._ranked_thresholds else "cold"

    def _assign_persona(self, company: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
        if not self._persona_bands:
            return None, {}
        n = company.get("employee_count")
        if n is None:
            n = company.get("estimated_employees")
        try:
            n = int(n) if n is not None else None
        except (TypeError, ValueError):
            n = None

        if n is None:
            # Default to the smallest band (founder-led) — matches the
            # pipeline's historical default of a single founder persona.
            lo, hi, key, mapping = self._persona_bands[0]
            detail = {"band": key, "inferred": False, **mapping}
            return mapping.get("primary_persona"), detail

        for lo, hi, key, mapping in self._persona_bands:
            if lo <= n <= hi:
                detail = {"band": key, "inferred": True, "employee_count": n, **mapping}
                return mapping.get("primary_persona"), detail
        # Above all bands -> use the largest band.
        lo, hi, key, mapping = self._persona_bands[-1]
        detail = {"band": key, "inferred": True, "employee_count": n,
                  "note": "above defined bands", **mapping}
        return mapping.get("primary_persona"), detail

    def _fit_dimension_key(self) -> str | None:
        for dim in self.dimensions:
            if "fit" in dim.key.lower():
                return dim.key
        return self.dimensions[0].key if self.dimensions else None

    # ------------------------------------------------------------------ #
    # Introspection
    # ------------------------------------------------------------------ #
    def signal_ids(self) -> dict[str, list[str]]:
        """Map each dimension key -> list of its signal ids (for evidence)."""
        return {dim.key: [s.id for s in dim.signals] for dim in self.dimensions}

    def evidence_signals(self) -> list[Signal]:
        """All non-keyword signals (those that require explicit evidence)."""
        return [s for dim in self.dimensions for s in dim.signals if not s.is_keyword]

    def find_signal(self, predicate) -> Signal | None:
        """Return the first signal whose label matches *predicate* (callable)."""
        for dim in self.dimensions:
            for s in dim.signals:
                if predicate(s.label):
                    return s
        return None


# ---------------------------------------------------------------------------
# Module-level cached access
# ---------------------------------------------------------------------------
_ENGINE_CACHE: dict[str, tuple[float, ScoringEngine]] = {}


def _resolve_schema_path(path: str | Path | None = None) -> Path:
    if path:
        return Path(path)
    env = os.getenv("RUPYZ_SCORING_SCHEMA")
    return Path(env) if env else DEFAULT_SCHEMA_PATH


def get_engine(path: str | Path | None = None) -> ScoringEngine:
    """
    Return a cached, validated :class:`ScoringEngine`.

    The cache is keyed by resolved path and invalidated automatically when the
    schema file's modification time changes, so edits are picked up without a
    process restart while avoiding a re-parse on every call.
    """
    resolved = _resolve_schema_path(path)
    key = str(resolved)
    try:
        mtime = resolved.stat().st_mtime
    except OSError:
        mtime = -1.0
    cached = _ENGINE_CACHE.get(key)
    if cached and cached[0] == mtime:
        return cached[1]
    engine = ScoringEngine.from_file(resolved)
    _ENGINE_CACHE[key] = (mtime, engine)
    return engine


def clear_cache() -> None:
    """Drop the cached engine(s) (primarily for tests)."""
    _ENGINE_CACHE.clear()


def score_company(
    company: dict[str, Any] | None = None,
    *,
    text: str = "",
    evidence: dict[str, bool] | None = None,
    path: str | Path | None = None,
) -> ScoreResult:
    """Convenience wrapper: score with the cached default engine."""
    return get_engine(path).score(company, text=text, evidence=evidence)
