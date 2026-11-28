"""IMAP poller: jedna schránka na systém (ePACS / T3C). Pracovisko sa určuje z obsahu e-mailu, nie zo schránky."""
import imaplib, ssl, threading, logging
from . import tlsutil
from datetime import datetime, timezone, timedelta
from . import ingest, vault

log = logging.getLogger("teleradmon.imap")


def secret_key(mb_id):
    return f"mailbox-{mb_id}"


def _open(mb):
    pw = vault.get(secret_key(mb["id"]))
    if not (mb["host"] and mb["username"] and pw):
        raise RuntimeError("chýba server, používateľ alebo heslo")
    ctx = tlsutil.make_context(mb["tls_mode"], mb["ca_file"])
    if mb["security"] == "starttls":
        m = imaplib.IMAP4(mb["host"], mb["port"], timeout=30)
        try: m.starttls(ssl_context=ctx)
        except Exception:
            try: m.shutdown()
            except Exception: pass
            raise
    else:
        m = imaplib.IMAP4_SSL(mb["host"], mb["port"], ssl_context=ctx, timeout=30)
    try:
        m.login(mb["username"], pw)
    except Exception:
        try: m.logout()
        except Exception: pass
        raise
    return m


def test_mailbox(mb) -> dict:
    """Len číta: prihlási sa, otvorí priečinok (read-only) a spočíta správy. Nič nemení."""
    m = _open(mb)
    try:
        typ, data = m.select(mb["folder"], readonly=True)
        if typ != "OK":
            raise RuntimeError(f"priečinok „{mb['folder']}“ sa nedá otvoriť")
        return {"ok": True, "messages": int(data[0] or 0)}
    finally:
        try: m.logout()
        except Exception: pass


def poll_mailbox(conn, mb, archive_folder: str, tz: str) -> int:
    n = 0
    m = _open(mb)
    try:
        m.create(archive_folder)             # existujúci priečinok vráti NO – ignorujeme
        typ, _ = m.select(mb["folder"])
        if typ != "OK":
            raise RuntimeError(f"priečinok „{mb['folder']}“ sa nedá otvoriť")
        typ, data = m.uid("search", None, "ALL")
        for uid in (data[0].split() if data and data[0] else []):
            typ, parts = m.uid("fetch", uid, "(BODY.PEEK[])")
            raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
            if raw is None:
                continue
            try:
                ingest.ingest(conn, raw, tz)          # idempotentné (SHA-256 / Message-ID)
            except Exception:
                log.exception("e-mail %s sa nepodarilo spracovať – ostáva v schránke", uid)
                continue
            if m.uid("copy", uid, archive_folder)[0] == "OK":
                m.uid("store", uid, "+FLAGS", "(\\Deleted)")
            n += 1
        m.expunge()
    finally:
        try: m.logout()
        except Exception: pass
    return n


def poll_and_record(conn, mb, cfg) -> int:
    now = datetime.now(timezone.utc).isoformat()
    try:
        n = poll_mailbox(conn, mb, cfg["imap_archive_folder"], cfg["timezone"])
        conn.execute("UPDATE mailboxes SET last_ok=?, last_error=NULL, last_count=? WHERE id=?", (now, n, mb["id"]))
        conn.commit()
        return n
    except Exception as e:
        log.warning("IMAP %s: %s", mb["name"], e)
        conn.execute("UPDATE mailboxes SET last_error=? WHERE id=?", (f"{now[:16]} {str(e)[:200]}", mb["id"]))
        conn.commit()
        raise


def purge_personal(conn, days: int, today=None) -> dict:
    """Po uplynutí lehoty zmaže osobné údaje (meno, RČ, texty e-mailov). Štatistiky a rok narodenia/pohlavie ostávajú."""
    if not days or days <= 0:
        return {"events": 0, "mails": 0}
    today = today or datetime.now(timezone.utc).date()
    cutoff = (today - timedelta(days=days)).isoformat()
    e = conn.execute("UPDATE events SET patient_name=NULL, patient_rc=NULL WHERE day<? AND (patient_name IS NOT NULL OR patient_rc IS NOT NULL)", (cutoff,)).rowcount
    k = conn.execute("UPDATE raw_mails SET body='' WHERE received_at<? AND body!='' AND id NOT IN (SELECT raw_id FROM unmatched WHERE resolved=0)", (cutoff,)).rowcount
    conn.commit()
    return {"events": e, "mails": k}


def run_forever(open_conn, cfg, stop: threading.Event):
    conn = open_conn()
    last_purge = None
    while not stop.is_set():
        for mb in conn.execute("SELECT * FROM mailboxes WHERE active=1").fetchall():
            try: poll_and_record(conn, mb, cfg)
            except Exception: pass
        today = datetime.now(timezone.utc).date()
        if last_purge != today:
            try: log.info("retencia: %s", purge_personal(conn, int(cfg.get("retention_days") or 0)))
            except Exception: log.exception("retencia zlyhala")
            last_purge = today
        stop.wait(max(15, int(cfg["imap_poll_seconds"])))
