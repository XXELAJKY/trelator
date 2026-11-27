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
