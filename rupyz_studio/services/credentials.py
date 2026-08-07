"""
services.credentials
====================
Secure, layered credential storage.

Resolution order (first hit wins, highest trust first)
-----------------------------------------------------
1. ``st.secrets`` — the deployment-managed store. Read-only by design; if a
   key is defined there it is authoritative and the UI shows it as managed.
2. **Encrypted local vault** — Fernet (AES-128-CBC + HMAC) over a JSON blob,
   with the key held in a separate ``0600`` file. This is what the API
   Settings page writes.
3. ``os.environ`` / the backend's ``.env`` — whatever the operator already had.

Nothing is ever written to the backend's ``config.yaml`` or ``.env``; the app
injects values into the process environment at call time instead
(see :mod:`backend_adapter.config_bridge`).
"""

from __future__ import annotations

import base64
import json
import logging
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Mapping

from config.settings import get_settings
from utils.validators import mask_secret

logger = logging.getLogger("rupyz_studio.credentials")

try:  # pragma: no cover - availability depends on the install
    from cryptography.fernet import Fernet, InvalidToken

    _CRYPTO_AVAILABLE = True
except ImportError:  # pragma: no cover
    Fernet = None  # type: ignore[assignment]
    InvalidToken = Exception  # type: ignore[assignment,misc]
    _CRYPTO_AVAILABLE = False


#: Credential fields the UI manages, with display metadata.
FIELDS: Final[tuple[tuple[str, str, str, bool], ...]] = (
    # --- required for discovery and enrichment -------------------------------
    ("openai_api_key", "OpenAI API Key", "Used by ICP, personalisation, reply "
     "classification and handoff agents.", True),
    ("serp_api_key", "SERP API Key", "Used by discovery and enrichment agents "
     "for Google searches.", True),
    ("openai_model", "OpenAI Model", "Model name, e.g. gpt-4o or gpt-4o-mini.", False),
    # --- outbound email (config.yaml resolves ${SMTP_*} from these) -----------
    ("smtp_host", "SMTP Host", "e.g. smtp.gmail.com, smtp.sendgrid.net.", False),
    ("smtp_port", "SMTP Port", "587 for STARTTLS, 465 for SSL.", False),
    ("smtp_user", "SMTP User", "The sending address, e.g. outreach@yourdomain.com.", False),
    ("smtp_password", "SMTP Password", "App password or API key. Gmail requires an "
     "App Password, not your account password.", True),
    # --- inbound email (IMAP) ------------------------------------------------
    ("imap_user", "IMAP User", "Mailbox to read replies from. Usually the same "
     "address as SMTP User.", False),
    ("imap_password", "IMAP Password", "App password for the IMAP mailbox.", True),
    # --- optional integrations ----------------------------------------------
    ("slack_webhook_url", "Slack Webhook", "Optional. Where qualified-lead "
     "dossiers are posted by the handoff agent.", True),
)

#: Fields shown in the readiness strip at the top of API Settings.
CORE_FIELDS: Final[tuple[str, ...]] = ("openai_api_key", "serp_api_key", "smtp_password")

SECRET_FIELDS: Final[frozenset[str]] = frozenset(
    name for name, _, _, secret in FIELDS if secret
)


@dataclass(frozen=True, slots=True)
class CredentialState:
    """Where a single credential came from, and whether it is usable."""

    name: str
    value: str
    source: str          # "secrets" | "vault" | "environment" | "none"
    editable: bool

    @property
    def configured(self) -> bool:
        """True when a non-empty value is available."""
        return bool(self.value)

    @property
    def masked(self) -> str:
        """Display-safe rendering."""
        return mask_secret(self.value) if self.name in SECRET_FIELDS else (self.value or "not set")


class CredentialStore:
    """
    Layered credential store with an encrypted local vault.

    Parameters
    ----------
    vault_path, key_path : Path | None
        Overrides for the encrypted blob and its key file.
    """

    def __init__(self, vault_path: Path | None = None, key_path: Path | None = None):
        settings = get_settings()
        self._vault_path = Path(vault_path or settings.vault_path)
        self._key_path = Path(key_path or settings.vault_key_path)

    # ------------------------------------------------------------------ #
    # Encryption primitives
    # ------------------------------------------------------------------ #

    @property
    def encryption_available(self) -> bool:
        """True when ``cryptography`` is installed and a vault can be encrypted."""
        return _CRYPTO_AVAILABLE

    def _load_or_create_key(self) -> bytes:
        """Return the Fernet key, generating a ``0600`` key file on first use."""
        if self._key_path.exists():
            return self._key_path.read_bytes().strip()
        key = Fernet.generate_key() if _CRYPTO_AVAILABLE else base64.urlsafe_b64encode(os.urandom(32))
        self._key_path.parent.mkdir(parents=True, exist_ok=True)
        self._key_path.write_bytes(key)
        try:
            self._key_path.chmod(stat.S_IRUSR | stat.S_IWUSR)
        except OSError:  # Windows without POSIX perms — acceptable
            logger.debug("Could not tighten permissions on %s", self._key_path)
        return key

    def _encrypt(self, payload: Mapping[str, str]) -> bytes:
        """Serialise and encrypt the credential mapping."""
        blob = json.dumps(dict(payload), ensure_ascii=False).encode("utf-8")
        if not _CRYPTO_AVAILABLE:
            logger.warning(
                "cryptography is not installed — credentials will be obfuscated, not encrypted. "
                "Install it with: pip install cryptography"
            )
            return base64.b64encode(blob)
        return Fernet(self._load_or_create_key()).encrypt(blob)

    def _decrypt(self, blob: bytes) -> dict[str, str]:
        """Decrypt a vault blob; returns ``{}`` when unreadable."""
        if not blob:
            return {}
        try:
            if not _CRYPTO_AVAILABLE:
                return json.loads(base64.b64decode(blob).decode("utf-8"))
            return json.loads(Fernet(self._load_or_create_key()).decrypt(blob).decode("utf-8"))
        except (InvalidToken, ValueError, json.JSONDecodeError) as exc:
            logger.error("Credential vault could not be decrypted: %s", exc)
            return {}

    # ------------------------------------------------------------------ #
    # Vault I/O
    # ------------------------------------------------------------------ #

    def read_vault(self) -> dict[str, str]:
        """Return the decrypted vault contents (``{}`` when absent)."""
        if not self._vault_path.exists():
            return {}
        try:
            return self._decrypt(self._vault_path.read_bytes())
        except OSError as exc:
            logger.error("Could not read credential vault: %s", exc)
            return {}

    def write_vault(self, values: Mapping[str, str]) -> None:
        """
        Persist *values*, merging over whatever is already stored.

        Empty strings delete a key rather than storing a blank.
        """
        merged = self.read_vault()
        for key, value in values.items():
            text = str(value or "").strip()
            if text:
                merged[key] = text
            else:
                merged.pop(key, None)
        self._vault_path.parent.mkdir(parents=True, exist_ok=True)
        self._vault_path.write_bytes(self._encrypt(merged))
        try:
            self._vault_path.chmod(stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        logger.info("Credential vault updated (%d entries)", len(merged))

    def clear_vault(self) -> None:
        """Delete the vault and its key file."""
        for path in (self._vault_path, self._key_path):
            try:
                if path.exists():
                    path.unlink()
            except OSError as exc:
                logger.error("Could not remove %s: %s", path, exc)
        logger.info("Credential vault cleared")

    # ------------------------------------------------------------------ #
    # Layered resolution
    # ------------------------------------------------------------------ #

    @staticmethod
    def _from_streamlit_secrets(name: str) -> str:
        """Read *name* from ``st.secrets``, tolerating its absence entirely."""
        try:
            import streamlit as st

            if name in st.secrets:
                return str(st.secrets[name])
            for section in ("rupyz", "api_keys", "secrets"):
                block = st.secrets.get(section)
                if isinstance(block, Mapping) and name in block:
                    return str(block[name])
        except Exception:  # noqa: BLE001 - no secrets.toml is the normal case
            return ""
        return ""

    def resolve(self, name: str) -> CredentialState:
        """
        Resolve one credential across all layers.

        Returns
        -------
        CredentialState
            Includes the winning source so the UI can explain itself.
        """
        from backend_adapter.config_bridge import ENV_KEYS

        managed = self._from_streamlit_secrets(name)
        if managed:
            return CredentialState(name, managed, "secrets", editable=False)

        stored = self.read_vault().get(name, "")
        if stored:
            return CredentialState(name, stored, "vault", editable=True)

        env_name = ENV_KEYS.get(name, name.upper())
        from_env = os.getenv(env_name, "").strip()
        if from_env:
            return CredentialState(name, from_env, "environment", editable=True)

        return CredentialState(name, "", "none", editable=True)

    def resolve_all(self) -> dict[str, CredentialState]:
        """Resolve every managed field."""
        return {name: self.resolve(name) for name, _, _, _ in FIELDS}

    def as_mapping(self) -> dict[str, str]:
        """Return ``{field: value}`` for every configured credential."""
        return {n: s.value for n, s in self.resolve_all().items() if s.value}

    def apply_to_environment(self) -> list[str]:
        """
        Push all resolved credentials into the environment for the agents.

        This is the hand-off point between the UI and
        :mod:`backend_adapter.config_bridge`.
        """
        from backend_adapter.config_bridge import apply_credentials

        return apply_credentials(self.as_mapping())

    def status_summary(self) -> dict[str, Any]:
        """Compact readiness summary used by the sidebar indicator."""
        states = self.resolve_all()
        return {
            "openai": states["openai_api_key"].configured,
            "serp": states["serp_api_key"].configured,
            "ready": states["openai_api_key"].configured and states["serp_api_key"].configured,
            "encrypted": self.encryption_available,
            "sources": {name: state.source for name, state in states.items()},
        }


_STORE: CredentialStore | None = None


def get_store() -> CredentialStore:
    """Return the process-wide :class:`CredentialStore`."""
    global _STORE
    if _STORE is None:
        _STORE = CredentialStore()
    return _STORE
