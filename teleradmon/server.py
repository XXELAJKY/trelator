"""Vstavaný HTTP(S) server (stdlib), SPA + REST API. Bez externých závislostí."""
import json, mimetypes, ssl, threading, time, logging
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from . import db, security, rbac, stats, config, admin, ingest, tokens, report, ldap_auth, backup, __version__

log = logging.getLogger("teleradmon.web")
STATIC = Path(__file__).parent / "static"
COOKIE = "telerad_sid"
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
_fails = {}   # ip -> (count, first_ts)  jednoduchý limit pokusov o prihlásenie

def _test_mb(mid):
    c = db.connect()
    try: return admin.test_mailbox(c, mid)
    finally: c.close()


def _send_report(to, tz):
    c = db.connect()          # vlastné spojenie – odosielanie môže trvať, nesmie blokovať zámok aplikácie
    try:
        return report.send(c, tz, to)
    finally: c.close()


class App:
    def __init__(self, cfg, conn=None):
        self.cfg = cfg
        self.conn = conn or db.connect()
        self.lock = threading.Lock()        # jedno spojenie SQLite zdieľané vláknami
        cp, kp = backup.cert_paths(cfg)
        self.tls = bool(cp)
        if cp: cfg["tls_cert"], cfg["tls_key"] = cp, kp

def make_handler(app: App):
    class H(BaseHTTPRequestHandler):
        timeout = 60                              # nečinné spojenie sa po minúte zatvorí (nezostanú visieť vlákna)
        server_version = "TeleradMonitor"
        sys_version = ""
        def log_message(self, fmt, *a): log.info("%s %s", self.address_string(), fmt % a)

        # ---- pomocné
        def _send(self, code, body=b"", ctype="application/json; charset=utf-8", headers=(), csp=CSP):
            if isinstance(body, (dict, list)): body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Security-Policy", csp); self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer"); self.send_header("Cache-Control", "no-store")
            if app.tls: self.send_header("Strict-Transport-Security", "max-age=31536000")
            for k, v in headers: self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD": self.wfile.write(body)

        def _host_ok(self):
            h = (self.headers.get("Host") or "").split(":")[0].lower()
            return h in app.cfg["allowed_hosts"]

        def _user(self):
            c = SimpleCookie(self.headers.get("Cookie") or "")
            tok = c[COOKIE].value if COOKIE in c else ""
            with app.lock:
                return security.session_user(app.conn, tok), tok

        def _json_body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > 65536: raise ValueError("príliš veľké")
            return json.loads(self.rfile.read(n) or b"{}")

        # ---- smerovanie
        def do_HEAD(self): self.do_GET()

        def do_GET(self):
            if not self._host_ok(): return self._send(421, {"error": "neplatný názov servera"})
            u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path == "/api/health": return self._send(200, {"ok": True, "version": __version__})
            if u.path.startswith("/api/v1/"): return self._token_get(u.path, q)
            if u.path == "/rss/feed.xml": return self._rss(q)
            if u.path.startswith("/api/"):
                user, _ = self._user()
                if not user: return self._send(401, {"error": "neprihlásený"})
                return self._api_get(user, u.path, q)
            return self._static(u.path)

        def do_POST(self):
            if not self._host_ok(): return self._send(421, {"error": "neplatný názov servera"})
            if self.headers.get("X-Requested-With") != "telerad":      # ochrana pred CSRF (spolu so SameSite=Strict)
                return self._send(403, {"error": "chýba hlavička"})
            u = urlparse(self.path)
            try: body = self._json_body()
            except Exception: return self._send(400, {"error": "neplatné JSON"})
            if u.path == "/api/login": return self._login(body)
            user, tok = self._user()
            if not user: return self._send(401, {"error": "neprihlásený"})
            if u.path == "/api/logout":
                with app.lock: security.end_session(app.conn, tok)
                return self._send(200, {"ok": True}, headers=[("Set-Cookie", f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict")])
            if u.path.startswith("/api/admin/"): return self._admin_post(user, u.path, body)
            return self._send(404, {"error": "nenájdené"})

        def _token_user(self, plain, kind):
            ip = self.client_address[0]; n, t0 = _fails.get("t" + ip, (0, time.time()))
            if time.time() - t0 > 600: n, t0 = 0, time.time()
            if n >= 30: return None, self._send(429, {"error": "príliš veľa pokusov, skúste neskôr"})
            with app.lock: u = tokens.authenticate(app.conn, plain, kind)
            if not u:
                _fails["t" + ip] = (n + 1, t0)
                return None, self._send(401, {"error": "neplatný alebo expirovaný token"}, headers=[("WWW-Authenticate", "Bearer")])
            return u, None

        def _token_get(self, path, q):
            h = self.headers.get("Authorization") or ""
            user, err = self._token_user(h[7:].strip() if h[:7].lower() == "bearer " else "", "api")
            if not user: return err
            sub = path[len("/api/v1"):]
            if sub == "/instances":
                with app.lock: return self._send(200, tokens.list_workplaces(app.conn))
            if sub == "/overview" or (sub.startswith("/instances/") and sub.endswith("/events")):
                return self._api_get(user, "/api" + sub, q)
            return self._send(404, {"error": "nenájdené"})

        def _rss(self, q):
            user, err = self._token_user(q.get("token", ""), "rss")
            if not user: return err
            base = ("https" if app.tls else "http") + "://" + (self.headers.get("Host") or app.cfg["server_name"]) + "/"
            with app.lock: body = tokens.rss(app.conn, user, base, app.cfg["timezone"])
            return self._send(200, body, "application/rss+xml; charset=utf-8")

        def _admin_post(self, user, path, b):
            c = rbac.caps(user["role"])
            need = "users" if path.startswith("/api/admin/user/") else "api" if path.startswith("/api/admin/token/") else "settings"
            if not c[need]: return self._send(403, {"error": "nedostatočné oprávnenie"})
            try:
                with app.lock:
                    if path == "/api/admin/instance/save": r = {"id": admin.save_instance(app.conn, b)}
                    elif path == "/api/admin/catalog/import":
                        r = admin.import_catalog(app.conn, b.get("data")); r["reprocessed"] = ingest.reprocess_unmatched(app.conn, app.cfg["timezone"])
                    elif path == "/api/admin/instance/delete": admin.delete_instance(app.conn, int(b.get("id"))); r = {"ok": True}
                    elif path == "/api/admin/alias/add": r = {"id": admin.add_alias(app.conn, b.get("instance_id"), b.get("alias"))}
                    elif path == "/api/admin/alias/remove": admin.remove_alias(app.conn, b.get("id")); r = {"ok": True}
                    elif path == "/api/admin/token/create":
                        tid, tok = tokens.create(app.conn, b.get("name"), b.get("kind"), b.get("role"), b.get("days")); r = {"id": tid, "token": tok}
                    elif path == "/api/admin/token/revoke": tokens.revoke(app.conn, b.get("id")); r = {"ok": True}
                    elif path == "/api/admin/report/save": report.save_config(app.conn, b); r = {"ok": True}
                    elif path == "/api/admin/report/send": r = {}
                    elif path == "/api/admin/backup/save": backup.save_config(app.conn, b); r = {"ok": True}
                    elif path == "/api/admin/backup/run": r = {}
                    elif path == "/api/admin/ldap/save": ldap_auth.save_config(app.conn, b); r = {"ok": True}
                    elif path == "/api/admin/ldap/test": r = {}
                    elif path == "/api/admin/parser/test": r = admin.parser_test(app.conn, b, app.cfg["timezone"])
                    elif path == "/api/admin/unmatched/assign": r = admin.assign_unmatched(app.conn, b.get("instance_id"), b.get("alias"), app.cfg["timezone"])
                    elif path == "/api/admin/unmatched/reprocess": r = ingest.reprocess_unmatched(app.conn, app.cfg["timezone"])
                    elif path == "/api/admin/unmatched/dismiss-junk": r = admin.dismiss_junk(app.conn)
                    elif path == "/api/admin/unmatched/dismiss": admin.dismiss_unmatched(app.conn, b.get("id")); r = {"ok": True}
                    elif path == "/api/admin/mailbox/save": r = {"id": admin.save_mailbox(app.conn, b)}
                    elif path == "/api/admin/mailbox/delete": admin.delete_mailbox(app.conn, b.get("id")); r = {"ok": True}
                    elif path == "/api/admin/settings/save": admin.save_settings(app.conn, app.cfg, b); r = {"ok": True}
                    elif path in ("/api/admin/mailbox/test", "/api/admin/mailbox/poll"): r = None
                    elif path == "/api/admin/user/save": r = {"id": admin.save_user(app.conn, b, user["id"])}
                    else: return self._send(404, {"error": "nenájdené"})
                if r is None:
                    mid = int(b.get("id"))
                    r = _test_mb(mid) if path.endswith("/test") else admin.poll_now(db.connect, app.cfg, mid)
                if path == "/api/admin/ldap/test":                            # sieť mimo zámku
                    with app.lock: lcfg = ldap_auth.get_config(app.conn)
                    r = ldap_auth.test(lcfg, b.get("username"), b.get("password"))
                if path == "/api/admin/backup/run":                        # mimo zámku, vlastné spojenie
                    r = {"name": backup.run(db.connect(), app.cfg["timezone"])}
                if path == "/api/admin/report/send":                       # mimo zámku
                    to = [str(b["to"]).strip()] if b.get("to") else None
                    if to and not report.EMAIL.match(to[0]): raise admin.AdminError("Neplatná e-mailová adresa")
                    r = {"sent": _send_report(to, app.cfg["timezone"])}
                log.info("admin %s: %s", user["username"], path)
                return self._send(200, r)
            except (admin.AdminError, tokens.TokenError) as e:
                return self._send(e.code, {"error": e.msg})
            except backup.BackupError as e:
                return self._send(e.code, {"error": str(e)})
            except (report.ReportError, ldap_auth.LdapError) as e:
                return self._send(502, {"error": str(e)})
            except (TypeError, ValueError):
                return self._send(400, {"error": "neplatné údaje"})

        def _login(self, b):
            ip = self.client_address[0]; n, t0 = _fails.get(ip, (0, time.time()))
            if time.time() - t0 > 600: n, t0 = 0, time.time()
            if n >= 10: return self._send(429, {"error": "príliš veľa pokusov, skúste neskôr"})
            uname, pw = str(b.get("username", "")), str(b.get("password", ""))
            with app.lock:
                r = app.conn.execute("SELECT * FROM users WHERE username=? COLLATE NOCASE", (uname,)).fetchone()
                lcfg = ldap_auth.get_config(app.conn)
            ok = False
            if r is not None and r["source"] == "local":                      # lokálny účet má vždy prednosť, nikdy cez LDAP
                ok = bool(r["active"]) and security.verify_password(pw, r["pass_hash"])
            elif lcfg["enabled"] and (r is None or r["source"] == "ldap"):
                try:
                    lu = ldap_auth.lookup(lcfg, uname, pw)                      # sieť mimo zámku databázy
                except ldap_auth.LdapError as e:
                    log.warning("LDAP nedostupný: %s", e)
                    return self._send(503, {"error": "overenie cez LDAP je momentálne nedostupné"})
                if lu:
                    with app.lock: r = ldap_auth.provision(app.conn, lu)
                    ok = r is not None
            if not ok:
                _fails[ip] = (n + 1, t0)
                return self._send(401, {"error": "nesprávne meno alebo heslo"})
            _fails.pop(ip, None)
            with app.lock: tok = security.new_session(app.conn, r["id"], app.cfg["session_hours"])
            ck = f"{COOKIE}={tok}; Path=/; HttpOnly; SameSite=Strict; Max-Age={app.cfg['session_hours']*3600}" + ("; Secure" if app.tls else "")
            return self._send(200, self._me(r), headers=[("Set-Cookie", ck)])

        def _me(self, u):
            c = rbac.caps(u["role"])
            with app.lock:
                ids = rbac.allowed_instance_ids(app.conn, u)
                pend = app.conn.execute("SELECT COUNT(*) FROM unmatched WHERE resolved=0").fetchone()[0] if c["settings"] else 0
            return {"username": u["username"], "display": u["display"], "role": u["role"], "caps": c,
                    "service_count": len(ids), "unmatched": pend, "version": __version__}

        def _api_get(self, user, path, q):
            c = rbac.caps(user["role"])
            if path == "/api/me": return self._send(200, self._me(user))
            if path == "/api/overview":
                try:
                    with app.lock:
                        d = stats.overview(app.conn, user, q.get("period", "today"), q.get("system", "ALL"),
                                           q.get("compare") == "1", q.get("from"), q.get("to"), app.cfg["timezone"], q.get("scope", "ALL"))
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
                return self._send(200, d)
            if path.startswith("/api/instances/") and path.endswith("/events"):
                try: iid = int(path.split("/")[3])
                except ValueError: return self._send(404, {"error": "nenájdené"})
                with app.lock: ev = stats.instance_events(app.conn, user, iid, q.get("day"), q.get("direction"))
                return self._send(404 if ev is None else 200, {"error": "nenájdené"} if ev is None else ev)
            if path == "/api/admin/catalog":
                if not c["settings"]: return self._send(403, {"error": "nedostatočné oprávnenie"})
                with app.lock: return self._send(200, admin.export_catalog(app.conn))
            if path == "/api/admin/instances":
                if not c["settings"]: return self._send(403, {"error": "nedostatočné oprávnenie"})
                with app.lock: return self._send(200, admin.list_instances(app.conn))
            if path == "/api/admin/mailboxes":
                if not c["settings"]: return self._send(403, {"error": "nedostatočné oprávnenie"})
                with app.lock: return self._send(200, admin.list_mailboxes(app.conn))
            if path == "/api/admin/settings":
                if not c["settings"]: return self._send(403, {"error": "nedostatočné oprávnenie"})
                with app.lock: return self._send(200, admin.get_settings(app.conn, app.cfg))
            if path == "/api/admin/backup":
                if not c["settings"]: return self._send(403, {"error": "nedostatočné oprávnenie"})
                with app.lock:
                    return self._send(200, {"config": backup.get_config(app.conn), "backups": backup.list_backups(app.conn), "state": backup.state(app.conn),
                                            "folder": str(backup.folder(backup.get_config(app.conn))), "restore": backup.restore_instructions(), "tls": backup.cert_info(app.cfg)})
            if path == "/api/admin/ldap":
                if not c["settings"]: return self._send(403, {"error": "nedostatočné oprávnenie"})
                with app.lock: return self._send(200, ldap_auth.public(app.conn))
            if path == "/api/admin/report":
                if not c["settings"]: return self._send(403, {"error": "nedostatočné oprávnenie"})
                with app.lock: return self._send(200, report.public(app.conn))
            if path == "/api/admin/report/preview":
                if not c["settings"]: return self._send(403, {"error": "nedostatočné oprávnenie"})
                with app.lock: html = report.build(app.conn, app.cfg["timezone"])[1]
                return self._send(200, ('<!doctype html><meta charset="utf-8"><body style="margin:16px;background:#fff">' + html).encode("utf-8"), "text/html; charset=utf-8",
                                  csp="default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'; base-uri 'none'")
            if path == "/api/admin/tokens":
                if not c["api"]: return self._send(403, {"error": "nedostatočné oprávnenie"})
                with app.lock: return self._send(200, tokens.list_tokens(app.conn))
            if path == "/api/admin/users":
                if not c["users"]: return self._send(403, {"error": "nedostatočné oprávnenie"})
                with app.lock: return self._send(200, admin.list_users(app.conn))
            if path == "/api/admin/unmatched/detail":
                if not c["settings"]: return self._send(403, {"error": "nedostatočné oprávnenie"})
                try: uid = int(q.get("id", ""))
                except ValueError: return self._send(400, {"error": "chýba id"})
                try:
                    with app.lock: return self._send(200, admin.unmatched_detail(app.conn, uid))
                except admin.AdminError as e: return self._send(e.code, {"error": str(e)})
            if path == "/api/unmatched":
                if not c["settings"]: return self._send(403, {"error": "nedostatočné oprávnenie"})
                with app.lock: return self._send(200, admin.list_unmatched(app.conn))
            return self._send(404, {"error": "nenájdené"})

        def _static(self, path):
            rel = "index.html" if path in ("/", "") else path.lstrip("/")
            f = (STATIC / rel).resolve()
            if STATIC.resolve() not in f.parents or not f.is_file():
                f = STATIC / "index.html"          # SPA fallback (hash routing)
            ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"): ctype += "; charset=utf-8"
            self._send(200, f.read_bytes(), ctype)
    return H

class _Server(ThreadingHTTPServer):
    """TLS handshake sa robí až vo vlákne spojenia (s časovým limitom), nie v slučke prijímania spojení. Inak by jediné
    nečinné spojenie (predpripojenie prehliadača, skener portov, monitoring) zablokovalo celý server."""
    ctx = None
    daemon_threads = True
    request_queue_size = 64

    def finish_request(self, request, client_address):
        if not self.ctx:
            return super().finish_request(request, client_address)
        request.settimeout(10)
        try:
            conn = self.ctx.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            return                                   # zlyhaný alebo nedokončený handshake, spojenie sa zahodí
        try:
            conn.settimeout(None)
            super().finish_request(conn, client_address)
        finally:
            try: conn.close()
            except OSError: pass


def serve(app: App):
    srv = _Server((app.cfg["bind"], app.cfg["port"]), make_handler(app))
    if app.tls:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(app.cfg["tls_cert"], app.cfg["tls_key"])
        srv.ctx = ctx
    return srv
