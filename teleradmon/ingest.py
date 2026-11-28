import hashlib, json, re, sqlite3, unicodedata
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from . import parsers, catalog

# T3C: odoslaná = od nás preč (SENT), uložená = k nám (RECV); ostatné fázy sa len zaznamenajú
DEFAULT_T3C_STAGE_MAP = {"SENT": "SENT", "STORED": "RECV"}

def get_setting(conn, key, default):
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(r[0]) if r else default

DEFAULT_EXCLUDED_MODALITIES = ["DOC", "SR", "Lekárske správy"]     # nie sú zobrazovacie vyšetrenia, zo štatistík modalít sa vynechávajú
DEFAULT_T3C_SENDERS = ["tatramed.sk"]                              # odosielateľ, podľa ktorého sa e-mail považuje za T3C

def excluded_modalities(conn):
    return {norm(m) for m in get_setting(conn, "excluded_modalities", DEFAULT_EXCLUDED_MODALITIES)}

def t3c_senders(conn):
    return [x.lower() for x in get_setting(conn, "t3c_senders", DEFAULT_T3C_SENDERS)]

AUTOREPLY = re.compile(r"\s*(automatick|automatic reply|autoreply|auto-reply|out of office|mimo kancel|undeliverable|delivery status|nedoru[cč]iteln|read:|prečítané)", re.I)

def norm(s):
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " " + re.sub(r"[^a-z0-9]+", " ", s).strip() + " "

def _own_aliases(conn, typ):
    return [(norm(r["alias"]), r["instance_id"]) for r in conn.execute(
        "SELECT a.alias, a.instance_id FROM instance_aliases a JOIN instances i ON i.id=a.instance_id "
        "WHERE i.active=1 AND i.own=1 AND i.type=?", (typ,)) if r["alias"].strip()]

def _resolve_own(text, aliases):
    """Naše pracovisko podľa najdlhšieho zhodného aliasu. Vráti (id|None, nejednoznačné?)."""
    t = norm(text); best, best_len, ids = None, 0, set()
    for a, iid in aliases:
        if a in t:
            if len(a) > best_len: best_len, ids = len(a), {iid}
            elif len(a) == best_len: ids.add(iid)
    return (ids.pop(), False) if len(ids) == 1 else (None, len(ids) > 1)

def _foreign_id(conn, typ):
    catalog.ensure_foreign(conn)
    return conn.execute("SELECT id FROM instances WHERE own=0 AND type=?", (typ,)).fetchone()[0]

def ingest(conn, raw: bytes, tz: str = "Europe/Bratislava", mailbox_instance_id=None) -> str:
    """Vráti 'event', 'ignored', 'unmatched' alebo 'duplicate'."""
    sha = hashlib.sha256(raw).hexdigest()
    if conn.execute("SELECT 1 FROM raw_mails WHERE sha256=?", (sha,)).fetchone():
        return "duplicate"
    msg = parsers.read_message(raw)
    if msg["message_id"] and conn.execute("SELECT 1 FROM raw_mails WHERE message_id=?", (msg["message_id"],)).fetchone():
        return "duplicate"
    received = msg["date"] or datetime.now(timezone.utc)
    if received.tzinfo is None:
        received = received.replace(tzinfo=timezone.utc)
    raw_id = conn.execute("INSERT INTO raw_mails(instance_id,message_id,sha256,received_at,subject,body,status,from_addr) VALUES(?,?,?,?,?,?,?,?)",
                          (mailbox_instance_id, msg["message_id"], sha, received.isoformat(), msg["subject"], msg["body"], "new", (msg.get("from") or "")[:300])).lastrowid

    return _process(conn, raw_id, sha, msg, received, tz)


def _process(conn, raw_id, sha, msg, received, tz):
    """Rozpozná e-mail a zapíše udalosti; vráti 'event' / 'ignored' / 'unmatched' / 'duplicate'."""
    def finish(status, reason=None):
        conn.execute("UPDATE raw_mails SET status=? WHERE id=?", (status, raw_id))
        if status == "unmatched":
            conn.execute("INSERT INTO unmatched(raw_id,reason,created_at) VALUES(?,?,?)", (raw_id, reason, datetime.now(timezone.utc).isoformat()))
        conn.commit()
        return status

    if AUTOREPLY.match(msg["subject"] or ""):
        return finish("ignored")                       # automatická odpoveď / doručenka – nie je notifikácia
    kind = parsers.detect_kind(msg, t3c_senders(conn))
    try:
        p = parsers.parse(kind, msg["subject"], msg["body"])
    except parsers.ParseError as e:
        return finish("unmatched", str(e))

    plan = []          # (instance_id, direction, protistrana)
    if kind == "T3C":
        direction = get_setting(conn, "t3c_stage_map", DEFAULT_T3C_STAGE_MAP).get(p["stage"])
        if direction is None:
            return finish("ignored")
        iid, amb = _resolve_own(p["institution"], _own_aliases(conn, "T3C"))
        if amb:
            return finish("unmatched", f"Inštitúcia '{p['institution']}' zodpovedá viacerým pracoviskám")
        plan.append((iid or _foreign_id(conn, "T3C"), direction, None if iid else p["institution"]))  # pri nasom pracovisku je institucia to iste pracovisko
    else:
        al = _own_aliases(conn, "EPACS")
        s_id, s_amb = _resolve_own(p["sender"], al); r_id, r_amb = _resolve_own(p["receiver"], al)
        if s_amb or r_amb:
            return finish("unmatched", "ePACS: strana zodpovedá viacerým pracoviskám")
        if s_id is None and r_id is None:
            return finish("unmatched", f"ePACS: ani odosielateľ, ani príjemca nie je naše pracovisko ({(p['sender'] or '').strip()} → {(p['receiver'] or '').strip()})")
        if s_id: plan.append((s_id, "SENT", (p["receiver"] or "").strip()))
        if r_id: plan.append((r_id, "RECV", (p["sender"] or "").strip()))     # medzi našimi pracoviskami = 2 udalosti

    day = received.astimezone(ZoneInfo(tz)).date().isoformat()
    n = 0
    for iid, direction, cp in plan:
        key = "|".join([str(iid), direction, p["study_uid"], p.get("transfer_start") or ""]) if p["study_uid"] else "|".join([str(iid), direction, sha])
        try:
            ec = conn.execute(
                "INSERT INTO events(instance_id,direction,notified_at,day,study_time,study_uid,patient_name,patient_rc,patient_birth_year,"
                "patient_sex,series,images,error,description,counterpart,raw_id,dedup_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (iid, direction, received.isoformat(), day, p["study_time"], p["study_uid"], p["patient_name"], p["patient_rc"],
                 p["patient_birth_year"], p["patient_sex"], p["series"], p["images"], p["error"], p["description"], cp, raw_id, key))
        except sqlite3.IntegrityError:
            continue
        for m in p["modalities"]:
            conn.execute("INSERT OR IGNORE INTO event_modalities(event_id,modality) VALUES(?,?)", (ec.lastrowid, m))
        n += 1
    conn.execute("UPDATE raw_mails SET instance_id=? WHERE id=?", (plan[0][0], raw_id))
    return finish("ok" if n else "duplicate") and ("event" if n else "duplicate")


def reprocess_unmatched(conn, tz: str = "Europe/Bratislava") -> dict:
    """Znova spracuje všetky nezaradené e-maily (po pridaní aliasu). Vráti počty výsledkov."""
    out = {"event": 0, "ignored": 0, "unmatched": 0, "duplicate": 0}
    rows = conn.execute("SELECT u.id AS uid, r.* FROM unmatched u JOIN raw_mails r ON r.id=u.raw_id WHERE u.resolved=0 ORDER BY u.id").fetchall()
    for r in rows:
        try:
            received = datetime.fromisoformat(r["received_at"])
        except ValueError:
            received = datetime.now(timezone.utc)
        conn.execute("DELETE FROM unmatched WHERE id=?", (r["uid"],))
        msg = {"subject": r["subject"] or "", "body": r["body"] or "", "from": r["from_addr"] or "", "message_id": r["message_id"], "date": received}
        res = _process(conn, r["id"], r["sha256"], msg, received, tz)
        out[res if res in out else "event"] += 1
    return out
