"""Zálohy databázy (sqlite online backup) a správa TLS certifikátu.

Záloha sa robí cez sqlite3 backup API, takže je konzistentná aj počas prevádzky. Po zápise sa skontroluje
(PRAGMA integrity_check) a staré zálohy sa mažú podľa počtu. Nastavenia sú v tabuľke settings (kľúč "backup")."""
import json, logging, re, sqlite3, datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo
from . import config, ingest

log = logging.getLogger("teleradmon.backup")
DEFAULT = {"enabled": True, "time": "02:15", "keep": 14, "dir": ""}
NAME = re.compile(r"^telerad-\d{8}-\d{6}\.db$")


class BackupError(Exception):
    def __init__(self, msg, code=400): super().__init__(msg); self.code = code


def get_config(conn):
    c = dict(DEFAULT); c.update(ingest.get_setting(conn, "backup", {}) or {}); return c


def save_config(conn, d):
    from . import admin
    cur = get_config(conn); new = dict(cur)
    if "enabled" in d: new["enabled"] = bool(d["enabled"])
    if "time" in d:
        t = str(d["time"]).strip()
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t): raise BackupError("Čas zálohy: HH:MM")
        new["time"] = t
    if "keep" in d:
        k = int(d["keep"])
        if not 1 <= k <= 365: raise BackupError("Počet uchovávaných záloh: 1–365")
        new["keep"] = k
    if "dir" in d:
        p = str(d["dir"]).strip()
        if p:
            try: Path(p).mkdir(parents=True, exist_ok=True)
            except OSError as e: raise BackupError(f"Priečinok sa nedá použiť: {e}")
        new["dir"] = p
    admin._put_setting(conn, "backup", new); conn.commit(); return new


def folder(cfg):
    p = Path(cfg["dir"]) if cfg.get("dir") else config.data_dir() / "backups"
    p.mkdir(parents=True, exist_ok=True); return p


def list_backups(conn):
    d = folder(get_config(conn))
    out = [{"name": f.name, "size": f.stat().st_size, "mtime": dt.datetime.fromtimestamp(f.stat().st_mtime, dt.timezone.utc).isoformat()}
           for f in d.iterdir() if NAME.match(f.name)]
    return sorted(out, key=lambda x: x["name"], reverse=True)


def run(conn, tz="Europe/Bratislava"):
    """Spraví zálohu a vráti jej meno. Pri chybe súbor zmaže a vyhodí BackupError."""
    cfg = get_config(conn); d = folder(cfg)
    name = "telerad-" + dt.datetime.now(ZoneInfo(tz)).strftime("%Y%m%d-%H%M%S") + ".db"
    target = d / name; tmp = d / (name + ".part")
    dst = sqlite3.connect(str(tmp))
    try:
        conn.backup(dst)
        res = dst.execute("PRAGMA integrity_check").fetchone()[0]
        if res != "ok": raise BackupError("Kontrola integrity zálohy zlyhala: " + str(res), 500)
        dst.close(); tmp.replace(target)
    except BackupError: raise
    except Exception as e: raise BackupError(f"Záloha zlyhala: {e}", 500)
    finally:
        try: dst.close()
        except Exception: pass
        if tmp.exists():
            try: tmp.unlink()
            except OSError: pass
    for old in list_backups(conn)[cfg["keep"]:]:
        try: (d / old["name"]).unlink()
        except OSError: log.warning("nepodarilo sa zmazať starú zálohu %s", old["name"])
    ingest_state(conn, {"ok": True, "name": name, "at": dt.datetime.now(dt.timezone.utc).isoformat()})
    log.info("záloha %s", name); return name


def ingest_state(conn, st):
    from . import admin
    admin._put_setting(conn, "backup_state", st); conn.commit()


def state(conn): return ingest.get_setting(conn, "backup_state", None)


def tick(conn, tz):
    cfg = get_config(conn)
    if not cfg["enabled"]: return
    now = dt.datetime.now(ZoneInfo(tz))
    if now.strftime("%H:%M") < cfg["time"]: return
    st = state(conn) or {}
    today = now.strftime("%Y-%m-%d")
    if st.get("day") == today: return
    tried = st.get("tried")
    if tried and (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(tried)).total_seconds() < 600: return   # po chybe znova najskôr o 10 min
    try:
        run(conn, tz); ingest_state(conn, {**state(conn), "day": today})
    except Exception as e:
        log.exception("plánovaná záloha")
        ingest_state(conn, {"ok": False, "error": str(e), "at": dt.datetime.now(dt.timezone.utc).isoformat(),
                            "day": st.get("day"), "tried": dt.datetime.now(dt.timezone.utc).isoformat()})


def run_forever(open_conn, cfg, stop):
    conn = open_conn()
    while not stop.is_set():
        try: tick(conn, cfg["timezone"])
        except Exception: log.exception("plánovač záloh")
        stop.wait(30)


def restore_instructions(): return "Zastavte službu, súbor zálohy skopírujte ako telerad.db do dátového priečinka (staré telerad.db-wal a -shm zmažte) a službu spustite."


# ----- TLS -----
def tls_dir(): d = config.data_dir() / "tls"; d.mkdir(parents=True, exist_ok=True); return d


def make_cert(names, days=825, force=False):
    """Samopodpísaný certifikát s SAN pre zadané mená/IP. Vráti (cert, key)."""
    import ipaddress
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    d = tls_dir(); cert_p, key_p = d / "cert.pem", d / "key.pem"
    if cert_p.exists() and not force: raise BackupError(f"Certifikát už existuje ({cert_p}); použite --force na prepísanie", 409)
    names = [n.strip() for n in names if n.strip()]
    if not names: raise BackupError("Zadajte aspoň jedno meno servera")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    san = []
    for n in names:
        try: san.append(x509.IPAddress(ipaddress.ip_address(n)))
        except ValueError: san.append(x509.DNSName(n))
    sub = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0])])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(sub).issuer_name(sub).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=days))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256()))
    cert_p.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_p.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    try: key_p.chmod(0o600)
    except OSError: pass
    return str(cert_p), str(key_p)


def cert_paths(cfg):
    """Konfigurovaný certifikát, inak data/tls/cert.pem + key.pem ak existujú."""
    if cfg.get("tls_cert"): return cfg["tls_cert"], cfg.get("tls_key") or cfg["tls_cert"]
    d = config.data_dir() / "tls"
    if (d / "cert.pem").exists() and (d / "key.pem").exists(): return str(d / "cert.pem"), str(d / "key.pem")
    return "", ""


def cert_info(cfg):
    cp, kp = cert_paths(cfg)
    if not cp: return {"enabled": False}
    try:
        from cryptography import x509
        c = x509.load_pem_x509_certificate(Path(cp).read_bytes())
        end = c.not_valid_after_utc
        try: names = c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)
        except Exception: names = []
        return {"enabled": True, "path": cp, "subject": c.subject.rfc4514_string(), "names": names, "expires": end.isoformat(),
                "days_left": (end - dt.datetime.now(dt.timezone.utc)).days, "self_signed": c.issuer == c.subject}
    except Exception as e:
        return {"enabled": True, "path": cp, "error": str(e)}
