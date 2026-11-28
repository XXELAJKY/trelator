"""Konfigurácia: JSON súbor v dátovom priečinku (TELERADMON_DATA)."""
import json, os, sys
from pathlib import Path

DEFAULTS = {
    "bind": "0.0.0.0",
    "port": 8445,
    "server_name": "telerad-monitoring.example.local",
    "allowed_hosts": [],          # doplnia sa z server_name + localhost
    "tls_cert": "",
    "tls_key": "",
    "timezone": "Europe/Bratislava",
    "session_hours": 12,
    "imap_poll_seconds": 60,
    "imap_archive_folder": "Teleradmon-Spracovane",
    "report_time": "06:30",
    "retention_days": 0,           # 0 = osobné údaje sa nemažú
}

def default_dir() -> str:
    """Zabalený exe vo Windows používa %ProgramData%\\TeleradMonitor (rovnaké pre službu aj príkazy), vývoj ./data."""
    if os.name == "nt" and getattr(sys, "frozen", False):
        return os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "TeleradMonitor")
    return "./data"

def data_dir() -> Path:
    d = Path(os.environ.get("TELERADMON_DATA") or default_dir()).resolve()
    d.mkdir(parents=True, exist_ok=True)
    return d

def load() -> dict:
    cfg = dict(DEFAULTS)
    p = data_dir() / "config.json"
    if p.exists():
        cfg.update(json.loads(p.read_text(encoding="utf-8")))
    hosts = {h.lower() for h in cfg["allowed_hosts"]}
    hosts |= {cfg["server_name"].lower(), "localhost", "127.0.0.1"}
    cfg["allowed_hosts"] = sorted(hosts)
    return cfg
