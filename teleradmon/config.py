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

def _local_addresses_raw() -> set:
    import socket
    out = set()
    try:
        host = socket.gethostname(); out.add(host.lower())
        fq = socket.getfqdn()
        if fq: out.add(fq.lower())
        for ip in socket.gethostbyname_ex(host)[2]:
            out.add(ip)
        for info in socket.getaddrinfo(host, None, socket.AF_INET):
            out.add(info[4][0])
    except OSError:
        pass
    return out

def local_addresses(timeout=3.0) -> set:
    """IPv4 adresy a mená tohto servera (pre povolené Host hlavičky a TLS certifikát).
    Zisťovanie môže pri štarte systému (ešte bez DNS) trvať dlho, preto má časový limit; po jeho uplynutí sa vráti, čo sa stihlo."""
    import threading
    box = set()
    def work():
        try: box.update(_local_addresses_raw())
        except Exception: pass
    t = threading.Thread(target=work, daemon=True); t.start(); t.join(timeout)
    return {x for x in set(box) if x and not x.startswith("169.254.") and x != "0.0.0.0"}

def load() -> dict:
    cfg = dict(DEFAULTS)
    p = data_dir() / "config.json"
    if p.exists():
        try:
            cfg.update(json.loads(p.read_text(encoding="utf-8-sig")))      # -sig: Poznámkový blok niekedy pridá BOM
        except json.JSONDecodeError as e:
            raise SystemExit(f"Súbor {p} nie je platný JSON (riadok {e.lineno}, stĺpec {e.colno}: {e.msg}). Opravte ho, "
                             f"typicky chýba alebo je navyše čiarka, alebo zmažte celý súbor (nastavenia sa vrátia na predvolené).")
    hosts = {h.lower() for h in cfg["allowed_hosts"]}
    hosts |= {cfg["server_name"].lower(), "localhost", "127.0.0.1"}
    if cfg.get("allow_local_addresses", True): hosts |= local_addresses()      # IP a meno samotného servera; vypnutie: "allow_local_addresses": false
    cfg["allowed_hosts"] = sorted(hosts)
    return cfg
