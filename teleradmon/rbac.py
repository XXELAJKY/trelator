"""Oprávnenia podľa rolí – vynucované na serveri."""
ROLES = ("admin", "marketing", "ekonom", "recepcia")

CAPS = {
    "admin":     {"settings": True,  "users": True,  "api": True,  "rss": True,  "rc": "full",   "all_services": True},
    "marketing": {"settings": False, "users": False, "api": False, "rss": True,  "rc": "full",   "all_services": True},
    "ekonom":    {"settings": False, "users": False, "api": False, "rss": False, "rc": "masked", "all_services": True},
    "recepcia":  {"settings": False, "users": False, "api": False, "rss": False, "rc": "full",   "all_services": False},
}

def caps(role: str) -> dict:
    return CAPS[role]

def allowed_instance_ids(conn, user) -> list:
    if caps(user["role"])["all_services"]:
        return [r[0] for r in conn.execute("SELECT id FROM instances WHERE active=1")]
    return [r[0] for r in conn.execute(
        "SELECT i.id FROM user_services us JOIN instances i ON i.id=us.instance_id "
        "WHERE us.user_id=? AND i.active=1", (user["id"],))]

def mask_rc(rc):
    """900101****  (prvých 6 číslic, zvyšok hviezdičky)."""
    if not rc:
        return rc
    d = rc.replace("/", "")
    return d[:6] + "*" * max(0, len(d) - 6)

def present_rc(role: str, rc):
    return rc if caps(role)["rc"] == "full" else mask_rc(rc)
