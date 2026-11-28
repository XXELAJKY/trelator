# Teleradiológia Monitor (etapa 1 – jadro)

Samostatná aplikácia vedľa inej existujúcej aplikácie na tom istom serveri (iný port 8445, iná služba, iná cookie, iné priečinky).
Python 3.13, iba štandardná knižnica (pytest len na testy).

## Windows – skripty (priečinok scripts)
Všetky .ps1 majú .cmd obaľovač (Execution Policy sa obíde len pre daný proces, súbory sa odblokujú).
- `scripts\check-env.cmd [-Fix]` – kontrola Python 3.13 x64, .venv, balíkov, Inno Setup; s `-Fix` ich doinštaluje (winget / pip; `-WheelDir`/`-PipIndex` pre server bez internetu)
- `scripts\run-dev.cmd [-Demo]` – vývojový beh na http://localhost:8445
- `scripts\test.cmd` – testy
- `scripts\build.cmd` – testy + TeleradMonitor.exe (PyInstaller) + inštalátor, ak existuje installer\TeleradMonitor.iss
Skripty zatiaľ NIE sú vyskúšané na Windows (vznikli na Linuxe).

## Spustenie (vývoj, ručne)
    set TELERADMON_DATA=C:\ProgramData\TeleradMonitor   (alebo ./data)
    python -m teleradmon demo            # demo dáta + účty admin/marketing/ekonom/recepcia (heslo = meno)
    python -m teleradmon run --port 8445
    python -m teleradmon create-admin    # ostrý admin
    python -m teleradmon init --file workplaces.json   # voliteľne: zoznam našich pracovísk (súbor držte mimo repozitára)

TLS: v `config.json` v dátovom priečinku nastavte `tls_cert` a `tls_key`, inak beží HTTP (len vývoj).
IMAP heslá: keyring `TeleradMon-IMAP` alebo premenná `TELERADMON_IMAP_<id inštancie>`.

## Testy
    python -m pytest -q tests

## Formát e-mailov (overené na vzorkách)
T3C: 5 fáz štúdie (vytvorená, dostupná, odoslaná, uložená, stiahnutá). Predvolene sa počíta odoslaná = SENT a stiahnutá = RECV,
ostatné sa len zaznamenajú (nastaviteľné kľúčom `t3c_stage_map` v tabuľke settings).
ePACS: jedna schránka pre všetky pracoviská; pracovisko sa určuje podľa protistrany (PŘÍJEMCE/ODESÍLATEL) a aliasu,
„naša strana“ sa pozná podľa aliasov našich pracovísk.

## Hotové
DB schéma, scrypt + sessions, role a RBAC na serveri (maskovanie rodných čísel), parsery T3C/ePACS,
ingest s deduplikáciou a frontou Nezaradené, štatistiky (obdobia, medziročné porovnanie), HTTP server
(Host check 421, CSP, CSRF hlavička, limit prihlásení), SPA hlavné okno + detail + Nezaradené v štýle Via,
IMAP poller (netestovaný proti reálnemu serveru).

## Chýba (ďalšie etapy)
Parsery overiť na reálnych e-mailoch; Admin UI (pracoviská, aliasy, používatelia), LDAP, API tokeny a RSS,
ranný e-mail report, Windows služba (pywin32), PyInstaller a Inno Setup inštalátor, zálohy.

## Zálohy a TLS

- **Zálohy:** denne (predvolene 02:15) sa spraví konzistentná kópia databázy do `backups` v dátovom priečinku (alebo do priečinka z obrazovky *Zálohy & TLS*), skontroluje sa integrita a ponechá sa zvolený počet záloh. Ručne: `TeleradMonitor.exe backup`. Obnova: zastaviť službu, zálohu skopírovať ako `telerad.db`, zmazať `telerad.db-wal` a `-shm`, spustiť službu. Zálohu je vhodné ukladať na iný disk alebo sieťovú cestu.
- **TLS:** `TeleradMonitor.exe make-cert --name <meno servera> [--name <ďalšie meno alebo IP>]` vytvorí samopodpísaný certifikát v `tls\` (platí 825 dní) a pri ďalšom štarte pobeží HTTPS. Certifikát vlastnej CA nastavte v `config.json` (`tls_cert`, `tls_key`), má prednosť. Samopodpísaný certifikát treba na klientoch dôverovať.
- **LDAP:** obrazovka *LDAP prihlásenie*, lokálne účty fungujú vždy.
