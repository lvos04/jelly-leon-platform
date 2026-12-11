"""jelly-leon-platform — alles-in-één procesbewaker (zelf PID 1 van de container, geen root-init).

Eén container draait alles: PostgreSQL 16 (alleen unix-socket, geen netwerkpoort, geen wachtwoord), eerste-start-
initialisatie (geheimen), databasemigraties, de API (poort 30440) en de worker. Eén datamap (``/appdata``) en één poort:
installeerbaar als **standaard TrueNAS Custom App** zonder YAML (zie ``deploy/truenas/CUSTOM_APP.md``).

Regels (naar het voorbeeld van MSO ``deploy/allinone``):
- Start de container als root, dan wordt alléén eigenaarschap van de eigen submappen van ``/appdata`` naar 568:568
  gezet. De eigen mappen worden 0700 en hun bestanden in ``secrets`` en ``backups`` 0600, zonder overgeërfde
  NFSv4-ACL (TrueNAS-preset Apps); de inhoud, zoals een bestaand ``hub-link.json``, blijft onaangeroerd en symlinks
  worden niet gevolgd. Daarna (contract 1.3 §2.2, R11, K3) eerst de **bounding set leeg** (``PR_CAPBSET_DROP`` voor elke
  capability tot ``cap_last_cap``; mislukt één, dan stopt de start met een Nederlandse melding), dan volledig naar
  568:568 en ``no_new_privs`` vóór de eerste ``execve``. Zo draait **elk** proces — ook deze bewaker als PID 1 — als
  568 zonder capabilities (``CapEff``/``CapPrm``/``CapAmb`` 0, bij een root-start ook ``CapBnd`` 0), ook als het
  TrueNAS-formulier no-new-privileges en cap_drop weglaat. De bewaker controleert dat zelf in ``/proc/self/status``
  en stopt met een Nederlandse melding als het niet klopt.
- Als PID 1 ruimt de bewaker verweesde processen (zombies) op en vangt SIGTERM/SIGINT vanaf de eerste regel af
  (PID 1 heeft geen standaard signaalafhandeling); er draait dus geen ``dumb-init`` als root meer.
- Start hij als 568 (TrueNAS "Custom User"), dan blijft het eigenaarschap ongemoeid; rechten en ACL van de eigen mappen
  worden zoals hierboven rechtgezet voor zover de eigenaar dat mag, en de schrijfbaarheid wordt gecontroleerd.
- Duidelijke Nederlandse fout en pauze (geen snelle crashlus) als ``/appdata`` ontbreekt of niet schrijfbaar is.
- Openstaande migraties: eerst een volledig leesbare ``pg_dump`` van de bestaande database (nieuwste 3 blijven),
  dan migreren in één transactie. Bij een fout blijft de vorige revisie actief en stopt de start.
- Gecrashte processen herstarten met oplopende wachttijd; SIGTERM stopt api → worker → database netjes.
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import grp
import json
import os
import pwd
import re
import shutil
import signal
import stat
import struct
import subprocess
import sys
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

UID = int(os.environ.get("LIFECYCLE_UID", "568"))
GID = int(os.environ.get("LIFECYCLE_GID", "568"))
DATA = Path(os.environ.get("LIFECYCLE_DATA_DIR") or "/appdata")  # leeg in het formulier = standaard
PGDATA = DATA / "postgres"
BACKUPS = DATA / "backups"
SOCKET_DIR = Path("/tmp/lifecycle-pg")
PORT = os.environ.get("LIFECYCLE_PORT", "30440")
DB_URL = f"postgresql+psycopg://lifecycle@/lifecycle?host={SOCKET_DIR}"
MANAGED = ("postgres", "secrets", "backups")
KEEP_BACKUPS = 3
PR_SET_NO_NEW_PRIVS = 38
PR_CAPBSET_DROP = 24
NUL = "0000000000000000"
STOP = threading.Event()
STARTED_AS_ROOT = os.getuid() == 0 or os.geteuid() == 0
ZFS_ACL = "system.nfs4_acl_xdr"
# READ_NAMED_ATTRS, READ_ATTRIBUTES, READ_ACL, SYNCHRONIZE: wat ZFS group@ en everyone@ in elke triviale ACL geeft.
ACL_METADATA = 0x00120088


def log(msg: str) -> None:
    print(f"[jelly-leon-platform] {msg}", flush=True)


def fail(msg: str, code: int = 78) -> NoReturn:
    log("FOUT: " + msg)
    time.sleep(int(os.environ.get("LIFECYCLE_FAIL_PAUSE_SECONDS", "30")))  # zichtbaar houden in de TrueNAS-log
    sys.exit(code)


def set_no_new_privs() -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        log("waarschuwing: no_new_privs kon niet worden gezet")


def last_cap() -> int:
    try:
        return int(Path("/proc/sys/kernel/cap_last_cap").read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return 63  # onbekend: alle 64 bits proberen; EINVAL boven het maximum van de kernel telt dan niet als fout


def drop_bounding_set() -> None:
    """Contract 1.3 §2.2 (K3): bij een start als root de bounding set legen vóór de wissel naar 568, zodat geen enkel
    later proces (ook niet via een setuid-programma) nog een capability kan krijgen. Mislukt dat: stoppen."""
    libc = ctypes.CDLL(None, use_errno=True)
    known = last_cap()
    for cap in range(known + 1):
        if libc.prctl(PR_CAPBSET_DROP, cap, 0, 0, 0) != 0:
            fail(f"bounding set kon niet worden geleegd (capability {cap}, fout {ctypes.get_errno()}); gestopt. "
                 "Start de app zonder extra beperkingen op capabilities, of als Custom User 568.")


def demote() -> None:
    if os.getuid() == 0 or os.geteuid() == 0:
        drop_bounding_set()
        os.setgroups([])
        os.setgid(GID)
        os.setuid(UID)
    os.umask(0o077)  # nieuwe bestanden (o.a. pg_dump-back-ups) alleen leesbaar voor 568
    set_no_new_privs()


def own_status() -> dict[str, str]:
    fields: dict[str, str] = {}
    with open("/proc/self/status", encoding="ascii") as fh:
        for line in fh:
            key, _, value = line.partition(":")
            fields[key] = value.strip()
    return fields


def verify_privileges() -> None:
    """Na de wissel: Uid/Gid 568 (alle vier), geen effectieve/toegestane capabilities en no_new_privs (fail-closed)."""
    st = own_status()
    uids, gids = st.get("Uid", "").split(), st.get("Gid", "").split()
    if set(uids) != {str(UID)} or set(gids) != {str(GID)}:
        fail(f"procesbewaker draait niet volledig als {UID}:{GID} (Uid {uids}, Gid {gids}); gestopt")
    if st.get("CapEff") != NUL or st.get("CapPrm") != NUL or st.get("CapAmb", NUL) != NUL:
        fail("procesbewaker heeft na de wissel nog capabilities; gestopt")
    if STARTED_AS_ROOT and st.get("CapBnd") != NUL:
        fail("bounding set is na een start als root niet leeg; gestopt")
    if st.get("NoNewPrivs") != "1":
        fail("no_new_privs (PR_SET_NO_NEW_PRIVS) kon niet worden gezet; gestopt")


def reap_orphans(known: set[int]) -> None:
    """PID 1: verweesde processen opruimen zonder de exitstatus van eigen kinderen weg te nemen."""
    if os.getpid() != 1:
        return
    while True:
        try:
            info = os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        except ChildProcessError:
            return
        if info is None or info.si_pid in known:
            return
        try:
            os.waitpid(info.si_pid, os.WNOHANG)
        except ChildProcessError:
            return


def acl_te_ruim(data: bytes) -> bool:
    """Waar: meer dan de triviale ZFS-ACL (benoemde partijen, overerving, of group@/everyone@ meer dan metadata)."""
    try:
        aantal = struct.unpack_from(">II", data)[1]
        regels = list(struct.iter_unpack(">5I", data[8:]))
    except struct.error:
        return True
    return not aantal or len(regels) != aantal or any(
        soort not in (0, 1) or speciaal != 1 or wie not in (1, 2, 3) or vlag & ~0xC0
        or (soort == 0 and wie != 1 and masker & ~ACL_METADATA)
        for soort, vlag, speciaal, masker, wie in regels
    )


def triviale_acl(mode: int) -> bytes:
    """De ACL die ZFS na Strip ACL voor 0700 (map) of 0600 (bestand) zet; daarna werkt chmod ook onder restricted."""
    eigenaar = 0x001E01FF if mode == 0o700 else 0x001E019F
    regels = ((eigenaar, 0, 1), (ACL_METADATA, 0x40, 2), (ACL_METADATA, 0, 3))
    return struct.pack(">II", 0, len(regels)) + b"".join(
        struct.pack(">5I", 0, vlag, 1, masker, wie) for masker, vlag, wie in regels
    )


def maak_prive(fd: int, mode: int) -> None:
    """Op de geopende map of het bestand: 568:568 (als root), triviale ACL en ``mode``. Inhoud blijft gelijk."""
    st = os.fstat(fd)
    if os.getuid() == 0 and (st.st_uid, st.st_gid) != (UID, GID):
        os.fchown(fd, UID, GID)
    try:
        acl: bytes | None = os.getxattr(fd, ZFS_ACL)
    except OSError:
        acl = None  # geen ZFS-ACL; de dienst controleert de rechten zelf nogmaals bij het lezen
    if acl is not None and acl_te_ruim(acl):
        try:
            os.setxattr(fd, ZFS_ACL, triviale_acl(mode))
        except OSError as exc:
            log(f"waarschuwing: overgeërfde NFSv4-ACL niet te vervangen ({exc.strerror}); Strip ACL op de dataset")
    if stat.S_IMODE(os.fstat(fd).st_mode) != mode:
        os.fchmod(fd, mode)


def prive_inhoud(map_fd: int) -> None:
    """Gewone bestanden direct in de map naar 0600; symlinks, hardlinks en andere typen blijven onaangeroerd."""
    for naam in os.listdir(map_fd):
        try:
            st = os.stat(naam, dir_fd=map_fd, follow_symlinks=False)
            if not stat.S_ISREG(st.st_mode):
                continue
            if st.st_nlink != 1:
                # Een hardlink deelt eigenaar en rechten met een bestand elders; dat passen we niet aan.
                log(f"waarschuwing: {naam} is een hardlink en blijft ongemoeid; verwijder de extra link")
                continue
            fd = os.open(naam, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY, dir_fd=map_fd)
        except OSError:
            continue  # intussen verdwenen of vervangen door een symlink
        try:
            if os.path.samestat(st, os.fstat(fd)):
                maak_prive(fd, 0o600)
        except OSError as exc:
            log(f"waarschuwing: rechten van {naam} niet recht te zetten ({exc.strerror})")
        finally:
            os.close(fd)


def prepare_dirs() -> None:
    if not DATA.is_absolute():
        fail(f"LIFECYCLE_DATA_DIR moet een absoluut pad zijn (gekregen: {str(DATA)!r}); laat dit veld leeg.")
    if not DATA.is_dir():
        fail(f"{DATA} bestaat niet. Voeg in de app-instellingen opslag toe met Mount Path {DATA}.")
    root = os.getuid() == 0
    if root:
        st = DATA.stat()
        if (st.st_uid, st.st_gid) != (UID, GID):
            log(f"eigenaar van {DATA} (alleen de map zelf) wordt {UID}:{GID}")
            os.chown(DATA, UID, GID)
        for name in MANAGED:
            path = DATA / name
            if path.is_symlink():
                fail(f"{path} is een symlink; verwijder de symlink en maak er een gewone map van.")
            if not path.is_dir():
                continue  # nog niet aangemaakt (verse installatie) of een bestand: de mkdir hieronder handelt dat af
            # fwalk volgt geen symlinks (ook niet een die tussentijds een map vervangt) en werkt via descriptors.
            for _, dirnames, filenames, fd in os.fwalk(path):
                try:
                    if os.fstat(fd).st_uid != UID:
                        os.fchown(fd, UID, GID)
                except OSError:
                    pass
                for n in dirnames + filenames:
                    try:
                        st = os.stat(n, dir_fd=fd, follow_symlinks=False)
                        # Submappen komen zelf aan de beurt; een hardlink deelt zijn eigenaar met een bestand elders.
                        if not stat.S_ISDIR(st.st_mode) and st.st_nlink == 1 and st.st_uid != UID:
                            os.chown(n, UID, GID, dir_fd=fd, follow_symlinks=False)
                    except OSError:
                        pass
    for sub in (PGDATA, DATA / "secrets", BACKUPS):
        try:
            sub.mkdir(parents=True, exist_ok=True)
            if root:
                os.lchown(sub, UID, GID)
        except FileExistsError:  # een bestand of losse symlink met die naam
            fail(f"{sub} is geen gewone map; verwijder de symlink of het bestand met die naam.")
        except PermissionError:
            fail(
                f"geen schrijfrechten op {sub}. Zet 'Custom User' uit (de app regelt de rechten zelf) of geef "
                f"gebruiker {UID} (apps) schrijfrechten op de dataset."
            )
    # database, geheimen en back-ups (de dumps bevatten de hele database) alleen voor 568
    # Dumps van oudere versies (toen 0644) en geheimen met overgeërfde ACL worden ook dichtgezet.
    for private in (PGDATA, DATA / "secrets", BACKUPS):
        try:
            fd = os.open(private, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                fail(f"{private} is geen gewone map; verwijder de symlink of het bestand met die naam.")
            if exc.errno in (errno.EACCES, errno.EPERM):
                fail(
                    f"geen toegangsrechten op {private}. Zet 'Custom User' uit (de app regelt de rechten zelf) of "
                    f"maak gebruiker {UID} (apps) eigenaar."
                )
            fail(f"{private} is niet te openen ({exc.strerror}).")
        try:
            maak_prive(fd, 0o700)
            if private != PGDATA:
                prive_inhoud(fd)
        except PermissionError:
            fail(f"{private} is niet van gebruiker {UID}; start de app zonder 'Custom User' of maak {UID} eigenaar.")
        finally:
            os.close(fd)
    try:
        SOCKET_DIR.mkdir(parents=True, exist_ok=True)
        fd = os.open(SOCKET_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:  # o.a. een symlink of bestand in /tmp: nooit volgen
        fail(f"{SOCKET_DIR} is geen gewone map ({exc.strerror}); verwijder de symlink of het bestand met die naam.")
    try:
        os.fchmod(fd, 0o700)
        if root:
            os.fchown(fd, UID, GID)
    finally:
        os.close(fd)
    probe = subprocess.run(
        [sys.executable, "-c", f"p='{DATA}/.schrijftest';open(p,'w').close();import os;os.remove(p)"],
        preexec_fn=demote,
        capture_output=True,
        check=False,
    )
    if probe.returncode != 0:
        fail(f"gebruiker {UID} kan niet schrijven in {DATA}. Pas de rechten van de dataset aan (Apps-gebruiker).")


def env_for(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("LIFECYCLE_DATABASE")}
    env.update(
        {
            "HOME": "/tmp",
            "LIFECYCLE_DATA_DIR": str(DATA),
            "LIFECYCLE_DATABASE_URL": DB_URL,
            "LIFECYCLE_PORT": PORT,
            "PYTHONUNBUFFERED": "1",
        }
    )
    with contextlib.suppress(KeyError):
        env["USER"] = pwd.getpwuid(UID).pw_name
    env.update(extra or {})
    return env


def run_once(name: str, cmd: list[str], capture: bool = False) -> subprocess.CompletedProcess[str]:
    log(f"{name}: {' '.join(cmd)}")
    return subprocess.run(
        cmd, env=env_for(), preexec_fn=demote, check=False, text=True, capture_output=capture
    )


class Child:
    def __init__(self, name: str, cmd: list[str], stop_signal: int = signal.SIGTERM) -> None:
        self.name, self.cmd, self.stop_signal = name, cmd, stop_signal
        self.proc: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        log(f"start {self.name}")
        self.proc = subprocess.Popen(self.cmd, env=env_for(), preexec_fn=demote)

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self, timeout: float = 25) -> None:
        if not self.alive():
            return
        assert self.proc is not None
        self.proc.send_signal(self.stop_signal)
        try:
            self.proc.wait(timeout)
        except subprocess.TimeoutExpired:
            log(f"{self.name} reageert niet; geforceerd stoppen")
            self.proc.kill()
            self.proc.wait(5)


def init_database() -> None:
    version_file = PGDATA / "PG_VERSION"
    if version_file.exists():
        major = version_file.read_text().strip()
        if major != "16":
            fail(f"database in {PGDATA} is PostgreSQL {major}; deze image gebruikt 16.")
        pid = PGDATA / "postmaster.pid"
        if pid.exists():
            log("oude postmaster.pid van een onderbroken stop verwijderd")
            pid.unlink()
        return
    log("eerste start: database aanmaken")
    rc = run_once(
        "initdb",
        ["initdb", "-D", str(PGDATA), "-U", "lifecycle", "--auth-local=trust", "--auth-host=reject",
         "--encoding=UTF8", "--locale=C.UTF-8", "--data-checksums", "--no-instructions"],
    ).returncode
    if rc != 0:
        fail("initdb mislukt (zie log hierboven)")


def postgres_child() -> Child:
    return Child(
        "database",
        ["postgres", "-D", str(PGDATA), "-c", "listen_addresses=", "-c", f"unix_socket_directories={SOCKET_DIR}",
         "-c", "max_connections=30", "-c", "shared_buffers=32MB", "-c", "jit=off", "-c", "logging_collector=off",
         "-c", "log_min_messages=warning"],
        stop_signal=signal.SIGINT,  # snelle, nette stop
    )


def wait_for_db(pg: Child, timeout: float = 90) -> bool:
    """Wacht op PostgreSQL en meld of deze start de lege lifecycle-database zelf heeft aangemaakt."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if STOP.is_set():
            return False
        if not pg.alive():
            fail("database stopte tijdens het opstarten (zie log hierboven)")
        if run_once("pg_isready", ["pg_isready", "-h", str(SOCKET_DIR), "-U", "lifecycle", "-d", "postgres", "-q"],
                    capture=True).returncode == 0:
            break
        time.sleep(1)
    else:
        fail("database niet klaar binnen 90 s")
    exists = run_once(
        "controle database",
        ["psql", "-h", str(SOCKET_DIR), "-U", "lifecycle", "-d", "postgres", "-tAc",
         "SELECT 1 FROM pg_database WHERE datname='lifecycle'"],
        capture=True,
    )
    if exists.returncode:
        fail("bestaan van de lifecycle-database kon niet worden vastgesteld")
    if exists.stdout.strip() == "1":
        return False
    if run_once(
        "createdb", ["psql", "-h", str(SOCKET_DIR), "-U", "lifecycle", "-d", "postgres", "-qc",
                     "CREATE DATABASE lifecycle"]
    ).returncode != 0:
        fail("database 'lifecycle' aanmaken mislukt")
    return True


def backup_before_migrations(*, net_aangemaakt: bool = False) -> None:
    """Geef de migratie van een bestaande database pas vrij na een volledig leesbare dump."""
    pending = run_once("openstaande migraties", [sys.executable, "-m", "lifecycle", "pending"], capture=True)
    if pending.returncode not in (0, 10):
        raise RuntimeError("migratiestatus opvragen mislukt")
    try:
        info = json.loads(pending.stdout.strip().splitlines()[-1])
        current, head = info["current"], info["head"]
    except (ValueError, IndexError, KeyError, TypeError) as exc:
        raise RuntimeError("migratiestatus onleesbaar") from exc
    if (not isinstance(head, str) or not head or (current is not None and
            (not isinstance(current, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", current)))
            or (current == head) != (pending.returncode == 0)):
        raise RuntimeError("ongeldige migratiestatus")
    if current == head or (current is None and net_aangemaakt):
        return

    # Ook een bestaande database zonder Alembic-revisie kan gegevens bevatten.
    verbinding = ["-h", str(SOCKET_DIR), "-U", "lifecycle", "-d", "lifecycle"]
    db_size = run_once("databasegrootte", ["psql", *verbinding, "-XAtc", "SELECT pg_database_size('lifecycle')"],
                       capture=True)
    if db_size.returncode or not db_size.stdout.strip().isdecimal():
        raise RuntimeError("databasegrootte opvragen mislukt")
    if shutil.disk_usage(BACKUPS).free < int(db_size.stdout.strip()) * 2 + 50 * 1024 * 1024:
        raise RuntimeError("te weinig vrije ruimte voor de back-up vóór de upgrade")

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    target = BACKUPS / f"voor-upgrade-{current or 'basis'}-{stamp}-{uuid.uuid4().hex}.dump"
    tijdelijk = target.with_suffix(".part")
    try:
        if run_once("back-up vóór upgrade", ["pg_dump", *verbinding, "-Fc", "-f", str(tijdelijk)]).returncode:
            raise RuntimeError("pg_dump mislukt")
        # Lees ook de gecomprimeerde tabeldata. Een leesbare inhoudsopgave alleen is onvoldoende.
        controle = ["pg_restore", "--format=custom", "--file", os.devnull, str(tijdelijk)]
        if run_once("controle herstelarchief", controle).returncode:
            raise RuntimeError("herstelarchief is onleesbaar")
        tijdelijk.rename(target)
    finally:
        tijdelijk.unlink(missing_ok=True)
    dumps = sorted(BACKUPS.glob("voor-upgrade-*.dump"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in [p for p in dumps if p != target][KEEP_BACKUPS - 1:]:
        old.unlink(missing_ok=True)
    log(f"back-up vóór upgrade: {target.name}")


def shutdown(signum: int, _frame: object) -> None:
    log(f"signaal {signum}: netjes stoppen")
    STOP.set()


def main() -> None:
    signal.signal(signal.SIGTERM, shutdown)  # PID 1: zonder eigen afhandeling negeert de kernel SIGTERM
    signal.signal(signal.SIGINT, shutdown)
    log(f"lifecycle-dienst (alles-in-één) · data {DATA} · poort {PORT} · pid {os.getpid()}")
    prepare_dirs()
    demote()  # vanaf hier draait niets meer als root, ook deze bewaker (PID 1) niet
    verify_privileges()
    if run_once("eerste-start-initialisatie", [sys.executable, "-m", "lifecycle", "init"]).returncode != 0:
        fail("geheimen aanmaken mislukt (zie log hierboven)")
    init_database()
    pg = postgres_child()
    pg.start()
    net_aangemaakt = wait_for_db(pg)
    if STOP.is_set():
        pg.stop(60)
        log("gestopt tijdens het opstarten")
        return
    try:
        backup_before_migrations(net_aangemaakt=net_aangemaakt)
    except (OSError, RuntimeError) as exc:
        pg.stop(60)
        fail(f"upgrade gestopt vóór migratie: {exc}. Controleer de back-upmap en start de app opnieuw.")
    if run_once("migraties", [sys.executable, "-m", "lifecycle", "migrate"]).returncode != 0:
        pg.stop(60)
        fail("databasemigratie mislukt; de database staat ongewijzigd op de vorige versie. Zet de vorige image-tag "
             "terug (Edit → Tag) of herstel de back-up uit /appdata/backups.")

    py = sys.executable
    children = [
        Child("api", [py, "-m", "lifecycle", "api"]),
        Child("worker", [py, "-m", "lifecycle", "worker"]),
    ]
    for c in children:
        c.start()

    backoff: dict[str, float] = {}
    while not STOP.is_set():
        reap_orphans({c.proc.pid for c in [pg, *children] if c.proc is not None})
        if not pg.alive():
            log("database gestopt; opnieuw starten")
            for c in children:
                c.stop()
            init_database()
            pg.start()
            wait_for_db(pg)
            for c in children:
                c.start()
        for c in children:
            if not c.alive() and not STOP.is_set():
                wait = min(60.0, backoff.get(c.name, 1.0))
                log(f"{c.name} gestopt (code {c.proc.returncode if c.proc else '?'}); herstart over {wait:.0f} s")
                STOP.wait(wait)
                backoff[c.name] = wait * 2
                if not STOP.is_set():
                    c.start()
            elif c.alive():
                backoff[c.name] = max(1.0, backoff.get(c.name, 1.0) * 0.9)
        STOP.wait(2)

    for c in children:  # api → worker
        c.stop()
    pg.stop(60)
    log("gestopt")


if __name__ == "__main__":
    try:
        pwd.getpwuid(UID)
        grp.getgrgid(GID)
    except KeyError:
        fail(f"gebruiker {UID}:{GID} bestaat niet in de image")
    if shutil.which("postgres") is None:
        fail("postgres ontbreekt in de image")
    main()
