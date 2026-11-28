"""Overovanie TLS certifikátov odchádzajúcich spojení (IMAP, SMTP).

strict    - predvolené správanie Pythonu (aj prísna kontrola X.509; odmietne napr. certifikát bez Authority Key Identifier)
relaxed   - certifikát sa aj tak overí (reťaz dôvery + názov servera), len bez prísnej X.509 kontroly. Rieši chybu
            "Missing Authority Key Identifier" pri starších interných CA
insecure  - bez overovania (šifruje, ale nechráni pred podvrhnutým serverom). Len na krátke testovanie
Voliteľný CA súbor (PEM) nahradí systémové dôveryhodné CA, použite ho pre vlastnú firemnú CA alebo samopodpísaný certifikát servera."""
import os, ssl

MODES = ("strict", "relaxed", "insecure")
LABELS = {"strict": "Prísne (odporúčané)", "relaxed": "Zmierne (staršie interné CA)", "insecure": "Bez overovania (nebezpečné)"}


class TlsError(ValueError): pass


def check(mode, ca_file):
    mode = mode or "strict"; ca_file = (ca_file or "").strip()
    if mode not in MODES: raise TlsError("Neplatný režim overovania certifikátu")
    if ca_file and not os.path.isfile(ca_file): raise TlsError("CA súbor sa nenašiel: " + ca_file)
    return mode, ca_file


def make_context(mode="strict", ca_file=""):
    mode, ca_file = check(mode, ca_file)
    try:
        ctx = ssl.create_default_context(cafile=ca_file or None)
    except (ssl.SSLError, OSError) as e:
        raise TlsError(f"CA súbor sa nedá načítať: {e}")
    if mode == "relaxed":
        ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    elif mode == "insecure":
        ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
    return ctx
