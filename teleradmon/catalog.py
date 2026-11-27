"""Zoznam NAŠICH pracovísk načítaný zo súboru JSON (príkaz `init --file workplaces.json`) – v repozitári sú len vymyslené príklady.
Skutočný zoznam patrí do privátneho súboru mimo repozitára. Pracoviská sa dajú definovať aj ručne v aplikácii.
Všetko, čo nie je naše, je „cudzie" a spadá pod jedno spoločné pracovisko za systém.

Formát: {"EPACS": [{"name": "...", "aliases": ["...", ...]}], "T3C": [...]}
Alias sa hľadá v texte e-mailu bez ohľadu na diakritiku, veľkosť písmen a interpunkciu; pri viacerých zhodách vyhráva najdlhší.
"""
import json

EXAMPLE = {
    "EPACS": [
        {"name": "Alfa Praha", "aliases": ["alfa.test", "Alfa Praha"]},
        {"name": "Beta Centrum", "aliases": ["beta.test", "Beta Centrum"]},
        {"name": "Example Group", "aliases": ["example-group.test", "Example Group"]},
    ],
    "T3C": [
        {"name": "Gama", "aliases": ["Gama"]},
        {"name": "Gama PET/CT", "aliases": ["Gama PET/CT"]},
        {"name": "Delta Kramáre", "aliases": ["Delta Kramáre"]},
        {"name": "Epsilon Mesto", "aliases": ["Epsilon Mesto"]},
        {"name": "Beta Centrum", "aliases": ["Beta Centrum"]},
        {"name": "Zeta Mesto", "aliases": ["Zeta Mesto"]},
        {"name": "Zeta Mesto – MR Okres", "aliases": ["Zeta Mesto MR Okres", "MR Okres"]},
    ],
}
FOREIGN = {"EPACS": "ePACS – cudzie", "T3C": "T3C – cudzie"}

def load_file(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)

def _prefix(typ):
    return "ePACS " if typ == "EPACS" else "T3C "

def seed_catalog(conn, data=None, mailbox_epacs="", mailbox_t3c=""):
    """Idempotentne založí pracoviská, aliasy a dve „cudzie" pracoviská."""
    data = data or EXAMPLE
    for typ in ("EPACS", "T3C"):
        for w in data.get(typ, []):
            full = _prefix(typ) + w["name"]
            r = conn.execute("SELECT id FROM instances WHERE name=?", (full,)).fetchone()
            iid = r[0] if r else conn.execute("INSERT INTO instances(name,type,mailbox,own) VALUES(?,?,?,1)",
                                               (full, typ, mailbox_epacs if typ == "EPACS" else mailbox_t3c)).lastrowid
            for a in w["aliases"]:
                conn.execute("INSERT OR IGNORE INTO instance_aliases(instance_id,alias) VALUES(?,?)", (iid, a))
    ensure_foreign(conn)
    conn.commit()

def ensure_foreign(conn):
    for typ, name in FOREIGN.items():
        if not conn.execute("SELECT 1 FROM instances WHERE name=?", (name,)).fetchone():
            conn.execute("INSERT INTO instances(name,type,own) VALUES(?,?,0)", (name, typ))
    conn.commit()
