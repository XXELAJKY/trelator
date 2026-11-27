import hashlib, hmac, os, secrets, base64
from datetime import datetime, timedelta, timezone

def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()

def verify_password(pw: str, stored: str) -> bool:
    try:
        _, s, h = stored.split("$")
        salt, want = base64.b64decode(s), base64.b64decode(h)
        got = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(got, want)
    except Exception:
        return False

def _th(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()

def new_session(conn, user_id: int, hours: int) -> str:
    token = secrets.token_urlsafe(32)
    exp = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()
    conn.execute("INSERT INTO sessions(token_hash,user_id,expires) VALUES(?,?,?)", (_th(token), user_id, exp))
    conn.execute("DELETE FROM sessions WHERE expires < ?", (datetime.now(timezone.utc).isoformat(),))
    conn.commit()
    return token

def session_user(conn, token: str):
    if not token:
        return None
    r = conn.execute("SELECT u.* , s.expires FROM sessions s JOIN users u ON u.id=s.user_id "
                     "WHERE s.token_hash=? AND u.active=1", (_th(token),)).fetchone()
    if not r or r["expires"] < datetime.now(timezone.utc).isoformat():
        return None
    return r

def end_session(conn, token: str):
    conn.execute("DELETE FROM sessions WHERE token_hash=?", (_th(token),)); conn.commit()

def create_user(conn, username, password, role, display="", services=()):
    cur = conn.execute("INSERT INTO users(username,display,pass_hash,role) VALUES(?,?,?,?)",
                       (username, display or username, hash_password(password), role))
    for sid in services:
        conn.execute("INSERT INTO user_services(user_id,instance_id) VALUES(?,?)", (cur.lastrowid, sid))
    conn.commit()
    return cur.lastrowid
