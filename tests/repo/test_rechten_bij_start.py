"""Start als root op een TrueNAS-dataset met preset Apps: eigen mappen en geheimen worden 0700/0600 zonder overgeërfde
NFSv4-ACL, een bestaand ``hub-link.json`` blijft inhoudelijk gelijk en symlinks worden niet gevolgd."""

import errno
import os
import stat
import struct
import sys
from pathlib import Path
from subprocess import CompletedProcess

import pytest

from deploy.allinone import supervisor

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps" / "api" / "src"))

from lifecycle.geheimbestand import _prive_acl

ZFS = "system.nfs4_acl_xdr"
MODIFY, VOLLEDIG = 0x001301BF, 0x001F01FF


def acl(*regels: tuple[int, int, int, int]) -> bytes:
    """Regels als (vlaggen, speciaal, masker, wie); alle ALLOW."""
    return struct.pack(">II", 0, len(regels)) + b"".join(struct.pack(">5I", 0, *r) for r in regels)


# Preset Apps: owner@ Full Control, group@ Modify en gebruiker 568 Modify, overerfbaar (map) of overgeërfd (bestand).
APPS_MAP = acl((0x03, 1, VOLLEDIG, 1), (0x43, 1, MODIFY, 2), (0x03, 0, MODIFY, 568))
APPS_BESTAND = acl((0x80, 1, VOLLEDIG, 1), (0xC0, 1, MODIFY, 2), (0x80, 0, MODIFY, 568))
TRIVIAAL_BESTAND = acl((0, 1, 0x001E019F, 1), (0x40, 1, 0x00120088, 2), (0, 1, 0x00120088, 3))


@pytest.fixture
def dataset(tmp_path, monkeypatch):
    """Een /appdata met ZFS-ACL's als xattr per inode (ZFS met NFSv4-ACL is lokaal niet beschikbaar)."""
    acls: dict[tuple[int, int], bytes] = {}
    gezet: list[tuple[int, int]] = []
    eigenaar: list[str] = []

    def sleutel(doel):
        st = os.fstat(doel) if isinstance(doel, int) else os.lstat(doel)
        return st.st_dev, st.st_ino

    def getxattr(doel, naam, **_):
        if naam == ZFS and sleutel(doel) in acls:
            return acls[sleutel(doel)]
        raise OSError(errno.ENODATA, "geen ACL")

    def setxattr(doel, naam, waarde, *_args, **_kw):
        assert isinstance(doel, int) and naam == ZFS  # alleen op een geopende descriptor
        acls[sleutel(doel)] = waarde
        gezet.append(sleutel(doel))

    data = tmp_path / "appdata"
    for naam in ("postgres", "secrets", "backups"):
        (data / naam).mkdir(parents=True, mode=0o755)
    monkeypatch.setattr(supervisor, "DATA", data)
    monkeypatch.setattr(supervisor, "PGDATA", data / "postgres")
    monkeypatch.setattr(supervisor, "BACKUPS", data / "backups")
    monkeypatch.setattr(supervisor, "SOCKET_DIR", tmp_path / "pg-socket")
    monkeypatch.setattr(supervisor.os, "getxattr", getxattr)
    monkeypatch.setattr(supervisor.os, "setxattr", setxattr)
    # Root-start nabootsen zonder echte eigendomswissel en zonder het schrijfproefproces als 568.
    monkeypatch.setattr(supervisor.os, "getuid", lambda: 0)
    for functie in ("chown", "lchown", "fchown"):
        monkeypatch.setattr(supervisor.os, functie, lambda doel, *_a, f=functie: eigenaar.append(f"{f}:{doel}"))
    monkeypatch.setattr(supervisor.subprocess, "run", lambda *a, **k: CompletedProcess(a, 0))
    return data, acls, gezet, eigenaar, sleutel


def modus(pad: Path) -> int:
    return stat.S_IMODE(pad.lstat().st_mode)


def test_root_start_zet_geheimen_recht_en_behoudt_de_koppeling(tmp_path, dataset):
    data, acls, gezet, eigenaar, sleutel = dataset
    secrets = data / "secrets"
    koppeling = secrets / "hub-link.json"
    inhoud = b'{"schema_version": "1.3", "state": "gekoppeld"}\n'
    koppeling.write_bytes(inhoud)
    koppeling.chmod(0o660)
    (secrets / "vault.key").write_bytes(b"k" * 32)
    (secrets / "vault.key").chmod(0o600)
    extern = tmp_path / "extern.txt"
    extern.write_bytes(b"niet van de app")
    extern.chmod(0o644)
    (secrets / "extern").symlink_to(extern)
    dump = data / "backups" / "voor-upgrade-0003.dump"
    dump.write_bytes(b"dump")
    dump.chmod(0o644)
    acls[sleutel(secrets)] = APPS_MAP
    acls[sleutel(koppeling)] = APPS_BESTAND
    acls[sleutel(secrets / "vault.key")] = TRIVIAAL_BESTAND
    acls[sleutel(extern)] = APPS_BESTAND

    supervisor.prepare_dirs()

    for map_ in ("postgres", "secrets", "backups"):
        assert modus(data / map_) == 0o700
    assert modus(koppeling) == modus(secrets / "vault.key") == modus(dump) == 0o600
    assert koppeling.read_bytes() == inhoud and [p.name for p in secrets.iterdir()].count("hub-link.json") == 1
    # De overgeërfde ACL's zijn vervangen door de triviale; die keurt de dienst zelf ook goed.
    assert _prive_acl(ZFS, acls[sleutel(secrets)]) and _prive_acl(ZFS, acls[sleutel(koppeling)])
    assert not _prive_acl(ZFS, APPS_MAP) and not _prive_acl(ZFS, APPS_BESTAND)
    assert sleutel(secrets / "vault.key") not in gezet  # al triviaal: ongemoeid
    # De symlink en zijn doel blijven onaangeroerd.
    assert (secrets / "extern").is_symlink() and modus(extern) == 0o644 and acls[sleutel(extern)] == APPS_BESTAND
    assert not [regel for regel in eigenaar if str(extern) in regel]  # lchown op de link zelf mag

    # Idempotent: een tweede start wijzigt niets meer.
    gezet.clear()
    supervisor.prepare_dirs()
    assert gezet == [] and koppeling.read_bytes() == inhoud and modus(koppeling) == 0o600


def test_symlink_als_eigen_map_stopt_de_start(tmp_path, dataset, monkeypatch):
    data, *_ = dataset
    elders = tmp_path / "elders"
    elders.mkdir(mode=0o755)
    (data / "secrets").rmdir()
    (data / "secrets").symlink_to(elders)
    monkeypatch.setenv("LIFECYCLE_FAIL_PAUSE_SECONDS", "0")
    with pytest.raises(SystemExit):
        supervisor.prepare_dirs()
    assert modus(elders) == 0o755
