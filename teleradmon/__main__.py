import argparse, logging, sys, threading, getpass
from . import config, db, server, security, imap_poller, demo, report

def main():
    for _s in (sys.stdout, sys.stderr):
        try: _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception: pass
    ap = argparse.ArgumentParser(prog="teleradmon")
    ap.add_argument("cmd", nargs="?", default="run", choices=["run", "demo", "create-admin", "init"])
    ap.add_argument("--file"); ap.add_argument("--port", type=int); ap.add_argument("--bind")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    cfg = config.load()
    if a.port: cfg["port"] = a.port
    if a.bind: cfg["bind"] = a.bind
    conn = db.connect()
    from . import admin; admin.apply_general(conn, cfg)
    if a.cmd == "demo":
        if conn.execute("SELECT COUNT(*) FROM instances").fetchone()[0]: raise SystemExit("DB nie je prázdna")
        demo.seed(conn); print("Demo dáta vytvorené. Prihlásenie: admin/admin, marketing/marketing, ekonom/ekonom, recepcia/recepcia"); return
    if a.cmd == "init":
        from . import catalog; catalog.seed_catalog(conn, catalog.load_file(a.file) if a.file else None); print("Štartovací zoznam pracovísk založený (voliteľné – pracoviská sa dajú definovať aj ručne)."); return
    if a.cmd == "create-admin":
        u = input("Meno: "); pw = getpass.getpass("Heslo: ")
        security.create_user(conn, u, pw, "admin", u); print("Vytvorené."); return
    stop = threading.Event()
    threading.Thread(target=imap_poller.run_forever, args=(db.connect, cfg, stop), daemon=True).start()
    threading.Thread(target=report.run_forever, args=(db.connect, cfg, stop), daemon=True).start()
    app = server.App(cfg, conn); srv = server.serve(app)
    logging.info("Teleradiológia Monitor na %s:%s (TLS=%s)", cfg["bind"], cfg["port"], app.tls)
    try: srv.serve_forever()
    except KeyboardInterrupt: stop.set()

if __name__ == "__main__":
    main()
