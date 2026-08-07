#!/usr/bin/env python3
"""
Comprehensive offline tests for the schema-driven lead-scoring engine.

Run directly (no third-party test runner required):

    python tests/test_scoring_engine.py

Exit code 0 = all passed, 1 = at least one failure.  No network or API keys
are required; everything runs against the bundled lead_scoring_schema.json.
"""

from __future__ import annotations

import copy
import json
import os
import sys
import time
import traceback
from pathlib import Path

# --- make the project root importable -------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scoring.scoring_engine import (  # noqa: E402
    ScoringEngine,
    SchemaValidationError,
    get_engine,
    score_company,
    clear_cache,
    DEFAULT_SCHEMA_PATH,
)

SCHEMA = json.loads(DEFAULT_SCHEMA_PATH.read_text(encoding="utf-8"))


# ===========================================================================
# Tiny test runner
# ===========================================================================
_results: list[tuple[str, bool, str]] = []


def check(name: str):
    def deco(fn):
        try:
            fn()
            _results.append((name, True, ""))
        except AssertionError as exc:
            _results.append((name, False, f"assertion: {exc}"))
        except Exception:  # noqa: BLE001
            _results.append((name, False, traceback.format_exc().splitlines()[-1]))
        return fn
    return deco


def _all_keywords(dim_key: str) -> str:
    kws: list[str] = []
    for s in SCHEMA["dimensions"][dim_key]["signals"]:
        kws.extend(s.get("keywords") or [])
    return " ".join(kws)


def _evidence_ids_for(engine: ScoringEngine, dim_key: str) -> dict[str, bool]:
    ids = {}
    for dim in engine.dimensions:
        if dim.key == dim_key:
            for s in dim.signals:
                if not s.is_keyword:
                    ids[s.id] = True
    return ids


# ===========================================================================
# 1. Schema loading + validation of the real schema
# ===========================================================================
@check("real schema loads and validates")
def _():
    eng = get_engine()
    assert eng.version == SCHEMA["version"]
    assert eng.max_score == SCHEMA["max_score"] == 100
    assert [d.key for d in eng.dimensions] == list(SCHEMA["dimensions"].keys())


@check("schema dimension maxes sum to max_score")
def _():
    total = sum(d.max for d in get_engine().dimensions)
    assert total == get_engine().max_score, total


@check("every dimension's signal points equal its declared max (weighting loaded)")
def _():
    for dim in get_engine().dimensions:
        pts = sum(s.points for s in dim.signals)
        assert pts == dim.max, f"{dim.key}: {pts} != {dim.max}"


# ===========================================================================
# 2. Weighted scoring — caps and totals
# ===========================================================================
@check("each dimension reaches exactly its max with all keywords + evidence")
def _():
    eng = get_engine()
    for dim in eng.dimensions:
        text = _all_keywords(dim.key)
        ev = _evidence_ids_for(eng, dim.key)
        r = eng.score({}, text=text, evidence=ev)
        # Check the pre-modifier raw: the fit category modifier (which may fire
        # if the keyword blob contains an ICP example like "nutraceuticals")
        # adjusts .score, not .raw.
        got = r.dimensions[dim.key].raw
        assert got == dim.max, f"{dim.key}: {got} != {dim.max}"


@check("fully-evidenced company totals exactly max_score (core ICP, no penalty)")
def _():
    eng = get_engine()
    text = " ".join(_all_keywords(d.key) for d in eng.dimensions)
    ev = {}
    for d in eng.dimensions:
        ev.update(_evidence_ids_for(eng, d.key))
    # Pin a core ICP category so the fit modifier is 1.0 (packaged_food_beverages
    # wins the category match on its 1.0 modifier).
    r = eng.score({"category": "snacks"}, text=text, evidence=ev)
    assert r.category_modifier == 1.0, r.matched_category
    # Pre-modifier raws must sum to the schema max regardless of category.
    assert sum(d.raw for d in r.dimensions.values()) == eng.max_score
    assert r.total_score == eng.max_score == 100, r.total_score
    assert r.effective_total == 100


@check("scores never exceed caps on noisy/over-stuffed input")
def _():
    eng = get_engine()
    text = (" ".join(_all_keywords(d.key) for d in eng.dimensions) + " ") * 5
    r = eng.score({}, text=text)
    for dim in eng.dimensions:
        assert 0 <= r.dimension_value(dim.key) <= dim.max
    assert 0 <= r.total_score <= 100


# ===========================================================================
# 3. Keyword matching: whole-token, no substring inflation
# ===========================================================================
@check("keyword matches whole tokens (positive)")
def _():
    r = get_engine().score({}, text="our company runs on Tally ERP for accounting")
    kws = r.matched_keywords("fit_score")
    assert any("tally" in k for k in kws), kws


@check("keyword does NOT match inside larger words (no substring inflation)")
def _():
    # 'tally' must not fire on 'metallica'/'totally'; 'DMS' must not fire on 'dmsystems'
    r = get_engine().score({}, text="totally metallica dmsystems goodsy")
    fit_kws = r.matched_keywords("fit_score")
    assert not any(k == "tally" for k in fit_kws), fit_kws
    pain_kws = r.matched_keywords("pain_score")
    assert "dms" not in pain_kws, pain_kws


@check("matched_keywords are reported for explanations")
def _():
    text = "distributor network with field sales team across pan India, uses Tally"
    r = get_engine().score({}, text=text)
    assert r.matched_keywords("fit_score"), "expected fit keywords"


# ===========================================================================
# 4. Category modifier
# ===========================================================================
@check("category modifier reduces fit for a 0.9 category (home_care)")
def _():
    eng = get_engine()
    text = "detergent and floor cleaner brand, distributor network, field sales, Tally, pan India"
    r = eng.score({"category": "home care"}, text=text)
    assert r.matched_category == "home_care", r.matched_category
    assert r.category_modifier == 0.9
    fit = r.dimensions["fit_score"]
    assert fit.score == int(round(fit.raw * 0.9)), (fit.raw, fit.score)
    assert fit.score < fit.raw


@check("core ICP category (1.0) leaves fit unchanged")
def _():
    eng = get_engine()
    text = "biscuits and namkeen snacks brand with distributor network and field sales, Tally"
    r = eng.score({"category": "snacks"}, text=text)
    assert r.category_modifier == 1.0
    assert r.dimensions["fit_score"].score == r.dimensions["fit_score"].raw


# ===========================================================================
# 5. Disqualification
# ===========================================================================
@check("keyword disqualification (D2C) -> classification disqualify, effective_total 0")
def _():
    r = get_engine().score({}, text="we are a pure D2C brand, direct to consumer, online only")
    assert r.disqualified is True
    assert r.classification == "disqualify"
    assert r.effective_total == 0
    assert r.disqualification_reasons


@check("evidence-based auto_disqualify_on token disqualifies")
def _():
    eng = get_engine()
    token = next(iter(eng.auto_disqualify_on))
    r = eng.score({}, text="FMCG distributor field sales Tally", evidence={token: True})
    assert r.disqualified is True
    assert any(token in reason for reason in r.disqualification_reasons)
    assert r.effective_total == 0


@check("a strong lead with no disqualifiers is not disqualified")
def _():
    text = " ".join(_all_keywords(d.key) for d in get_engine().dimensions)
    r = get_engine().score({"category": "snacks"}, text=text)
    assert r.disqualified is False


# ===========================================================================
# 6. Score modifiers — auto-upgrade to hot
# ===========================================================================
@check("auto_upgrade_to_hot_on evidence upgrades a sub-hot lead to hot")
def _():
    eng = get_engine()
    trigger = next(iter(eng.auto_upgrade_to_hot_on))
    # Modest text -> would classify below hot
    base = eng.score({}, text="distributor network and field sales team")
    assert base.classification != "hot"
    up = eng.score({}, text="distributor network and field sales team",
                   evidence={trigger: True})
    assert up.classification == "hot", up.classification
    assert any("auto-upgraded" in m for m in up.modifiers_applied)


# ===========================================================================
# 7. Persona mapping
# ===========================================================================
@check("persona mapping resolves per size band")
def _():
    eng = get_engine()
    cases = {
        30: "founder_ceo",
        120: "founder_ceo",
        300: "vp_sales",
        800: "distribution_ops_head",
    }
    for n, expected in cases.items():
        r = eng.score({"employee_count": n}, text="")
        assert r.assigned_persona == expected, f"{n} -> {r.assigned_persona} (want {expected})"


@check("persona above all bands uses the largest band")
def _():
    r = get_engine().score({"employee_count": 5000}, text="")
    assert r.assigned_persona == "distribution_ops_head", r.assigned_persona
    assert r.persona_detail.get("band") == "company_size_501_1000"


@check("persona defaults to smallest band when size unknown")
def _():
    r = get_engine().score({}, text="")
    assert r.assigned_persona == "founder_ceo", r.assigned_persona
    assert r.persona_detail.get("inferred") is False


# ===========================================================================
# 8. Confidence scoring
# ===========================================================================
@check("confidence is 0 for empty input")
def _():
    r = get_engine().score({}, text="")
    assert r.confidence == 0.0
    assert r.confidence_label == "low"


@check("confidence is 1.0/high when everything is assessable")
def _():
    eng = get_engine()
    text = " ".join(_all_keywords(d.key) for d in eng.dimensions)
    ev = {}
    for d in eng.dimensions:
        ev.update(_evidence_ids_for(eng, d.key))
    r = eng.score({}, text=text, evidence=ev)
    assert r.confidence == 1.0, r.confidence
    assert r.confidence_label == "high"


@check("confidence increases monotonically with available evidence")
def _():
    eng = get_engine()
    empty = eng.score({}, text="").confidence
    text = " ".join(_all_keywords(d.key) for d in eng.dimensions)
    partial = eng.score({}, text=text).confidence            # keywords only
    ev = {}
    for d in eng.dimensions:
        ev.update(_evidence_ids_for(eng, d.key))
    full = eng.score({}, text=text, evidence=ev).confidence  # keywords + evidence
    assert empty < partial < full, (empty, partial, full)


# ===========================================================================
# 9. Explanations
# ===========================================================================
@check("to_dict() exposes the full structured breakdown")
def _():
    r = get_engine().score({"category": "snacks"},
                           text="distributor network field sales Tally pan India")
    d = r.to_dict()
    for key in ("total_score", "effective_total", "classification", "confidence",
                "disqualified", "assigned_persona", "matched_category",
                "category_modifier", "modifiers_applied", "dimensions"):
        assert key in d, f"missing {key}"
    for dim_key, dim in d["dimensions"].items():
        for k in ("raw", "score", "max", "matched_signals", "unassessed_signals"):
            assert k in dim, f"{dim_key} missing {k}"


@check("explain() returns non-empty human-readable text with matched signals")
def _():
    r = get_engine().score({"category": "snacks"},
                           text="distributor network field sales Tally")
    txt = r.explain()
    assert isinstance(txt, str) and len(txt) > 50
    assert "fit_score" in txt
    assert "Action:" in txt


# ===========================================================================
# 10. Schema validation rejects invalid schemas
# ===========================================================================
def _minimal_valid() -> dict:
    return {
        "version": "test",
        "max_score": 10,
        "dimensions": {
            "fit_score": {"max": 5, "signals": [
                {"signal": "a", "points": 5, "detection_method": "keyword", "keywords": ["x"]}]},
            "pain_score": {"max": 5, "signals": [
                {"signal": "b", "points": 5, "detection_method": "keyword", "keywords": ["y"]}]},
        },
        "thresholds": {"cold": {"min_score": 0}, "hot": {"min_score": 8}},
    }


@check("validation: minimal valid schema is accepted")
def _():
    ScoringEngine(_minimal_valid())


def _expect_invalid(mutate, needle: str | None = None):
    schema = _minimal_valid()
    mutate(schema)
    try:
        ScoringEngine(schema)
    except SchemaValidationError as exc:
        if needle:
            assert any(needle in e for e in exc.errors), exc.errors
        return
    raise AssertionError("expected SchemaValidationError")


@check("validation: rejects non-dict schema")
def _():
    try:
        ScoringEngine(["not", "a", "dict"])
    except SchemaValidationError:
        return
    raise AssertionError("expected SchemaValidationError")


@check("validation: rejects bad max_score")
def _():
    _expect_invalid(lambda s: s.update(max_score=0), "max_score")


@check("validation: rejects missing/empty dimensions")
def _():
    _expect_invalid(lambda s: s.update(dimensions={}), "dimensions")


@check("validation: rejects signal points exceeding dimension max")
def _():
    _expect_invalid(
        lambda s: s["dimensions"]["fit_score"]["signals"][0].update(points=99),
        "exceeds its max",
    )


@check("validation: rejects dimension maxes not summing to max_score")
def _():
    _expect_invalid(
        lambda s: s["dimensions"]["fit_score"].update(max=6),
        "equal max_score",
    )


@check("validation: rejects missing thresholds")
def _():
    _expect_invalid(lambda s: s.pop("thresholds"), "thresholds")


@check("validation: rejects malformed icp_categories")
def _():
    _expect_invalid(
        lambda s: s.update(icp_categories=[{"examples": ["z"], "fit_modifier": 1.0}]),
        "category",
    )


@check("validation: rejects disqualification signal without keywords or method")
def _():
    _expect_invalid(
        lambda s: s.update(disqualification_signals=[{"signal": "bad"}]),
        "detection_keywords",
    )


@check("validation: rejects persona band without primary_persona")
def _():
    _expect_invalid(
        lambda s: s.update(persona_mapping={"company_size_1_50": {"sequence": "x"}}),
        "primary_persona",
    )


@check("validation: rejects non-JSON schema file")
def _():
    import tempfile
    p = Path(tempfile.mkdtemp()) / "broken.json"
    p.write_text("{ not valid json ", encoding="utf-8")
    try:
        ScoringEngine.from_file(p)
    except SchemaValidationError:
        return
    raise AssertionError("expected SchemaValidationError on bad JSON")


# ===========================================================================
# 11. Caching / singleton + mtime invalidation
# ===========================================================================
@check("get_engine returns a cached singleton")
def _():
    assert get_engine() is get_engine()


@check("clear_cache forces a fresh engine")
def _():
    a = get_engine()
    clear_cache()
    assert get_engine() is not a
    # restore default cache state for later tests
    get_engine()


@check("engine cache invalidates when the schema file mtime changes")
def _():
    import tempfile
    d = Path(tempfile.mkdtemp())
    p = d / "schema.json"
    s = _minimal_valid()
    s["version"] = "v1"
    p.write_text(json.dumps(s), encoding="utf-8")
    e1 = get_engine(p)
    assert e1.version == "v1"
    # rewrite with a new version and a newer mtime
    s["version"] = "v2"
    p.write_text(json.dumps(s), encoding="utf-8")
    os.utime(p, (time.time() + 5, time.time() + 5))
    e2 = get_engine(p)
    assert e2.version == "v2", "expected reload after mtime change"
    assert e2 is not e1


# ===========================================================================
# 12. Performance
# ===========================================================================
@check("scores 1000 companies quickly and reuses the cached engine")
def _():
    eng = get_engine()
    text = ("FMCG distributor network field sales team Tally ERP pan India "
            "WhatsApp orders manual reporting hiring distributor management "
            "Series B funding new product launch")
    ev = {"verified_work_email_found": True, "company_linkedin_page_active": True}
    company = {"category": "snacks", "employee_count": 150}
    t0 = time.perf_counter()
    last = None
    for _i in range(1000):
        last = score_company(company, text=text, evidence=ev)  # uses cache each call
    elapsed = time.perf_counter() - t0
    assert last is not None and 0 <= last.total_score <= 100
    assert get_engine() is eng, "engine should be reused from cache"
    assert elapsed < 3.0, f"too slow: {elapsed:.2f}s for 1000 scores"


# ===========================================================================
# 13. Pipeline integration (offline) — backward-compatible contract
# ===========================================================================
@check("enrich_company returns all backward-compatible keys plus new metadata (offline)")
def _():
    import agents.enrichment_agent as e
    comp = {"company_name": "Acme Foods", "category": "snacks",
            "website": "", "linkedin_url": ""}
    out = e.enrich_company(comp)  # website='' + no api key => no network
    old = ["website_text_preview", "pain_signals_detected", "timing_signals",
           "contact_emails", "decision_maker_mentions", "fit_score", "pain_score",
           "reachability_score", "timing_score", "total_score", "is_enriched"]
    new = ["classification", "lead_confidence", "confidence_label",
           "assigned_persona", "disqualified", "disqualification_reasons",
           "score_breakdown"]
    for k in old + new:
        assert k in out, f"missing key: {k}"
    assert isinstance(out["fit_score"], int) and 0 <= out["fit_score"] <= 25
    assert isinstance(out["total_score"], int) and 0 <= out["total_score"] <= 100
    assert isinstance(out["pain_signals_detected"], list)


@check("enrich_company maps reachability evidence from contact data (offline)")
def _():
    import agents.enrichment_agent as e
    # Inject emails/linkedin so reachability evidence is populated deterministically
    comp = {"company_name": "Beta Brands", "category": "snacks",
            "website": "", "linkedin_url": "https://linkedin.com/company/beta"}
    out = e.enrich_company(comp)
    # company LinkedIn present -> reachability should be > 0 even with no website text
    assert out["reachability_score"] >= 3, out["reachability_score"]


# ===========================================================================
# Runner
# ===========================================================================
def main() -> int:
    passed = sum(1 for _, ok, _ in _results if ok)
    failed = [(n, m) for n, ok, m in _results if not ok]
    print(f"\nScoring-engine tests: {passed}/{len(_results)} passed")
    for name, ok, _ in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    if failed:
        print("\nFailures:")
        for name, msg in failed:
            print(f"  - {name}: {msg}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
