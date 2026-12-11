"""Contract 1.3 §3.5 (C1.3-JLP-03): ``/appdata/secrets/hub-link.json`` — atomair, 0600, vergrendeld, opnieuw lezen
bij wijziging, witte lijst naar buiten, ``schema_version`` "1.3" schrijven en elke 1.x lezen, fail-closed bij een
onleesbaar bestand (ook verkeerde rechten of een andere major), vervangen alleen op verzoek met het origineel als
``hub-link.json.onleesbaar-<UTC-tijd>`` (0600) en ``unreadable_replaced_at``."""

from __future__ import annotations

import json
import multiprocessing
import os
import re
import stat
from pathlib import Path
from typing import Any

import pytest

from lifecycle.hublink import (
    MAX_USED_TOKENS,
    HubLinkCorrupt,
    HubLinkNotSaved,
    HubLinkStore,
    add_used_token,
    clear_link,
    empty_doc,
    validate_doc,
)

TOKEN = "svc_" + "T" * 43


def linked_doc(doc: dict[str, Any]) -> None:
    entry = {"kid": "k1", "jwk": {"kty": "OKP", "crv": "Ed25519", "x": "11qYAYKxCrfVS_7TyWQHOg7hcvPapiMlrwIaaPcHURo"},
             "thumbprint": "kPrK_qmxVWaYVA9wwBF6Iuo3vVzz7TxHCTwXBygrS4k", "pinned_at": "2026-11-09T00:00:00Z",
             "source": "enroll"}
    policy = {**entry, "kid": "p1", "jwk": {**entry["jwk"], "x": "A6EHv_POEL4dcN0Y50vAmWfk1jCbpQ1fHdyGZBJVMbg"},
              "thumbprint": "1IG2tMH7J2wbJZnOf8LJzQitKf7LMvoAElsuDMVM54Y"}
    doc.update(state="gekoppeld", hub_url="http://hub.example", service_id="7c0a3c3e-6f0b-4a8e-9c4e-0f1d2e3a4b5c",
               first_linked_at="2026-11-09T00:00:00Z", linked_at="2026-11-09T00:00:00Z", service_token=TOKEN,
               service_token_last4=TOKEN[-4:],
               pins={"jwt": [entry], "policy": [policy], "keyset_fingerprint": "MEGG-8GFG-2E4Y-K2RQ",
                     "rotation_sequence": 0},
               pending={"kind": "token", "secret_sha256": "a" * 64, "hub_url": "http://hub.example",
                        "started_at": "2026-11-09T00:00:00Z", "attempts": 1})


def test_missing_file_is_never_linked(tmp_path: Path) -> None:
    link = HubLinkStore(tmp_path).read()
    assert link.state == "nooit_gekoppeld" and not link.linked and not link.ever_linked and not link.corrupt


def test_atomic_write_with_0600_and_lock_file(tmp_path: Path) -> None:
    store = HubLinkStore(tmp_path)
    link = store.update(linked_doc)
    assert link.linked and link.service_token == TOKEN and link.keyset_fingerprint == "MEGG-8GFG-2E4Y-K2RQ"
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert store.lock_path.exists() and stat.S_IMODE(store.lock_path.stat().st_mode) == 0o600
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]  # geen tijdelijke resten
    assert json.loads(store.path.read_text())["schema_version"] == "1.3"


def test_other_process_sees_change_immediately(tmp_path: Path) -> None:
    api, worker = HubLinkStore(tmp_path), HubLinkStore(tmp_path)  # twee "processen" met eigen cache
    worker.update(linked_doc)
    assert api.read().linked
    worker.update(lambda d: clear_link(d, "ontkoppeld"))
    assert api.read().state == "ontkoppeld" and api.read().service_token is None


def _bump(path: str, n: int) -> None:
    store = HubLinkStore(Path(path))
    for i in range(n):
        store.update(lambda d, i=i: add_used_token(d, f"{(os.getpid() * 1000 + i) % 16**8:064x}"))


def test_concurrent_writers_lose_no_update(tmp_path: Path) -> None:
    HubLinkStore(tmp_path).update(lambda d: None)
    ctx = multiprocessing.get_context("fork")
    procs = [ctx.Process(target=_bump, args=(str(tmp_path), 5)) for _ in range(3)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(30)
        assert p.exitcode == 0
    assert len(HubLinkStore(tmp_path).read().used_tokens) == 15  # vergrendeling: geen verloren schrijfactie


def test_public_view_is_a_whitelist(tmp_path: Path) -> None:
    store = HubLinkStore(tmp_path)
    store.update(linked_doc)
    view = store.read().connector_view()
    text = json.dumps(view)
    assert TOKEN not in text and "a" * 64 not in text and "secret_sha256" not in text
    assert view["koppelen_bezig"] is True and view["service_token_last4"] == TOKEN[-4:]
    assert view["pinned_kids"] == {"jwt": ["k1"], "policy": ["p1"]} and view["rotation_sequence"] == 0
    # §3.5: precies de witte lijst (een maximum) + pinned_kids/rotation_sequence van §6
    assert set(view) == {"state", "koppelen_bezig", "hub_url", "service_id", "via", "linked_at", "first_linked_at",
                         "keyset_fingerprint", "service_token_last4", "last_error", "pinned_kids", "rotation_sequence"}


def test_unlink_moves_pins_to_previous_and_keeps_first_linked_at(tmp_path: Path) -> None:
    store = HubLinkStore(tmp_path)
    store.update(linked_doc)
    link = store.update(lambda d: clear_link(d, "ontkoppeld"))
    assert link.state == "ontkoppeld" and link.doc["previous_pins"]["jwt"][0]["kid"] == "k1"
    assert link.pins is None and link.pin_map("jwt") == {} and link.ever_linked


def test_used_tokens_capped_at_20(tmp_path: Path) -> None:
    doc = empty_doc()
    for i in range(25):
        add_used_token(doc, f"{i:064x}")
    add_used_token(doc, f"{24:064x}")  # dubbel: niet nog eens
    assert len(doc["used_enrollment_token_sha256"]) == MAX_USED_TOKENS
    assert doc["used_enrollment_token_sha256"][-1] == f"{24:064x}"


@pytest.mark.parametrize(
    "content",
    ["{ kapot", "[]", json.dumps({"state": "onbekend", "schema_version": "1.3"}),
     json.dumps({"state": "gekoppeld", "schema_version": "1.3"}),
     json.dumps({**empty_doc(), "service_token": TOKEN}), json.dumps({**empty_doc(), "pending": {"kind": "x"}}),
     json.dumps({**empty_doc(), "schema_version": "2.0"}),  # andere major
     json.dumps({k: v for k, v in empty_doc().items() if k != "schema_version"}),  # verplicht veld ontbreekt
     json.dumps({**empty_doc(), "unreadable_replaced_at": 5})],
)
def test_corrupt_file_fails_closed_and_is_only_replaced_on_request(tmp_path: Path, content: str) -> None:
    store = HubLinkStore(tmp_path)
    store.path.write_text(content)
    os.chmod(store.path, 0o600)
    link = store.read()
    assert link.corrupt and link.onleesbaar and not link.linked and link.ever_linked  # nooit het koppelformulier
    view = link.public()
    assert view["state"] is None and view["last_error"]["code"] == "koppelstatus_onleesbaar"
    with pytest.raises(HubLinkCorrupt):
        store.update(lambda d: None)  # een gewone schrijfactie zet het nooit stil terug
    before = store.path.read_bytes()
    fresh = store.update(lambda d: d.update(pending={"kind": "token", "secret_sha256": "b" * 64, "hub_url": "http://h",
                                                     "started_at": "2026-11-10T00:00:00Z", "attempts": 1}),
                         replace_corrupt=True)
    assert not fresh.corrupt and fresh.doc["unreadable_replaced_at"] and fresh.doc["schema_version"] == "1.3"
    assert fresh.onleesbaar and fresh.ever_linked  # §3.5: zolang first_linked_at leeg is, blijft het "onleesbaar"
    assert fresh.public()["last_error"]["code"] == "koppelstatus_onleesbaar" and fresh.public()["koppelen_bezig"]
    kopie = [p for p in tmp_path.iterdir() if p.name.startswith("hub-link.json.onleesbaar-")]
    assert len(kopie) == 1 and kopie[0].read_bytes() == before and stat.S_IMODE(kopie[0].stat().st_mode) == 0o600
    assert re.fullmatch(r"hub-link\.json\.onleesbaar-\d{8}T\d{6}Z", kopie[0].name)
    linked = store.update(linked_doc)  # na een geslaagde koppeling (first_linked_at) is het gewoon gekoppeld
    assert linked.linked and not linked.onleesbaar and linked.doc["unreadable_replaced_at"]


def test_wrong_owner_or_mode_is_unreadable(tmp_path: Path) -> None:
    """§3.5: verkeerde rechten = onleesbaar (fail-closed), ook als de inhoud geldig is."""
    store = HubLinkStore(tmp_path)
    store.update(linked_doc)
    assert store.read().linked
    os.chmod(store.path, 0o644)
    assert store.read().corrupt and not store.read().linked
    os.chmod(store.path, 0o600)
    assert store.read().linked


def test_reader_accepts_any_1x_and_keeps_unknown_fields(tmp_path: Path) -> None:
    store = HubLinkStore(tmp_path)
    store.update(linked_doc)
    doc = json.loads(store.path.read_text())
    doc.update(schema_version="1.7", toekomstig_veld={"x": 1}, token_rotation_requested_at="2026-11-10T00:00:00Z",
               key_rotation_blocked_sequence=3)
    store.path.write_text(json.dumps(doc))
    os.chmod(store.path, 0o600)
    link = store.read()
    assert link.linked and link.doc["toekomstig_veld"] == {"x": 1}
    assert "toekomstig_veld" not in link.public() and "token_rotation_requested_at" not in link.connector_view()
    written = store.update(lambda d: None)
    assert written.doc["schema_version"] == "1.3" and written.doc["toekomstig_veld"] == {"x": 1}


def test_two_replacements_in_the_same_second_keep_both_originals(tmp_path: Path) -> None:
    store = HubLinkStore(tmp_path)
    for inhoud in ("{ eerste", "{ tweede"):
        store.path.write_text(inhoud)
        os.chmod(store.path, 0o600)
        store.update(lambda d: None, replace_corrupt=True)
    kopieën = sorted(p.read_text() for p in tmp_path.iterdir() if p.name.startswith("hub-link.json.onleesbaar-"))
    assert kopieën == ["{ eerste", "{ tweede"]


def test_validate_never_writes_an_invalid_doc(tmp_path: Path) -> None:
    store = HubLinkStore(tmp_path)
    with pytest.raises(HubLinkCorrupt):
        store.update(lambda d: d.update(state="gekoppeld"))  # zonder token/pins
    assert not store.path.exists()
    with pytest.raises(HubLinkCorrupt):
        validate_doc({**empty_doc(), "used_enrollment_token_sha256": ["geen-hex"]})


# ------------------------------------------------------------------ ACL-dataset (TrueNAS-preset Apps, NFSv4-ACL)
@pytest.mark.parametrize(("chmod", "herkend"), [("werkt", False), ("geweigerd", True), ("genegeerd", True)])
def test_acl_dataset_writes_a_readable_file(tmp_path: Path, acl_dataset: Any, chmod: str, herkend: bool) -> None:
    """0.1.0: op een dataset met preset Apps kreeg het net geschreven bestand groepsrechten (overgeërfde ACE's) en las
    de dienst het daarna als onleesbaar. Nu fchmod 0600 na aanmaken; waar de ACL dat weigert of negeert, telt de ACL."""
    acl_dataset(chmod, herkend)
    store = HubLinkStore(tmp_path)
    link = store.update(linked_doc)
    assert link.linked and not link.corrupt
    assert stat.S_IMODE(store.path.stat().st_mode) == (0o600 if chmod == "werkt" else 0o770)


def test_acl_dataset_replaces_a_corrupt_file_once_without_a_loop(tmp_path: Path, acl_dataset: Any) -> None:
    """Een nieuw env-token vervangt een onleesbaar bestand door een leesbaar (geen lus via replace_corrupt)."""
    store = HubLinkStore(tmp_path)
    store.path.write_text("{ kapot")
    os.chmod(store.path, 0o600)
    acl_dataset("geweigerd", True)
    assert not store.update(lambda d: None, replace_corrupt=True).corrupt
    assert not store.update(linked_doc).corrupt  # daarna gewoon schrijven, zonder nieuwe kopie
    assert len([p for p in tmp_path.iterdir() if p.name.startswith("hub-link.json.onleesbaar-")]) == 1


def test_unreadable_new_file_is_never_written_and_the_old_state_stays(tmp_path: Path, acl_dataset: Any) -> None:
    """ACL weigert chmod en is niet herkenbaar: het nieuwe bestand zou onleesbaar zijn. Dan wordt niets vervangen
    (geen tijdelijke resten), ook een onleesbaar origineel niet (geen kopie per poging)."""
    store = HubLinkStore(tmp_path)
    store.update(linked_doc)
    before = store.path.read_bytes()
    acl_dataset("geweigerd", False)
    with pytest.raises(HubLinkNotSaved):
        store.update(lambda d: clear_link(d, "ontkoppeld"))
    assert store.path.read_bytes() == before and store.read().linked
    store.path.write_text("{ kapot")
    for _ in range(2):
        with pytest.raises(HubLinkNotSaved):
            store.update(lambda d: None, replace_corrupt=True)
    assert store.path.read_text() == "{ kapot"
    assert not [p for p in tmp_path.iterdir() if ".onleesbaar-" in p.name or p.name.endswith(".tmp")]
    empty = HubLinkStore(tmp_path / "leeg")
    empty.dir.mkdir()
    with pytest.raises(HubLinkNotSaved):
        empty.update(lambda d: None)
    assert not empty.path.exists() and empty.read().state == "nooit_gekoppeld"


def test_koppeling_uit_0_1_1_blijft_na_update_op_triviale_acl(tmp_path: Path, triviale_acl: None) -> None:
    """Update 0.1.1 → 0.2.x op een TrueNAS-dataset: het bestaande ``hub-link.json`` (zelfde pad en formaat als 0.1.1
    schreef) met de triviale ZFS-ACL (group@/everyone@ 0x00120088) blijft gekoppeld, zonder opnieuw te koppelen.
    De fixture is letterlijk door de code van v0.1.1 geschreven; een wijziging in de huidige helpers telt niet mee."""
    oud = (Path(__file__).parent / "fixtures" / "hub-link-0.1.1.json").read_bytes()
    pad = tmp_path / "hub-link.json"
    pad.touch(mode=0o600)
    pad.write_bytes(oud)
    for _ in range(2):  # eerste start na de update en een herstart
        link = HubLinkStore(tmp_path).read()
        assert link.linked and not link.corrupt and link.service_token == TOKEN
    assert pad.read_bytes() == oud
    assert [p.name for p in tmp_path.iterdir() if ".onleesbaar-" in p.name] == []


def test_read_rules_on_an_acl_dataset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Groeps-/overige-rechten alleen met NFSv4-ACL (dan aangescherpt waar het kan); wereld-schrijfbaar en een symlink
    blijven altijd onleesbaar, ook met ACL. Zonder ACL alleen 0600, zoals voorheen."""
    from lifecycle import geheimbestand

    echte_acl = geheimbestand.nfs4_acl
    store = HubLinkStore(tmp_path)
    store.update(linked_doc)

    def oordeel(modus: int, *, acl: bool) -> bool:
        os.chmod(store.path, modus)
        monkeypatch.setattr(geheimbestand, "nfs4_acl", lambda path: acl)
        return store.read().linked

    assert oordeel(0o600, acl=False) and not oordeel(0o640, acl=False) and not oordeel(0o660, acl=False)
    assert oordeel(0o770, acl=True) and stat.S_IMODE(store.path.stat().st_mode) == 0o600  # aangescherpt
    assert not oordeel(0o666, acl=True) and not oordeel(0o602, acl=True)
    os.chmod(store.path, 0o600)
    echt = tmp_path / "echt.json"
    store.path.rename(echt)
    store.path.symlink_to(echt)
    assert store.read().corrupt
    assert not echte_acl(echt)  # gewoon bestandssysteem: geen NFSv4-ACL


@pytest.mark.parametrize("chmod", ["geweigerd", "genegeerd"])
def test_onbevestigde_acl_geeft_geen_koppelstatus(tmp_path: Path, acl_dataset: Any, chmod: str) -> None:
    store = HubLinkStore(tmp_path)
    assert store.update(linked_doc).linked
    inhoud = store.path.read_bytes()
    store.path.chmod(0o644)
    acl_dataset(chmod, True, toegang="groep")

    link = store.read()
    assert link.onleesbaar and not link.linked and link.service_token is None
    with pytest.raises(HubLinkCorrupt):
        store.update(lambda doc: clear_link(doc, "ontkoppeld"))
    assert store.path.read_bytes() == inhoud


def test_acl_wijziging_trekt_ook_een_gecachete_koppeling_in(tmp_path: Path, acl_dataset: Any) -> None:
    store = HubLinkStore(tmp_path)
    acl_dataset("geweigerd", True)
    assert store.update(linked_doc).linked and store.read().linked
    acl_dataset("geweigerd", True, toegang="groep")
    assert store.read().onleesbaar


def test_bij_onbevestigde_acl_wordt_geen_koppelinhoud_geschreven(
    tmp_path: Path, acl_dataset: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = HubLinkStore(tmp_path)
    acl_dataset("geweigerd", True, toegang="groep")
    with monkeypatch.context() as m:
        m.setattr(os, "write", lambda *args: pytest.fail("koppelinhoud geschreven vóór de rechtencontrole"))
        with pytest.raises(HubLinkNotSaved):
            store.update(linked_doc)
    assert not store.path.exists() and not list(tmp_path.glob("*.tmp"))


def test_vervanging_bewaart_te_ruim_origineel_in_privekopie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = HubLinkStore(tmp_path)
    store.update(linked_doc)
    voor = store.path.read_bytes()
    store.path.chmod(0o644)

    def weiger(*args: object) -> None:
        raise PermissionError

    monkeypatch.setattr(os, "chmod", weiger)
    assert store.read().onleesbaar
    store.update(lambda doc: None, replace_corrupt=True)
    (kopie,) = tmp_path.glob("hub-link.json.onleesbaar-*")
    assert stat.S_IMODE(kopie.stat().st_mode) == 0o600
    assert kopie.read_bytes() == voor


@pytest.mark.parametrize("gedeeld", [False, True])
def test_herstel_eigen_bestand_zonder_leesrecht(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                gedeeld: bool) -> None:
    store = HubLinkStore(tmp_path)
    store.update(linked_doc)
    voor = store.path.read_bytes()
    store.path.chmod(0)
    if gedeeld:
        os.link(store.path, tmp_path / "tweede-naam")
    # Ook een testrunner met extra leesrechten oefent het gedrag van de dienstgebruiker.
    openen = os.open

    def open_als_dienst(pad: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if pad == store.path and not flags & os.O_PATH and not store.path.stat().st_mode & stat.S_IRUSR:
            raise PermissionError
        return openen(pad, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", open_als_dienst)
    assert store.read().onleesbaar
    if gedeeld:
        with pytest.raises(HubLinkNotSaved):
            store.update(lambda doc: None, replace_corrupt=True)
        assert stat.S_IMODE(store.path.stat().st_mode) == 0
        assert not list(tmp_path.glob("hub-link.json.onleesbaar-*"))
        store.path.chmod(0o600)
        assert store.path.read_bytes() == voor
    else:
        # Na onderbreking tussen archiveren en vervangen blijft de oude koppeling onbetrouwbaar.
        def onderbreek(*args: object) -> None:
            raise OSError("proefonderbreking")

        with monkeypatch.context() as m:
            m.setattr(os, "replace", onderbreek)
            with pytest.raises(OSError, match="proefonderbreking"):
                store.update(lambda doc: None, replace_corrupt=True)
        assert HubLinkStore(tmp_path).read().onleesbaar
        vervanging = store.update(lambda doc: None, replace_corrupt=True)
        assert not vervanging.corrupt and vervanging.doc["unreadable_replaced_at"]
        (kopie,) = tmp_path.glob("hub-link.json.onleesbaar-*")
        assert stat.S_IMODE(kopie.stat().st_mode) == 0o600 and kopie.read_bytes() == voor
