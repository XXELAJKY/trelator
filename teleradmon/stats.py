"""Štatistiky – všetko filtrované na serveri podľa povolených inštancií."""
from datetime import date, timedelta
from zoneinfo import ZoneInfo
from datetime import datetime
from . import rbac, ingest

PERIODS = ("today", "yesterday", "7d", "30d", "month", "year", "custom")

def today(tz="Europe/Bratislava") -> date:
    return datetime.now(ZoneInfo(tz)).date()

def period_range(period: str, ref: date, start=None, end=None):
    if period == "today":      return ref, ref
    if period == "yesterday":  d = ref - timedelta(days=1); return d, d
    if period == "7d":         return ref - timedelta(days=6), ref
    if period == "30d":        return ref - timedelta(days=29), ref
    if period == "month":      return ref.replace(day=1), ref
    if period == "year":       return ref.replace(month=1, day=1), ref
    if period == "custom" and start and end:
        return date.fromisoformat(start), date.fromisoformat(end)
    raise ValueError("neplatné obdobie")

def minus_year(d: date) -> date:
    try:
        return d.replace(year=d.year - 1)
    except ValueError:           # 29. 2.
        return d.replace(year=d.year - 1, day=28)

def _ids(conn, user, system):
    ids = rbac.allowed_instance_ids(conn, user)
    if system in ("EPACS", "T3C") and ids:
        q = ",".join("?" * len(ids))
        ids = [r[0] for r in conn.execute(f"SELECT id FROM instances WHERE type=? AND id IN ({q})", [system, *ids])]
    return ids

def _agg(conn, ids, d1, d2):
    """instance_id -> dict súčtov za rozsah."""
    if not ids: return {}
    q = ",".join("?" * len(ids))
    out = {}
    for r in conn.execute(
            f"SELECT instance_id, SUM(direction='SENT') s, SUM(direction='RECV') r, SUM(series) ser, SUM(images) img, "
            f"SUM(COALESCE(error,0)) err, MAX(notified_at) last FROM events "
            f"WHERE day BETWEEN ? AND ? AND instance_id IN ({q}) GROUP BY instance_id", [d1.isoformat(), d2.isoformat(), *ids]):
        out[r["instance_id"]] = dict(r)
    return out

def overview(conn, user, period="today", system="ALL", compare=False, start=None, end=None, tz="Europe/Bratislava", scope="ALL"):
    ref = today(tz)
    d1, d2 = period_range(period, ref, start, end)
    ids = _ids(conn, user, system)
    if scope not in ("ALL", "OWN", "FOREIGN"): raise ValueError("Neplatný rozsah pracovísk")
    if scope != "ALL" and ids:
        q0 = ",".join("?" * len(ids))
        ids = [r[0] for r in conn.execute(f"SELECT id FROM instances WHERE own=? AND id IN ({q0})", [1 if scope == "OWN" else 0, *ids])]
    cur = _agg(conn, ids, d1, d2)
    p1, p2 = minus_year(d1), minus_year(d2)
    prev = _agg(conn, ids, p1, p2) if compare else {}
    insts = {r["id"]: r for r in conn.execute("SELECT * FROM instances WHERE id IN (%s)" % ",".join("?" * len(ids)), ids)} if ids else {}

    # modality (počty výskytov) per inštancia
    mods = {}; excl = ingest.excluded_modalities(conn)
    if ids:
        q = ",".join("?" * len(ids))
        for r in conn.execute(
                f"SELECT e.instance_id iid, m.modality mo, COUNT(*) n FROM events e JOIN event_modalities m ON m.event_id=e.id "
                f"WHERE e.day BETWEEN ? AND ? AND e.instance_id IN ({q}) GROUP BY e.instance_id, m.modality",
                [d1.isoformat(), d2.isoformat(), *ids]):
            if ingest.norm(r["mo"]) in excl: continue
            mods.setdefault(r["iid"], {})[r["mo"]] = r["n"]

    rows, tot = [], {"EPACS": {"s": 0, "r": 0}, "T3C": {"s": 0, "r": 0}}
    split = {"own": {"s": 0, "r": 0}, "foreign": {"s": 0, "r": 0}}
    ser = img = err = 0
    cs = ps = cr = pr = cser = pser = 0
    for iid, inst in sorted(insts.items(), key=lambda kv: (not kv[1]["own"], kv[1]["name"])):
        c = cur.get(iid, {})
        s, r = int(c.get("s") or 0), int(c.get("r") or 0)
        is_e = inst["type"] == "EPACS"
        t = tot[inst["type"]]; t["s"] += s; t["r"] += r
        sp = split["own" if inst["own"] else "foreign"]; sp["s"] += s; sp["r"] += r
        if is_e:
            ser += int(c.get("ser") or 0); img += int(c.get("img") or 0); err += int(c.get("err") or 0)
        row = {"id": iid, "name": inst["name"], "type": inst["type"], "mailbox": inst["mailbox"],
               "last": c.get("last") or None, "sent": s, "recv": r, "total": s + r,
               "series": int(c.get("ser") or 0) if is_e else None, "images": int(c.get("img") or 0) if is_e else None,
               "errors": int(c.get("err") or 0) if is_e else None,
               "healthy": not inst["last_poll_error"], "poll_error": inst["last_poll_error"],
               "modalities": sorted(mods.get(iid, {}).items(), key=lambda kv: -kv[1])[:3]}
        if compare:
            if inst["since"] > p2.isoformat():
                row["delta_pct"], row["is_new"] = None, True
            else:
                pv = prev.get(iid, {}); pt = int(pv.get("s") or 0) + int(pv.get("r") or 0)
                row["delta_pct"] = round((s + r - pt) * 100 / pt) if pt else None
                row["is_new"] = False
                cs += s; ps += int(pv.get("s") or 0); cr += r; pr += int(pv.get("r") or 0)
                if is_e: cser += int(c.get("ser") or 0); pser += int(pv.get("ser") or 0)
        row["own"] = bool(inst["own"]); rows.append(row)

    def pct(c, p): return round((c - p) * 100 / p) if p else None
    kpi = {"sent": {"total": tot["EPACS"]["s"] + tot["T3C"]["s"], "epacs": tot["EPACS"]["s"], "t3c": tot["T3C"]["s"]},
           "recv": {"total": tot["EPACS"]["r"] + tot["T3C"]["r"], "epacs": tot["EPACS"]["r"], "t3c": tot["T3C"]["r"]},
           "own": split["own"], "foreign": split["foreign"], "series": ser, "images": img, "errors": err,
           "error_pct": round(err * 100 / (tot["EPACS"]["s"] + tot["EPACS"]["r"]), 1) if (tot["EPACS"]["s"] + tot["EPACS"]["r"]) else 0.0}
    if compare:
        kpi["sent"]["delta_pct"] = pct(cs, ps); kpi["recv"]["delta_pct"] = pct(cr, pr); kpi["series_delta_pct"] = pct(cser, pser)

    # trend – posledných 7 dní vrátane dneška
    days = [(ref - timedelta(days=i)) for i in range(6, -1, -1)]
    trend = {d.isoformat(): {"sent": 0, "recv": 0} for d in days}
    if ids:
        q = ",".join("?" * len(ids))
        for r in conn.execute(f"SELECT day, SUM(direction='SENT') s, SUM(direction='RECV') r FROM events "
                              f"WHERE day BETWEEN ? AND ? AND instance_id IN ({q}) GROUP BY day",
                              [days[0].isoformat(), days[-1].isoformat(), *ids]):
            trend[r["day"]] = {"sent": int(r["s"]), "recv": int(r["r"])}
    modtot = {}
    for per in mods.values():
        for k, v in per.items(): modtot[k] = modtot.get(k, 0) + v
    return {"range": {"from": d1.isoformat(), "to": d2.isoformat(), "prev_from": p1.isoformat(), "prev_to": p2.isoformat()},
            "kpi": kpi, "trend": [{"day": k, **v} for k, v in trend.items()],
            "modalities": sorted(modtot.items(), key=lambda kv: -kv[1]), "rows": rows}

def instance_events(conn, user, instance_id, day=None, direction=None, limit=200):
    if instance_id not in rbac.allowed_instance_ids(conn, user):
        return None
    sql = "SELECT * FROM events WHERE instance_id=?"; args = [instance_id]
    if day: sql += " AND day=?"; args.append(day)
    if direction in ("SENT", "RECV"): sql += " AND direction=?"; args.append(direction)
    sql += " ORDER BY notified_at DESC LIMIT ?"; args.append(min(limit, 1000))
    out = []
    for e in conn.execute(sql, args):
        mods = [r[0] for r in conn.execute("SELECT modality FROM event_modalities WHERE event_id=?", (e["id"],))]
        out.append({"id": e["id"], "notified_at": e["notified_at"], "direction": e["direction"], "modalities": mods,
                    "patient_name": e["patient_name"], "patient_rc": rbac.present_rc(user["role"], e["patient_rc"]),
                    "study_time": e["study_time"], "counterpart": e["counterpart"], "description": e["description"], "series": e["series"],
                    "images": e["images"], "error": e["error"]})
    return out
