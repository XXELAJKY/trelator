"""Správa pracovísk, aliasov a používateľov (Admin UI). Čisté funkcie nad spojením SQLite, vynucujú pravidlá na serveri."""
import re, json
from datetime import date, datetime
from zoneinfo import ZoneInfo
from . import security, rbac, ingest, parsers, vault, imap_poller, tlsutil

PREFIX = {"EPACS": "ePACS ", "T3C": "T3C "}


class AdminError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.msg, self.code = msg, code


def _text(v, label, lo, hi):
    v = str(v or "").strip()
    if not (lo <= len(v) <= hi):
        raise AdminError(f"{label}: dĺžka {lo}–{hi} znakov")
    return v


# ---------------------------------------------------------------- pracoviská
def list_instances(conn):
    out = []
    rows = conn.execute("SELECT i.*, (SELECT COUNT(*) FROM events e WHERE e.instance_id=i.id) AS events FROM instances i "
                        "ORDER BY i.type, i.own DESC, i.name").fetchall()
    for r in rows:
        al = [{"id": a["id"], "alias": a["alias"]} for a in conn.execute(
            "SELECT id, alias FROM instance_aliases WHERE instance_id=? ORDER BY alias", (r["id"],))]
        out.append({"id": r["id"], "name": r["name"], "type": r["type"], "own": bool(r["own"]), "active": bool(r["active"]),
                    "since": r["since"], "events": r["events"], "aliases": al})
    return out


def export_catalog(conn):
    """Naše pracoviská s aliasmi vo formáte, ktorý prijíma import (záloha konfigurácie)."""
    from . import catalog
    out = {"EPACS": [], "T3C": []}
    for r in conn.execute("SELECT * FROM instances WHERE own=1 ORDER BY type, name"):
        pre = catalog._prefix(r["type"]); nm = r["name"][len(pre):] if r["name"].startswith(pre) else r["name"]
        out[r["type"]].append({"name": nm, "aliases": [a[0] for a in conn.execute("SELECT alias FROM instance_aliases WHERE instance_id=? ORDER BY alias", (r["id"],))]})
    return out


def import_catalog(conn, data):
    """Hromadné založenie pracovísk a aliasov (idempotentné). Vráti počty nových položiek."""
    from . import catalog
    if not isinstance(data, dict) or not (set(data) & {"EPACS", "T3C"}) or not set(data) <= {"EPACS", "T3C"}:
        raise AdminError("Neplatný formát: očakáva sa objekt s kľúčmi EPACS a T3C (zoznam pracovísk s názvom a aliasmi)")
    clean = {"EPACS": [], "T3C": []}; total = 0
    for typ in ("EPACS", "T3C"):
        items = data.get(typ) or []
        if not isinstance(items, list): raise AdminError(f"{typ}: očakáva sa zoznam")
        for w in items:
            total += 1
            if total > 500: raise AdminError("Najviac 500 pracovísk naraz")
            if not isinstance(w, dict): raise AdminError(f"{typ}: každé pracovisko musí byť objekt s názvom a aliasmi")
            name = _text(w.get("name"), "Názov pracoviska", 1, 100)
            al = w.get("aliases") or [name]
            if not isinstance(al, list) or len(al) > 50: raise AdminError(f"{name}: aliasy musia byť zoznam (najviac 50)")
            als = []
            for a in al:
                a = str(a).strip()
                if len(a) > 200: raise AdminError(f"{name}: alias je príliš dlhý")
                if a and a not in als: als.append(a)
            clean[typ].append({"name": name, "aliases": als})
    before_i = conn.execute("SELECT COUNT(*) FROM instances").fetchone()[0]; before_a = conn.execute("SELECT COUNT(*) FROM instance_aliases").fetchone()[0]
    catalog.seed_catalog(conn, clean)
    return {"workplaces": conn.execute("SELECT COUNT(*) FROM instances").fetchone()[0] - before_i,
            "aliases": conn.execute("SELECT COUNT(*) FROM instance_aliases").fetchone()[0] - before_a}


def _get_instance(conn, iid):
    r = conn.execute("SELECT * FROM instances WHERE id=?", (iid,)).fetchone()
    if not r:
        raise AdminError("Pracovisko neexistuje", 404)
    return r


def save_instance(conn, d):
    since = str(d.get("since") or "2000-01-01").strip()
    try:
        date.fromisoformat(since)
    except ValueError:
        raise AdminError("Dátum 'od' musí byť v tvare RRRR-MM-DD")
    active = 1 if d.get("active", True) else 0
    if d.get("id"):
        r = _get_instance(conn, int(d["id"]))
        if not r["own"]:
            conn.execute("UPDATE instances SET since=? WHERE id=?", (since, r["id"]))       # cudzie: nemenné okrem dátumu
            conn.commit()
            return r["id"]
        name = _text(d.get("name"), "Názov", 1, 100)
        if not name.lower().startswith(PREFIX[r["type"]].lower()):
            name = PREFIX[r["type"]] + name
        _unique_name(conn, name, r["id"])
        conn.execute("UPDATE instances SET name=?, since=?, active=? WHERE id=?", (name, since, active, r["id"]))
        conn.commit()
        return r["id"]
    typ = str(d.get("type") or "")
    if typ not in PREFIX:
        raise AdminError("Systém musí byť EPACS alebo T3C")
    name = _text(d.get("name"), "Názov", 1, 100)
    if not name.lower().startswith(PREFIX[typ].lower()):
        name = PREFIX[typ] + name
    _unique_name(conn, name, None)
    cur = conn.execute("INSERT INTO instances(name,type,own,since,active) VALUES(?,?,1,?,?)", (name, typ, since, active))
    conn.commit()
    return cur.lastrowid


def _unique_name(conn, name, own_id):
    r = conn.execute("SELECT id FROM instances WHERE name=? COLLATE NOCASE", (name,)).fetchone()
    if r and r["id"] != own_id:
        raise AdminError("Pracovisko s týmto názvom už existuje", 409)


def delete_instance(conn, iid):
    r = _get_instance(conn, iid)
    if not r["own"]:
        raise AdminError("Pracovisko „cudzie“ sa nedá zmazať", 409)
    if conn.execute("SELECT COUNT(*) FROM events WHERE instance_id=?", (iid,)).fetchone()[0]:
        raise AdminError("Pracovisko má históriu udalostí – zmazať sa nedá, vypnite ho (neaktívne)", 409)
    conn.execute("DELETE FROM instances WHERE id=?", (iid,))
    conn.commit()


def add_alias(conn, instance_id, alias):
    r = _get_instance(conn, int(instance_id))
    if not r["own"]:
        raise AdminError("Aliasy sa pridávajú len našim pracoviskám", 409)
    alias = _text(alias, "Alias", 2, 200)
    n = ingest.norm(alias)
    if len(n.strip()) < 2:
        raise AdminError("Alias musí obsahovať písmená alebo číslice")
    for a in conn.execute("SELECT a.alias, i.name, i.id FROM instance_aliases a JOIN instances i ON i.id=a.instance_id "
                          "WHERE i.type=? AND i.own=1", (r["type"],)):
        if ingest.norm(a["alias"]) == n:
            raise AdminError(f"Rovnaký alias už má pracovisko „{a['name']}“", 409)
    cur = conn.execute("INSERT INTO instance_aliases(instance_id,alias) VALUES(?,?)", (r["id"], alias))
    conn.commit()
    return cur.lastrowid


def remove_alias(conn, alias_id):
    cur = conn.execute("DELETE FROM instance_aliases WHERE id=?", (int(alias_id),))
    if not cur.rowcount:
        raise AdminError("Alias neexistuje", 404)
    conn.commit()


# ---------------------------------------------------------------- používatelia
USERNAME = re.compile(r"^[A-Za-z0-9._@-]{2,64}$")


def list_users(conn):
    out = []
    for u in conn.execute("SELECT * FROM users ORDER BY username"):
        sv = [r[0] for r in conn.execute("SELECT instance_id FROM user_services WHERE user_id=? ORDER BY instance_id", (u["id"],))]
        out.append({"id": u["id"], "username": u["username"], "display": u["display"], "role": u["role"],
                    "active": bool(u["active"]), "source": u["source"], "services": sv})
    return out


def _admins_left(conn, excluding=None):
    q = "SELECT COUNT(*) FROM users WHERE role='admin' AND active=1" + (" AND id<>?" if excluding else "")
    return conn.execute(q, (excluding,) if excluding else ()).fetchone()[0]


def save_user(conn, d, actor_id):
    role = str(d.get("role") or "")
    if role not in rbac.ROLES:
        raise AdminError("Neplatná rola")
    display = str(d.get("display") or "").strip()[:100]
    active = 1 if d.get("active", True) else 0
    pw = d.get("password") or ""
    if pw and len(pw) < 8:
        raise AdminError("Heslo musí mať aspoň 8 znakov")
    services = []
    if role == "recepcia":
        ids = {int(x) for x in (d.get("services") or [])}
        ok = {r[0] for r in conn.execute("SELECT id FROM instances WHERE own=1")}
        if ids - ok:
            raise AdminError("Neplatné pracovisko v zozname služieb")
        services = sorted(ids)
    if d.get("id"):
        uid = int(d["id"])
        u = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not u:
            raise AdminError("Používateľ neexistuje", 404)
        if uid == actor_id and (not active or role != u["role"]):
            raise AdminError("Vlastný účet nemožno vypnúť ani zmeniť mu rolu", 409)
        if u["role"] == "admin" and (role != "admin" or not active) and _admins_left(conn, excluding=uid) < 1:
            raise AdminError("Musí zostať aspoň jeden aktívny administrátor", 409)
        if u["source"] == "ldap" and role != u["role"]:
            raise AdminError("Rolu LDAP účtu určuje skupina v adresári, tu sa nemení", 409)
        if u["source"] != "local" and pw:
            raise AdminError("Heslo externého (LDAP) účtu sa tu nemení", 409)
        conn.execute("UPDATE users SET display=?, role=?, active=? WHERE id=?", (display or u["username"], role, active, uid))
        if pw:
            conn.execute("UPDATE users SET pass_hash=? WHERE id=?", (security.hash_password(pw), uid))
        if pw or not active:
            conn.execute("DELETE FROM sessions WHERE user_id=?", (uid,))              # odhlási aktívne relácie
    else:
        username = str(d.get("username") or "").strip()
        if not USERNAME.match(username):
            raise AdminError("Meno: 2–64 znakov (písmená, číslice, . _ @ -)")
        if not pw:
            raise AdminError("Heslo musí mať aspoň 8 znakov")
        if conn.execute("SELECT 1 FROM users WHERE username=? COLLATE NOCASE", (username,)).fetchone():
            raise AdminError("Používateľ s týmto menom už existuje", 409)
        uid = conn.execute("INSERT INTO users(username,display,pass_hash,role,active) VALUES(?,?,?,?,?)",
                           (username, display or username, security.hash_password(pw), role, active)).lastrowid
    conn.execute("DELETE FROM user_services WHERE user_id=?", (uid,))
    for s in services:
        conn.execute("INSERT INTO user_services(user_id,instance_id) VALUES(?,?)", (uid, s))
    conn.commit()
    return uid


# ---------------------------------------------------------------- nezaradené e-maily
def _is_junk(reason):
    """Chyba rozpoznania formátu (e-mail nie je notifikácia) – na rozdiel od „pracovisko nie je v zozname“."""
    return str(reason or "").startswith(("ePACS: chýba pole", "T3C: predmet", "ePACS: chýba", "T3C: chýba"))


def list_unmatched(conn):
    out = []
    for r in conn.execute("SELECT u.id, u.reason, u.created_at, r.subject, r.body, r.received_at, r.from_addr FROM unmatched u "
                          "JOIN raw_mails r ON r.id=u.raw_id WHERE u.resolved=0 ORDER BY u.id DESC LIMIT 200"):
        kind, suggest, sender, receiver, institution = "EPACS", [], "", "", ""
        msg = {"subject": r["subject"] or "", "body": r["body"] or "", "from": ""}
        try:
            kind = parsers.detect_kind(msg, ingest.t3c_senders(conn))
            p = parsers.parse(kind, msg["subject"], msg["body"])
            cands = [p.get("institution")] if kind == "T3C" else [p.get("receiver"), p.get("sender")]
            suggest = [str(c).strip() for c in cands if c and str(c).strip()]
            sender, receiver, institution = (str(p.get("sender") or "").strip(), str(p.get("receiver") or "").strip(), str(p.get("institution") or "").strip())
        except Exception:
            pass
        out.append({"id": r["id"], "reason": r["reason"], "created_at": r["created_at"], "subject": r["subject"],
                    "received_at": r["received_at"], "type": kind, "suggest": suggest,
                    "sender": sender, "receiver": receiver, "institution": institution,
                    "from": r["from_addr"], "category": "junk" if _is_junk(r["reason"]) else "workplace"})
    return out


def unmatched_detail(conn, uid):
    r = conn.execute("SELECT u.id, u.reason, r.subject, r.body, r.received_at, r.from_addr FROM unmatched u JOIN raw_mails r ON r.id=u.raw_id WHERE u.id=?", (int(uid),)).fetchone()
    if not r:
        raise AdminError("Záznam neexistuje", 404)
    body = r["body"] or ""
    return {"id": r["id"], "reason": r["reason"], "subject": r["subject"], "from": r["from_addr"], "received_at": r["received_at"],
            "body": body[:20000], "truncated": len(body) > 20000}


def dismiss_junk(conn):
    """Zahodí všetky nezaradené e-maily, ktoré nie sú notifikácie (nezhodný formát)."""
    n = 0
    for r in conn.execute("SELECT id, reason FROM unmatched WHERE resolved=0").fetchall():
        if _is_junk(r["reason"]):
            conn.execute("UPDATE unmatched SET resolved=1 WHERE id=?", (r["id"],)); n += 1
    conn.commit()
    return {"dismissed": n}


def dismiss_unmatched(conn, uid):
    cur = conn.execute("UPDATE unmatched SET resolved=1 WHERE id=? AND resolved=0", (int(uid),))
    if not cur.rowcount:
        raise AdminError("Záznam neexistuje", 404)
    conn.commit()


def assign_unmatched(conn, instance_id, alias, tz):
    """Pridá alias k nášmu pracovisku a znova spracuje všetky nezaradené e-maily."""
    add_alias(conn, instance_id, alias)
    return ingest.reprocess_unmatched(conn, tz)


# ---------------------------------------------------------------- poštové schránky
def _mb_key(mid):
    return imap_poller.secret_key(mid)


def list_mailboxes(conn):
    out = []
    for r in conn.execute("SELECT * FROM mailboxes ORDER BY system, name"):
        out.append({"id": r["id"], "name": r["name"], "system": r["system"], "host": r["host"], "port": r["port"],
                    "username": r["username"], "folder": r["folder"], "active": bool(r["active"]),
                    "mode": r["mode"], "since": r["since"], "security": r["security"], "tls_mode": r["tls_mode"], "ca_file": r["ca_file"], "has_password": vault.has(_mb_key(r["id"])), "last_ok": r["last_ok"], "last_error": r["last_error"],
                    "last_count": r["last_count"]})
    return out


def save_mailbox(conn, d):
    name = _text(d.get("name"), "Názov", 1, 100)
    system = str(d.get("system") or "")
    if system not in PREFIX:
        raise AdminError("Systém musí byť EPACS alebo T3C")
    host = _text(d.get("host"), "Server", 3, 253)
    if re.search(r"[\s/]", host):
        raise AdminError("Server: zadajte len názov (napr. imap.example.com)")
    try:
        port = int(d.get("port") or 993)
    except (TypeError, ValueError):
        raise AdminError("Port musí byť číslo")
    if not 1 <= port <= 65535:
        raise AdminError("Port musí byť 1–65535")
    user = _text(d.get("username"), "Používateľ", 1, 200)
    folder = _text(d.get("folder") or "INBOX", "Priečinok", 1, 100)
    active = 1 if d.get("active", True) else 0
    security_ = str(d.get("security") or "ssl")
    if security_ not in ("ssl", "starttls"): raise AdminError("Zabezpečenie musí byť ssl alebo starttls")
    try: tls_mode, ca_file = tlsutil.check(d.get("tls_mode"), d.get("ca_file"))
    except tlsutil.TlsError as e: raise AdminError(str(e))
    mode = str(d.get("mode") or "readonly")
    if mode not in ("readonly", "archive"): raise AdminError("Režim musí byť readonly alebo archive")
    since = str(d.get("since") or "").strip()
    if since:
        try: datetime.strptime(since, "%Y-%m-%d")
        except ValueError: raise AdminError("Čítať od dátumu: použite tvar RRRR-MM-DD")
    pw = d.get("password") or ""
    dup = conn.execute("SELECT id FROM mailboxes WHERE name=? COLLATE NOCASE", (name,)).fetchone()
    if d.get("id"):
        mid = int(d["id"])
        if not conn.execute("SELECT 1 FROM mailboxes WHERE id=?", (mid,)).fetchone():
            raise AdminError("Schránka neexistuje", 404)
        if dup and dup["id"] != mid:
            raise AdminError("Schránka s týmto názvom už existuje", 409)
        old = conn.execute("SELECT folder, since FROM mailboxes WHERE id=?", (mid,)).fetchone()
        if old["folder"] != folder or old["since"] != since:
            conn.execute("UPDATE mailboxes SET last_uid=0, uidvalidity=0 WHERE id=?", (mid,))     # iný priečinok/dátum = čítať odznova
        conn.execute("UPDATE mailboxes SET name=?, system=?, host=?, port=?, username=?, folder=?, active=?, security=?, tls_mode=?, ca_file=?, mode=?, since=? WHERE id=?",
                     (name, system, host, port, user, folder, active, security_, tls_mode, ca_file, mode, since, mid))
    else:
        if dup:
            raise AdminError("Schránka s týmto názvom už existuje", 409)
        mid = conn.execute("INSERT INTO mailboxes(name,system,host,port,username,folder,active,security,tls_mode,ca_file,mode,since) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           (name, system, host, port, user, folder, active, security_, tls_mode, ca_file, mode, since)).lastrowid
    conn.commit()
    if pw:
        try:
            vault.put(_mb_key(mid), pw)
        except vault.VaultError as e:
            raise AdminError(str(e), 500)
    return mid


def delete_mailbox(conn, mid):
    if not conn.execute("DELETE FROM mailboxes WHERE id=?", (int(mid),)).rowcount:
        raise AdminError("Schránka neexistuje", 404)
    conn.commit()
    vault.remove(_mb_key(int(mid)))


def _mailbox(conn, mid):
    r = conn.execute("SELECT * FROM mailboxes WHERE id=?", (int(mid),)).fetchone()
    if not r:
        raise AdminError("Schránka neexistuje", 404)
    return r


def test_mailbox(conn, mid):
    mb = _mailbox(conn, mid)
    try:
        return imap_poller.test_mailbox(mb)
    except Exception as e:
        return {"ok": False, "error": str(e)[:300] or type(e).__name__}


def poll_now(open_conn, cfg, mid):
    c = open_conn()
    try:
        mb = _mailbox(c, mid)
        try:
            return {"ok": True, "processed": imap_poller.poll_and_record(c, mb, cfg)}
        except Exception as e:
            return {"ok": False, "error": str(e)[:300] or type(e).__name__}
    finally:
        c.close()


# ---------------------------------------------------------------- všeobecné nastavenia + mapovanie fáz T3C
T3C_STAGES = ("CREATED", "AVAILABLE", "SENT", "STORED", "DOWNLOADED")
GENERAL_KEYS = ("timezone", "imap_poll_seconds", "imap_archive_folder", "retention_days")


def apply_general(conn, cfg):
    """Pri štarte prekryje config hodnotami uloženými v DB."""
    for k in GENERAL_KEYS:
        v = ingest.get_setting(conn, k, None)
        if v is not None:
            cfg[k] = v


def get_settings(conn, cfg):
    m = ingest.get_setting(conn, "t3c_stage_map", ingest.DEFAULT_T3C_STAGE_MAP)
    return {"general": {k: cfg[k] for k in GENERAL_KEYS}, "t3c_map": {s: m.get(s, "") for s in T3C_STAGES}, "stages": list(T3C_STAGES),
            "excluded_modalities": ingest.get_setting(conn, "excluded_modalities", ingest.DEFAULT_EXCLUDED_MODALITIES),
            "t3c_senders": ingest.get_setting(conn, "t3c_senders", ingest.DEFAULT_T3C_SENDERS)}


def _put_setting(conn, key, value):
    conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))


def save_settings(conn, cfg, d):
    g = d.get("general") or {}
    new = {}
    if "timezone" in g:
        tz = str(g["timezone"]).strip()
        try:
            ZoneInfo(tz)
        except Exception:
            raise AdminError("Neznáma časová zóna (napr. Europe/Bratislava)")
        new["timezone"] = tz
    if "imap_poll_seconds" in g:
        v = int(g["imap_poll_seconds"])
        if not 15 <= v <= 3600:
            raise AdminError("Interval kontroly schránky: 15–3600 s")
        new["imap_poll_seconds"] = v
    if "imap_archive_folder" in g:
        new["imap_archive_folder"] = _text(g["imap_archive_folder"], "Archívny priečinok", 1, 100)
    if "retention_days" in g:
        v = int(g["retention_days"])
        if not (v == 0 or 30 <= v <= 3650):
            raise AdminError("Uchovávanie osobných údajov: 0 (nemazať) alebo 30–3650 dní")
        new["retention_days"] = v
    mp = d.get("t3c_map")
    if mp is not None:
        clean = {}
        for s, v in mp.items():
            if s not in T3C_STAGES or v not in ("", "SENT", "RECV"):
                raise AdminError("Neplatné mapovanie fáz T3C")
            if v:
                clean[s] = v
        _put_setting(conn, "t3c_stage_map", clean)
    for key, label, lo in (("excluded_modalities", "Vynechané modality", 0), ("t3c_senders", "Odosielatelia T3C", 1)):
        if key in d:
            raw = d[key]
            if isinstance(raw, str): raw = raw.split(",")
            vals = []
            for x in raw:
                x = str(x).strip()
                if x and x.lower() not in [v.lower() for v in vals]: vals.append(x)
            if len(vals) > 50 or any(len(x) > 80 for x in vals): raise AdminError(f"{label}: najviac 50 položiek po 80 znakov")
            if len(vals) < lo: raise AdminError(f"{label}: zadajte aspoň jednu položku")
            _put_setting(conn, key, vals)
    for k, v in new.items():
        _put_setting(conn, k, v)
        cfg[k] = v
    conn.commit()


# ---------------------------------------------------------------- testovací parser (nič sa nezapisuje)
def _dry_copy(conn):
    """Kópia len konfigurácie (pracoviská, aliasy, nastavenia) v pamäti – spracovanie na nej nemení ostrú databázu."""
    from . import db
    mem = db.connect(":memory:")
    for t in ("instances", "instance_aliases", "settings"):
        rows = conn.execute(f"SELECT * FROM {t}").fetchall()
        if rows:
            cols = rows[0].keys()
            mem.executemany(f"INSERT INTO {t}({','.join(cols)}) VALUES({','.join('?' * len(cols))})", [tuple(r) for r in rows])
    mem.commit()
    return mem


def parser_test(conn, d, tz):
    text = str(d.get("text") or "")
    subject = str(d.get("subject") or "").strip()
    if not text.strip():
        raise AdminError("Vložte text e-mailu")
    if len(text) > 200_000:
        raise AdminError("Text je príliš dlhý")
    if subject:
        raw = f"From: test@example.invalid\nSubject: {subject}\nMessage-ID: <parser-test>\nContent-Type: text/plain; charset=utf-8\n\n{text}".encode("utf-8")
    else:
        raw = text.replace("\r\n", "\n").encode("utf-8")
        if not re.search(rb"^Subject:", raw, re.M | re.I):
            raise AdminError("Chýba predmet – vyplňte pole Predmet alebo vložte celý e-mail aj s hlavičkami (Subject: …)")
    msg = parsers.read_message(raw)
    out = {"subject": msg["subject"], "kind": parsers.detect_kind(msg, ingest.t3c_senders(conn)), "parsed": None, "result": None, "reason": None, "events": []}
    try:
        p = parsers.parse(out["kind"], msg["subject"], msg["body"])
        out["parsed"] = {k: (v if not isinstance(v, (list, tuple, set)) else list(v)) for k, v in p.items()}
    except parsers.ParseError as e:
        out["result"], out["reason"] = "parse_error", str(e)
        return out
    mem = _dry_copy(conn)
    try:
        out["result"] = ingest.ingest(mem, raw, tz)
        u = mem.execute("SELECT reason FROM unmatched ORDER BY id DESC LIMIT 1").fetchone()
        out["reason"] = u["reason"] if u else None
        for e in mem.execute("SELECT i.name, e.direction, e.counterpart FROM events e JOIN instances i ON i.id=e.instance_id ORDER BY e.id"):
            out["events"].append({"workplace": e["name"], "direction": e["direction"], "counterpart": e["counterpart"]})
    finally:
        mem.close()
    return out
