"""Ranný e-mailový report: zostavenie (HTML + text), odoslanie cez SMTP, plánovač. Bez osobných údajov pacientov."""
import json, re, smtplib, ssl, logging
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from html import escape
from zoneinfo import ZoneInfo
from . import stats, vault, ingest, tlsutil
from .admin import AdminError, _put_setting

log = logging.getLogger("teleradmon.report")
DAYS = ["Po", "Ut", "St", "Št", "Pi", "So", "Ne"]
DEFAULT = {"enabled": False, "send_time": "06:30", "weekdays": [0, 1, 2, 3, 4], "recipients": [],
           "smtp": {"host": "", "port": 465, "security": "ssl", "username": "", "from_addr": "", "tls_mode": "strict", "ca_file": ""}}
EMAIL = re.compile(r"^[^@\s,;<>]{1,64}@[^@\s,;<>]{1,255}\.[A-Za-z]{2,}$")
HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
ALL_USER = {"id": 0, "username": "report", "display": "report", "role": "marketing"}   # všetky pracoviská, bez osobných údajov


class ReportError(Exception):
    pass


# ---------------------------------------------------------------- nastavenia
def get_config(conn):
    saved = ingest.get_setting(conn, "report", {}) or {}
    cfg = json.loads(json.dumps(DEFAULT)); cfg.update({k: v for k, v in saved.items() if k != "smtp"}); cfg["smtp"].update(saved.get("smtp") or {})
    return cfg


def get_state(conn):
    return ingest.get_setting(conn, "report_state", {}) or {}


def public(conn):
    cfg = get_config(conn); cfg["smtp"]["has_password"] = vault.has("smtp")
    return {"config": cfg, "state": get_state(conn), "days": DAYS}


def save_config(conn, d):
    cur = get_config(conn)
    sm = d.get("smtp") or {}
    new = {"enabled": bool(d.get("enabled", cur["enabled"]))}
    t = str(d.get("send_time", cur["send_time"])).strip()
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
        raise AdminError("Čas odoslania musí byť v tvare HH:MM")
    new["send_time"] = t
    wd = sorted({int(x) for x in d.get("weekdays", cur["weekdays"])})
    if not wd or any(x < 0 or x > 6 for x in wd):
        raise AdminError("Vyberte aspoň jeden deň v týždni")
    new["weekdays"] = wd
    rec = []
    raw = d.get("recipients", cur["recipients"])
    if isinstance(raw, str):
        raw = re.split(r"[\s,;]+", raw.strip())
    for r in raw:
        r = str(r).strip()
        if r:
            if not EMAIL.match(r):
                raise AdminError(f"Neplatná e-mailová adresa: {r}")
            if r.lower() not in [x.lower() for x in rec]:
                rec.append(r)
    if len(rec) > 30:
        raise AdminError("Najviac 30 príjemcov")
    new["recipients"] = rec
    host = str(sm.get("host", cur["smtp"]["host"])).strip()
    port = int(sm.get("port", cur["smtp"]["port"]) or 0)
    sec = str(sm.get("security", cur["smtp"]["security"]))
    frm = str(sm.get("from_addr", cur["smtp"]["from_addr"])).strip()
    if host and not HOST.match(host):
        raise AdminError("Neplatný SMTP server")
    if not 1 <= port <= 65535:
        raise AdminError("Neplatný port")
    if sec not in ("ssl", "starttls"):
        raise AdminError("Zabezpečenie musí byť ssl alebo starttls")
    if frm and not EMAIL.match(frm):
        raise AdminError("Neplatná adresa odosielateľa")
    try: tm, caf = tlsutil.check(sm.get("tls_mode", cur["smtp"]["tls_mode"]), sm.get("ca_file", cur["smtp"]["ca_file"]))
    except tlsutil.TlsError as e: raise AdminError(str(e))
    new["smtp"] = {"host": host, "port": port, "security": sec, "username": str(sm.get("username", cur["smtp"]["username"])).strip()[:200], "from_addr": frm, "tls_mode": tm, "ca_file": caf}
    if new["enabled"] and not (host and frm and rec):
        raise AdminError("Pre zapnutie reportu vyplňte SMTP server, adresu odosielateľa a aspoň jedného príjemcu")
    pw = sm.get("password")
    if pw:
        try: vault.put("smtp", str(pw))
        except vault.VaultError as e: raise AdminError(str(e))
    _put_setting(conn, "report", new)
    conn.commit()


# ---------------------------------------------------------------- obsah
def _pct(v):
    return "" if v is None else f"{v:+d} % oproti minulému roku"


def _sk_date(d):
    y, m, dd = d.split("-")
    return f"{int(dd)}. {int(m)}. {y}"


def build(conn, tz):
    """Vráti (predmet, html, text)."""
    y = stats.overview(conn, ALL_USER, "yesterday", "ALL", True, None, None, tz)
    mtd = stats.overview(conn, ALL_USER, "month", "ALL", False, None, None, tz)
    day = y["range"]["from"]
    wd = DAYS[datetime.fromisoformat(day).weekday()]
    k, mk = y["kpi"], mtd["kpi"]
    own = [r for r in y["rows"] if r["own"]]
    active = [r for r in own if r["total"]]
    idle = [r["name"] for r in own if not r["total"]]
    unmatched = conn.execute("SELECT COUNT(*) FROM unmatched WHERE resolved=0").fetchone()[0]
    mb_err = [(m["name"], m["last_error"]) for m in conn.execute("SELECT name,last_error FROM mailboxes WHERE active=1 AND last_error IS NOT NULL AND last_error<>''")]
    new_ws = [r["name"] for r in own if r.get("is_new")]
    alerts = []
    if k["errors"]: alerts.append(f"Chyby prenosu včera: {k['errors']} ({k['error_pct']} %)")
    if unmatched: alerts.append(f"Nezaradené e-maily čakajú na spracovanie: {unmatched}")
    for n, e in mb_err: alerts.append(f"Schránka {n} hlási chybu: {e}")
    if new_ws: alerts.append("Nové pracoviská: " + ", ".join(new_ws))
    subject = f"Teleradiológia – denný report {_sk_date(day)} ({wd}): odoslané {k['sent']['total']}, prijaté {k['recv']['total']}"
    mods = ", ".join(f"{m} {n}" for m, n in y["modalities"][:6]) or "–"
    month_name = f"od {_sk_date(mtd['range']['from'])}"

    txt = [subject, "", f"ODOSLANÉ  {k['sent']['total']} (ePACS {k['sent']['epacs']}, T3C {k['sent']['t3c']}) {_pct(k['sent'].get('delta_pct'))}",
           f"PRIJATÉ   {k['recv']['total']} (ePACS {k['recv']['epacs']}, T3C {k['recv']['t3c']}) {_pct(k['recv'].get('delta_pct'))}",
           f"Série {k['series']}, snímky {k['images']}, chyby {k['errors']}", f"Modality: {mods}", ""]
    txt.append("Pracoviská s aktivitou:")
    txt += [f"  {r['name']}: odoslané {r['sent']}, prijaté {r['recv']}" for r in active] or ["  žiadne"]
    if idle: txt += ["", "Bez aktivity: " + ", ".join(idle)]
    txt += ["", f"Mesiac {month_name}: odoslané {mk['sent']['total']}, prijaté {mk['recv']['total']}"]
    if alerts: txt += ["", "Upozornenia:"] + ["  - " + a for a in alerts]

    S = "font-family:Segoe UI,Arial,sans-serif;"
    def kpi(label, big, small, delta=""):
        return (f'<td style="{S}padding:12px 16px;background:#f4f6f9;border-radius:8px;width:50%;vertical-align:top">'
                f'<div style="font-size:12px;color:#5b6b7c">{escape(label)}</div><div style="font-size:30px;font-weight:700;color:#0e2a47">{big}</div>'
                f'<div style="font-size:12px;color:#5b6b7c">{escape(small)}</div><div style="font-size:12px;color:#2e7d32">{escape(delta)}</div></td>')
    rows_html = "".join(f'<tr><td style="{S}padding:6px 8px;border-top:1px solid #e3e8ee">{escape(r["name"])}</td>'
                        f'<td style="{S}padding:6px 8px;border-top:1px solid #e3e8ee;text-align:right">{r["sent"]}</td>'
                        f'<td style="{S}padding:6px 8px;border-top:1px solid #e3e8ee;text-align:right">{r["recv"]}</td></tr>' for r in active) \
        or f'<tr><td colspan="3" style="{S}padding:8px;color:#5b6b7c">Žiadna aktivita.</td></tr>'
    alert_html = ("".join(f'<li style="margin:2px 0">{escape(a)}</li>' for a in alerts))
    html = (f'<div style="{S}max-width:640px;margin:0 auto;color:#1a2b3c">'
            f'<h2 style="margin:0 0 4px;color:#0e2a47">Telerádiológia Monitor</h2>'
            f'<div style="color:#5b6b7c;margin-bottom:14px">Denný report za {escape(_sk_date(day))} ({wd})</div>'
            f'<table role="presentation" width="100%" cellspacing="8" style="border-collapse:separate"><tr>'
            + kpi("Odoslané (od nás preč)", k["sent"]["total"], f"ePACS {k['sent']['epacs']} · T3C {k['sent']['t3c']}", _pct(k["sent"].get("delta_pct")))
            + kpi("Prijaté (k nám)", k["recv"]["total"], f"ePACS {k['recv']['epacs']} · T3C {k['recv']['t3c']}", _pct(k["recv"].get("delta_pct")))
            + f'</tr></table><div style="font-size:13px;margin:6px 0 14px;color:#5b6b7c">Série {k["series"]} · snímky {k["images"]} · chyby prenosu {k["errors"]} · modality: {escape(mods)}</div>'
            + (f'<div style="background:#fff4e5;border:1px solid #f0c36d;border-radius:8px;padding:8px 14px;margin-bottom:14px"><b>Upozornenia</b><ul style="margin:6px 0 0;padding-left:18px">{alert_html}</ul></div>' if alerts else "")
            + f'<table width="100%" cellspacing="0" style="border-collapse:collapse;font-size:14px"><tr><th style="{S}text-align:left;padding:6px 8px">Pracovisko</th>'
              f'<th style="{S}text-align:right;padding:6px 8px">Odoslané</th><th style="{S}text-align:right;padding:6px 8px">Prijaté</th></tr>{rows_html}</table>'
            + (f'<div style="{S}font-size:13px;color:#5b6b7c;margin-top:10px">Bez aktivity: {escape(", ".join(idle))}</div>' if idle else "")
            + f'<div style="{S}font-size:13px;margin-top:14px">Mesiac {escape(month_name)}: odoslané <b>{mk["sent"]["total"]}</b>, prijaté <b>{mk["recv"]["total"]}</b></div>'
            + f'<div style="{S}font-size:11px;color:#8a97a6;margin-top:18px">Automatický report bez osobných údajov pacientov.</div></div>')
    return subject, html, "\n".join(txt)


# ---------------------------------------------------------------- odoslanie
def send(conn, tz, recipients=None):
    cfg = get_config(conn); sm = cfg["smtp"]
    to = recipients if recipients is not None else cfg["recipients"]
    if not (sm["host"] and sm["from_addr"] and to):
        raise ReportError("Nie je nastavený SMTP server, odosielateľ alebo príjemca")
    subject, html, text = build(conn, tz)
    try: ctx = tlsutil.make_context(sm.get("tls_mode"), sm.get("ca_file"))
    except tlsutil.TlsError as e: raise ReportError(str(e))
    try:
        cli = smtplib.SMTP_SSL(sm["host"], sm["port"], timeout=30, context=ctx) if sm["security"] == "ssl" else smtplib.SMTP(sm["host"], sm["port"], timeout=30)
        with cli:
            if sm["security"] == "starttls":
                cli.starttls(context=ctx)
            if sm["username"]:
                pw = vault.get("smtp")
                if not pw:
                    raise ReportError("Chýba heslo k SMTP (uložte ho v nastaveniach reportu alebo nastavte TELERADMON_SMTP_PASSWORD)")
                cli.login(sm["username"], pw)
            for addr in to:
                m = EmailMessage()
                m["Subject"], m["From"], m["To"], m["Date"], m["Message-ID"] = subject, sm["from_addr"], addr, formatdate(localtime=True), make_msgid()
                m.set_content(text); m.add_alternative(html, subtype="html")
                cli.send_message(m)
    except ReportError:
        raise
    except (smtplib.SMTPException, OSError) as e:
        raise ReportError(f"Odoslanie zlyhalo: {type(e).__name__}: {str(e)[:200]}")
    return len(to)


# ---------------------------------------------------------------- plánovač
def tick(conn, tz, now=None, sender=send):
    cfg = get_config(conn)
    if not cfg["enabled"]:
        return None
    now = now or datetime.now(ZoneInfo(tz))
    if now.weekday() not in cfg["weekdays"] or now.strftime("%H:%M") < cfg["send_time"]:
        return None
    st = get_state(conn); today = now.date().isoformat()
    if st.get("last_sent") == today:
        return None
    if st.get("attempt_day") == today and (st.get("attempts", 0) >= 3 or (st.get("next_retry") and now.isoformat() < st["next_retry"])):
        return None
    attempts = st.get("attempts", 0) + 1 if st.get("attempt_day") == today else 1
    try:
        n = sender(conn, tz)
        _put_setting(conn, "report_state", {"last_sent": today, "last_ok": now.isoformat(), "count": n}); conn.commit()
        log.info("ranný report odoslaný (%s príjemcov)", n)
        return "sent"
    except ReportError as e:
        _put_setting(conn, "report_state", {**st, "attempt_day": today, "attempts": attempts, "last_error": str(e), "last_error_at": now.isoformat(),
                                            "next_retry": (now + timedelta(minutes=10)).isoformat()}); conn.commit()
        log.warning("ranný report zlyhal (%s/3): %s", attempts, e)
        return "error"


def run_forever(open_conn, cfg, stop):
    conn = open_conn()
    while not stop.is_set():
        try: tick(conn, cfg["timezone"])
        except Exception: log.exception("plánovač reportu")
        stop.wait(30)
