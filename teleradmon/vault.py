"""Heslá k IMAP schránkam: Windows Credential Manager cez keyring; záloha pre čítanie je premenná prostredia."""
import os, re

SERVICE = "TeleradMon-IMAP"
_backend = None            # v testoch sa dá nahradiť slovníkom: vault._backend = {}


class VaultError(Exception):
    pass


def _env_name(key):
    if key in ("smtp", "ldap"):
        return f"TELERADMON_{key.upper()}_PASSWORD"
    return "TELERADMON_IMAP_" + re.sub(r"[^A-Za-z0-9]+", "_", key).upper()


def get(key):
    if _backend is not None:
        return _backend.get(key)
    try:
        import keyring
        v = keyring.get_password(SERVICE, key)
        if v:
            return v
    except Exception:
        pass
    return os.environ.get(_env_name(key))


def has(key):
    return bool(get(key))


def put(key, value):
    if _backend is not None:
        _backend[key] = value
        return
    try:
        import keyring
        keyring.set_password(SERVICE, key, value)
    except Exception as e:
        raise VaultError(f"Heslo sa nepodarilo uložiť do úložiska hesiel ({type(e).__name__}). "
                         f"Nastavte premennú prostredia {_env_name(key)}.")


def remove(key):
    if _backend is not None:
        _backend.pop(key, None)
        return
    try:
        import keyring
        keyring.delete_password(SERVICE, key)
    except Exception:
        pass
