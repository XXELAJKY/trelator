"""Demo dáta: syntetické e-maily vo formáte reálnych vzoriek T3C/ePACS prejdú reálnym ingestom."""
import random
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from . import ingest, security, catalog

# (typ, názov v katalógu | None = cudzie, text do e-mailu, váha)
TRAFFIC = [
    ("EPACS", "Alfa Praha", "alfa.test - Alfa a.s.", 0.30),
    ("EPACS", "Beta Centrum", "beta.test - Beta Centrum", 0.25),
    ("EPACS", "Example Group", "example-group.test - Example Group, a.s.", 0.25),
    ("EPACS", None, "cudzia-a.test - Cudzia nemocnica A", 0.12),
    ("EPACS", None, "cudzia-b.test - Cudzia nemocnica B", 0.12),
    ("T3C", "Gama", "Gama, s.r.o. - GA", 0.30),
    ("T3C", "Delta Kramáre", "Delta Kramáre", 0.22),
    ("T3C", "Epsilon Mesto", "Epsilon Mesto", 0.20),
    ("T3C", None, "Cudzia nemocnica A", 0.10),
    ("T3C", None, "Cudzia nemocnica B", 0.15),
]
PAT = [("Testova Anna", "9001019999"), ("Novak Petr", "9101019998"), ("Horvathova Eva", "9201019997"), ("Kovac Jan", "8501019996")]
EP_MODS = ["PR,MR", "DX,SR", "CT", "MR,SR", "US"]; T3C_MODS = ["MR", "MR, SR, Lekárske správy", "CT", "MR, OT, SR"]

def _mail(frm, subject, body, when, mid):
    m = EmailMessage(); m["Subject"] = subject; m["Date"] = when.strftime("%a, %d %b %Y %H:%M:%S +0000")
    m["Message-ID"] = f"<{mid}@demo>"; m["From"] = frm
    m.set_content("POZOR! : Tento email prichádza zo serverov mimo siete.\n\n\n" + body)
    return m.as_bytes()

def seed(conn, days=400, rng_seed=7):
    rnd = random.Random(rng_seed)
    catalog.seed_catalog(conn)
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    n = 0
    for d in range(days):
        day = now - timedelta(days=d, hours=rnd.randint(0, 6))
        base = 0.3 if day.weekday() >= 5 else 1.0
        for typ, name, label, w in TRAFFIC:
            for _ in range(int(rnd.randint(8, 40) * w * base * (1.15 if d < 200 else 1.0))):
                when = day - timedelta(minutes=rnd.randint(0, 600)); p = rnd.choice(PAT); n += 1
                if typ == "T3C":
                    stage = rnd.choice(["odoslaná pre", "uložená inštitúciou", "stiahnutá inštitúciou", "dostupná pre"])
                    sd = f"{when.day}.{when.month}.{when.year}"
                    subj = f"T3C: Štúdia {p[0][0]}***/{sd} {stage} {label}"
                    body = (f"Štúdia {p[0][0]}***/{sd} {stage} {label}\nMeno pacienta: {p[0][0]}***\nRok narodenia: {rnd.randint(1940, 2015)}\n"
                            f"Pohlavie: {rnd.choice(['Muž', 'Žena'])}\nModality: {rnd.choice(T3C_MODS)}\nČas štúdie: {sd} {when:%H:%M:%S}\n")
                    ingest.ingest(conn, _mail("noreply@tatramed.sk", subj, body, when, n))
                else:
                    own, other = "example-group.test - Example Group, a.s.", label
                    sent = rnd.random() < 0.8
                    if name == "Example Group": sent, other = True, "beta.test - Beta Centrum"
                    t = when - timedelta(minutes=2)
                    body = (f"ODESÍLATEL: {own if sent else other}\nPŘÍJEMCE:   {other if sent else own}\n\nPACIENT: {p[0]} - {p[1]}\n\n"
                            f"STUDIE: UID: '1.3.6.1.4.1.20468.2.305.0.1.{n}' Datum: '{when:%Y%m%d}' Čas: '{when:%H%M%S}.000000' "
                            f"Modality: '{rnd.choice(EP_MODS)}' Instituce: 'Alfa Praha' Popis: 'Koleno'\n"
                            f"Počet sérií: {rnd.randint(1, 16)}\nPočet snímků: {rnd.randint(1, 1200)}\nDošlo k chybě: {'Ano' if rnd.random() < 0.03 else 'Ne'}\n\n"
                            f"Začátek přenosu: {t:%Y-%m-%d %H:%M:%S}\nKonec přenosu:   {when:%Y-%m-%d %H:%M:%S}\n")
                    ingest.ingest(conn, _mail("epacs@example.test", "ePACS notifikace", body, when, n))
    ingest.ingest(conn, _mail("epacs@example.test", "ePACS notifikace", "Nezmysel bez polí\n", now, "x1"))
    ids = {r["name"]: r["id"] for r in conn.execute("SELECT id,name FROM instances")}
    security.create_user(conn, "admin", "admin", "admin", "Demo Admin")
    security.create_user(conn, "marketing", "marketing", "marketing", "Demo Marketing")
    security.create_user(conn, "ekonom", "ekonom", "ekonom", "Demo Ekonóm")
    security.create_user(conn, "recepcia", "recepcia", "recepcia", "Demo Recepcia",
                         services=[ids["ePACS Alfa Praha"], ids["T3C Gama"]])
