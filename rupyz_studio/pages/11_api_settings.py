"""
API Settings — credentials and connectivity.

Keys are held in an encrypted local vault (Fernet) or supplied through
``st.secrets``.  Nothing is written to the backend's ``.env`` or
``config.yaml``; values are injected into the process environment at call time,
which is exactly what the agents already read.
"""

from __future__ import annotations

import streamlit as st

from backend_adapter import loader
from backend_adapter.config_bridge import ENV_KEYS, effective_model, get_config
from components import state
from components.feedback import confirm_button, show_error, show_validation
from components.layout import bootstrap, divider, page_header, section
from config.settings import BACKEND_PATH_ENV, DATA_DIR_ENV, get_settings
from services.connection_test import test_openai, test_serpapi
from services.credentials import CORE_FIELDS, FIELDS, get_store
from utils.formatting import badge
from utils.validators import ValidationResult, validate_openai_key, validate_serp_key

bootstrap("API Settings")

_VALIDATORS = {
    "openai_api_key": validate_openai_key,
    "serp_api_key": validate_serp_key,
}

_SOURCE_LABELS = {
    "secrets": ("Managed by deployment secrets", "info"),
    "vault": ("Saved in the encrypted vault", "success"),
    "environment": ("Read from the environment", "warning"),
    "none": ("Not configured", "danger"),
}


def _current_status() -> None:
    """Render the readiness strip at the top of the page."""
    store = get_store()
    states = store.resolve_all()
    labels = {name: label for name, label, _, _ in FIELDS}
    columns = st.columns(len(CORE_FIELDS))
    for slot, name in zip(columns, CORE_FIELDS):
        credential, label = states[name], labels[name]
        text, tone = _SOURCE_LABELS.get(credential.source, ("Unknown", "neutral"))
        with slot:
            st.markdown(
                f"**{label}**<br/>{badge(text, tone, dot=True)}<br/>"
                f'<code style="font-size:11px;">{credential.masked}</code>',
                unsafe_allow_html=True,
            )

    if not store.encryption_available:
        st.warning(
            "**Encryption unavailable.** The `cryptography` package is not installed, "
            "so saved keys would only be obfuscated.\n\n"
            "**What to do:** run `pip install cryptography`, then save your keys again."
        )


def _credentials_form() -> None:
    """Render the save/clear form for the managed credentials."""
    store = get_store()
    states = store.resolve_all()
    managed = [name for name, s in states.items() if s.source == "secrets"]

    groups = (
        ("Discovery & AI", ("openai_api_key", "serp_api_key", "openai_model")),
        ("Outbound email (SMTP)", ("smtp_host", "smtp_port", "smtp_user", "smtp_password")),
        ("Inbound email (IMAP)", ("imap_user", "imap_password")),
        ("Optional integrations", ("slack_webhook_url",)),
    )
    by_name = {name: (label, help_text, secret) for name, label, help_text, secret in FIELDS}

    with st.form("credentials_form", border=False):
        entered: dict[str, str] = {}
        for group_title, group_names in groups:
            st.markdown(f"**{group_title}**")
            for name in group_names:
                label, help_text, is_secret = by_name[name]
                credential = states[name]
                if credential.source == "secrets":
                    st.text_input(
                        label, value=credential.masked, disabled=True,
                        help="Supplied by st.secrets and cannot be edited here.",
                    )
                    continue
                entered[name] = st.text_input(
                    label,
                    value="" if is_secret else credential.value,
                    type="password" if is_secret else "default",
                    placeholder="Leave blank to keep the current value"
                    if credential.configured and is_secret else "",
                    help=help_text,
                )

        buttons = st.columns([1, 1, 3])
        with buttons[0]:
            save = st.form_submit_button("Save keys", type="primary",
                                         use_container_width=True)
        with buttons[1]:
            test = st.form_submit_button("Save & test", use_container_width=True)

    if not (save or test):
        return

    to_store = {k: v for k, v in entered.items() if str(v).strip()}
    validation = ValidationResult()
    for name, value in to_store.items():
        validator = _VALIDATORS.get(name)
        if validator is not None:
            validation.merge(validator(value))

    if validation.errors:
        show_validation(validation)
        return
    if validation.warnings:
        show_validation(validation, show_warnings=True)

    if not to_store:
        st.info("Nothing to save — every field was left blank.")
        return

    try:
        store.write_vault(to_store)
        store.apply_to_environment()
    except Exception as exc:  # noqa: BLE001
        from utils.errors import classify

        show_error(classify(exc))
        return

    state.push_toast(f"Saved {len(to_store)} credential(s).", "🔐")
    if test:
        st.session_state["_rz_run_tests"] = True
    st.rerun()


def _connection_tests() -> None:
    """Render the Test Connection controls and their results."""
    store = get_store()
    values = store.as_mapping()
    auto = st.session_state.pop("_rz_run_tests", False)

    buttons = st.columns([1.2, 1.2, 3])
    with buttons[0]:
        test_all = st.button("Test all connections", type="primary",
                             use_container_width=True, icon=":material/bolt:")
    with buttons[1]:
        clear = confirm_button(
            "Clear saved keys", key="clear_vault",
            confirm_label="Delete the vault",
            help_text="Removes the encrypted vault and its key file.",
        )

    if clear:
        store.clear_vault()
        state.set_value(state.CONNECTION_RESULTS, {})
        state.push_toast("Saved keys removed.", "🧹")
        st.rerun()

    if test_all or auto:
        with st.spinner("Contacting providers…"):
            results = {
                "openai": test_openai(
                    values.get("openai_api_key", ""), effective_model()
                ),
                "serpapi": test_serpapi(values.get("serp_api_key", "")),
            }
        state.set_value(state.CONNECTION_RESULTS, results)

    results = state.get(state.CONNECTION_RESULTS, {})
    if not results:
        st.caption("Run a test to confirm both providers accept your keys.")
        return

    for provider, result in results.items():
        with st.container(border=True):
            head = st.columns([2, 1])
            with head[0]:
                st.markdown(
                    f"**{provider.upper()}** &nbsp; "
                    + badge("Connected" if result.ok else "Failed", result.tone, dot=True),
                    unsafe_allow_html=True,
                )
            with head[1]:
                if result.latency_ms:
                    st.caption(f"{result.latency_ms} ms")
            if result.ok:
                st.success(result.message)
                if result.detail:
                    st.caption(
                        " · ".join(f"{k}: {v}" for k, v in result.detail.items())
                    )
            elif result.error is not None:
                show_error(result.error, show_detail=False)
            else:
                st.error(result.message)


def _environment_panel() -> None:
    """Show how the app is wired to the backend, read-only."""
    settings = get_settings()
    config = get_config()

    rows = [
        ("Backend project", str(settings.backend_root or "not found")),
        ("Backend override", f"${BACKEND_PATH_ENV}"),
        ("Data directory", str(settings.data_dir)),
        ("Data override", f"${DATA_DIR_ENV}"),
        ("History database", str(settings.history_db_path)),
        ("Lead database", str((config.get("db_path") or "rupyz_leads.db"))),
        ("OpenAI model", effective_model()),
    ]
    for label, value in rows:
        columns = st.columns([1.4, 4])
        with columns[0]:
            st.caption(label)
        with columns[1]:
            st.code(value, language="text")

    st.caption(
        "The agents read secrets from these environment variables: "
        + ", ".join(f"`{v}`" for v in ENV_KEYS.values())
    )

    status = loader.probe()
    if status.healthy:
        st.success(status.message)
    elif status.available:
        st.warning(status.message)
        for name, reason in status.modules_failed:
            st.caption(f"• `{name}` — {reason}")
    else:
        st.error(
            "**Agent backend not found.** " + status.message
            + f"\n\n**What to do:** set `{BACKEND_PATH_ENV}` to the rupyz_agent "
            "folder and restart the app."
        )


def render_page() -> None:
    """Compose the API Settings page."""
    page_header(
        "API Settings",
        "Keys are encrypted locally and injected only when an agent runs.",
    )
    _current_status()
    divider()

    section("Credentials", "Blank fields keep whatever is already saved")
    _credentials_form()
    divider()

    section("Connectivity", "Cheapest possible call per provider — no token spend")
    _connection_tests()
    divider()

    section("Environment", "How this app is wired to the agent backend")
    _environment_panel()

    with st.expander("Where are my keys stored?", expanded=False):
        settings = get_settings()
        st.markdown(
            f"""
1. **Deployment secrets** — anything in `.streamlit/secrets.toml` wins and is read-only here.
2. **Encrypted vault** — `{settings.vault_path.name}` encrypted with Fernet
   (AES-128-CBC + HMAC). The key lives beside it in `{settings.vault_key_path.name}`
   with owner-only permissions.
3. **Environment** — existing `OPENAI_API_KEY` / `SERP_API_KEY` variables, including
   anything loaded from the backend's `.env`.

Keys are never written into the backend's `config.yaml` or `.env`. When a search runs,
the resolved values are exported to the process environment — precisely what
`config_loader` already resolves `${{ENV_VAR}}` placeholders from.
"""
        )


render_page()
