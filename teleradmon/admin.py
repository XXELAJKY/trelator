"""Správa pracovísk, aliasov a používateľov (Admin UI). Čisté funkcie nad spojením SQLite, vynucujú pravidlá na serveri."""
import re
from datetime import date
from . import security, rbac, ingest, parsers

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
def list_unmatched(conn):
    out = []
    for r in conn.execute("SELECT u.id, u.reason, u.created_at, r.subject, r.body, r.received_at FROM unmatched u "
                          "JOIN raw_mails r ON r.id=u.raw_id WHERE u.resolved=0 ORDER BY u.id DESC LIMIT 200"):
        kind, suggest = "EPACS", []
        msg = {"subject": r["subject"] or "", "body": r["body"] or "", "from": ""}
        try:
            kind = parsers.detect_kind(msg)
            p = parsers.parse(kind, msg["subject"], msg["body"])
            cands = [p.get("institution")] if kind == "T3C" else [p.get("receiver"), p.get("sender")]
            suggest = [str(c).strip() for c in cands if c and str(c).strip()]
        except Exception:
            pass
        out.append({"id": r["id"], "reason": r["reason"], "created_at": r["created_at"], "subject": r["subject"],
                    "received_at": r["received_at"], "type": kind, "suggest": suggest})
    return out


def dismiss_unmatched(conn, uid):
    cur = conn.execute("UPDATE unmatched SET resolved=1 WHERE id=? AND resolved=0", (int(uid),))
    if not cur.rowcount:
        raise AdminError("Záznam neexistuje", 404)
    conn.commit()


def assign_unmatched(conn, instance_id, alias, tz):
    """Pridá alias k nášmu pracovisku a znova spracuje všetky nezaradené e-maily."""
    add_alias(conn, instance_id, alias)
    return ingest.reprocess_unmatched(conn, tz)
