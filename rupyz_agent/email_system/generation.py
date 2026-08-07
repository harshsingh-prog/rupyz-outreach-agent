"""
email_system.generation
------------------------
Deterministic, offline improvements applied on top of whatever produced the
draft (the LLM ``personalization_agent`` in production, or a hand-written draft
in tests).  Nothing here calls an API, so it is fully unit-testable.

Provides:

* ``improve_subject``      — trims spam triggers, caps length, personalizes a
                             generic subject with the company name.
* ``personalization_score``— 0-100: how tailored the copy is to the company.
* ``spam_score``           — 0-100 risk: higher = more likely to trip filters.
* ``optimize_cta``         — ensures exactly one clear call-to-action.
* ``enhance_email``        — runs all of the above and returns an EmailContent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# Words/phrases that commonly trigger spam filters (lower-cased).
SPAM_TRIGGERS: tuple[str, ...] = (
    "free", "100% free", "risk free", "guarantee", "guaranteed", "act now",
    "click here", "click now", "buy now", "order now", "limited time",
    "urgent", "winner", "congratulations", "cash", "cheap", "discount",
    "lowest price", "best price", "amazing", "incredible", "once in a lifetime",
    "no obligation", "no cost", "earn money", "make money", "double your",
    "instant", "apply now", "call now", "subscribe", "offer expires",
    "$$$", "!!!", "100%", "credit card", "get paid", "income", "investment",
    "miracle", "promise you", "satisfaction", "this isn't spam", "not spam",
)

# Generic subject lines that should be personalized.
_GENERIC_SUBJECTS = {
    "", "hi", "hello", "hey", "quick question", "question", "introduction",
    "intro", "checking in", "following up", "follow up", "touching base",
    "reaching out", "partnership", "opportunity", "a quick note",
}

# Recognized call-to-action patterns (soft, low-friction B2B asks).
_CTA_PATTERNS = (
    r"\bworth a (quick )?(call|chat)\b",
    r"\bopen to (a )?(call|chat|conversation)\b",
    r"\b(book|schedule|set up)\b.{0,20}\b(demo|call|time)\b",
    r"\b15[- ]min(ute)?\b",
    r"\bfree to (talk|chat|connect)\b",
    r"\bcan i (send|share)\b",
    r"\bwould (you|this) be\b.{0,30}\?",
    r"\bany interest\b",
    r"\bmakes sense to\b",
    r"\breply .* (yes|interested)\b",
)

DEFAULT_CTA = "Worth a quick 15-minute call next week?"

SUBJECT_MAX_LEN = 60


@dataclass
class EmailContent:
    """Enhanced email content plus quality scores."""

    subject: str
    body: str
    personalization_score: float
    spam_score: float
    cta: str
    had_cta: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "subject": self.subject,
            "body": self.body,
            "personalization_score": self.personalization_score,
            "spam_score": self.spam_score,
            "cta": self.cta,
            "had_cta": self.had_cta,
        }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _company_name(company: dict[str, Any] | None) -> str:
    if not company:
        return ""
    return str(company.get("company_name") or "").strip()


def _count_spam_hits(text: str) -> list[str]:
    low = text.lower()
    return [t for t in SPAM_TRIGGERS if t in low]


def _caps_ratio(text: str) -> float:
    words = re.findall(r"[A-Za-z]{2,}", text)
    if not words:
        return 0.0
    shouty = sum(1 for w in words if w.isupper())
    return shouty / len(words)


# ---------------------------------------------------------------------------
# Subject
# ---------------------------------------------------------------------------
def improve_subject(subject: str, company: dict[str, Any] | None = None) -> str:
    """
    Clean and (if needed) personalize a subject line.

    * strips spam trigger words and runaway punctuation
    * personalizes a generic/empty subject with the company name
    * enforces a ~60-char cap without cutting mid-word
    """
    subj = (subject or "").strip()
    name = _company_name(company)

    # Collapse shouty punctuation and whitespace.
    subj = re.sub(r"[!]{2,}", "!", subj)
    subj = re.sub(r"[?]{2,}", "?", subj)
    subj = re.sub(r"\${2,}", "", subj)
    subj = re.sub(r"\s+", " ", subj).strip()

    # Remove obvious spam trigger words (whole-word), tidy leftover spaces.
    for trigger in ("free", "guaranteed", "act now", "click here", "buy now",
                    "limited time", "winner", "100% free", "risk free"):
        subj = re.sub(rf"(?i)\b{re.escape(trigger)}\b", "", subj)
    subj = re.sub(r"\s{2,}", " ", subj).strip(" -–—:")

    # Personalize if generic/empty and we know the company name.
    if subj.lower() in _GENERIC_SUBJECTS and name:
        subj = f"{name}: streamlining distribution & field sales"
    elif name and name.lower() not in subj.lower() and len(subj) + len(name) + 2 <= SUBJECT_MAX_LEN:
        # Prefix the company name for relevance when it fits.
        subj = f"{name}: {subj}" if subj else name

    if not subj:
        subj = f"{name} × rupyz" if name else "A quick idea for your distribution ops"

    # Length cap without cutting a word in half.
    if len(subj) > SUBJECT_MAX_LEN:
        cut = subj[:SUBJECT_MAX_LEN].rsplit(" ", 1)[0].strip(" -–—:")
        subj = cut or subj[:SUBJECT_MAX_LEN]
    return subj


# ---------------------------------------------------------------------------
# Scores
# ---------------------------------------------------------------------------
def personalization_score(
    subject: str, body: str, company: dict[str, Any] | None = None
) -> float:
    """
    Score 0-100 for how tailored the copy is to *company*.

    Rewards references to the company name, detected pain/timing signals, the
    category, and decision-maker context; penalizes generic filler.
    """
    company = company or {}
    text = f"{subject}\n{body}".lower()
    if not text.strip():
        return 0.0

    score = 0.0
    name = _company_name(company).lower()
    if name and name in text:
        score += 30  # explicit company reference is the strongest signal

    pains = [str(p).lower() for p in (company.get("pain_signals_detected") or [])]
    pain_hits = sum(1 for p in pains if p and p in text)
    score += min(pain_hits, 3) * 10  # up to 30 for referencing real pain signals

    timing = [str(t).lower() for t in (company.get("timing_signals") or [])]
    if any(t and t in text for t in timing):
        score += 10

    category = str(company.get("category") or "").lower()
    if category and category not in ("", "unknown") and category in text:
        score += 10

    dm = [str(m).lower() for m in (company.get("decision_maker_mentions") or [])]
    if any(m and any(tok in text for tok in m.split()[:3]) for m in dm):
        score += 10

    # Penalize generic filler phrases.
    filler = ("i hope this email finds you well", "to whom it may concern",
              "dear sir/madam", "we are a leading", "we provide solutions",
              "one-stop", "world-class", "revolutionary")
    if any(f in text for f in filler):
        score -= 15

    return round(max(0.0, min(score, 100.0)), 1)


def spam_score(subject: str, body: str) -> float:
    """
    Score 0-100 for spam-filter risk (higher = riskier).

    Combines trigger-word density, shouting (ALL CAPS), excessive punctuation
    and links, and a very short/very long body.
    """
    subject = subject or ""
    body = body or ""
    combined = f"{subject}\n{body}"
    if not combined.strip():
        return 0.0

    score = 0.0

    hits = _count_spam_hits(combined)
    score += min(len(hits), 8) * 8  # up to 64 from trigger words

    caps = _caps_ratio(combined)
    if caps > 0.3:
        score += 20
    elif caps > 0.15:
        score += 10

    exclamations = combined.count("!")
    score += min(exclamations, 5) * 4  # up to 20

    if subject.isupper() and len(subject) > 3:
        score += 15

    links = len(re.findall(r"https?://", body))
    if links > 3:
        score += 15
    elif links > 1:
        score += 5

    # Deceptive Re:/Fwd: on a cold subject.
    if re.match(r"(?i)^\s*(re|fwd?):", subject):
        score += 10

    words = len(re.findall(r"\w+", body))
    if words and words < 15:
        score += 10  # too thin looks templated/scammy

    return round(max(0.0, min(score, 100.0)), 1)


# ---------------------------------------------------------------------------
# CTA
# ---------------------------------------------------------------------------
def _find_ctas(body: str) -> list[str]:
    found = []
    for pat in _CTA_PATTERNS:
        for m in re.finditer(pat, body, flags=re.IGNORECASE):
            found.append(m.group(0))
    # Also treat any question-ending line as a potential CTA.
    for line in body.splitlines():
        s = line.strip()
        if s.endswith("?") and len(s) <= 140:
            found.append(s)
    return found


def optimize_cta(body: str) -> tuple[str, str, bool]:
    """
    Ensure the body has exactly one clear call-to-action.

    Returns ``(new_body, cta_text, had_cta)``.  If no CTA is present, a soft
    default is appended.  If one already exists it is preserved (we do not
    rewrite good human copy); the detected CTA is reported.
    """
    body = (body or "").rstrip()
    ctas = _find_ctas(body)

    if ctas:
        # Keep the copy as-is; report the last (usually closing) CTA.
        return body, ctas[-1].strip(), True

    # No CTA — append a low-friction default.
    sep = "\n\n" if body else ""
    new_body = f"{body}{sep}{DEFAULT_CTA}"
    return new_body, DEFAULT_CTA, False


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def enhance_email(
    company: dict[str, Any] | None,
    subject: str,
    body: str,
) -> EmailContent:
    """
    Apply subject improvement + CTA optimization, then score the result.

    Deterministic and offline — safe to run on every draft before queueing.
    """
    improved_subject = improve_subject(subject, company)
    new_body, cta, had_cta = optimize_cta(body)
    return EmailContent(
        subject=improved_subject,
        body=new_body,
        personalization_score=personalization_score(improved_subject, new_body, company),
        spam_score=spam_score(improved_subject, new_body),
        cta=cta,
        had_cta=had_cta,
    )
