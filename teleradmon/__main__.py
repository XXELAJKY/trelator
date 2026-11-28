import argparse, logging, sys, threading, getpass
from . import config, db, server, security, imap_poller, demo, report, backup, runner

def main():
    for _s in (sys.stdout, sys.stderr):
        try: _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception: pass
    ap = argparse.ArgumentParser(prog="teleradmon")
    ap.add_argument("cmd", nargs="?", default="run", choices=["run", "demo", "create-admin", "init", "backup", "make-cert", "service", "service-run"])
    ap.add_argument("action", nargs="?", help="pre príkaz service: install | remove | start | stop | restart | status")
    ap.add_argument("--data", help="dátový priečinok (service install)"); ap.add_argument("--user", help="účet služby (service install), inak LocalSystem"); ap.add_argument("--password"); ap.add_argument("--admin-user", help="create-admin: meno bez dopytovania (heslo z TELERADMON_ADMIN_PASSWORD)")
    ap.add_argument("--file"); ap.add_argument("--port", type=int); ap.add_argument("--bind"); ap.add_argument("--name", action="append", help="meno/IP servera pre certifikát (možno opakovať)"); ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    if a.cmd == "service-run":
        from . import winservice
        try: winservice.run_as_service()
        except winservice.ServiceError as e: raise SystemExit(str(e))
        return
    if a.cmd == "service":
        from . import winservice as ws
        try:
            act = a.action or "status"
            if act == "install": d = ws.install(a.data, a.user, a.password); print(f"Služba {ws.NAME} nainštalovaná (automatický štart). Dáta: {d}\nSpustenie: TeleradMonitor.exe service start")
            elif act == "remove": print("Služba odstránená." if ws.remove() else "Služba nebola nainštalovaná.")
            elif act == "start": ws.start(); print("Služba beží.")
            elif act == "stop": ws.stop(); print("Služba zastavená.")
            elif act == "restart":
                try: ws.stop()
                except ws.ServiceError: pass
                ws.start(); print("Služba reštartovaná.")
            elif act == "status": print(ws.status())
            else: raise SystemExit("Použitie: service install|remove|start|stop|restart|status")
        except ws.ServiceError as e: raise SystemExit(str(e))
        return
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    cfg = config.load()
    if a.cmd == "make-cert":
        names = list(dict.fromkeys((a.name or [cfg["server_name"]]) + ["localhost", "127.0.0.1"] + sorted(config.local_addresses())))   # certifikát zahrnie aj IP a meno servera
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
        import os
        if a.admin_user:
            u = a.admin_user; pw = os.environ.get("TELERADMON_ADMIN_PASSWORD", "")
            if not pw: raise SystemExit("Heslo zadajte v premennej TELERADMON_ADMIN_PASSWORD")
        else: u = input("Meno: "); pw = getpass.getpass("Heslo: ")
        security.create_user(conn, u, pw, "admin", u); print("Vytvorené."); return
    stop = threading.Event()
    runner.run_server(cfg, conn=conn)

if __name__ == "__main__":
    main()
