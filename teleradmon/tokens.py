"""API tokeny (REST + RSS). V databáze je len SHA-256 hash; samotný token sa zobrazí raz pri vytvorení."""
import secrets
from datetime import datetime, timezone, timedelta
from email.utils import format_datetime
from xml.sax.saxutils import escape
from . import security, stats

KINDS = ("api", "rss")
ROLES = ("admin", "marketing")
MAX_TOKENS = 50


class TokenError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.msg, self.code = msg, code


def _now():
    return datetime.now(timezone.utc)


def create(conn, name, kind, role, days=None):
    name = str(name or "").strip()
    if not 1 <= len(name) <= 100:
        raise TokenError("Názov: 1–100 znakov")
    if kind not in KINDS:
        raise TokenError("Typ musí byť api alebo rss")
    if role not in ROLES:
        raise TokenError("Rola tokenu musí byť admin alebo marketing")
    if conn.execute("SELECT COUNT(*) FROM api_tokens").fetchone()[0] >= MAX_TOKENS:
        raise TokenError("Dosiahnutý maximálny počet tokenov", 409)
    exp = None
    if days not in (None, "", 0):
        days = int(days)
        if not 1 <= days <= 3650:
            raise TokenError("Platnosť: 1–3650 dní (prázdne = bez expirácie)")
        exp = (_now() + timedelta(days=days)).isoformat()
    token = "tm_" + secrets.token_urlsafe(32)
    cur = conn.execute("INSERT INTO api_tokens(name,token_hash,kind,created_at,role,prefix,expires) VALUES(?,?,?,?,?,?,?)",
                       (name, security._th(token), kind, _now().isoformat(), role, token[:7], exp))
    conn.commit()
    return cur.lastrowid, token


def list_tokens(conn):
    now = _now().isoformat()
    return [{"id": r["id"], "name": r["name"], "kind": r["kind"], "role": r["role"], "prefix": r["prefix"], "created_at": r["created_at"],
             "expires": r["expires"], "expired": bool(r["expires"] and r["expires"] < now), "last_used": r["last_used"]}
            for r in conn.execute("SELECT * FROM api_tokens ORDER BY id DESC")]


def revoke(conn, tid):
    if not conn.execute("DELETE FROM api_tokens WHERE id=?", (int(tid),)).rowcount:
        raise TokenError("Token neexistuje", 404)
    conn.commit()


def authenticate(conn, plain, kind):
    """Vráti pseudo-používateľa (rola tokenu) alebo None."""
    if not plain or len(plain) > 200:
        return None
    r = conn.execute("SELECT * FROM api_tokens WHERE token_hash=? AND kind=?", (security._th(plain), kind)).fetchone()
    if not r or (r["expires"] and r["expires"] < _now().isoformat()):
        return None
    conn.execute("UPDATE api_tokens SET last_used=? WHERE id=?", (_now().isoformat(), r["id"]))
    conn.commit()
    return {"id": 0, "username": "token:" + r["name"], "display": r["name"], "role": r["role"]}


def list_workplaces(conn):
    return [{"id": r["id"], "name": r["name"], "type": r["type"], "own": bool(r["own"]), "since": r["since"]}
            for r in conn.execute("SELECT * FROM instances WHERE active=1 ORDER BY type, own DESC, name")]


def rss(conn, user, base_url, tz):
    """RSS 2.0: denný súhrn za včerajšok, nezaradené e-maily a chyby prenosu za 7 dní. Bez osobných údajov pacientov."""
    items = []
    k = stats.overview(conn, user, "yesterday", "ALL", False, None, None, tz)
    d = k["range"].get("from") or ""
    ki = k["kpi"]
    items.append((f"summary-{d}", f"Súhrn za {d}: odoslané {ki['sent']['total']}, prijaté {ki['recv']['total']}",
                  f"ePACS odoslané {ki['sent']['epacs']}, T3C odoslané {ki['sent']['t3c']}; ePACS prijaté {ki['recv']['epacs']}, T3C prijaté {ki['recv']['t3c']}; "
                  f"chyby prenosu: {ki['errors']}.", datetime.fromisoformat(d + "T06:00:00+00:00") if d else _now()))
    for r in conn.execute("SELECT u.id, u.reason, u.created_at, m.subject FROM unmatched u JOIN raw_mails m ON m.id=u.raw_id "
                          "WHERE u.resolved=0 ORDER BY u.id DESC LIMIT 20"):
        items.append((f"unmatched-{r['id']}", f"Nezaradené: {r['subject']}", r["reason"] or "", _parse(r["created_at"])))
    cutoff = (_now().date() - timedelta(days=7)).isoformat()
    for r in conn.execute("SELECT e.id, e.day, e.direction, e.notified_at, i.name FROM events e JOIN instances i ON i.id=e.instance_id "
                          "WHERE e.error=1 AND e.day>=? ORDER BY e.id DESC LIMIT 50", (cutoff,)):
        items.append((f"error-{r['id']}", f"Chyba prenosu: {r['name']} ({r['day']})",
                      "Smer: " + ("odoslané" if r["direction"] == "SENT" else "prijaté"), _parse(r["notified_at"])))
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<rss version="2.0"><channel>', "<title>Telerádiológia Monitor</title>",
           f"<link>{escape(base_url)}</link>", "<description>Súhrny, nezaradené e-maily a chyby prenosu</description>", "<language>sk</language>"]
    for guid, title, desc, dt in items:
        out.append(f"<item><title>{escape(title)}</title><description>{escape(desc)}</description><link>{escape(base_url)}</link>"
                   f'<guid isPermaLink="false">{escape(guid)}</guid><pubDate>{format_datetime(dt)}</pubDate></item>')
    out.append("</channel></rss>")
    return "\n".join(out).encode("utf-8")


def _parse(s):
    try:
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return _now()
