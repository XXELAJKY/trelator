"""Voliteľné prihlásenie cez LDAP / Active Directory. Lokálne účty majú vždy prednosť a nikdy neprechádzajú cez LDAP.
Sieťová časť (lookup) beží bez zámku databázy; zápis používateľa (provision) až po úspešnom overení."""
import logging, re
from urllib.parse import urlparse
from . import ingest, vault, rbac
from .admin import AdminError, _put_setting

log = logging.getLogger("teleradmon.ldap")
ORDER = ("admin", "marketing", "ekonom", "recepcia")          # pri viacerých skupinách vyhráva silnejšia rola
DEFAULT = {"enabled": False, "url": "", "starttls": True, "verify_cert": True, "ca_file": "", "bind_dn": "", "base_dn": "",
           "user_filter": "(&(objectClass=user)(sAMAccountName={username}))", "display_attr": "displayName", "group_attr": "memberOf",
           "group_roles": [], "timeout": 10}
_factory = None          # v testoch: funkcia (cfg, dn, password) -> pripojené ldap3 spojenie


class LdapError(Exception):
    """Infraštruktúrna chyba (server nedostupný, zlý servisný účet) – nie nesprávne heslo používateľa."""


def get_config(conn):
    c = dict(DEFAULT); c.update(ingest.get_setting(conn, "ldap", {}) or {}); return c


def public(conn):
    c = get_config(conn); c["has_password"] = vault.has("ldap"); return {"config": c, "roles": list(ORDER)}


def save_config(conn, d):
    cur = get_config(conn); new = {}
    new["enabled"] = bool(d.get("enabled", cur["enabled"]))
    url = str(d.get("url", cur["url"])).strip()
    if url:
        u = urlparse(url)
        if u.scheme not in ("ldap", "ldaps") or not u.hostname:
            raise AdminError("Adresa servera musí byť v tvare ldaps://server:636 alebo ldap://server:389")
    new["url"] = url
    new["starttls"] = bool(d.get("starttls", cur["starttls"]))
    new["verify_cert"] = bool(d.get("verify_cert", cur["verify_cert"]))
    if url.startswith("ldap://") and not new["starttls"] and urlparse(url).hostname not in ("localhost", "127.0.0.1", "::1"):
        raise AdminError("Nešifrované spojenie nie je povolené – použite ldaps:// alebo zapnite STARTTLS")
    new["ca_file"] = str(d.get("ca_file", cur["ca_file"])).strip()[:500]
    new["bind_dn"] = str(d.get("bind_dn", cur["bind_dn"])).strip()[:500]
    new["base_dn"] = str(d.get("base_dn", cur["base_dn"])).strip()[:500]
    flt = str(d.get("user_filter", cur["user_filter"])).strip()
    if "{username}" not in flt or flt.count("(") != flt.count(")"):
        raise AdminError("Filter musí obsahovať {username} a mať vyvážené zátvorky")
    new["user_filter"] = flt[:500]
    for k in ("display_attr", "group_attr"):
        v = str(d.get(k, cur[k])).strip()
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{0,63}", v):
            raise AdminError("Neplatný názov atribútu")
        new[k] = v
    gr = []
    for g in d.get("group_roles", cur["group_roles"]):
        grp, role = str(g.get("group", "")).strip(), str(g.get("role", ""))
        if not grp:
            continue
        if role not in ORDER:
            raise AdminError("Neplatná rola v mapovaní skupín")
        gr.append({"group": grp[:500], "role": role})
    if len(gr) > 50:
        raise AdminError("Najviac 50 mapovaní skupín")
    new["group_roles"] = gr
    t = int(d.get("timeout", cur["timeout"]))
    if not 3 <= t <= 60:
        raise AdminError("Časový limit: 3–60 s")
    new["timeout"] = t
    if new["enabled"] and not (url and new["base_dn"] and gr and new["bind_dn"]):
        raise AdminError("Pre zapnutie vyplňte server, bind DN, základ vyhľadávania a aspoň jedno mapovanie skupiny na rolu")
    pw = d.get("password")
    if pw:
        try: vault.put("ldap", str(pw))
        except vault.VaultError as e: raise AdminError(str(e))
    _put_setting(conn, "ldap", new); conn.commit()


# ---------------------------------------------------------------- sieť
def _open(cfg, dn, password):
    if _factory:
        return _factory(cfg, dn, password)
    import ssl
    from ldap3 import Server, Connection, Tls
    u = urlparse(cfg["url"]); ssl_on = u.scheme == "ldaps"
    tls = Tls(validate=ssl.CERT_REQUIRED if cfg["verify_cert"] else ssl.CERT_NONE, ca_certs_file=cfg["ca_file"] or None, version=ssl.PROTOCOL_TLS_CLIENT) \
        if (ssl_on or cfg["starttls"]) else None
    srv = Server(u.hostname, port=u.port or (636 if ssl_on else 389), use_ssl=ssl_on, tls=tls, connect_timeout=cfg["timeout"], get_info="NONE")
    c = Connection(srv, user=dn, password=password, receive_timeout=cfg["timeout"], raise_exceptions=True)
    c.open()
    if not ssl_on and cfg["starttls"]:
        c.start_tls()
    c.bind()
    return c


def _first(v):
    if isinstance(v, (list, tuple)):
        v = v[0] if v else ""
    return str(v or "")


def _search(cfg, username, bind_pw):
    """Servisný bind + vyhľadanie používateľa. Vráti (dn, display, skupiny) alebo None, ak používateľ neexistuje."""
    from ldap3.utils.conv import escape_filter_chars
    try:
        c = _open(cfg, cfg["bind_dn"], bind_pw)
    except Exception as e:
        raise LdapError(f"Servisný účet / server: {type(e).__name__}: {str(e)[:150]}")
    try:
        flt = cfg["user_filter"].replace("{username}", escape_filter_chars(username))
        c.search(cfg["base_dn"], flt, attributes=[cfg["display_attr"], cfg["group_attr"]], size_limit=2)
        ents = c.entries
        if len(ents) != 1:
            return None
        e = ents[0]; at = e.entry_attributes_as_dict
        groups = [str(x) for x in (at.get(cfg["group_attr"]) or [])]
        return e.entry_dn, _first(at.get(cfg["display_attr"])) or username, groups
    except Exception as e:
        raise LdapError(f"Vyhľadávanie: {type(e).__name__}: {str(e)[:150]}")
    finally:
        try: c.unbind()
        except Exception: pass


def role_for(cfg, groups):
    have = {g.strip().lower() for g in groups}
    hit = {m["role"] for m in cfg["group_roles"] if m["group"].strip().lower() in have}
    return next((r for r in ORDER if r in hit), None)


def lookup(cfg, username, password):
    """Overí meno a heslo v LDAP. Vráti {'username','display','role'}, None pri odmietnutí; LdapError pri chybe infraštruktúry."""
    username = str(username or "").strip()
    if not cfg["enabled"] or not username or not password or len(username) > 128 or len(password) > 256:
        return None                                   # prázdne heslo by LDAP mohol brať ako anonymný bind
    found = _search(cfg, username, vault.get("ldap") or "")
    if not found:
        return None
    dn, display, groups = found
    try:
        c = _open(cfg, dn, password); c.unbind()
    except Exception as e:
        if type(e).__name__ in ("LDAPInvalidCredentialsResult", "LDAPBindError", "LDAPInvalidDnError"):
            return None
        raise LdapError(f"Prihlásenie používateľa: {type(e).__name__}")
    role = role_for(cfg, groups)
    if not role:
        log.info("LDAP: %s nie je v žiadnej mapovanej skupine", username)
        return None
    return {"username": username.lower(), "display": display, "role": role}


def provision(conn, lu):
    """Založí alebo aktualizuje účet po úspešnom overení. Vráti riadok používateľa alebo None (vypnutý účet / lokálny účet s rovnakým menom)."""
    r = conn.execute("SELECT * FROM users WHERE username=? COLLATE NOCASE", (lu["username"],)).fetchone()
    if r and r["source"] != "ldap":
        return None
    if r:
        if not r["active"]:
            return None
        conn.execute("UPDATE users SET display=?, role=? WHERE id=?", (lu["display"], lu["role"], r["id"]))
        if lu["role"] != "recepcia":
            conn.execute("DELETE FROM user_services WHERE user_id=?", (r["id"],))
    else:
        conn.execute("INSERT INTO users(username,display,pass_hash,role,active,source) VALUES(?,?,?,?,1,'ldap')", (lu["username"], lu["display"], "!", lu["role"]))
    conn.commit()
    return conn.execute("SELECT * FROM users WHERE username=? COLLATE NOCASE", (lu["username"],)).fetchone()


def test(cfg, username, password=None):
    """Skúška v nastaveniach: servisný bind, vyhľadanie používateľa, prípadne overenie hesla. Nič nezapisuje."""
    username = str(username or "").strip()
    if not cfg["url"]:
        raise LdapError("Nie je zadaný server")
    if not username:
        _open(cfg, cfg["bind_dn"], vault.get("ldap") or "").unbind()       # len spojenie a servisný účet
        return {"ok": True, "message": "Spojenie a servisný účet fungujú."}
    found = _search(cfg, username, vault.get("ldap") or "")
    if not found:
        return {"ok": False, "message": "Používateľ sa podľa filtra a základu vyhľadávania nenašiel (alebo sa našlo viac záznamov)."}
    dn, display, groups = found
    role = role_for(cfg, groups)
    out = {"ok": True, "dn": dn, "display": display, "groups": len(groups), "role": role,
           "message": "Nájdený." + ("" if role else " Používateľ nie je v žiadnej mapovanej skupine – prihlásiť sa nebude môcť.")}
    if password:
        try: _open(cfg, dn, password).unbind(); out["password"] = "heslo je správne"
        except Exception: out["ok"] = False; out["password"] = "heslo je nesprávne"; out["message"] = "Používateľ existuje, ale heslo sa neoverilo."
    return out
