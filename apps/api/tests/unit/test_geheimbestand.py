"""Een bestand met modus 0600 kan op NFSv4 ook afzonderlijke toegangsregels hebben."""

import errno
import os
import struct
from pathlib import Path

import pytest

from lifecycle.geheimbestand import eigen_geheim


@pytest.mark.parametrize("naam", ["system.nfs4_acl_xdr", "system.nfs4_acl"])
@pytest.mark.parametrize(("invoer", "vertrouwd"), [
    ("eigenaar", True), ("groep", False), ("benoemde_gebruiker", False),
    ("afgekapt", False), ("onbekende_regel", False), ("onleesbaar", False),
])
def test_alle_acl_regels_op_het_geopende_bestand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, naam: str, invoer: str, vertrouwd: bool,
) -> None:
    pad = tmp_path / "proef"
    pad.touch(mode=0o600)
    st = pad.lstat()
    soort = 7 if invoer == "onbekende_regel" else 0
    # Naast de eigenaar krijgt de tweede ACE leesrecht. Een benoemde gebruiker met id 1 is geen OWNER@.
    if naam == "system.nfs4_acl_xdr":
        speciaal = int(invoer != "benoemde_gebruiker")
        wie = 2 if invoer == "groep" else 1
        data = struct.pack(">12I", 0, 2, 0, 0, 1, 3, 1, soort, 0, speciaal, 1, wie)
    else:
        wie_nfs = {"groep": b"GROUP@", "benoemde_gebruiker": b"1"}.get(invoer, b"OWNER@")
        data = (struct.pack(">5I8s", 2, 0, 0, 3, 6, b"OWNER@")
                + struct.pack(">4I", soort, 0, 1, len(wie_nfs)) + wie_nfs.ljust((len(wie_nfs) + 3) & ~3, b"\0"))

    def getxattr(fd: int, attribuut: str) -> bytes:
        assert os.path.samestat(st, os.fstat(fd))
        if attribuut != naam:
            raise OSError(errno.ENODATA, "geen ACL")
        if invoer == "onleesbaar":
            raise PermissionError(errno.EACCES, "ACL onleesbaar")
        return data[:-1] if invoer == "afgekapt" else data

    monkeypatch.setattr(os, "getxattr", getxattr)
    assert eigen_geheim(pad, st) is vertrouwd


# Wat ZFS na Strip ACL of bij het TrueNAS-preset Apps op een 0600-bestand zet (acl_trivial_access_masks):
# group@ en everyone@ krijgen READ_NAMED_ATTRS, READ_ATTRIBUTES, READ_ACL en SYNCHRONIZE.
TRIVIAAL = 0x00120088
EIGENAAR_BESTAND, EIGENAAR_MAP = 0x001E019F, 0x001E01FF


def zfs_acl(eigenaar: int, groep: int = TRIVIAAL, iedereen: int = TRIVIAAL) -> bytes:
    regels = ((eigenaar, 0, 1), (groep, 0x40, 2), (iedereen, 0, 3))
    return struct.pack(">II", 0, 3) + b"".join(struct.pack(">5I", 0, vlag, 1, masker, wie)
                                               for masker, vlag, wie in regels)


def nfs_acl(groep: int = TRIVIAAL, iedereen: int = TRIVIAAL) -> bytes:
    regels = ((EIGENAAR_BESTAND, 0, b"OWNER@"), (groep, 0x40, b"GROUP@"), (iedereen, 0, b"EVERYONE@"))
    return struct.pack(">I", 3) + b"".join(struct.pack(">4I", 0, vlag, masker, len(wie)) + wie.ljust(
        (len(wie) + 3) & ~3, b"\0") for masker, vlag, wie in regels)


def test_triviale_zfs_acl_wordt_geaccepteerd(tmp_path: Path, triviale_acl: None) -> None:
    from lifecycle.geheimbestand import _prive_acl

    assert _prive_acl("system.nfs4_acl_xdr", zfs_acl(EIGENAAR_BESTAND))
    assert _prive_acl("system.nfs4_acl_xdr", zfs_acl(EIGENAAR_MAP))
    assert _prive_acl("system.nfs4_acl", nfs_acl())
    pad = tmp_path / "hub-link.json"
    pad.touch(mode=0o600)
    assert eigen_geheim(pad, pad.lstat())


@pytest.mark.parametrize("recht", [0x01, 0x02, 0x04, 0x20, 0x10, 0x40, 0x100, 0x10000, 0x40000, 0x80000])
@pytest.mark.parametrize("partij", ["groep", "iedereen"])
def test_inhoud_of_schrijfrecht_voor_anderen_blijft_geweigerd(partij: str, recht: int) -> None:
    """READ_DATA, WRITE_DATA, APPEND_DATA, EXECUTE, WRITE_NAMED_ATTRS, DELETE_CHILD, WRITE_ATTRIBUTES, DELETE,
    WRITE_ACL en WRITE_OWNER."""
    from lifecycle.geheimbestand import _prive_acl

    masker = {"groep": TRIVIAAL | recht} if partij == "groep" else {"iedereen": TRIVIAAL | recht}
    assert not _prive_acl("system.nfs4_acl_xdr", zfs_acl(EIGENAAR_BESTAND, **masker))
    assert not _prive_acl("system.nfs4_acl", nfs_acl(**masker))


def test_sleutels_op_een_dataset_met_triviale_acl(tmp_path: Path, triviale_acl: None) -> None:
    from lifecycle.secrets_store import Vault, ensure_secrets, load_identity, secrets_present

    map_ = tmp_path / "secrets"
    assert sorted(ensure_secrets(map_)) == ["identity.ed25519", "vault.key"]
    sleutel = (map_ / "vault.key").read_bytes()
    assert ensure_secrets(map_) == [] and secrets_present(map_)
    assert Vault.load(map_).key == sleutel
    load_identity(map_)
