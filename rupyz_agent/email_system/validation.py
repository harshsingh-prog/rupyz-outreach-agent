"""
email_system.validation
------------------------
Recipient validation for outbound email.

Covers the four checks the milestone requires:

* **Syntax** — a pragmatic RFC-5322-inspired check (not a full grammar; that is
  famously undecidable in regex).  Rejects the malformed shapes that actually
  reach an outbound queue: empty, whitespace, missing/duplicate ``@``, missing
  domain or TLD, consecutive/leading/trailing dots.
* **Disposable domains** — matched against a bundled, extensible set.
* **Role-based addresses** — ``info@``, ``sales@``, ``support@`` … local parts
  that are shared inboxes rather than a person.
* **Duplicates** — :func:`validate_batch` de-duplicates by normalized address.

Validation is *pure* (no I/O): it reports facts.  Send/skip *policy*
(``reject_disposable`` / ``reject_role_based``) is applied by the caller via
:func:`is_sendable`, so the same result can be judged under different policies
and unit-tested deterministically.
"""

from __future__ import annotations

import re

from .models import ValidationResult

# A deliberately strict-but-practical address pattern.
_LOCAL = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
_DOMAIN = r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}"
_EMAIL_RE = re.compile(rf"^{_LOCAL}@{_DOMAIN}$")

MAX_EMAIL_LENGTH = 254  # RFC 5321 upper bound on a path

# Common disposable / throwaway email domains.  Not exhaustive — extend via
# add_disposable_domains() or by shipping a larger data file.
DISPOSABLE_DOMAINS: set[str] = {
    "mailinator.com", "guerrillamail.com", "guerrillamail.net", "10minutemail.com",
    "10minutemail.net", "yopmail.com", "tempmail.com", "temp-mail.org",
    "throwawaymail.com", "trashmail.com", "getnada.com", "dispostable.com",
    "maildrop.cc", "fakeinbox.com", "sharklasers.com", "grr.la", "spam4.me",
    "mailnesia.com", "mintemail.com", "mytemp.email", "moakt.com", "emailondeck.com",
    "tempinbox.com", "mohmal.com", "burnermail.io", "tempmailo.com", "luxusmail.org",
    "discard.email", "mailcatch.com", "spambog.com", "trbvm.com", "wegwerfmail.de",
}

# Role / shared-mailbox local parts (not a specific human decision-maker).
ROLE_LOCAL_PARTS: set[str] = {
    "info", "admin", "administrator", "support", "sales", "contact", "hello",
    "help", "helpdesk", "billing", "accounts", "accounting", "careers", "career",
    "jobs", "hr", "recruiting", "recruitment", "noreply", "no-reply", "donotreply",
    "do-not-reply", "postmaster", "webmaster", "hostmaster", "abuse", "office",
    "marketing", "team", "enquiry", "enquiries", "inquiry", "inquiries", "mail",
    "mailer", "newsletter", "notifications", "notification", "service", "services",
    "feedback", "press", "media", "legal", "compliance", "privacy", "security",
    "orders", "order", "purchasing", "procurement", "finance", "ap", "ar",
}


def add_disposable_domains(domains) -> None:
    """Register additional disposable domains at runtime (e.g. from a file)."""
    for d in domains:
        d = (d or "").strip().lower()
        if d:
            DISPOSABLE_DOMAINS.add(d)


def normalize(address: str) -> str:
    """Lower-case and strip surrounding whitespace / angle brackets."""
    return (address or "").strip().strip("<>").strip().lower()


def is_disposable_domain(domain: str) -> bool:
    """True if *domain* (or any parent domain) is a known disposable provider."""
    domain = (domain or "").lower()
    if domain in DISPOSABLE_DOMAINS:
        return True
    # Catch sub-domains of disposable providers (e.g. foo.mailinator.com).
    parts = domain.split(".")
    for i in range(1, len(parts) - 1):
        if ".".join(parts[i:]) in DISPOSABLE_DOMAINS:
            return True
    return False


def is_role_based(local_part: str) -> bool:
    """True if the local part is a shared/role mailbox rather than a person."""
    return (local_part or "").lower() in ROLE_LOCAL_PARTS


def validate_email(address: str) -> ValidationResult:
    """
    Validate a single recipient address.

    Returns a :class:`ValidationResult` describing syntactic validity plus the
    disposable / role-based facts.  Does not apply send policy — see
    :func:`is_sendable`.
    """
    raw = address or ""
    norm = normalize(raw)
    result = ValidationResult(address=raw, normalized=norm)

    if not norm:
        result.reason = "empty address"
        return result
    if len(norm) > MAX_EMAIL_LENGTH:
        result.reason = "address too long"
        return result
    if norm.count("@") != 1:
        result.reason = "must contain exactly one '@'"
        return result

    local, domain = norm.split("@", 1)
    if not local or not domain:
        result.reason = "missing local part or domain"
        return result
    if ".." in norm:
        result.reason = "consecutive dots"
        return result
    if local.startswith(".") or local.endswith("."):
        result.reason = "local part has leading/trailing dot"
        return result
    if domain.startswith("-") or domain.endswith("-"):
        result.reason = "domain has leading/trailing hyphen"
        return result
    if not _EMAIL_RE.match(norm):
        result.reason = "invalid email syntax"
        return result

    # Syntactically valid — annotate facts.
    result.valid = True
    result.is_disposable = is_disposable_domain(domain)
    result.is_role_based = is_role_based(local)
    if result.is_disposable:
        result.reason = "disposable domain"
    elif result.is_role_based:
        result.reason = "role-based address"
    else:
        result.reason = "ok"
    return result


def is_sendable(
    result: ValidationResult,
    *,
    reject_disposable: bool = True,
    reject_role_based: bool = False,
) -> bool:
    """
    Apply send policy to a validation result.

    An address is sendable when it is syntactically valid and not excluded by
    the disposable / role-based policy flags.
    """
    if not result.valid:
        return False
    if reject_disposable and result.is_disposable:
        return False
    if reject_role_based and result.is_role_based:
        return False
    return True


def validate_batch(
    addresses,
    *,
    reject_disposable: bool = True,
    reject_role_based: bool = False,
) -> dict:
    """
    Validate and de-duplicate a batch of addresses.

    Returns a dict with:

    * ``sendable``   — list of unique normalized addresses that pass policy
    * ``results``    — {normalized_address: ValidationResult} for first sighting
    * ``duplicates`` — list of normalized addresses seen more than once
    * ``skipped``    — {normalized_address: reason} for anything not sendable
    """
    results: dict[str, ValidationResult] = {}
    duplicates: list[str] = []
    seen: set[str] = set()
    sendable: list[str] = []
    skipped: dict[str, str] = {}

    for addr in addresses:
        res = validate_email(addr)
        key = res.normalized or (addr or "").strip().lower()

        if key in seen:
            duplicates.append(key)
            continue
        seen.add(key)
        results[key] = res

        if is_sendable(res, reject_disposable=reject_disposable,
                       reject_role_based=reject_role_based):
            sendable.append(key)
        else:
            skipped[key] = res.reason or "not sendable"

    return {
        "sendable": sendable,
        "results": results,
        "duplicates": duplicates,
        "skipped": skipped,
    }
