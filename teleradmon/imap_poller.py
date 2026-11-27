"""IMAP poller – každá inštancia má vlastnú schránku. (Netestované proti reálnemu serveru.)"""
import imaplib, os, ssl, threading, time, logging
from datetime import datetime, timezone
from . import ingest

log = logging.getLogger("teleradmon.imap")

def get_password(inst_id: int):
    """DPAPI/keyring v ostrej verzii; v dev režime premenná prostredia TELERADMON_IMAP_<id>."""
    try:
        import keyring
        v = keyring.get_password("TeleradMon-IMAP", str(inst_id))
        if v: return v
    except Exception:
        pass
    return os.environ.get(f"TELERADMON_IMAP_{inst_id}")

def poll_instance(conn, inst, archive_folder: str, tz: str) -> int:
    pw = get_password(inst["id"])
    if not (inst["imap_host"] and inst["imap_user"] and pw):
        raise RuntimeError("chýba IMAP host/používateľ/heslo")
    n = 0
    m = imaplib.IMAP4_SSL(inst["imap_host"], inst["imap_port"], ssl_context=ssl.create_default_context(), timeout=30)
    try:
        m.login(inst["imap_user"], pw)
        m.create(archive_folder)  # existujúci priečinok vráti NO – ignorujeme
        m.select("INBOX")
        typ, data = m.uid("search", None, "ALL")
        for uid in (data[0].split() if data and data[0] else []):
            typ, parts = m.uid("fetch", uid, "(BODY.PEEK[])")
            raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
            if raw is None: continue
            ingest.ingest(conn, raw, tz, inst["id"])      # idempotentné (SHA-256 / Message-ID)
            if m.uid("copy", uid, archive_folder)[0] == "OK":
                m.uid("store", uid, "+FLAGS", "(\\Deleted)")
            n += 1
        m.expunge()
    finally:
        try: m.logout()
        except Exception: pass
    return n

def run_forever(open_conn, cfg, stop: threading.Event):
    conn = open_conn()
    while not stop.is_set():
        for inst in conn.execute("SELECT * FROM instances WHERE active=1 AND imap_host!='' GROUP BY imap_host, imap_port, imap_user").fetchall():
            now = datetime.now(timezone.utc).isoformat()
            try:
                poll_instance(conn, inst, cfg["imap_archive_folder"], cfg["timezone"])
                conn.execute("UPDATE instances SET last_poll_ok=?, last_poll_error=NULL WHERE imap_host=? AND imap_user=?", (now, inst["imap_host"], inst["imap_user"]))
            except Exception as e:
                log.warning("IMAP %s: %s", inst["name"], e)
                conn.execute("UPDATE instances SET last_poll_error=? WHERE imap_host=? AND imap_user=?", (str(e)[:200], inst["imap_host"], inst["imap_user"]))
            conn.commit()
        stop.wait(cfg["imap_poll_seconds"])
