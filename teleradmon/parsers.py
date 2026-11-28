"""Parsovanie notifikačných e-mailov T3C/Redimed a ePACS.

POZOR: formát je odvodený zo špecifikácie, nie z reálnych správ. Pred ostrým
nasadením treba overiť na 10–20 anonymizovaných vzorkách (Testovací parser).
"""
import email, re
from email import policy
from datetime import datetime

SPAM = re.compile(r"\*{2,}\s*SPAM\s*\*{2,}\s*", re.I)
BANNER = re.compile(r"^.*POZOR!\s*:.*$", re.I | re.M)

class ParseError(Exception):
    pass

def read_message(raw: bytes) -> dict:
    msg = email.message_from_bytes(raw, policy=policy.default)
    subject = SPAM.sub("", str(msg.get("Subject", "") or "")).strip()
    body = ""
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is not None:
        body = part.get_content()
        if part.get_content_type() == "text/html":
            body = re.sub(r"<(br|/p|/div|/tr)[^>]*>", "\n", body, flags=re.I)
            body = re.sub(r"<[^>]+>", " ", body)
    body = BANNER.sub("", body)
    date = None
    try:
        date = email.utils.parsedate_to_datetime(str(msg.get("Date")))
    except Exception:
        pass
    return {"subject": subject, "body": body.strip(), "from": str(msg.get("From", "")),
            "message_id": str(msg.get("Message-ID", "") or "").strip("<> "), "date": date}

def _fields(body: str) -> dict:
    out = {}
    for line in body.splitlines():
        m = re.match(r"^\s*([^:\n]{2,40}?)\s*:\s*(.*?)\s*$", line)
        if m:
            out.setdefault(_norm(m.group(1)), m.group(2))
    return out

def _norm(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in s if not unicodedata.combining(c)).strip()

def _mods(s):
    return [m.strip().upper() if len(m.strip()) <= 3 else m.strip()
            for m in re.split(r"[,;/]", s or "") if m.strip()]

def _int(s):
    m = re.search(r"\d+", (s or "").replace(" ", ""))
    return int(m.group()) if m else None

def _dt(date_s, time_s=None):
    """Vráti naive ISO 'YYYY-MM-DDTHH:MM:SS' alebo None."""
    s = f"{date_s or ''} {time_s or ''}".strip()
    for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
                "%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).isoformat()
        except ValueError:
            pass
    return None

T3C_STAGES = {"vytvorená": "CREATED", "vytvorena": "CREATED", "dostupná": "AVAILABLE", "dostupna": "AVAILABLE",
              "odoslaná": "SENT", "odoslana": "SENT", "uložená": "STORED", "ulozena": "STORED",
              "stiahnutá": "DOWNLOADED", "stiahnuta": "DOWNLOADED"}
T3C_SUBJECT = re.compile(r"[Šš]túdia\s+(?P<init>\S+?)/(?P<date>\d{1,2}\.\d{1,2}\.\d{4})\s+"
                         r"(?P<stage>vytvorená|vytvorena|dostupná|dostupna|odoslaná|odoslana|uložená|ulozena|stiahnutá|stiahnuta)\s+"
                         r"(?:pre|inštitúciou|institúciou|instituciou)\s+(?P<inst>.+?)\s*$", re.I)

def parse_t3c(subject: str, body: str) -> dict:
    """T3C notifikácia = jedna fáza životného cyklu štúdie (vytvorená, dostupná, odoslaná, uložená, stiahnutá)."""
    m = T3C_SUBJECT.search(subject) or T3C_SUBJECT.search(body.split("\n\n")[0] if body else "") or \
        next((mm for mm in (T3C_SUBJECT.search(l) for l in body.splitlines()) if mm), None)
    if not m:
        raise ParseError("T3C: predmet nezodpovedá vzoru 'Štúdia X/dátum <fáza> <inštitúcia>'")
    f = _fields(body)
    stage = T3C_STAGES[m.group("stage").lower()]
    return {"kind": "T3C", "stage": stage, "institution": m.group("inst").strip(),
            "patient_name": f.get("meno pacienta"), "patient_birth_year": _int(f.get("rok narodenia")),
            "patient_sex": f.get("pohlavie"), "patient_rc": None,
            "modalities": _mods(f.get("modality")), "study_time": _dt(f.get("cas studie")) or f.get("cas studie"),
            "series": None, "images": None, "error": None, "study_uid": None, "description": None}

_STUDY_KV = re.compile(r"([A-Za-zÁ-ž]+):\s*'([^']*)'")

def parse_epacs(subject: str, body: str) -> dict:
    f = _fields(body)
    if "odesilatel" not in f and "prijemce" not in f:
        raise ParseError("ePACS: chýba pole ODESÍLATEL aj PŘÍJEMCE")
    st = {_norm(k): v for k, v in _STUDY_KV.findall(f.get("studie", "") + " " + " ".join(
        l for l in body.splitlines() if l.strip().upper().startswith("STUDIE")))}
    pac = f.get("pacient") or ""
    name, rc = pac, None
    m = re.match(r"^(.*?)\s*-\s*([0-9/]{6,12})\s*$", pac)
    if m:
        name, rc = m.group(1), m.group(2).replace("/", "")
    d, t = st.get("datum"), (st.get("cas") or "")
    study_time = None
    if d and re.fullmatch(r"\d{8}", d) and re.match(r"\d{6}", t):
        study_time = f"{d[:4]}-{d[4:6]}-{d[6:]}T{t[:2]}:{t[2:4]}:{t[4:6]}"
    err = f.get("doslo k chybe")
    return {"kind": "EPACS", "sender": f.get("odesilatel"), "receiver": f.get("prijemce"),
            "patient_name": name or None, "patient_rc": rc, "patient_birth_year": None, "patient_sex": None,
            "study_uid": st.get("uid"), "study_time": study_time, "modalities": _mods(st.get("modality")),
            "institution": st.get("instituce") or None, "description": st.get("popis"),
            "series": _int(f.get("pocet serii")), "images": _int(f.get("pocet snimku")),
            "error": None if err is None else (1 if _norm(err).startswith("ano") else 0),
            "transfer_start": _dt(f.get("zacatek prenosu")), "transfer_end": _dt(f.get("konec prenosu"))}

def detect_kind(msg: dict, senders=("tatramed.sk",)) -> str:
    """Typ notifikácie podľa odosielateľa/predmetu/tela (jedna schránka môže mať oba typy)."""
    if any(x and x in msg["from"].lower() for x in senders) or re.match(r"\s*T3C\s*:", msg["subject"], re.I) or T3C_SUBJECT.search(msg["subject"]):
        return "T3C"
    return "EPACS"

def parse(kind: str, subject: str, body: str) -> dict:
    return parse_t3c(subject, body) if kind == "T3C" else parse_epacs(subject, body)
