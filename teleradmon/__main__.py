import argparse, logging, sys, threading, getpass
from . import config, db, server, security, imap_poller, demo, report, backup

def main():
    for _s in (sys.stdout, sys.stderr):
        try: _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception: pass
    ap = argparse.ArgumentParser(prog="teleradmon")
    ap.add_argument("cmd", nargs="?", default="run", choices=["run", "demo", "create-admin", "init", "backup", "make-cert"])
    ap.add_argument("--file"); ap.add_argument("--port", type=int); ap.add_argument("--bind"); ap.add_argument("--name", action="append", help="meno/IP servera pre certifikát (možno opakovať)"); ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    cfg = config.load()
    if a.cmd == "make-cert":
        names = a.name or [cfg["server_name"], "localhost", "127.0.0.1"]
        try: c, k = backup.make_cert(names, force=a.force)
        except backup.BackupError as e: raise SystemExit(str(e))
        print(f"Certifikát: {c}\nKľúč:      {k}\nPlatí pre: {', '.join(names)}\nPri ďalšom štarte pobeží HTTPS. Samopodpísaný certifikát treba na klientoch dôverovať (alebo použite certifikát vašej CA cez tls_cert/tls_key v config.json)."); return
    if a.port: cfg["port"] = a.port
    if a.bind: cfg["bind"] = a.bind
    conn = db.connect()
    from . import admin; admin.apply_general(conn, cfg)
    if a.cmd == "backup":
        print("Záloha:", backup.folder(backup.get_config(conn)) / backup.run(conn, cfg["timezone"])); return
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
    threading.Thread(target=backup.run_forever, args=(db.connect, cfg, stop), daemon=True).start()
    app = server.App(cfg, conn)
    if not app.tls: logging.warning("TLS nie je nastavené, beží nešifrované HTTP. Spustite 'make-cert' alebo nastavte tls_cert/tls_key.")
    else:
        ci = backup.cert_info(cfg)
        if ci.get("days_left") is not None and ci["days_left"] < 30: logging.warning("TLS certifikát vyprší o %s dní", ci["days_left"])
    srv = server.serve(app)
    logging.info("Teleradiológia Monitor na %s:%s (TLS=%s)", cfg["bind"], cfg["port"], app.tls)
    try: srv.serve_forever()
    except KeyboardInterrupt: stop.set()

if __name__ == "__main__":
    main()
