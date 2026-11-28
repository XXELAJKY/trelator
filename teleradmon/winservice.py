"""Windows služba TeleradMonitor (pywin32).

    TeleradMonitor.exe service install [--data DIR] [--user DOMAIN\\ucet --password ...]
    TeleradMonitor.exe service start | stop | restart | status | remove

Služba spúšťa ten istý exe s argumentom `service-run`. Dátový priečinok (predvolene %ProgramData%\\TeleradMonitor)
sa uloží do prostredia služby v registri. Pri páde sa služba sama reštartuje (1 min, 1 min, 5 min).
Voliteľný `config.json` v dátovom priečinku určuje port, bind a TLS."""
import logging, logging.handlers, os, sys, threading, time
from pathlib import Path

NAME = "TeleradMonitor"
DISPLAY = "Teleradiológia Monitor"
DESC = "Štatistiky z notifikačných e-mailov T3C a ePACS (webové rozhranie, HTTPS, predvolene port 8445)."


class ServiceError(Exception): pass


def _w32():
    try:
        import win32service, win32serviceutil, servicemanager, win32event, pywintypes, winreg   # noqa: F401
    except ImportError as e:
        raise ServiceError(f"Služby sú dostupné len vo Windows s balíkom pywin32 ({e})")
    return win32service, win32serviceutil, servicemanager, win32event, pywintypes, winreg


def default_data_dir():
    return os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "TeleradMonitor")   # rovnaké ako config.default_dir pre exe


def exe_command():
    """Príkaz, ktorý SCM spustí. V zabalenom exe samotný exe, pri vývoji python -m teleradmon."""
    if getattr(sys, "frozen", False): return f'"{sys.executable}" service-run'
    return f'"{sys.executable}" -m teleradmon service-run'


def _scm(access):
    ws = _w32()[0]; return ws.OpenSCManager(None, None, access)


def _exists():
    ws, _, _, _, pw, _ = _w32(); scm = _scm(ws.SC_MANAGER_CONNECT)
    try:
        h = ws.OpenService(scm, NAME, ws.SERVICE_QUERY_STATUS); ws.CloseServiceHandle(h); return True
    except pw.error as e:
        if e.winerror == 1060: return False
        raise
    finally: ws.CloseServiceHandle(scm)


def install(data_dir=None, user=None, password=None):
    ws, wsu, _, _, pw, winreg = _w32()
    data_dir = os.path.abspath(data_dir or default_data_dir()); Path(data_dir).mkdir(parents=True, exist_ok=True)
    if _exists(): raise ServiceError(f"Služba {NAME} už existuje. Najprv ju odstráňte (service remove) alebo použite service restart.")
    scm = _scm(ws.SC_MANAGER_ALL_ACCESS)
    try:
        h = ws.CreateService(scm, NAME, DISPLAY, ws.SERVICE_ALL_ACCESS, ws.SERVICE_WIN32_OWN_PROCESS, ws.SERVICE_AUTO_START,
                             ws.SERVICE_ERROR_NORMAL, exe_command(), None, 0, ["Tcpip"], user, password)
        try:
            ws.ChangeServiceConfig2(h, ws.SERVICE_CONFIG_DESCRIPTION, DESC)
            ws.ChangeServiceConfig2(h, ws.SERVICE_CONFIG_DELAYED_AUTO_START_INFO, False)   # štart hneď po naštartovaní Windowsu
            ws.ChangeServiceConfig2(h, ws.SERVICE_CONFIG_FAILURE_ACTIONS, {"ResetPeriod": 86400, "RebootMsg": "", "Command": "",
                "Actions": [(ws.SC_ACTION_RESTART, 60000), (ws.SC_ACTION_RESTART, 60000), (ws.SC_ACTION_RESTART, 300000)]})
            ws.ChangeServiceConfig2(h, ws.SERVICE_CONFIG_FAILURE_ACTIONS_FLAG, True)           # reštart aj keď sa služba skončí s chybovým kódom
        finally: ws.CloseServiceHandle(h)
    finally: ws.CloseServiceHandle(scm)
    k = winreg.CreateKey(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Services\{NAME}")
    winreg.SetValueEx(k, "Environment", 0, winreg.REG_MULTI_SZ, [f"TELERADMON_DATA={data_dir}"]); winreg.CloseKey(k)
    return data_dir


def remove():
    ws, wsu, _, _, pw, _ = _w32()
    if not _exists(): return False
    try: stop()
    except ServiceError: pass
    wsu.RemoveService(NAME); return True


def status():
    ws, wsu, _, _, pw, _ = _w32()
    if not _exists(): return "NOT_INSTALLED"
    st = wsu.QueryServiceStatus(NAME)[1]
    return {ws.SERVICE_RUNNING: "RUNNING", ws.SERVICE_STOPPED: "STOPPED", ws.SERVICE_START_PENDING: "STARTING", ws.SERVICE_STOP_PENDING: "STOPPING"}.get(st, str(st))


def start(wait=30):
    ws, wsu, _, _, pw, _ = _w32()
    if not _exists(): raise ServiceError("Služba nie je nainštalovaná.")
    try: wsu.StartService(NAME)
    except pw.error as e:
        if e.winerror != 1056: raise ServiceError(f"Štart zlyhal: {e.strerror}")       # 1056 = už beží
    t = time.time()
    while time.time() - t < wait:
        s = status()
        if s == "RUNNING": return
        if s == "STOPPED": raise ServiceError("Služba sa po štarte zastavila. Pozrite logs\\teleradmon.log v dátovom priečinku a Prehliadač udalostí.")
        time.sleep(0.5)
    raise ServiceError("Služba sa nespustila v časovom limite.")


def stop(wait=30):
    ws, wsu, _, _, pw, _ = _w32()
    if not _exists(): raise ServiceError("Služba nie je nainštalovaná.")
    try: wsu.StopService(NAME)
    except pw.error as e:
        if e.winerror != 1062: raise ServiceError(f"Zastavenie zlyhalo: {e.strerror}")  # 1062 = nebeží
    t = time.time()
    while time.time() - t < wait:
        if status() == "STOPPED": return
        time.sleep(0.5)
    raise ServiceError("Služba sa nezastavila v časovom limite.")


def setup_file_log():
    from . import config
    d = config.data_dir() / "logs"; d.mkdir(parents=True, exist_ok=True)
    hd = logging.handlers.RotatingFileHandler(d / "teleradmon.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", handlers=[hd], force=True)


def run_as_service():
    """Vstup pre SCM. Volá sa z `TeleradMonitor.exe service-run`. Všetko sa loguje do logs\\teleradmon.log od prvej sekundy."""
    os.environ.setdefault("TELERADMON_DATA", default_data_dir())
    try: setup_file_log()
    except Exception: pass
    logging.info("service-run: štart procesu pid=%s exe=%s", os.getpid(), sys.executable)
    try:
        ws, wsu, sm, we, _, _ = _w32()
    except Exception:
        logging.exception("pywin32 sa nepodarilo načítať"); raise

    class Svc(wsu.ServiceFramework):
        _svc_name_ = NAME
        _svc_display_name_ = DISPLAY
        _svc_description_ = DESC

        def __init__(self, args):
            super().__init__(args); self.stop_evt = threading.Event(); self.ready = threading.Event(); self.err = None

        def SvcStop(self):
            logging.info("SCM žiada zastavenie")
            self.ReportServiceStatus(ws.SERVICE_STOP_PENDING, waitHint=30000); self.stop_evt.set()
            def watchdog():                                # ak sa čisté zastavenie zasekne, proces sa ukončí natvrdo a SCM ho podľa nastavenia reštartuje
                time.sleep(20); logging.error("čisté zastavenie trvá príliš dlho, ukončujem proces"); os._exit(1)
            threading.Thread(target=watchdog, daemon=True).start()

        def _pending(self):
            while not self.ready.is_set() and not self.stop_evt.is_set():
                self.ReportServiceStatus(ws.SERVICE_START_PENDING, waitHint=60000); self.ready.wait(3)

        def _running(self, srv):
            self.ready.set(); self.ReportServiceStatus(ws.SERVICE_RUNNING); logging.info("Služba beží")

        def SvcDoRun(self):
            self.ReportServiceStatus(ws.SERVICE_START_PENDING, waitHint=60000)          # hneď, aby SCM nevyhlásil časový limit
            threading.Thread(target=self._pending, daemon=True).start()
            try:
                logging.info("Služba sa spúšťa (PID %s)", os.getpid())
                from . import config, runner
                cfg = config.load()
                runner.run_server(cfg, self.stop_evt, on_ready=self._running)
            except (Exception, SystemExit) as e:
                logging.exception("služba zlyhala pri štarte"); self.err = e; self.ready.set()
                sm.LogErrorMsg(f"{NAME}: {e}")
                self.ReportServiceStatus(ws.SERVICE_STOPPED, win32ExitCode=1)       # SCM uvidí chybu a použije reštart podľa nastavenia
                return
            logging.info("Služba zastavená")
            self.ReportServiceStatus(ws.SERVICE_STOPPED)

    sm.Initialize(); sm.PrepareToHostSingle(Svc); sm.StartServiceCtrlDispatcher()
