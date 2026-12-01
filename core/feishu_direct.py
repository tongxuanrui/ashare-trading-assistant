# -*- coding: utf-8 -*-
"""Direct Feishu delivery via app credentials (im/v1/messages).

Why this exists: the webhook queue path is unreliable on this host —
- Windows registry proxy 127.0.0.1:7892 is enabled but usually down, so
  urllib-based webhook posts fail with WinError 10061;
- the legacy custom-bot webhook returns Feishu code 19007 "Bot Not Enabled".

This module talks to the Feishu Open API with the same app credentials the
gateway already uses, so alerts reach the DM without depending on a webhook
bot or on the dead local proxy.
"""

from __future__ import annotations

import json
import os
import ssl
import time
from typing import Any, Dict, Optional, Tuple
from urllib import request

CONFIG_PATH = os.path.expanduser("~/.openclaw/openclaw.json")
API_BASE = "https://open.feishu.cn/open-apis"
DEFAULT_OPEN_ID = ""

_token_cache: Dict[str, Any] = {"token": None, "exp": 0.0}


def _app_credentials() -> Tuple[str, str]:
    with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
    feishu = (cfg.get("channels") or {}).get("feishu") or {}
    app_id = str(feishu.get("appId") or "").strip()
    app_secret = str(feishu.get("appSecret") or "").strip()
    if not app_id or not app_secret:
        raise RuntimeError("feishu app credentials missing in openclaw.json")
    return app_id, app_secret


def _opener():
    """Opener that ignores the (usually dead) registry proxy."""
    ctx = ssl.create_default_context()
    return request.build_opener(request.ProxyHandler({}),
                                request.HTTPSHandler(context=ctx))


def _post_json(url: str, payload: Dict[str, Any], token: Optional[str] = None,
               timeout: int = 10) -> Dict[str, Any]:
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = "Bearer " + token
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = request.Request(url, data=body, headers=headers, method="POST")
    with _opener().open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _tenant_token(force: bool = False) -> str:
    now = time.time()
    if not force and _token_cache["token"] and _token_cache["exp"] > now + 60:
        return str(_token_cache["token"])
    app_id, app_secret = _app_credentials()
    data = _post_json(API_BASE + "/auth/v3/tenant_access_token/internal",
                      {"app_id": app_id, "app_secret": app_secret})
    if data.get("code") != 0:
        raise RuntimeError("tenant_access_token failed: %s" % data)
    _token_cache["token"] = data["tenant_access_token"]
    _token_cache["exp"] = now + int(data.get("expire", 7200))
    return str(_token_cache["token"])


def send_text(text: str, open_id: Optional[str] = None,
              receive_id_type: str = "open_id") -> Dict[str, Any]:
    """Send a plain-text DM. Returns the API reply (code 0 on success)."""
    target = open_id or os.getenv("OPENCLAW_ALERT_OPEN_ID") or DEFAULT_OPEN_ID
    payload = {
        "receive_id": target,
        "msg_type": "text",
        "content": json.dumps({"text": text}, ensure_ascii=False),
    }
    url = "%s/im/v1/messages?receive_id_type=%s" % (API_BASE, receive_id_type)
    try:
        return _post_json(url, payload, token=_tenant_token())
    except RuntimeError:
        raise
    except Exception:
        return _post_json(url, payload, token=_tenant_token(force=True))


if __name__ == "__main__":
    import sys
    msg = " ".join(sys.argv[1:]) or "童心推送通道自检"
    print(send_text(msg))
