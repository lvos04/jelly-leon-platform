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

    def pad_van(doel, dir_fd=None) -> str:
        """Het echte pad achter een descriptor of ``dir_fd``-relatieve naam: elke eigendomswissel is herleidbaar."""
        if isinstance(doel, int):
            return os.readlink(f"/proc/self/fd/{doel}")
        return os.path.join(os.readlink(f"/proc/self/fd/{dir_fd}"), doel) if dir_fd is not None else str(doel)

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
        monkeypatch.setattr(
            supervisor.os, functie,
            lambda doel, *_a, f=functie, dir_fd=None, **_k: eigenaar.append(f"{f}:{pad_van(doel, dir_fd)}"),
        )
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


def elders_met_inhoud(tmp_path: Path) -> Path:
    elders = tmp_path / "elders"
    (elders / "sub" / "dieper").mkdir(parents=True)
    for pad in (elders, elders / "sub", elders / "sub" / "dieper"):
        pad.chmod(0o755)
    for pad in (elders / "geheim.txt", elders / "sub" / "a.txt", elders / "sub" / "dieper" / "b.txt"):
        pad.write_bytes(b"niet van de app")
        pad.chmod(0o644)
    return elders


def test_symlink_als_eigen_map_stopt_de_start_zonder_het_doel_aan_te_raken(tmp_path, dataset, monkeypatch, capsys):
    data, _acls, gezet, eigenaar, _ = dataset
    elders = elders_met_inhoud(tmp_path)
    (data / "secrets").rmdir()
    (data / "secrets").symlink_to(elders)
    monkeypatch.setenv("LIFECYCLE_FAIL_PAUSE_SECONDS", "0")
    with pytest.raises(SystemExit):
        supervisor.prepare_dirs()
    assert "is een symlink" in capsys.readouterr().out
    assert not [regel for regel in eigenaar if str(elders) in regel]  # geen (l/f)chown op het doel of erbinnen
    assert gezet == [] and all(modus(p) in (0o755, 0o644) for p in [elders, *elders.rglob("*")])


def test_symlink_naar_een_map_binnen_eigen_map_wordt_niet_gevolgd(tmp_path, dataset):
    data, _acls, _gezet, eigenaar, _ = dataset
    elders = elders_met_inhoud(tmp_path)
    (data / "postgres" / "base").mkdir()
    (data / "postgres" / "base" / "link").symlink_to(elders)
    (data / "backups" / "link").symlink_to(elders)

    supervisor.prepare_dirs()

    assert f"chown:{data / 'postgres' / 'base' / 'link'}" in eigenaar  # alleen de link zelf (lchown-semantiek)
    assert not [regel for regel in eigenaar if str(elders) in regel]
    assert all(modus(p) in (0o755, 0o644) for p in [elders, *elders.rglob("*")])


def test_hardlink_in_geheimen_blijft_ongemoeid(tmp_path, dataset, capsys):
    data, acls, gezet, eigenaar, sleutel = dataset
    extern = tmp_path / "extern.txt"
    extern.write_bytes(b"niet van de app")
    extern.chmod(0o644)
    acls[sleutel(extern)] = APPS_BESTAND
    os.link(extern, data / "secrets" / "hard")
    assert (data / "secrets" / "hard").stat().st_nlink > 1

    supervisor.prepare_dirs()

    assert "hard is een hardlink" in capsys.readouterr().out
    assert modus(extern) == 0o644 and acls[sleutel(extern)] == APPS_BESTAND and sleutel(extern) not in gezet
    assert not [regel for regel in eigenaar if regel.endswith(("/hard", str(extern)))]


def test_acl_niet_te_vervangen_geeft_een_waarschuwing(dataset, monkeypatch, capsys):
    """Bijvoorbeeld aclmode=restricted: setxattr weigert met EPERM; de start gaat door en meldt Strip ACL."""
    data, acls, _gezet, _eigenaar, sleutel = dataset
    acls[sleutel(data / "secrets")] = APPS_MAP

    def weiger(*_a, **_k):
        raise PermissionError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(supervisor.os, "setxattr", weiger)
    supervisor.prepare_dirs()
    uit = capsys.readouterr().out
    assert "ACL niet te vervangen (Operation not permitted); Strip ACL" in uit
    assert acls[sleutel(data / "secrets")] == APPS_MAP and modus(data / "secrets") == 0o700


def test_start_als_gebruiker_568_wisselt_geen_eigenaar(dataset, monkeypatch):
    data, _acls, _gezet, eigenaar, _ = dataset
    (data / "secrets" / "hub-link.json").write_bytes(b"{}")
    (data / "secrets" / "hub-link.json").chmod(0o644)
    monkeypatch.setattr(supervisor.os, "getuid", lambda: 568)

    supervisor.prepare_dirs()

    assert eigenaar == []
    assert all(modus(data / m) == 0o700 for m in ("postgres", "secrets", "backups"))
    assert modus(data / "secrets" / "hub-link.json") == 0o600


def test_eigen_map_zonder_toegang_meldt_de_rechten(dataset, monkeypatch, capsys):
    monkeypatch.setenv("LIFECYCLE_FAIL_PAUSE_SECONDS", "0")
    echte_open = os.open

    def open_(pad, vlaggen, *a, **k):
        if str(pad).endswith("/secrets") and vlaggen & os.O_DIRECTORY:
            raise PermissionError(errno.EACCES, "Permission denied")
        return echte_open(pad, vlaggen, *a, **k)

    monkeypatch.setattr(supervisor.os, "open", open_)
    with pytest.raises(SystemExit):
        supervisor.prepare_dirs()
    uit = capsys.readouterr().out
    assert "geen toegangsrechten op" in uit and "verwijder de symlink" not in uit


def test_verse_installatie_op_lege_appdata(dataset):
    data, *_ = dataset
    for naam in ("postgres", "secrets", "backups"):
        (data / naam).rmdir()

    supervisor.prepare_dirs()

    assert all(modus(data / m) == 0o700 for m in ("postgres", "secrets", "backups"))


@pytest.mark.parametrize("naam", ["postgres", "secrets", "backups"])
def test_bestand_als_eigen_map_meldt_verwijderen(dataset, monkeypatch, capsys, naam):
    data, *_ = dataset
    (data / naam).rmdir()
    (data / naam).write_bytes(b"")
    monkeypatch.setenv("LIFECYCLE_FAIL_PAUSE_SECONDS", "0")
    with pytest.raises(SystemExit):
        supervisor.prepare_dirs()
    assert "geen gewone map; verwijder de symlink of het bestand" in capsys.readouterr().out


def test_symlink_als_socketmap_stopt_zonder_het_doel_aan_te_raken(tmp_path, dataset, monkeypatch, capsys):
    _data, _acls, _gezet, eigenaar, _ = dataset
    elders = elders_met_inhoud(tmp_path)
    socket = tmp_path / "pg-socket"
    socket.symlink_to(elders)
    monkeypatch.setattr(supervisor, "SOCKET_DIR", socket)
    monkeypatch.setenv("LIFECYCLE_FAIL_PAUSE_SECONDS", "0")
    with pytest.raises(SystemExit):
        supervisor.prepare_dirs()
    assert f"{socket} is geen gewone map" in capsys.readouterr().out
    assert socket.is_symlink() and modus(elders) == 0o755
    assert not [regel for regel in eigenaar if str(elders) in regel or str(socket) in regel]


TRIVIAAL_KOP = struct.pack(">II", 0x30000, 3) + TRIVIAAL_BESTAND[8:]  # ZFS-kopvlaggen (o.a. ACL_PROTECTED)


@pytest.mark.parametrize(("data", "te_ruim"), [
    (TRIVIAAL_BESTAND, False),
    (supervisor.triviale_acl(0o700), False),
    (TRIVIAAL_KOP, False),
    (struct.pack(">II", 0, 4) + TRIVIAAL_BESTAND[8:] + struct.pack(">5I", 1, 0, 1, VOLLEDIG, 3), False),  # DENY
    (acl((0, 1, 0x001E019F, 1), (0x40, 1, 0x00120088 | 0x1, 2), (0, 1, 0x00120088, 3)), True),  # group@ READ_DATA
    (acl((0, 1, 0x001E019F, 1), (0, 1, 0x00120088 | 0x1, 3)), True),  # everyone@ READ_DATA
    (APPS_MAP, True),  # overerfbaar en benoemde gebruiker
    (APPS_BESTAND, True),  # overgeërfd
    (TRIVIAAL_BESTAND[:-1], True),  # afgekapt
    (struct.pack(">II", 0, 0), True),  # geen regels
])
def test_acl_te_ruim(data: bytes, te_ruim: bool) -> None:
    assert supervisor.acl_te_ruim(data) is te_ruim
