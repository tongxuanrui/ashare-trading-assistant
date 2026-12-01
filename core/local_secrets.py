# -*- coding: utf-8 -*-
"""Read machine-local secrets without embedding them in source files."""
from __future__ import annotations

import os


def user_environment(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if value:
        return value
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                value, _ = winreg.QueryValueEx(key, name)
                return str(value).strip()
        except OSError:
            pass
    return ""


def get_l2_pg_dsn(required: bool = True) -> str:
    value = user_environment("L2_PG_DSN")
    if required and not value:
        raise RuntimeError("L2_PG_DSN is not configured in the process or current-user environment")
    return value

