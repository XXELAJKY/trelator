import sqlite3
from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS instances(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, type TEXT NOT NULL CHECK(type IN('EPACS','T3C')),
  mailbox TEXT NOT NULL DEFAULT '', imap_host TEXT NOT NULL DEFAULT '', imap_port INTEGER NOT NULL DEFAULT 993,
  imap_user TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1,
  own INTEGER NOT NULL DEFAULT 1, since TEXT NOT NULL DEFAULT '2000-01-01', last_poll_ok TEXT, last_poll_error TEXT);
CREATE TABLE IF NOT EXISTS instance_aliases(
  id INTEGER PRIMARY KEY, instance_id INTEGER NOT NULL REFERENCES instances(id) ON DELETE CASCADE,
  alias TEXT NOT NULL, UNIQUE(instance_id, alias));
CREATE TABLE IF NOT EXISTS raw_mails(
  id INTEGER PRIMARY KEY, instance_id INTEGER REFERENCES instances(id) ON DELETE SET NULL,
  message_id TEXT, sha256 TEXT NOT NULL UNIQUE, received_at TEXT NOT NULL, subject TEXT, body TEXT, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, instance_id INTEGER NOT NULL REFERENCES instances(id) ON DELETE CASCADE,
  direction TEXT NOT NULL CHECK(direction IN('SENT','RECV')), notified_at TEXT NOT NULL, day TEXT NOT NULL,
  study_time TEXT, study_uid TEXT, patient_name TEXT, patient_rc TEXT, patient_birth_year INTEGER, patient_sex TEXT,
  series INTEGER, images INTEGER, error INTEGER, description TEXT, counterpart TEXT,
  raw_id INTEGER REFERENCES raw_mails(id) ON DELETE SET NULL,
  dedup_key TEXT NOT NULL UNIQUE);
CREATE INDEX IF NOT EXISTS ix_events_day ON events(instance_id, day);
CREATE TABLE IF NOT EXISTS event_modalities(
  event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE, modality TEXT NOT NULL,
  PRIMARY KEY(event_id, modality));
CREATE TABLE IF NOT EXISTS unmatched(
  id INTEGER PRIMARY KEY, raw_id INTEGER NOT NULL REFERENCES raw_mails(id) ON DELETE CASCADE,
  reason TEXT NOT NULL, created_at TEXT NOT NULL, resolved INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, display TEXT NOT NULL DEFAULT '',
  pass_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN('admin','marketing','ekonom','recepcia')),
  active INTEGER NOT NULL DEFAULT 1, source TEXT NOT NULL DEFAULT 'local');
CREATE TABLE IF NOT EXISTS user_services(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  instance_id INTEGER NOT NULL REFERENCES instances(id) ON DELETE CASCADE, PRIMARY KEY(user_id, instance_id));
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS api_tokens(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mailboxes(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, system TEXT NOT NULL CHECK(system IN('EPACS','T3C')),
  host TEXT NOT NULL, port INTEGER NOT NULL DEFAULT 993, username TEXT NOT NULL, folder TEXT NOT NULL DEFAULT 'INBOX',
  active INTEGER NOT NULL DEFAULT 1, last_ok TEXT, last_error TEXT, last_count INTEGER);
"""

def connect(path=None) -> sqlite3.Connection:
    path = path or str(config.data_dir() / "telerad.db")
    c = sqlite3.connect(path, timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    if path != ":memory:":
        c.execute("PRAGMA journal_mode=WAL")
    c.executescript(SCHEMA)
    cols = [r[1] for r in c.execute("PRAGMA table_info(instances)")]
    if "own" not in cols:
        c.execute("ALTER TABLE instances ADD COLUMN own INTEGER NOT NULL DEFAULT 1")
    tcols = [r[1] for r in c.execute("PRAGMA table_info(api_tokens)")]
    for col, ddl in (("role", "TEXT NOT NULL DEFAULT 'marketing'"), ("prefix", "TEXT NOT NULL DEFAULT ''"), ("expires", "TEXT"), ("last_used", "TEXT")):
        if col not in tcols:
            c.execute(f"ALTER TABLE api_tokens ADD COLUMN {col} {ddl}")
    if "from_addr" not in [r[1] for r in c.execute("PRAGMA table_info(raw_mails)")]:
        c.execute("ALTER TABLE raw_mails ADD COLUMN from_addr TEXT NOT NULL DEFAULT ''")
    mcols = [r[1] for r in c.execute("PRAGMA table_info(mailboxes)")]
    for col, ddl in (("security", "TEXT NOT NULL DEFAULT 'ssl'"), ("tls_mode", "TEXT NOT NULL DEFAULT 'strict'"), ("ca_file", "TEXT NOT NULL DEFAULT ''"),
                     ("mode", "TEXT NOT NULL DEFAULT 'readonly'"), ("since", "TEXT NOT NULL DEFAULT ''"), ("last_uid", "INTEGER NOT NULL DEFAULT 0"), ("uidvalidity", "INTEGER NOT NULL DEFAULT 0")):
        if col not in mcols:
            c.execute(f"ALTER TABLE mailboxes ADD COLUMN {col} {ddl}")
    return c
