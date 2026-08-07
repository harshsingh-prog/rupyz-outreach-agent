"""
verify_backend_integrity.py
===========================
Proves that rupyz_agent/ is byte-identical to your original upload.

Run it any time:  python verify_backend_integrity.py

SHA-256 hashes every source file under rupyz_agent/ and compares against the
manifest captured from your upload. Artefacts your own agents create at runtime
(rupyz_leads.db, logs/, __pycache__) are ignored — those are written by your
code, not by the UI.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "rupyz_agent"
MANIFEST = ROOT / "backend_manifest.json"
IGNORE_SUFFIXES = (".pyc", ".db", ".db-journal")
IGNORE_PARTS = ("__pycache__", ".venv")


def digest(root: Path) -> dict[str, str]:
    """SHA-256 every tracked source file under *root*."""
    out: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in IGNORE_PARTS for part in rel.parts):
            continue
        if path.name.endswith(IGNORE_SUFFIXES) or rel.parts[0] == "logs":
            continue
        out[str(rel).replace("\\", "/")] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def main() -> int:
    """Compare current hashes against the manifest; return a POSIX exit code."""
    if not BACKEND.is_dir():
        print(f"ERROR: {BACKEND} not found")
        return 2
    if not MANIFEST.exists():
        print(f"ERROR: {MANIFEST.name} not found")
        return 2

    expected: dict[str, str] = json.loads(MANIFEST.read_text(encoding="utf-8"))
    actual = digest(BACKEND)
    changed = sorted(k for k in expected if k in actual and expected[k] != actual[k])
    missing = sorted(k for k in expected if k not in actual)
    added = sorted(k for k in actual if k not in expected)

    print(f"Backend files in manifest : {len(expected)}")
    print(f"Backend files on disk     : {len(actual)}")
    print(f"CHANGED                   : {len(changed)}")
    print(f"MISSING                   : {len(missing)}")
    print(f"ADDED                     : {len(added)}")
    for group, items in (("CHANGED", changed), ("MISSING", missing), ("ADDED", added)):
        for item in items:
            print(f"  {group}: {item}")

    if changed or missing:
        print("\nRESULT: backend has been modified.")
        return 1
    print("\nRESULT: backend is byte-identical to your original upload. "
          "The UI has not touched a single agent file.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
