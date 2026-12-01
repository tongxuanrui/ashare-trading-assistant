# -*- coding: utf-8 -*-
"""History-only adapter for the locked v5.2 engine's limit-up exclusion.

The locked engine mixes an execution rule (do not chase a limit-up stock)
with score production by continuing before the score is calculated.  This
module leaves the locked file byte-identical and builds an in-memory variant
whose *only* change is allowing that branch to fall through.  Callers must
use its output only to fill verified limit-up history gaps and must keep the
stock execution-ineligible for that trade date.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
from typing import Any


ADAPTER_VERSION = "v5.2_limit_up_history_v1"
LIMIT_UP_THRESHOLD = 9.5
_LIMIT_UP_GUARD = re.compile(
    r"(?m)^(?P<indent>[ \t]*)if pct_chg >= 9\.5:\n"
    r"(?P=indent)[ \t]+continue[ \t]*$"
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_history_source(engine: Path, expected_sha256: str) -> str:
    """Return audited source with only the pre-score limit-up skip disabled."""
    actual = _sha256(engine)
    if actual.lower() != expected_sha256.lower():
        raise RuntimeError(
            f"locked v5.2 hash mismatch: {actual} != {expected_sha256}"
        )
    source = engine.read_text(encoding="utf-8")
    matches = list(_LIMIT_UP_GUARD.finditer(source))
    if len(matches) != 1:
        raise RuntimeError(
            "locked v5.2 limit-up guard changed; expected exactly one match, "
            f"found {len(matches)}"
        )

    def replacement(match: re.Match[str]) -> str:
        indent = match.group("indent")
        return (
            f"{indent}if pct_chg >= 9.5:\n"
            f"{indent}    pass  # history adapter: score, never authorize execution"
        )

    return _LIMIT_UP_GUARD.sub(replacement, source, count=1)


def run_history_engine(
    engine: Path,
    expected_sha256: str,
    *,
    run_name: str = "__v52_limit_up_history__",
) -> dict[str, Any]:
    """Execute the audited history variant in the caller's isolated inputs."""
    source = build_history_source(engine, expected_sha256)
    namespace: dict[str, Any] = {
        "__name__": run_name,
        "__file__": str(engine),
        "__package__": None,
        "__cached__": None,
    }
    exec(compile(source, str(engine), "exec"), namespace)
    return namespace
