"""Spustenie servera so všetkými vláknami (IMAP, report, zálohy). Používa príkaz `run` aj Windows služba."""
import logging, threading
from . import db, server, imap_poller, report, backup, admin


def run_server(cfg, stop=None, conn=None, on_ready=None):
    """Blokuje, kým sa nenastaví `stop` (alebo kým neprerušia Ctrl+C). Vráti sa po čistom zastavení."""
    stop = stop or threading.Event()
    conn = conn or db.connect()
    admin.apply_general(conn, cfg)
    for fn in (imap_poller.run_forever, report.run_forever, backup.run_forever):
        threading.Thread(target=fn, args=(db.connect, cfg, stop), daemon=True).start()
    app = server.App(cfg, conn)
    if not app.tls: logging.warning("TLS nie je nastavené, beží nešifrované HTTP. Spustite 'make-cert' alebo nastavte tls_cert/tls_key.")
    else:
        ci = backup.cert_info(cfg)
        if ci.get("days_left") is not None and ci["days_left"] < 30: logging.warning("TLS certifikát vyprší o %s dní", ci["days_left"])
    srv = server.serve(app)
    logging.info("Teleradiológia Monitor na %s:%s (TLS=%s)", cfg["bind"], cfg["port"], app.tls)
    t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
    if on_ready: on_ready(srv)
    try:
        while not stop.is_set() and t.is_alive(): stop.wait(0.5)
    except KeyboardInterrupt: pass
    finally:
        stop.set()
        th = threading.Thread(target=srv.shutdown, daemon=True); th.start(); th.join(10)      # shutdown() by pri zaseknutí mohol blokovať navždy
        if th.is_alive(): logging.error("Server sa do 10 s nezastavil, ukončujem násilne")
        else: srv.server_close()
        logging.info("Zastavené.")
