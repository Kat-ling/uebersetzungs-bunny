"""Private Konfiguration aus systemd-Credentials."""
import json
import os
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


def load():
    path = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "bunny.json"
    cfg = json.loads(path.read_text())
    for name in ("paperless_url", "paperless_token", "cloud_host", "folder_link",
                 "cloud_token", "smtp_host", "smtp_user", "smtp_password", "sender",
                 "recipient", "greeting", "openai_key", "model"):
        if not isinstance(cfg.get(name), str) or not cfg[name].strip():
            raise ValueError("Fehlende Einstellung: " + name)
    for name in ("sender", "recipient"):
        if not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", cfg[name]):
            raise ValueError("Einzelne Mailadresse erforderlich.")
    url = urlsplit(cfg["paperless_url"])
    if (not url.hostname or url.username or url.password or url.query or url.fragment
        or url.path != "/api/" or not (url.scheme == "https" or
        url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1"))):
        raise ValueError("Paperless benötigt eine HTTPS-API oder lokales Loopback.")
    if cfg["cloud_host"] not in ("api.pcloud.com", "eapi.pcloud.com"):
        raise ValueError("Ungültige pCloud-Region.")
    link = urlsplit(cfg["folder_link"])
    if (link.scheme != "https" or link.username or link.password or link.port not in (443,None)
        or not any(link.hostname == d or (link.hostname or "").endswith("."+d)
                   for d in ("pcloud.com","pcloud.link"))):
        raise ValueError("Ungültiger pCloud-Leselink.")
    codes = parse_qs(link.query).get("code") or parse_qs(link.fragment.partition("?")[2]).get("code", [])
    if len(codes) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{4,256}",codes[0]):
        raise ValueError("Langer Ordnerlink mit code erforderlich.")
    cfg["code"] = codes[0]
    if type(cfg.get("daily_limit")) is not int or cfg["daily_limit"] < 1:
        raise ValueError("Positives Tageslimit erforderlich.")
    if type(cfg.get("use_text_layer",False)) is not bool:
        raise ValueError("use_text_layer muss true oder false sein.")
    return cfg
