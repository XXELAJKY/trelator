import json, threading, urllib.request, http.cookiejar
from email.message import EmailMessage
import pytest
from teleradmon import catalog, db, ingest, parsers, rbac, security, stats, server, demo

def mail(subject, body, mid, date="Fri, 27 Nov 2026 09:00:00 +0000", frm="noreply@tatramed.sk"):
    m = EmailMessage(); m["Subject"] = subject; m["Date"] = date; m["Message-ID"] = f"<{mid}@t>"; m["From"] = frm
    m.set_content("POZOR! : Tento email prichádza zo serverov mimo siete...\n\n" + body); return m.as_bytes()

@pytest.fixture
def conn():
    c = db.connect(":memory:"); catalog.seed_catalog(c); return c

def iid(c, name): return c.execute("SELECT id FROM instances WHERE name=?", (name,)).fetchone()[0]
LIB, VIV, FE, FT = "ePACS Alfa Praha", "T3C Gama", "ePACS – cudzie", "T3C – cudzie"

def ep(uid="1.2.3", sender="example-group.test - Example Group, a.s.", receiver="alfa.test - Alfa a.s.", err="Ne", start="2026-11-27 08:45:00"):
    return (f"ODESÍLATEL: {sender}\nPŘÍJEMCE:   {receiver}\n\nPACIENT: Testova Anna - 9001019999\n\n"
            f"STUDIE: UID: '{uid}' Datum: '20261127' Čas: '084200.123456' Modality: 'PR,MR' Instituce: '' Popis: 'Koleno L'\n"
            f"Počet sérií: 2\nPočet snímků: 3\nDošlo k chybě: {err}\n\nZačátek přenosu: {start}\nKonec přenosu:   2026-11-27 08:46:00\n")
T3 = "Meno pacienta: J***\nRok narodenia: 1962\nPohlavie: Muž\nModality: MR, SR, Lekárske správy\nČas štúdie: 27.11.2026 09:14:05\n"
SUB = "T3C: Štúdia J***/27.11.2026 {} Gama, s.r.o. - GA"
EPF = "epacs@example.test"
def evs(c): return [(r["name"], r["direction"]) for r in c.execute("SELECT i.name, e.direction FROM events e JOIN instances i ON i.id=e.instance_id ORDER BY e.id")]

def test_epacs_own_to_foreign_is_sent_from_our_sender(conn):
    assert ingest.ingest(conn, mail("ePACS notifikace", ep(sender="example-group.test - Example Group, a.s.", receiver="cudzia-a.test - Cudzia nemocnica A", err="Ano"), 1, frm=EPF)) == "event"
    assert evs(conn) == [("ePACS Example Group", "SENT")]
    e = conn.execute("SELECT * FROM events").fetchone()
    assert (e["series"], e["images"], e["error"]) == (2, 3, 1) and e["patient_rc"] == "9001019999" and e["study_time"] == "2026-11-27T08:42:00"
    assert {r[0] for r in conn.execute("SELECT modality FROM event_modalities")} == {"PR", "MR"}

def test_epacs_between_own_workplaces_makes_two_events(conn):
    ingest.ingest(conn, mail("ePACS notifikace", ep(), 2, frm=EPF))     # example-group.test -> alfa.test
    assert evs(conn) == [("ePACS Example Group", "SENT"), (LIB, "RECV")]

def test_epacs_foreign_to_own_is_recv(conn):
    ingest.ingest(conn, mail("ePACS notifikace", ep(sender="cudzia-a.test - Cudzia nemocnica A", receiver="beta.test - Beta Centrum"), 3, frm=EPF))
    assert evs(conn) == [("ePACS Beta Centrum", "RECV")]

def test_epacs_no_own_side_unmatched(conn):
    assert ingest.ingest(conn, mail("ePACS notifikace", ep(sender="a.cz - A", receiver="b.cz - B"), 4, frm=EPF)) == "unmatched"

def test_t3c_sent_and_stored_count_other_stages_ignored(conn):
    stages = ["vytvorená pre", "dostupná pre", "odoslaná pre", "uložená inštitúciou", "stiahnutá inštitúciou"]
    res = [ingest.ingest(conn, mail(SUB.format(st), T3, f"st{i}")) for i, st in enumerate(stages)]
    assert res == ["ignored", "ignored", "event", "event", "ignored"]
    assert evs(conn) == [(VIV, "SENT"), (VIV, "RECV")]

def test_t3c_longest_alias_wins_and_diacritics_insensitive(conn):
    ingest.ingest(conn, mail("T3C: Štúdia J***/27.11.2026 odoslaná pre Gama PET/CT", T3, "a"))
    ingest.ingest(conn, mail("T3C: Štúdia J***/27.11.2026 odoslaná pre BETA CENTRUM s.r.o.", T3, "b"))
    ingest.ingest(conn, mail("T3C: Štúdia J***/27.11.2026 odoslaná pre Zeta Mesto MR Okres", T3, "c"))
    assert [n for n, _ in evs(conn)] == ["T3C Gama PET/CT", "T3C Beta Centrum", "T3C Zeta Mesto – MR Okres"]

def test_t3c_foreign_institution_goes_to_foreign_workplace(conn):
    assert ingest.ingest(conn, mail("T3C: Štúdia B***/12.10.2026 odoslaná pre Cudzia nemocnica A", T3, 6)) == "event"
    assert evs(conn) == [(FT, "SENT")]

def test_t3c_multi_modality_one_event_separate_modalities(conn):
    assert ingest.ingest(conn, mail("****SPAM**** " + SUB.format("odoslaná pre"), T3, 4)) == "event"
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1
    assert {r[0] for r in conn.execute("SELECT modality FROM event_modalities")} == {"MR", "SR", "Lekárske správy"}
    e = conn.execute("SELECT * FROM events").fetchone()
    assert e["series"] is None and e["images"] is None and e["error"] is None and e["patient_birth_year"] == 1962
    assert e["study_time"] == "2026-11-27T09:14:05"

def test_garbage_unmatched(conn):
    assert ingest.ingest(conn, mail("Ahoj", "nič", 7, frm="x@y.sk")) == "unmatched"

def test_dedup_same_mail_same_message_id_and_same_transfer(conn):
    raw = mail("ePACS notifikace", ep(), 8, frm=EPF)
    assert ingest.ingest(conn, raw) == "event" and ingest.ingest(conn, raw) == "duplicate"
    assert ingest.ingest(conn, mail("ePACS notifikace", ep(uid="9.9"), 8, frm=EPF)) == "duplicate"   # rovnaké Message-ID
    assert ingest.ingest(conn, mail("ePACS notifikace", ep(), 9, frm=EPF)) == "duplicate"           # rovnaké UID + začiatok prenosu
    assert len(evs(conn)) == 2          # SENT + RECV medzi našimi pracoviskami, nič navyše

def test_rc_masking():
    assert rbac.present_rc("ekonom", "9001019999") == "900101****"
    assert rbac.present_rc("admin", "9001019999") == "9001019999"
    assert rbac.present_rc("recepcia", "9001019999") == "9001019999"
    assert rbac.present_rc("marketing", "9001019999") == "9001019999"

def test_password_and_session(conn):
    uid = security.create_user(conn, "x", "tajne", "admin")
    assert security.verify_password("tajne", conn.execute("SELECT pass_hash FROM users").fetchone()[0])
    assert not security.verify_password("zle", conn.execute("SELECT pass_hash FROM users").fetchone()[0])
    t = security.new_session(conn, uid, 1); assert security.session_user(conn, t)["username"] == "x"
    security.end_session(conn, t); assert security.session_user(conn, t) is None

def mk(conn, role, services=()):
    return conn.execute("SELECT * FROM users WHERE id=?", (security.create_user(conn, role, "p", role, services=services),)).fetchone()

def test_recepcia_sees_only_assigned_and_ekonom_masked(conn):
    ingest.ingest(conn, mail("ePACS notifikace", ep(err="Ano"), 10, frm=EPF)); ingest.ingest(conn, mail(SUB.format("odoslaná pre"), T3, 11))
    rec, ek, ad = mk(conn, "recepcia", [iid(conn, VIV)]), mk(conn, "ekonom"), mk(conn, "admin")
    kw = dict(period="custom", start="2026-11-27", end="2026-11-27")
    r = stats.overview(conn, rec, **kw); assert [x["id"] for x in r["rows"]] == [iid(conn, VIV)] and r["kpi"]["sent"]["total"] == 1
    lib = iid(conn, LIB)
    assert stats.instance_events(conn, rec, lib) is None
    assert stats.instance_events(conn, ek, lib)[0]["patient_rc"] == "900101****"
    assert stats.instance_events(conn, ad, lib)[0]["patient_rc"] == "9001019999"
    a = stats.overview(conn, ad, **kw)
    assert a["kpi"]["sent"]["total"] == 2 and a["kpi"]["recv"]["total"] == 1 and a["kpi"]["errors"] == 2
    assert [x["own"] for x in a["rows"]][-2:] == [False, False]            # cudzie na konci

def test_compare_previous_year_and_new_workplace(conn):
    conn.execute("UPDATE instances SET since='2026-09-01' WHERE name=?", (VIV,)); conn.commit()
    ingest.ingest(conn, mail("ePACS notifikace", ep(), 12, frm=EPF))
    ingest.ingest(conn, mail("ePACS notifikace", ep(uid="1.2.4", start="2025-11-27 08:45:00"), 13, "Thu, 27 Nov 2025 09:00:00 +0000", frm=EPF))
    ingest.ingest(conn, mail(SUB.format("odoslaná pre"), T3, 14))
    ad = mk(conn, "admin")
    r = stats.overview(conn, ad, period="custom", start="2026-11-27", end="2026-11-27", compare=True)
    row = {x["name"]: x for x in r["rows"]}
    assert row[LIB]["delta_pct"] == 0 and row[VIV]["is_new"] is True and r["range"]["prev_from"] == "2025-11-27"

@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setenv("TELERADMON_DATA", str(tmp_path))
    from teleradmon import config
    cfg = config.load(); cfg["port"] = 0; cfg["bind"] = "127.0.0.1"
    c = db.connect(":memory:"); demo.seed(c, days=20)
    app = server.App(cfg, c); srv = server.serve(app)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()

def call(base, path, data=None, jar=None, host=None, headers=None):
    h = {"X-Requested-With": "telerad", "Content-Type": "application/json", **(headers or {})}
    if host: h["Host"] = host
    req = urllib.request.Request(base + path, data=json.dumps(data).encode() if data is not None else None, headers=h, method="POST" if data is not None else "GET")
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar if jar is not None else http.cookiejar.CookieJar()))
    try:
        r = op.open(req); return r.status, json.loads(r.read() or b"{}"), r.headers
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), e.headers

def test_web_flow(web):
    assert call(web, "/api/overview")[0] == 401
    assert call(web, "/api/health", host="evil.example")[0] == 421
    assert call(web, "/api/login", {"username": "admin", "password": "zle"})[0] == 401
    jar = http.cookiejar.CookieJar()
    st, me, hd = call(web, "/api/login", {"username": "admin", "password": "admin"}, jar)
    assert st == 200 and me["role"] == "admin" and me["caps"]["api"] is True
    assert "HttpOnly" in hd["Set-Cookie"] and "SameSite=Strict" in hd["Set-Cookie"] and "default-src 'self'" in hd["Content-Security-Policy"]
    st, o, _ = call(web, "/api/overview?period=30d&compare=1", jar=jar); assert st == 200 and len(o["trend"]) == 7 and any(not r["own"] for r in o["rows"])
    assert call(web, "/api/overview?period=zzz", jar=jar)[0] == 400
    assert call(web, "/api/unmatched", jar=jar)[0] == 200
    # CSRF hlavička
    req = urllib.request.Request(web + "/api/logout", data=b"{}", method="POST")
    with pytest.raises(urllib.error.HTTPError) as ei: urllib.request.urlopen(req)
    assert ei.value.code == 403

def test_web_rbac(web):
    jar = http.cookiejar.CookieJar(); call(web, "/api/login", {"username": "recepcia", "password": "recepcia"}, jar)
    st, o, _ = call(web, "/api/overview?period=year", jar=jar); assert st == 200 and len(o["rows"]) == 2
    assert call(web, "/api/unmatched", jar=jar)[0] == 403
    iid = o["rows"][0]["id"]; assert call(web, f"/api/instances/{iid}/events", jar=jar)[0] == 200
    other = next(i for i in range(1, 40) if i not in [r["id"] for r in o["rows"]])
    assert call(web, f"/api/instances/{other}/events", jar=jar)[0] == 404
    jar2 = http.cookiejar.CookieJar(); call(web, "/api/login", {"username": "ekonom", "password": "ekonom"}, jar2)
    st, o2, _ = call(web, "/api/overview?period=year", jar=jar2); eid = next(r["id"] for r in o2["rows"] if r["type"] == "EPACS")
    ev = call(web, f"/api/instances/{eid}/events", jar=jar2)[1]
    assert all("*" in (e["patient_rc"] or "*") for e in ev)


def test_event_detail_has_counterpart(conn):
    ingest.ingest(conn, mail("ePACS notifikace", ep(uid="9.9.9", sender="example-group.test - Example Group, a.s.", receiver="cudzia-a.test - Cudzia nemocnica A"), 1, frm=EPF))
    u = {"id": 0, "role": "admin"}
    rows = stats.instance_events(conn, u, iid(conn, "ePACS Example Group"))
    assert rows and "Cudzia nemocnica A" in rows[0]["counterpart"]


# ---- Admin: pracoviská, aliasy, používatelia
from teleradmon import admin

def test_admin_instances_and_aliases(conn):
    new = admin.save_instance(conn, {"type": "T3C", "name": "Nove Mesto", "since": "2026-10-01"})
    assert conn.execute("SELECT name, own FROM instances WHERE id=?", (new,)).fetchone()[:] == ("T3C Nove Mesto", 1)
    with pytest.raises(admin.AdminError): admin.save_instance(conn, {"type": "T3C", "name": "nove mesto"})          # duplicita (bez ohľadu na veľkosť)
    with pytest.raises(admin.AdminError): admin.save_instance(conn, {"type": "T3C", "name": "X", "since": "zle"})
    a = admin.add_alias(conn, new, "Nové Mesto")
    with pytest.raises(admin.AdminError) as ei: admin.add_alias(conn, iid(conn, "T3C Gama"), "nove  mesto")        # rovnaký normalizovaný alias
    assert ei.value.code == 409
    # nový alias sa hneď použije pri spracovaní
    assert ingest.ingest(conn, mail("T3C: Štúdia J***/27.11.2026 odoslaná pre Nové Mesto, s.r.o.", T3, "nm1")) == "event"
    assert evs(conn) == [("T3C Nove Mesto", "SENT")]
    conn.execute("DELETE FROM events"); conn.commit()
    admin.remove_alias(conn, a)
    with pytest.raises(admin.AdminError): admin.remove_alias(conn, a)
    admin.delete_instance(conn, new)
    foreign = iid(conn, FE)
    with pytest.raises(admin.AdminError): admin.delete_instance(conn, foreign)
    with pytest.raises(admin.AdminError): admin.add_alias(conn, foreign, "cokolvek")
    admin.save_instance(conn, {"id": foreign, "name": "hack", "since": "2025-01-01"})                              # cudzie: meno sa nezmení
    assert conn.execute("SELECT name FROM instances WHERE id=?", (foreign,)).fetchone()[0] == FE
    ingest.ingest(conn, mail("ePACS notifikace", ep(), 5, frm=EPF))
    with pytest.raises(admin.AdminError) as ei: admin.delete_instance(conn, iid(conn, LIB))                       # má históriu
    assert ei.value.code == 409
    assert any(i["name"] == LIB and i["events"] == 1 and i["aliases"] for i in admin.list_instances(conn))

def test_admin_users_rules(conn):
    adm = admin.save_user(conn, {"username": "boss", "password": "dlhe-heslo-1", "role": "admin"}, 0)
    with pytest.raises(admin.AdminError): admin.save_user(conn, {"username": "x", "password": "kratke", "role": "admin"}, adm)
    with pytest.raises(admin.AdminError): admin.save_user(conn, {"username": "boss", "password": "dlhe-heslo-1", "role": "ekonom"}, adm)   # duplicita
    with pytest.raises(admin.AdminError) as ei: admin.save_user(conn, {"id": adm, "role": "ekonom"}, 0)                                  # posledný admin
    assert ei.value.code == 409
    with pytest.raises(admin.AdminError): admin.save_user(conn, {"id": adm, "role": "admin", "active": False}, adm)                      # sám seba
    rec = admin.save_user(conn, {"username": "rec1", "password": "dlhe-heslo-2", "role": "recepcia", "services": [iid(conn, VIV)]}, adm)
    assert [u["services"] for u in admin.list_users(conn) if u["id"] == rec] == [[iid(conn, VIV)]]
    with pytest.raises(admin.AdminError): admin.save_user(conn, {"username": "rec2", "password": "dlhe-heslo-3", "role": "recepcia", "services": [iid(conn, FE)]}, adm)  # cudzie nie
    tok = security.new_session(conn, rec, 1); assert security.session_user(conn, tok)
    admin.save_user(conn, {"id": rec, "role": "ekonom", "password": "nove-heslo-99"}, adm)
    assert security.session_user(conn, tok) is None                                                       # zmena hesla ukončí relácie
    r = conn.execute("SELECT * FROM users WHERE id=?", (rec,)).fetchone()
    assert security.verify_password("nove-heslo-99", r["pass_hash"]) and not conn.execute("SELECT 1 FROM user_services WHERE user_id=?", (rec,)).fetchone()

def test_web_admin_rbac(web):
    jar = http.cookiejar.CookieJar(); call(web, "/api/login", {"username": "marketing", "password": "marketing"}, jar)
    assert call(web, "/api/admin/instances", jar=jar)[0] == 403 and call(web, "/api/admin/users", jar=jar)[0] == 403
    assert call(web, "/api/admin/instance/save", {"type": "T3C", "name": "X"}, jar)[0] == 403
    ja = http.cookiejar.CookieJar(); call(web, "/api/login", {"username": "admin", "password": "admin"}, ja)
    st, lst, _ = call(web, "/api/admin/instances", jar=ja); assert st == 200 and any(not i["own"] for i in lst)
    st, r, _ = call(web, "/api/admin/instance/save", {"type": "EPACS", "name": "Web Test"}, ja); assert st == 200
    assert call(web, "/api/admin/alias/add", {"instance_id": r["id"], "alias": "web.test"}, ja)[0] == 200
    assert call(web, "/api/admin/alias/add", {"instance_id": r["id"], "alias": "web.test"}, ja)[0] == 409
    assert call(web, "/api/admin/user/save", {"username": "novy", "password": "x"}, ja)[0] == 400
    assert any(u["username"] == "admin" for u in call(web, "/api/admin/users", jar=ja)[1])


def test_unmatched_assign_alias_reprocesses(conn):
    m = mail("ePACS notifikace", ep(uid="7.7", sender="neznama.test - Neznama nemocnica", receiver="cudzia-a.test - Cudzia A"), "um1", frm=EPF)
    assert ingest.ingest(conn, m) == "unmatched"
    ingest.ingest(conn, mail(SUB.format("odoslaná pre"), T3, "um2"))                       # normálny e-mail nie je dotknutý
    lst = admin.list_unmatched(conn)
    assert len(lst) == 1 and lst[0]["type"] == "EPACS" and "neznama.test - Neznama nemocnica" in lst[0]["suggest"]
    new = admin.save_instance(conn, {"type": "EPACS", "name": "Neznama"})
    res = admin.assign_unmatched(conn, new, "neznama.test", "Europe/Bratislava")
    assert res["event"] == 1 and admin.list_unmatched(conn) == []
    assert ("ePACS Neznama", "SENT") in evs(conn)
    # opakované spracovanie nič nezduplikuje
    assert ingest.reprocess_unmatched(conn) == {"event": 0, "ignored": 0, "unmatched": 0, "duplicate": 0}
    # zahodenie
    ingest.ingest(conn, mail("ePACS notifikace", ep(uid="8.8", sender="x.test - X", receiver="y.test - Y"), "um3", frm=EPF))
    uid = admin.list_unmatched(conn)[0]["id"]; admin.dismiss_unmatched(conn, uid)
    assert admin.list_unmatched(conn) == []
    with pytest.raises(admin.AdminError): admin.dismiss_unmatched(conn, uid)


# ---- Nastavenia: schránky, IMAP (falošný server), mapovanie fáz, retencia
from teleradmon import vault, imap_poller

def c_star(a): return any(str(c).startswith('UID ') for c in a[1:])

class FakeIMAP:
    store = {"INBOX": []}            # uid -> raw
    fail_login = False
    def __init__(self, host, port, ssl_context=None, timeout=None): self.sel = None
    def login(self, u, p):
        if FakeIMAP.fail_login or p != "tajne-heslo": raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")
        return "OK", []
    def create(self, f): FakeIMAP.store.setdefault(f, []); return "OK", []
    def response(self, name): return "OK", [b"77"]
    def select(self, f, readonly=False):
        if f not in FakeIMAP.store: return "NO", []
        self.sel = f; return "OK", [str(len(FakeIMAP.store[f])).encode()]
    def uid(self, cmd, *a):
        box = FakeIMAP.store[self.sel]
        if cmd == "search":
            lo = 1
            for c in a[1:]:
                if c.startswith("UID "): lo = int(c[4:].split(":")[0])
            FakeIMAP.criteria = a[1:]
            return "OK", [b" ".join(str(i + 1).encode() for i in range(len(box)) if box[i] is not None and i + 1 >= lo or (box[i] is not None and c_star(a) and i == len(box) - 1))]
        if cmd == "fetch": return "OK", [(b"1 (BODY[] {1}", box[int(a[0]) - 1]), b")"]
        if cmd == "copy": FakeIMAP.store[a[1]].append(box[int(a[0]) - 1]); return "OK", []
        if cmd == "store": box[int(a[0]) - 1] = None; return "OK", []
    def expunge(self): FakeIMAP.store[self.sel] = [x for x in FakeIMAP.store[self.sel] if x is not None]; return "OK", []
    def logout(self): return "BYE", []

import imaplib

@pytest.fixture()
def fakeimap(monkeypatch):
    vault._backend = {}
    FakeIMAP.store = {"INBOX": []}; FakeIMAP.fail_login = False
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP)
    yield FakeIMAP
    vault._backend = None

def test_mailbox_crud_test_and_poll(conn, fakeimap):
    cfg = {"timezone": "Europe/Bratislava", "imap_archive_folder": "Archiv"}
    with pytest.raises(admin.AdminError): admin.save_mailbox(conn, {"name": "M", "system": "T3C", "host": "bad host/x", "username": "u"})
    with pytest.raises(admin.AdminError): admin.save_mailbox(conn, {"name": "M", "system": "T3C", "host": "imap.test", "port": 99999, "username": "u"})
    mid = admin.save_mailbox(conn, {"name": "T3C schranka", "system": "T3C", "host": "imap.test", "username": "u", "password": "tajne-heslo", "mode": "archive"})
    lst = admin.list_mailboxes(conn)
    assert lst[0]["has_password"] and "password" not in lst[0] and "tajne" not in str(lst)          # heslo sa nikdy nevracia
    assert admin.test_mailbox(conn, mid) == {"ok": True, "messages": 0}
    fakeimap.store["INBOX"] += [mail(SUB.format("odoslaná pre"), T3, "im1"), mail(SUB.format("uložená inštitúciou"), T3, "im2"), b"nie je e-mail \xff"]
    assert admin.test_mailbox(conn, mid)["messages"] == 3                                         # test nič nemení
    n = imap_poller.poll_and_record(conn, conn.execute("SELECT * FROM mailboxes").fetchone(), cfg)
    assert n >= 2 and fakeimap.store["INBOX"] == [] and len(fakeimap.store["Archiv"]) == n
    assert (VIV, "SENT") in evs(conn) and (VIV, "RECV") in evs(conn)
    row = conn.execute("SELECT last_ok, last_error, last_count FROM mailboxes").fetchone(); assert row[0] and row[1] is None and row[2] == n
    # zlé heslo: chyba sa zaznamená, nepadne tichý úspech
    admin.save_mailbox(conn, {"id": mid, "name": "T3C schranka", "system": "T3C", "host": "imap.test", "username": "u", "password": "zle"})
    assert admin.test_mailbox(conn, mid)["ok"] is False
    with pytest.raises(Exception): imap_poller.poll_and_record(conn, conn.execute("SELECT * FROM mailboxes").fetchone(), cfg)
    assert "AUTHENTICATIONFAILED" in conn.execute("SELECT last_error FROM mailboxes").fetchone()[0]
    # úprava bez hesla heslo nezmaže
    admin.save_mailbox(conn, {"id": mid, "name": "T3C schranka", "system": "T3C", "host": "imap.test", "username": "u"})
    assert vault.get(f"mailbox-{mid}") == "zle"
    admin.delete_mailbox(conn, mid); assert vault.get(f"mailbox-{mid}") is None

def test_settings_validation_and_t3c_map(conn):
    cfg = {"timezone": "Europe/Bratislava", "imap_poll_seconds": 60, "imap_archive_folder": "A", "retention_days": 0}
    for bad in ({"timezone": "Mars/Olympus"}, {"imap_poll_seconds": 5}, {"retention_days": 7}, {"imap_archive_folder": ""}):
        with pytest.raises(admin.AdminError): admin.save_settings(conn, cfg, {"general": bad})
    with pytest.raises(admin.AdminError): admin.save_settings(conn, cfg, {"t3c_map": {"SENT": "NIECO"}})
    admin.save_settings(conn, cfg, {"general": {"imap_poll_seconds": 120, "retention_days": 365}, "t3c_map": {"SENT": "SENT", "STORED": "RECV", "DOWNLOADED": "RECV"}})
    assert cfg["imap_poll_seconds"] == 120 and admin.get_settings(conn, cfg)["t3c_map"]["DOWNLOADED"] == "RECV"
    c2 = {"timezone": "x", "imap_poll_seconds": 1, "imap_archive_folder": "x", "retention_days": 0}; admin.apply_general(conn, c2)      # prežije reštart
    assert c2["retention_days"] == 365
    # mapovanie sa použije hneď: stiahnutá => príjem
    assert ingest.ingest(conn, mail(SUB.format("stiahnutá inštitúciou"), T3, "st-dl")) == "event"

def test_retention_purges_personal_data_only(conn):
    ingest.ingest(conn, ep(uid="r.1") if False else mail("ePACS notifikace", ep(uid="r.1"), "ret1", frm=EPF))
    row = conn.execute("SELECT day, patient_name, patient_rc FROM events").fetchone(); assert row[1] and row[2]
    from datetime import date, timedelta
    assert imap_poller.purge_personal(conn, 0) == {"events": 0, "mails": 0}
    assert imap_poller.purge_personal(conn, 365, today=date.fromisoformat(row[0])) == {"events": 0, "mails": 0}        # ešte v lehote
    r = imap_poller.purge_personal(conn, 365, today=date.fromisoformat(row[0]) + timedelta(days=400))
    total = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    assert r["events"] == total >= 1 and r["mails"] >= 1
    assert not conn.execute("SELECT 1 FROM events WHERE patient_name IS NOT NULL OR patient_rc IS NOT NULL").fetchone()      # osobné údaje preč
    assert conn.execute("SELECT COUNT(*) FROM events WHERE direction IS NOT NULL").fetchone()[0] == total                   # štatistika ostáva

def test_web_settings_rbac(web):
    jar = http.cookiejar.CookieJar(); call(web, "/api/login", {"username": "recepcia", "password": "recepcia"}, jar)
    for pth in ("/api/admin/mailboxes", "/api/admin/settings"): assert call(web, pth, jar=jar)[0] == 403
    assert call(web, "/api/admin/mailbox/test", {"id": 1}, jar)[0] == 403 and call(web, "/api/admin/settings/save", {}, jar)[0] == 403
    ja = http.cookiejar.CookieJar(); call(web, "/api/login", {"username": "admin", "password": "admin"}, ja)
    st, s, _ = call(web, "/api/admin/settings", jar=ja); assert st == 200 and s["general"]["timezone"] and s["stages"]
    assert call(web, "/api/admin/settings/save", {"general": {"timezone": "Mars/X"}}, ja)[0] == 400


def test_parser_test_dry_run(conn, web):
    before = conn.execute("SELECT (SELECT COUNT(*) FROM events)+(SELECT COUNT(*) FROM raw_mails)+(SELECT COUNT(*) FROM unmatched)").fetchone()[0]
    r = admin.parser_test(conn, {"subject": "T3C: Štúdia J***/27.11.2026 odoslaná pre Gama", "text": T3}, "Europe/Bratislava")
    assert r["kind"] == "T3C" and r["result"] == "event" and r["events"][0]["workplace"] == "T3C Gama" and r["events"][0]["direction"] == "SENT"
    r = admin.parser_test(conn, {"subject": "T3C: Štúdia J***/27.11.2026 vytvorená pre Gama", "text": T3}, "Europe/Bratislava")
    assert r["result"] == "ignored"
    r = admin.parser_test(conn, {"subject": "ePACS notifikace", "text": ep(sender="neznama.test - X", receiver="y.test - Y")}, "Europe/Bratislava")
    assert r["result"] == "unmatched" and "ani odosielateľ" in r["reason"]
    r = admin.parser_test(conn, {"text": "From: a@b.test\nSubject: ePACS notifikace\n\nnic zmysluplne"}, "Europe/Bratislava")
    assert r["result"] == "parse_error"
    with pytest.raises(admin.AdminError): admin.parser_test(conn, {"text": "bez predmetu"}, "Europe/Bratislava")
    with pytest.raises(admin.AdminError): admin.parser_test(conn, {"text": ""}, "Europe/Bratislava")
    # ostrá databáza sa nezmenila
    assert before == conn.execute("SELECT (SELECT COUNT(*) FROM events)+(SELECT COUNT(*) FROM raw_mails)+(SELECT COUNT(*) FROM unmatched)").fetchone()[0]
    jar = http.cookiejar.CookieJar(); call(web, "/api/login", {"username": "recepcia", "password": "recepcia"}, jar)
    assert call(web, "/api/admin/parser/test", {"subject": "x", "text": "y"}, jar)[0] == 403


# ---- API tokeny, REST v1, RSS
from teleradmon import tokens

def raw_get(base, path, headers=None):
    req = urllib.request.Request(base + path, headers=headers or {})
    try:
        r = urllib.request.urlopen(req); return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers

def test_tokens_lifecycle(conn):
    tid, tok = tokens.create(conn, "Grafana", "api", "marketing", 30)
    assert tok.startswith("tm_") and len(tok) > 30
    assert tok not in str(conn.execute("SELECT * FROM api_tokens").fetchall()[0][:])       # v DB nie je token, len hash
    assert tokens.authenticate(conn, tok, "api")["role"] == "marketing"
    assert tokens.authenticate(conn, tok, "rss") is None and tokens.authenticate(conn, tok + "x", "api") is None
    assert tokens.list_tokens(conn)[0]["last_used"]
    conn.execute("UPDATE api_tokens SET expires='2000-01-01T00:00:00+00:00'"); conn.commit()
    assert tokens.authenticate(conn, tok, "api") is None and tokens.list_tokens(conn)[0]["expired"]
    for bad in (("", "api", "admin"), ("x", "ftp", "admin"), ("x", "api", "ekonom"), ("x", "api", "recepcia")):
        with pytest.raises(tokens.TokenError): tokens.create(conn, *bad)
    with pytest.raises(tokens.TokenError): tokens.create(conn, "x", "api", "admin", 99999)
    tokens.revoke(conn, tid)
    with pytest.raises(tokens.TokenError): tokens.revoke(conn, tid)

def test_web_api_v1_and_rss(web):
    ja = http.cookiejar.CookieJar(); call(web, "/api/login", {"username": "admin", "password": "admin"}, ja)
    st, r, _ = call(web, "/api/admin/token/create", {"name": "t1", "kind": "api", "role": "marketing"}, ja); assert st == 200
    api_tok = r["token"]
    st, r, _ = call(web, "/api/admin/token/create", {"name": "feed", "kind": "rss", "role": "marketing"}, ja); rss_tok = r["token"]
    assert [t["name"] for t in call(web, "/api/admin/tokens", jar=ja)[1]] == ["feed", "t1"]
    assert "token_hash" not in json.dumps(call(web, "/api/admin/tokens", jar=ja)[1])
    H = {"Authorization": "Bearer " + api_tok}
    st, body, _ = raw_get(web, "/api/v1/overview?period=7d", H); d = json.loads(body)
    assert st == 200 and "kpi" in d and any(r["own"] for r in d["rows"])
    assert raw_get(web, "/api/v1/instances", H)[0] == 200
    iid_ = json.loads(raw_get(web, "/api/v1/instances", H)[1])[0]["id"]
    assert raw_get(web, f"/api/v1/instances/{iid_}/events", H)[0] == 200
    assert raw_get(web, "/api/v1/overview")[0] == 401                                              # bez tokenu
    assert raw_get(web, "/api/v1/overview", {"Authorization": "Bearer zly"})[0] == 401
    assert raw_get(web, "/api/v1/overview", {"Authorization": "Bearer " + rss_tok})[0] == 401      # RSS token nie je API token
    assert raw_get(web, "/api/v1/admin/users", H)[0] == 404 and raw_get(web, "/api/v1/unmatched", H)[0] == 404
    assert call(web, "/api/overview", headers=H)[0] == 401                                         # token nefunguje na cookie API
    assert call(web, "/api/admin/tokens", headers=H)[0] == 401
    # RSS
    st, body, hd = raw_get(web, "/rss/feed.xml?token=" + rss_tok)
    assert st == 200 and "rss+xml" in hd["Content-Type"]
    import xml.etree.ElementTree as ET
    root = ET.fromstring(body); titles = [i.findtext("title") for i in root.iter("item")]
    assert any(t.startswith("Súhrn za") for t in titles)
    assert "Testova" not in body.decode() and "9001019999" not in body.decode()                    # žiadne osobné údaje
    assert raw_get(web, "/rss/feed.xml?token=" + api_tok)[0] == 401 and raw_get(web, "/rss/feed.xml")[0] == 401
    # revoke -> okamžite prestane fungovať
    tid = [t["id"] for t in call(web, "/api/admin/tokens", jar=ja)[1] if t["name"] == "t1"][0]
    assert call(web, "/api/admin/token/revoke", {"id": tid}, ja)[0] == 200 and raw_get(web, "/api/v1/overview", H)[0] == 401
    # ostatné roly nemajú prístup k správe tokenov
    jm = http.cookiejar.CookieJar(); call(web, "/api/login", {"username": "marketing", "password": "marketing"}, jm)
    assert call(web, "/api/admin/tokens", jar=jm)[0] == 403 and call(web, "/api/admin/token/create", {"name": "x", "kind": "api", "role": "admin"}, jm)[0] == 403


# ---- Ranný report
import smtplib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from teleradmon import report, vault

TZ = "Europe/Bratislava"

class FakeSMTP:
    sent, logins, started = [], [], []
    def __init__(self, host, port, timeout=0, context=None): self.host, self.port = host, port
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def starttls(self, context=None): FakeSMTP.started.append(self.host)
    def login(self, u, p): FakeSMTP.logins.append((u, p))
    def send_message(self, m): FakeSMTP.sent.append(m)

@pytest.fixture
def rconn(monkeypatch):
    monkeypatch.setattr(vault, "_backend", {})
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP); monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    FakeSMTP.sent, FakeSMTP.logins, FakeSMTP.started = [], [], []
    c = db.connect(":memory:"); demo.seed(c, days=20)
    return c

GOOD = {"enabled": True, "send_time": "06:30", "weekdays": [0, 1, 2, 3, 4], "recipients": "a@example.test, b@example.test\nA@example.test",
        "smtp": {"host": "smtp.example.test", "port": 465, "security": "ssl", "username": "robot", "from_addr": "robot@example.test", "password": "tajne-heslo"}}

def test_report_config_validation(rconn):
    report.save_config(rconn, GOOD)
    pub = report.public(rconn)
    assert pub["config"]["recipients"] == ["a@example.test", "b@example.test"] and pub["config"]["smtp"]["has_password"]
    assert "tajne-heslo" not in json.dumps(pub) and "tajne-heslo" not in str(rconn.execute("SELECT * FROM settings").fetchall())
    for bad in ({"send_time": "25:00"}, {"weekdays": []}, {"recipients": "nie-adresa"}, {"smtp": {"security": "none"}}, {"smtp": {"port": 0}}, {"smtp": {"host": "zly host!"}}):
        with pytest.raises(admin.AdminError): report.save_config(rconn, bad)
    with pytest.raises(admin.AdminError): report.save_config(rconn, {"enabled": True, "recipients": "", "smtp": {"host": ""}})        # zapnúť bez údajov nejde

def test_report_content_and_send(rconn):
    report.save_config(rconn, GOOD)
    subj, html, text = report.build(rconn, TZ)
    assert "denný report" in subj and "Odoslané" in html and "Pracoviská s aktivitou" in text
    assert "Testova" not in html + text and "9001019999" not in html + text
    assert report.send(rconn, TZ) == 2 and len(FakeSMTP.sent) == 2 and FakeSMTP.logins == [("robot", "tajne-heslo")]
    m = FakeSMTP.sent[0]; assert m["To"] == "a@example.test" and m.is_multipart() and m["From"] == "robot@example.test"
    assert report.send(rconn, TZ, ["x@example.test"]) == 1
    report.save_config(rconn, {"smtp": {"security": "starttls", "port": 587}}); report.send(rconn, TZ, ["x@example.test"]); assert FakeSMTP.started
    vault._backend.clear()
    with pytest.raises(report.ReportError): report.send(rconn, TZ)                                    # chýba heslo

def test_report_scheduler(rconn):
    report.save_config(rconn, GOOD)
    mon = datetime(2026, 11, 30, 6, 0, tzinfo=ZoneInfo(TZ))                                            # pondelok
    assert report.tick(rconn, TZ, mon) is None                                                         # skoro
    assert report.tick(rconn, TZ, mon.replace(hour=6, minute=31)) == "sent" and len(FakeSMTP.sent) == 2
    assert report.tick(rconn, TZ, mon.replace(hour=9)) is None                                         # dnes už odoslané
    assert report.tick(rconn, TZ, mon + timedelta(days=5, hours=7)) is None                            # sobota – nepracovný deň
    tue = mon + timedelta(days=1, hours=7)
    assert report.tick(rconn, TZ, tue) == "sent"
    # chyby: opakovanie po 10 min, najviac 3 pokusy
    wed = mon + timedelta(days=2, hours=7)
    def boom(conn, tz): raise report.ReportError("SMTP padlo")
    assert report.tick(rconn, TZ, wed, boom) == "error" and report.tick(rconn, TZ, wed + timedelta(minutes=5), boom) is None
    assert report.tick(rconn, TZ, wed + timedelta(minutes=11), boom) == "error" and report.tick(rconn, TZ, wed + timedelta(minutes=22), boom) == "error"
    assert report.tick(rconn, TZ, wed + timedelta(minutes=40), boom) is None                           # 3 pokusy vyčerpané
    assert "SMTP padlo" in report.get_state(rconn)["last_error"]
    assert report.tick(rconn, TZ, wed + timedelta(days=1)) == "sent"                                   # ďalší deň funguje
    report.save_config(rconn, {"enabled": False}); assert report.tick(rconn, TZ, wed + timedelta(days=7, hours=1)) is None

def test_web_report_endpoints(web):
    jm = http.cookiejar.CookieJar(); call(web, "/api/login", {"username": "marketing", "password": "marketing"}, jm)
    for pth in ("/api/admin/report", "/api/admin/report/preview"): assert call(web, pth, jar=jm)[0] == 403
    assert call(web, "/api/admin/report/save", {"enabled": False}, jm)[0] == 403 and call(web, "/api/admin/report/send", {}, jm)[0] == 403
    ja = http.cookiejar.CookieJar(); call(web, "/api/login", {"username": "admin", "password": "admin"}, ja)
    assert call(web, "/api/admin/report", jar=ja)[1]["config"]["send_time"] == "06:30"
    req = urllib.request.Request(web + "/api/admin/report/preview"); op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(ja)); r = op.open(req)
    body = r.read().decode(); assert "Denný report" in body and "frame-ancestors 'self'" in r.headers["Content-Security-Policy"]
    assert call(web, "/api/admin/report/send", {"to": "zle"}, ja)[0] == 400
    assert call(web, "/api/admin/report/send", {"to": "x@example.test"}, ja)[0] == 502                # SMTP nie je nastavený
    assert call(web, "/api/admin/report/save", {"send_time": "99:99"}, ja)[0] == 400


# ---- LDAP (ldap3 MOCK_SYNC – bez skutočného servera)
from teleradmon import ldap_auth
from ldap3 import Server, Connection, MOCK_SYNC

@pytest.fixture
def ldapc(monkeypatch):
    monkeypatch.setattr(vault, "_backend", {"ldap": "svcpw"})
    srv = Server("mock")
    seed = Connection(srv, user="cn=svc,dc=ex,dc=test", password="svcpw", client_strategy=MOCK_SYNC)
    G = lambda n: f"CN={n},OU=Groups,DC=ex,DC=test"
    def add(dn, sam, disp, pw, groups=()):
        seed.strategy.add_entry(dn, {"objectClass": "user", "sAMAccountName": sam, "displayName": disp, "userPassword": pw, "memberOf": list(groups)})
    seed.strategy.add_entry("cn=svc,dc=ex,dc=test", {"objectClass": "user", "userPassword": "svcpw", "sAMAccountName": "svc"})
    add("cn=jana,ou=u,dc=ex,dc=test", "jana", "Jana Nová", "jana-pw1", [G("TM-Admins")])
    add("cn=peter,ou=u,dc=ex,dc=test", "peter", "Peter Mix", "peter-pw1", [G("TM-Marketing"), G("tm-admins")])        # silnejšia rola vyhrá
    add("cn=karol,ou=u,dc=ex,dc=test", "karol", "Karol Bez", "karol-pw1", [G("Ine")])
    add("cn=rea,ou=u,dc=ex,dc=test", "rea", "Rea Recepcna", "rea-pw1", [G("TM-Recepcia")])
    seed.bind()
    monkeypatch.setattr(ldap_auth, "_factory", lambda cfg, dn, pw: _mock_open(srv, dn, pw))
    c = db.connect(":memory:"); demo.seed(c, days=5)
    ldap_auth.save_config(c, {"enabled": True, "url": "ldaps://ldap.example.test", "bind_dn": "cn=svc,dc=ex,dc=test", "base_dn": "dc=ex,dc=test",
        "group_roles": [{"group": G("TM-Admins"), "role": "admin"}, {"group": G("TM-Marketing"), "role": "marketing"}, {"group": G("TM-Recepcia"), "role": "recepcia"}]})
    return c

def _mock_open(srv, dn, pw):
    c = Connection(srv, user=dn, password=pw, client_strategy=MOCK_SYNC, raise_exceptions=True); c.bind(); return c

def test_ldap_config_validation(ldapc):
    base = {"url": "ldaps://x.example.test", "bind_dn": "cn=a", "base_dn": "dc=a", "group_roles": [{"group": "g", "role": "admin"}], "enabled": True}
    for bad in ({"url": "http://x"}, {"url": "ldap://x.example.test", "starttls": False}, {"user_filter": "(uid=*)"}, {"user_filter": "(uid={username}"},
                {"group_roles": [{"group": "g", "role": "root"}]}, {"timeout": 1}, {"display_attr": "bad attr"}, {"group_roles": [], "enabled": True}):
        with pytest.raises(admin.AdminError): ldap_auth.save_config(ldapc, {**base, **bad})
    ldap_auth.save_config(ldapc, {"url": "ldap://localhost", "starttls": False})                                  # lokálny test bez TLS je povolený
    pub = ldap_auth.public(ldapc); assert pub["config"]["has_password"] and "svcpw" not in json.dumps(pub)

def test_ldap_lookup_and_provision(ldapc):
    cfg = ldap_auth.get_config(ldapc)
    lu = ldap_auth.lookup(cfg, "jana", "jana-pw1"); assert lu == {"username": "jana", "display": "Jana Nová", "role": "admin"}
    assert ldap_auth.lookup(cfg, "peter", "peter-pw1")["role"] == "admin"                                         # viac skupín -> najsilnejšia
    assert ldap_auth.lookup(cfg, "jana", "zle") is None and ldap_auth.lookup(cfg, "nikto", "x") is None
    assert ldap_auth.lookup(cfg, "karol", "karol-pw1") is None                                                    # bez mapovanej skupiny
    assert ldap_auth.lookup(cfg, "jana", "") is None and ldap_auth.lookup(cfg, "", "x") is None                  # prázdne heslo = žiaden anonymný bind
    assert ldap_auth.lookup(cfg, "*", "x") is None and ldap_auth.lookup(cfg, "jana)(sAMAccountName=*", "x") is None  # injekcia do filtra
    u = ldap_auth.provision(ldapc, lu); assert u["source"] == "ldap" and u["role"] == "admin" and u["pass_hash"] == "!"
    assert not security.verify_password("!", u["pass_hash"]) and not security.verify_password("", u["pass_hash"])
    # druhé prihlásenie aktualizuje rolu, vypnutý účet sa neobnoví
    ldapc.execute("UPDATE users SET active=0 WHERE id=?", (u["id"],)); ldapc.commit()
    assert ldap_auth.provision(ldapc, lu) is None
    # lokálny účet rovnakého mena sa nikdy neprepíše
    security.create_user(ldapc, "lokalny", "heslo-1234", "ekonom"); assert ldap_auth.provision(ldapc, {"username": "lokalny", "display": "x", "role": "admin"}) is None
    assert ldapc.execute("SELECT role,source FROM users WHERE username='lokalny'").fetchone()[:] == ("ekonom", "local")
    # recepcia: služby ostávajú, pri inej role sa zmažú
    rea = ldap_auth.provision(ldapc, ldap_auth.lookup(cfg, "rea", "rea-pw1")); assert rea["role"] == "recepcia"
    admin.save_user(ldapc, {"id": rea["id"], "role": "recepcia", "services": [iid(ldapc, VIV)], "active": True}, 0)
    ldap_auth.provision(ldapc, ldap_auth.lookup(cfg, "rea", "rea-pw1")); assert ldapc.execute("SELECT COUNT(*) FROM user_services WHERE user_id=?", (rea["id"],)).fetchone()[0] == 1
    with pytest.raises(admin.AdminError) as ei: admin.save_user(ldapc, {"id": rea["id"], "role": "admin", "active": True}, 0)   # rolu určuje LDAP
    assert ei.value.code == 409
    with pytest.raises(admin.AdminError): admin.save_user(ldapc, {"id": rea["id"], "role": "recepcia", "active": True, "password": "nove-heslo-1"}, 0)

def test_ldap_infrastructure_error_and_test(ldapc, monkeypatch):
    cfg = ldap_auth.get_config(ldapc)
    t = ldap_auth.test(cfg, "jana", "jana-pw1"); assert t["ok"] and t["role"] == "admin" and t["groups"] == 1 and t["password"] == "heslo je správne"
    assert not ldap_auth.test(cfg, "jana", "zle")["ok"] and not ldap_auth.test(cfg, "nikto")["ok"]
    assert ldap_auth.test(cfg, "karol")["role"] is None and ldap_auth.test(cfg, "")["ok"]
    monkeypatch.setattr(vault, "_backend", {"ldap": "zle-heslo-servisneho-uctu"})
    with pytest.raises(ldap_auth.LdapError): ldap_auth.lookup(cfg, "jana", "jana-pw1")                           # zlý servisný účet = chyba infraštruktúry, nie „zlé heslo“

def test_web_ldap_login(web, monkeypatch):
    # v `web` fixture nie je LDAP zapnutý: lokálne prihlásenie funguje, neznámy používateľ je 401 (nie 503)
    assert call(web, "/api/login", {"username": "admin", "password": "admin"}, http.cookiejar.CookieJar())[0] == 200
    assert call(web, "/api/login", {"username": "nikto", "password": "nic"}, http.cookiejar.CookieJar())[0] == 401
    jm = http.cookiejar.CookieJar(); call(web, "/api/login", {"username": "marketing", "password": "marketing"}, jm)
    assert call(web, "/api/admin/ldap", jar=jm)[0] == 403 and call(web, "/api/admin/ldap/test", {"username": "x"}, jm)[0] == 403
    ja = http.cookiejar.CookieJar(); call(web, "/api/login", {"username": "admin", "password": "admin"}, ja)
    assert call(web, "/api/admin/ldap", jar=ja)[0] == 200 and call(web, "/api/admin/ldap/save", {"url": "http://zle"}, ja)[0] == 400
    assert call(web, "/api/admin/ldap/test", {"username": "x"}, ja)[0] == 502                                    # nie je nastavený server


def test_web_ldap_login_end_to_end(ldapc, tmp_path, monkeypatch):
    monkeypatch.setenv("TELERADMON_DATA", str(tmp_path))
    from teleradmon import config
    cfg = config.load(); cfg["port"] = 0; cfg["bind"] = "127.0.0.1"
    app = server.App(cfg, ldapc); srv = server.serve(app); threading.Thread(target=srv.serve_forever, daemon=True).start()
    web = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        jar = http.cookiejar.CookieJar()
        st, me, _ = call(web, "/api/login", {"username": "jana", "password": "jana-pw1"}, jar)
        assert st == 200 and me["role"] == "admin" and me["display"] == "Jana Nová" and call(web, "/api/me", jar=jar)[0] == 200
        assert call(web, "/api/login", {"username": "jana", "password": "zle"}, http.cookiejar.CookieJar())[0] == 401
        assert call(web, "/api/login", {"username": "karol", "password": "karol-pw1"}, http.cookiejar.CookieJar())[0] == 401        # bez skupiny
        assert call(web, "/api/login", {"username": "admin", "password": "admin"}, http.cookiejar.CookieJar())[0] == 200               # lokálny účet funguje ďalej
        assert call(web, "/api/login", {"username": "admin", "password": "jana-pw1"}, http.cookiejar.CookieJar())[0] == 401           # lokálny účet nejde cez LDAP
        assert call(web, "/api/login", {"username": "jana", "password": "!"}, http.cookiejar.CookieJar())[0] == 401
        # servisný účet nefunguje -> 503, nie 401
        monkeypatch.setattr(vault, "_backend", {"ldap": "zle"})
        assert call(web, "/api/login", {"username": "peter", "password": "peter-pw1"}, http.cookiejar.CookieJar())[0] == 503
        assert call(web, "/api/login", {"username": "admin", "password": "admin"}, http.cookiejar.CookieJar())[0] == 200               # lokálny admin sa dostane dnu aj pri výpadku LDAP
    finally:
        srv.shutdown()


def test_parser_real_world_shapes():
    # tvary z reálnych e-mailov (anonymizované): prázdna inštitúcia v ePACS, viacslovná pseudo-modalita v T3C
    from teleradmon import parsers
    ep = ("ODESÍLATEL: a.sk - Odosielatel\nPŘÍJEMCE:   b.cz - Prijemca\n\nPACIENT: Novak Jan - 1001184789\n\n"
          "STUDIE: UID: '1.2.3' Datum: '20261023' Čas: '131345.3580' Modality: 'DX,SR' Instituce: '' Popis: 'Rameno L'\n"
          "Počet sérií: 2\nPočet snímků: 4\nDošlo k chybě: Ne\n\nZačátek přenosu: 2026-11-27 13:57:51\nKonec přenosu:   2026-11-27 13:57:56\n")
    r = parsers.parse("EPACS", "ePACS notifikace", ep)
    assert r["institution"] in (None, "") and r["modalities"] == ["DX", "SR"] and r["images"] == 4
    t3 = ("Štúdia B***/12.10.2026 odoslaná pre NsP Testovo\nMeno pacienta: B***\nRok narodenia: 1966\nPohlavie: Žena\n"
          "Modality: MR, PR, SR, Lekárske správy\nČas štúdie: 12.10.2026 17:05:48\n")
    r = parsers.parse("T3C", "T3C: Štúdia B***/12.10.2026 odoslaná pre NsP Testovo", t3)
    assert r["stage"] == "SENT" and r["institution"] == "NsP Testovo" and "Lekárske správy" in r["modalities"]


def test_backup_run_rotation_and_tick(conn, tmp_path, monkeypatch):
    from teleradmon import backup
    import sqlite3, datetime as dt
    monkeypatch.setenv("TELERADMON_DATA", str(tmp_path))
    backup.save_config(conn, {"keep": 2, "dir": str(tmp_path / "zal"), "time": "00:00"})
    with pytest.raises(backup.BackupError): backup.save_config(conn, {"time": "25:00"})
    with pytest.raises(backup.BackupError): backup.save_config(conn, {"keep": 0})
    names = []
    for i in range(3):
        n = backup.run(conn, "Europe/Bratislava"); names.append(n)
        # meno obsahuje sekundy; zosunieme ho dozadu, aby sa tri zálohy za sekundu nezlúčili
        f = tmp_path / "zal" / n; f.rename(tmp_path / "zal" / f"telerad-20200101-00000{i}.db"); 
    assert [b["name"] for b in backup.list_backups(conn)] == ["telerad-20200101-000002.db", "telerad-20200101-000001.db"]
    n = backup.run(conn, "Europe/Bratislava")
    assert len(backup.list_backups(conn)) == 2                                         # rotácia na 2 kusy
    c2 = sqlite3.connect(str(tmp_path / "zal" / n)); assert c2.execute("SELECT COUNT(*) FROM instances").fetchone()[0] == conn.execute("SELECT COUNT(*) FROM instances").fetchone()[0]
    # plánovač: dnes už raz bežal -> druhýkrát nič
    backup.tick(conn, "Europe/Bratislava"); first = backup.state(conn); assert first["ok"] and first["day"]
    backup.tick(conn, "Europe/Bratislava"); assert backup.state(conn) == first          # dnes už raz bežala


def test_backup_tick_failure_backs_off(conn, tmp_path, monkeypatch):
    from teleradmon import backup
    monkeypatch.setenv("TELERADMON_DATA", str(tmp_path))
    backup.save_config(conn, {"time": "00:00", "dir": str(tmp_path / "zal")})
    calls = []
    monkeypatch.setattr(backup, "run", lambda *a, **k: (calls.append(1), (_ for _ in ()).throw(backup.BackupError("disk plný")))[1])
    backup.tick(conn, "Europe/Bratislava"); backup.tick(conn, "Europe/Bratislava")
    assert len(calls) == 1 and backup.state(conn)["ok"] is False                       # po chybe sa 10 min neopakuje


def test_make_cert_and_https_serves(tmp_path, monkeypatch):
    import ssl
    from teleradmon import backup, config
    monkeypatch.setenv("TELERADMON_DATA", str(tmp_path))
    c, k = backup.make_cert(["telerad.test", "127.0.0.1"])
    with pytest.raises(backup.BackupError): backup.make_cert(["x"])                    # neprepíše existujúci
    cfg = config.load(); cfg["port"] = 0; cfg["bind"] = "127.0.0.1"
    info = backup.cert_info(cfg); assert info["enabled"] and info["self_signed"] and "telerad.test" in info["names"] and info["days_left"] > 700
    app = server.App(cfg, db.connect(":memory:")); assert app.tls
    srv = server.serve(app); threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctx = ssl.create_default_context(cafile=c)
        r = urllib.request.urlopen(f"https://127.0.0.1:{srv.server_address[1]}/api/health", context=ctx)
        assert r.status == 200 and "max-age" in r.headers["Strict-Transport-Security"]
    finally: srv.shutdown()


def test_web_backup_endpoints(web):
    jar = http.cookiejar.CookieJar()
    assert call(web, "/api/login", {"username": "admin", "password": "admin"}, jar)[0] == 200
    st, d, _ = call(web, "/api/admin/backup", jar=jar); assert st == 200 and d["tls"]["enabled"] is False and d["config"]["keep"] == 14
    assert call(web, "/api/admin/backup/save", {"keep": 5}, jar)[0] == 200
    assert call(web, "/api/admin/backup/save", {"time": "zle"}, jar)[0] == 400
    st, r, _ = call(web, "/api/admin/backup/run", {}, jar); assert st == 200 and r["name"].startswith("telerad-")
    assert call(web, "/api/admin/backup", jar=jar)[1]["backups"][0]["name"] == r["name"]
    j2 = http.cookiejar.CookieJar(); assert call(web, "/api/login", {"username": "ekonom", "password": "ekonom"}, j2)[0] == 200
    assert call(web, "/api/admin/backup", jar=j2)[0] == 403


def test_runner_starts_and_stops_cleanly(tmp_path, monkeypatch):
    from teleradmon import config, runner
    monkeypatch.setenv("TELERADMON_DATA", str(tmp_path))
    cfg = config.load(); cfg["port"] = 0; cfg["bind"] = "127.0.0.1"; cfg["imap_poll_seconds"] = 3600
    stop = threading.Event(); box = {}
    t = threading.Thread(target=runner.run_server, args=(cfg, stop), kwargs={"on_ready": lambda s: box.setdefault("port", s.server_address[1])}, daemon=True)
    t.start()
    for _ in range(50):
        if "port" in box: break
        threading.Event().wait(0.1)
    assert urllib.request.urlopen(f"http://127.0.0.1:{box['port']}/api/health").status == 200
    stop.set(); t.join(10); assert not t.is_alive()


def test_cli_create_admin_noninteractive_and_service_guard(tmp_path, monkeypatch, capsys):
    from teleradmon import __main__ as m, db
    monkeypatch.setenv("TELERADMON_DATA", str(tmp_path)); monkeypatch.setenv("TELERADMON_ADMIN_PASSWORD", "ci-test-password-1")
    monkeypatch.setattr("sys.argv", ["teleradmon", "create-admin", "--admin-user", "ciadmin"]); m.main()
    assert db.connect().execute("SELECT role FROM users WHERE username='ciadmin'").fetchone()[0] == "admin"
    monkeypatch.setattr("sys.argv", ["teleradmon", "service", "status"])
    with pytest.raises(SystemExit) as e: m.main()                                      # mimo Windows: zrozumiteľná chyba, nie traceback
    assert "pywin32" in str(e.value)


def test_windows_scripts_are_ascii_and_installer_present():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    for f in list((root / "scripts").glob("*.ps1")) + list((root / "scripts").glob("*.cmd")) + [root / "installer" / "TeleradMonitor.iss"]:
        f.read_bytes().decode("ascii") if f.name != "build.ps1" and f.name != "check-env.ps1" and f.name != "run-dev.ps1" and f.name != "test.ps1" else None
    assert "service-install.ps1" in (root / "installer" / "TeleradMonitor.iss").read_text()


def test_excluded_modalities_and_scope_and_senders(conn):
    from teleradmon import admin
    ingest.ingest(conn, mail("ePACS notifikace", ep(), 20, frm=EPF)); ingest.ingest(conn, mail(SUB.format("odoslaná pre"), T3, 21))
    ad = mk(conn, "admin"); kw = dict(period="custom", start="2026-11-27", end="2026-11-27")
    a = stats.overview(conn, ad, **kw); names = dict(a["modalities"])
    assert "MR" in names and "SR" not in names and "Lekárske správy" not in names and "PR" in names     # predvolene vynechané DOC, SR, Lekárske správy
    cfg = {"timezone": "Europe/Bratislava", "imap_poll_seconds": 60, "imap_archive_folder": "x", "retention_days": 0}
    admin.save_settings(conn, cfg, {"excluded_modalities": "DOC, Lekárske správy"})                      # SR sa už počíta, diakritika/veľkosť nezáleží
    assert "SR" in dict(stats.overview(conn, ad, **kw)["modalities"])
    admin.save_settings(conn, cfg, {"excluded_modalities": "lekarske SPRAVY, mr"})
    m = dict(stats.overview(conn, ad, **kw)["modalities"]); assert "MR" not in m and "Lekárske správy" not in m and "SR" in m
    # rozsah pracovísk
    al, own, fo = (stats.overview(conn, ad, scope=s, **kw) for s in ("ALL", "OWN", "FOREIGN"))
    ids = lambda r: sorted(x["id"] for x in r["rows"])
    assert ids(own) + ids(fo) == sorted(ids(al)) or sorted(ids(own) + ids(fo)) == ids(al)
    assert all(x["own"] for x in own["rows"]) and not any(x["own"] for x in fo["rows"])
    tot = lambda r: r["kpi"]["sent"]["total"] + r["kpi"]["recv"]["total"]
    assert tot(own) + tot(fo) == tot(al) and al["kpi"]["own"]["s"] + al["kpi"]["foreign"]["s"] == al["kpi"]["sent"]["total"]
    with pytest.raises(ValueError): stats.overview(conn, ad, scope="X", **kw)
    # odosielatelia T3C v nastaveniach
    other = mail("Nieco", T3, 22, frm="noreply@ina-domena.sk")
    assert parsers.detect_kind(parsers.read_message(other), ingest.t3c_senders(conn)) == "EPACS"
    admin.save_settings(conn, cfg, {"t3c_senders": ["tatramed.sk", "ina-domena.sk"]})
    assert parsers.detect_kind(parsers.read_message(other), ingest.t3c_senders(conn)) == "T3C"
    with pytest.raises(admin.AdminError): admin.save_settings(conn, cfg, {"t3c_senders": " , "})
    assert admin.get_settings(conn, cfg)["t3c_senders"] == ["tatramed.sk", "ina-domena.sk"]


def test_local_addresses_allowed_and_in_cert(tmp_path, monkeypatch):
    from teleradmon import config
    monkeypatch.setenv("TELERADMON_DATA", str(tmp_path))
    monkeypatch.setattr(config, "local_addresses", lambda: {"10.20.1.46", "srv1"})
    assert {"10.20.1.46", "srv1", "localhost"} <= set(config.load()["allowed_hosts"])
    (tmp_path / "config.json").write_text('{"allow_local_addresses": false}')
    assert "10.20.1.46" not in config.load()["allowed_hosts"]
    assert not any(a.startswith("169.254.") for a in config.local_addresses())


def test_tls_modes_and_mailbox_settings(conn, tmp_path):
    import ssl
    from teleradmon import tlsutil, admin, report
    assert tlsutil.make_context().verify_flags & ssl.VERIFY_X509_STRICT                  # predvolene prísne
    r = tlsutil.make_context("relaxed"); assert not r.verify_flags & ssl.VERIFY_X509_STRICT and r.verify_mode == ssl.CERT_REQUIRED and r.check_hostname
    i = tlsutil.make_context("insecure"); assert i.verify_mode == ssl.CERT_NONE and not i.check_hostname
    with pytest.raises(tlsutil.TlsError): tlsutil.make_context("x")
    with pytest.raises(tlsutil.TlsError): tlsutil.make_context("strict", str(tmp_path / "nie.pem"))
    mid = admin.save_mailbox(conn, {"name": "M", "system": "EPACS", "host": "imap.example.com", "username": "u", "tls_mode": "relaxed", "security": "starttls", "port": 143})
    m = [x for x in admin.list_mailboxes(conn) if x["id"] == mid][0]; assert m["tls_mode"] == "relaxed" and m["ca_file"] == "" and m["security"] == "starttls"
    with pytest.raises(admin.AdminError): admin.save_mailbox(conn, {"id": mid, "name": "M", "system": "EPACS", "host": "imap.example.com", "username": "u", "security": "plain"})
    with pytest.raises(admin.AdminError): admin.save_mailbox(conn, {"id": mid, "name": "M", "system": "EPACS", "host": "imap.example.com", "username": "u", "tls_mode": "zle"})
    with pytest.raises(admin.AdminError): admin.save_mailbox(conn, {"id": mid, "name": "M", "system": "EPACS", "host": "imap.example.com", "username": "u", "ca_file": str(tmp_path / "nie.pem")})
    assert report.get_config(conn)["smtp"]["tls_mode"] == "strict"
    report.save_config(conn, {"smtp": {"host": "smtp.example.com", "port": 465, "security": "ssl", "tls_mode": "relaxed"}})
    assert report.get_config(conn)["smtp"]["tls_mode"] == "relaxed"


def test_https_idle_connection_does_not_block_server(tmp_path, monkeypatch):
    import ssl, socket
    from teleradmon import backup, config
    monkeypatch.setenv("TELERADMON_DATA", str(tmp_path))
    c, k = backup.make_cert(["127.0.0.1"])
    cfg = config.load(); cfg["port"] = 0; cfg["bind"] = "127.0.0.1"
    srv = server.serve(server.App(cfg, db.connect(":memory:"))); threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    idle = [socket.create_connection(("127.0.0.1", port)) for _ in range(3)]          # spojenia, ktoré nikdy nepošlú ClientHello
    try:
        ctx = ssl.create_default_context(cafile=c)
        for _ in range(3):
            assert urllib.request.urlopen(f"https://127.0.0.1:{port}/api/health", context=ctx, timeout=5).status == 200
    finally:
        for s_ in idle: s_.close()
        srv.shutdown()


def test_invalid_config_json_gives_clear_error(tmp_path, monkeypatch):
    from teleradmon import config
    monkeypatch.setenv("TELERADMON_DATA", str(tmp_path))
    (tmp_path / "config.json").write_text('{"port": 8445,\n "allowed_hosts": ["10.0.0.1"],\n}')
    with pytest.raises(SystemExit) as e: config.load()
    assert ("riadok 2" in str(e.value) or "riadok 3" in str(e.value)) and "config.json" in str(e.value)   # číslo riadku závisí od verzie Pythonu
    (tmp_path / "config.json").write_bytes(b'\xef\xbb\xbf{"port": 8446}')               # BOM z Poznámkového bloku
    assert config.load()["port"] == 8446


def test_local_addresses_has_time_limit(monkeypatch):
    import time
    from teleradmon import config
    monkeypatch.setattr(config, "_local_addresses_raw", lambda: time.sleep(30) or {"x"})
    t = time.time(); r = config.local_addresses(timeout=0.3)
    assert time.time() - t < 3 and r == set()


def test_catalog_import_export_roundtrip(tmp_path):
    import pytest
    from teleradmon import admin, db
    conn = db.connect(tmp_path / "t.db")
    data = {"EPACS": [{"name": "Alfa", "aliases": ["alfa.sk", "Alfa Poliklinika"]}], "T3C": [{"name": "Beta"}]}
    r = admin.import_catalog(conn, data)
    assert r["workplaces"] >= 2 and r["aliases"] >= 3
    again = admin.import_catalog(conn, data)
    assert again == {"workplaces": 0, "aliases": 0}
    out = admin.export_catalog(conn)
    assert out["EPACS"][0]["name"] == "Alfa" and "alfa.sk" in out["EPACS"][0]["aliases"]
    assert out["T3C"][0]["name"] == "Beta"
    for bad in ([], {"X": []}, {"EPACS": "a"}, {"EPACS": [1]}, {"EPACS": [{"name": ""}]}):
        with pytest.raises(admin.AdminError):
            admin.import_catalog(conn, bad)


def test_readonly_mode_never_modifies_mailbox(conn, fakeimap):
    cfg = {"timezone": "Europe/Bratislava", "imap_archive_folder": "Archiv"}
    mid = admin.save_mailbox(conn, {"name": "RO", "system": "T3C", "host": "imap.test", "username": "u", "password": "tajne-heslo", "since": "2026-11-01"})
    assert admin.list_mailboxes(conn)[0]["mode"] == "readonly" and admin.list_mailboxes(conn)[0]["since"] == "2026-11-01"
    with pytest.raises(admin.AdminError): admin.save_mailbox(conn, {"id": mid, "name": "RO", "system": "T3C", "host": "imap.test", "username": "u", "since": "1.11.2026"})
    fakeimap.store["INBOX"] += [mail(SUB.format("odoslaná pre"), T3, "ro1")]
    row = lambda: conn.execute("SELECT * FROM mailboxes").fetchone()
    assert imap_poller.poll_and_record(conn, row(), cfg) == 1
    assert len(fakeimap.store["INBOX"]) == 1 and "Archiv" not in fakeimap.store          # nič nezmazané ani presunuté
    assert row()["last_uid"] == 1 and row()["uidvalidity"] == 77
    assert "SINCE 01-Nov-2026" in fakeimap.criteria
    assert imap_poller.poll_and_record(conn, row(), cfg) == 0                             # nič nové -> nič znova
    fakeimap.store["INBOX"] += [mail(SUB.format("uložená inštitúciou"), T3, "ro2")]
    assert imap_poller.poll_and_record(conn, row(), cfg) == 1 and row()["last_uid"] == 2
    admin.save_mailbox(conn, {"id": mid, "name": "RO", "system": "T3C", "host": "imap.test", "username": "u", "since": "2026-10-01"})
    assert row()["last_uid"] == 0                                                          # zmena dátumu = čítať odznova (duplicity sa vyfiltrujú)


def test_unmatched_detail_junk_and_autoreply(conn):
    assert ingest.ingest(conn, mail("Automatická odpoveď: ePACS notifikace", "Som mimo", "ar1", frm=EPF)) == "ignored"
    ingest.ingest(conn, mail("test", "ahoj", "jk1", frm=EPF))
    ingest.ingest(conn, mail("ePACS notifikace", ep(uid="9.9", sender="x.test - X", receiver="y.test - Y"), "jk2", frm=EPF))
    lst = admin.list_unmatched(conn)
    cats = {u["subject"]: u["category"] for u in lst}
    assert cats["test"] == "junk" and cats["ePACS notifikace"] == "workplace"
    ws = [u for u in lst if u["category"] == "workplace"][0]
    assert ws["sender"].startswith("x.test") and ws["receiver"].startswith("y.test") and ws["from"]
    d = admin.unmatched_detail(conn, [u for u in lst if u["category"] == "junk"][0]["id"])
    assert d["body"] == "ahoj" and d["subject"] == "test"
    with pytest.raises(admin.AdminError): admin.unmatched_detail(conn, 99999)
    assert admin.dismiss_junk(conn) == {"dismissed": 1}
    assert [u["category"] for u in admin.list_unmatched(conn)] == ["workplace"]
