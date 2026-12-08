"""Installeerbare manifesten per I-document (P1: I07, I08, I09, I13, I23; P2: I10; P3: kopieën I03, I04, I05) —
contract 1.2 §9, ADR-0014.

- Alle manifesten in ``install/manifests/`` worden gecontroleerd met de validator van de eigenaar van de standaard
  (``appstore-en-fork``: ``jl-manifest validate --strict``) via ``tools/manifesten.py``: zonder vermelding in
  ``validatie-uitzonderingen.yaml`` moet ``--strict`` schoon zijn; met vermelding precies die waarschuwingen.
- Eigen controles die altijd gelden: geen compose/YAML, geen ``latest``, upstream-images met digest en eigen gebruiker,
  geen host network, geen Docker-socket, geen voorbeeldwaarden, parameters uit wizard/datasetkiezer/geheimen.
- Vertaling naar ``app.create`` (``jl-manifest translate``) levert een standaard Custom App (``ix-app``) of de
  catalogusapp met vaste versie, met de tag als ``<versie>@sha256:<digest>`` (contract 1.2 §2.2).

Validator: ``$JL_MANIFEST`` of ``.venv-validator/bin/jl-manifest``. In CI zet de workflow
``MANIFEST_VALIDATOR_VERPLICHT=1``: dan faalt de test als de validator ontbreekt in plaats van over te slaan.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from ipaddress import IPv6Address
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import manifesten as mf  # noqa: E402

VERPLICHT = os.environ.get("MANIFEST_VALIDATOR_VERPLICHT") == "1"
VERWACHT = {
    "beszel-hub": ("custom_app", "I07_BESZEL"),
    "beszel-agent": ("custom_app", "I07_BESZEL"),
    "uptime-kuma": ("custom_app", "I08_UPTIME_KUMA"),
    "authentik": ("catalog_app", "I09_AUTHENTIK"),
    "adguard-home": ("catalog_app", "I12_ADGUARD_HOME"),
    "gotify": ("custom_app", "I13_GOTIFY"),
    "ai-server-manager": ("custom_app", "I23_HOME_CONTROL_HUB"),
    "ai-server-manager-executor": ("custom_app", "I23_HOME_CONTROL_HUB"),
    "node-red": ("custom_app", "I10_NODE_RED"),  # fase P2 (ADR-0023)
    # fase P3 (S-P3-450): kopieën van de eigen repo van de app (tools/manifest_kopie.py)
    "mediaguard": ("custom_app", "I03_MEDIAGUARD"),
    "media-source-optimizer": ("custom_app", "I04_MEDIA_SOURCE_OPTIMIZER"),
    "smart-home": ("custom_app", "I05_MY_HOUSE"),
    "zoeken-en-persoonlijke-ai": ("custom_app", "I25_SEARCH"),
}
# Gecontroleerd op 2026-11-09 met `docker buildx imagetools inspect` (index-digest, multi-arch).
DIGESTS = {
    "ghcr.io/henrygd/beszel/beszel:0.21.1": "sha256:8514a69d9bbbcb74f371a3205561ee231fc0289739cea64e8131f341d695b770",
    "ghcr.io/henrygd/beszel/beszel-agent:0.21.1":
        "sha256:cb6868012964d7a68debaa2c84bb72285e5f08531e81f506bd4c493bf052e41c",
    "ghcr.io/louislam/uptime-kuma:2.5.9": "sha256:e88415a90dd2f7efecdbc18de0490aff292764a3ac471531bf1d0481725591bd",
    "ghcr.io/gotify/server:3.1.1": "sha256:44fc5bbd1c0618878e33073d38c2c13126b48f245c3fe12236b1da48eb203b86",
    # Gecontroleerd op 2026-11-11 (zelfde werkwijze).
    "nodered/node-red:5.0.9-24": "sha256:2ccd38b4066648bd5e17430c50a2f8102c566a82fd4f2fc5c342e61664d6896f",
    # S-P5-86, gecontroleerd op 2026-12-08 met `skopeo inspect --raw` (sha256 van de onbewerkte index).
    "docker.io/rhasspy/wyoming-whisper:3.9.1":
        "sha256:ac3fdbdb4d6d7c5899634a63cfe4bac78634d27c7a1b061b2bb5d8f1054853b5",
    "docker.io/rhasspy/wyoming-piper:2.5.4": "sha256:333622ab9e4bcd00c80a37219b90a1a9d6aa3fd1ad34e0a6e3bddd36ee999efd",
    "docker.io/ollama/ollama:0.40.19": "sha256:7e8c7ba387b11b09dcce1eff1118b1ab433564ed263434a7730c209f2ee346f4",
}
# Parameterwaarden zoals de wizard/datasetkiezer ze tegen de TrueNAS-simulator zou meten (alleen voor de vertaaltest;
# 'simpool' is de pool van de simulator, geen echte poolnaam).
SIM_PARAMS: dict[str, Any] = {
    "timezone": "Europe/Amsterdam",
    "rpo": "P1D",
    "rto": "PT4H",
    "beszel_hub_public_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGVlbmxlZXNiYXJlc2xldXRlbHZvb3JkZXNpbXVsYXRvcg",
    "db_password": "sim-gegenereerd-db",
    "secret_key": "sim-gegenereerd-sleutel",
}


def _validator() -> Path:
    try:
        return mf.validator_pad(None)
    except FileNotFoundError as exc:
        if VERPLICHT:
            pytest.fail(str(exc))
        pytest.skip(str(exc))


def _load(name: str) -> dict[str, Any]:
    data = yaml.safe_load((mf.MANIFEST_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_every_p1_document_has_its_manifests() -> None:
    gevonden = {_load(p.name)["app_id"]: _load(p.name) for p in mf.manifesten()}
    assert set(VERWACHT) <= set(gevonden), sorted(set(VERWACHT) - set(gevonden))
    for app_id, (methode, doc) in VERWACHT.items():
        m = gevonden[app_id]
        assert m["install"]["method"] == methode, app_id
        assert doc in m["docs"], app_id


def test_all_manifests_pass_the_appstore_validator_in_strict_mode() -> None:
    """Contract 1.3 §9 (C1.3-JLP-09): gevalideerd met de 1.3-validator van appstore-en-fork in --strict; geaccepteerde
    waarschuwingen staan in het manifest (accepted_findings); overgang-1.3.yaml alleen voor kopieën van een andere repo
    en voor een hiaat in de standaard (exact)."""
    uitkomsten = mf.controleer(_validator())
    assert uitkomsten
    fouten = {u.bestand: u.afwijkingen for u in uitkomsten if not u.in_orde}
    assert fouten == {}
    schoon = {u.app_id for u in uitkomsten if not u.waarschuwingen}
    assert {"beszel-hub", "gotify", "uptime-kuma", "authentik", "zoeken-en-persoonlijke-ai"} <= schoon


@pytest.mark.parametrize("bestand", ["gotify.manifest.yaml", "uptime-kuma.manifest.yaml", "beszel-hub.manifest.yaml",
                                     "beszel-agent.manifest.yaml", "authentik.manifest.yaml",
                                     "node-red.manifest.yaml"])
def test_contract_1_3_fields(bestand: str) -> None:
    """§9 (1.3): kop "contract 1.3", geen HUB_*-parameters of -env, post_install_checks voor open eerste-gebruik-
    vensters en runtime-kenmerken, monitorplan (behalve de agent: alleen SSH), restrisico zonder no-new-privileges bij
    upstream-images als Custom App, reden bij een catalogusapp."""
    m = _load(bestand)
    tekst = (mf.MANIFEST_DIR / bestand).read_text(encoding="utf-8")
    assert "contract 1.3 §9" in tekst.splitlines()[0]
    assert not [p["name"] for p in m["parameters"] if p["name"].upper().startswith("HUB_")]
    assert not [e for e in m.get("custom_app", {}).get("env", []) if str(e.get("name", "")).upper().startswith("HUB_")]
    assert m["post_install_checks"] and all(c["beschrijving_nl"].strip() for c in m["post_install_checks"])
    if bestand != "beszel-agent.manifest.yaml":
        mon = m["healthcheck"]["monitor"]
        # Node-RED: de monitor bewaakt de beveiliging zelf — /diagnostics is 401 zolang adminAuth zonder anonieme
        # rechten actief is (besluit C-11, gemeten in de rooktest; ADR-0023).
        assert mon["pad"].startswith("/") and mon["verwachte_status"] == (401 if m["app_id"] == "node-red" else 200)
    if m["install"]["method"] == "custom_app":
        assert "no-new-privileges" in m["privilege_reason"]
    else:
        assert m["install"]["reason"] == "meerdere_containers"
        assert {p["container_port"] for p in m["network"]["ports"]} == {"same_as_host"}
    for p in m["parameters"]:
        if p.get("secret"):
            assert p["source"] == "generated" and "default" not in p and "example" not in p


def test_stopped_snapshot_for_apps_without_export() -> None:
    """§9 (1.3): Gotify en Uptime Kuma hebben geen export; consistente back-up = app stoppen + ZFS-snapshot."""
    for bestand in ("gotify.manifest.yaml", "uptime-kuma.manifest.yaml"):
        backup = _load(bestand)["backup"]
        assert backup["db_export"]["method"] == "stopped_snapshot" and backup["snapshot_datasets"]


def test_transition_file_never_holds_acceptable_codes_for_own_manifests() -> None:
    """De losse uitzonderingenlijst is vervallen; overgang-1.3.yaml mag alleen kopieën en hiaten bevatten."""
    import yaml as _yaml

    data = _yaml.safe_load(mf.UITZONDERINGEN.read_text(encoding="utf-8"))
    assert set(data) == {"kopieen", "hiaten"}
    per_app = {_load(p.name)["app_id"]: _load(p.name) for p in mf.manifesten()}
    for app_id in data["kopieen"]:
        assert per_app[app_id]["owner_repo"] != mf.EIGEN_REPO
    for regels in data["hiaten"].values():
        assert not {r["code"] for r in regels} & mf.ACCEPTEERBAAR
    assert not (mf.MANIFEST_DIR / "validatie-uitzonderingen.yaml").exists()


def _controleer_met(tmp_path: Path, extra: dict[str, Any]) -> dict[str, list[str]]:
    map_ = shutil.copytree(mf.MANIFEST_DIR, tmp_path / "manifests")
    pad = map_ / mf.UITZONDERINGEN.name
    data = yaml.safe_load(pad.read_text(encoding="utf-8"))
    data["kopieen"].update(extra)
    pad.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return {u.bestand: u.afwijkingen for u in mf.controleer(_validator(), map_) if not u.in_orde}


def test_copies_of_s_p3_450_need_no_transition_entry() -> None:
    """S-P3-450 bouwpunt 4: de validator geeft voor de drie kopieën geen open waarschuwing (digest_pending_release staat
    als accepted_findings in het manifest van de eigen repo); dus geen vermelding onder ``kopieen``."""
    uitkomsten = {u.app_id: u for u in mf.controleer(_validator())}
    data = yaml.safe_load(mf.UITZONDERINGEN.read_text(encoding="utf-8"))
    for app_id in ("mediaguard", "media-source-optimizer", "smart-home"):
        u = uitkomsten[app_id]
        assert u.in_orde and u.strict_exit == 0 and u.fouten == 0 and u.waarschuwingen == [], u
        assert app_id not in data["kopieen"]
        m = _load(u.bestand)
        assert m["owner_repo"] != mf.EIGEN_REPO
        assert [f["code"] for f in m["accepted_findings"]] == ["digest_pending_release"]


def test_a_transition_entry_the_validator_no_longer_gives_fails(tmp_path: Path) -> None:
    """Negatief (c): een vermelding in overgang-1.3.yaml die de validator niet geeft, laat tools/manifesten.py falen."""
    extra = {"mediaguard": [{"code": "digest_pending_release", "pad": "image.digest", "reden_nl": "proef"}]}
    fouten = _controleer_met(tmp_path, extra)
    assert list(fouten) == ["mediaguard.manifest.yaml"], fouten
    assert any("niet meer nodig" in a for a in fouten["mediaguard.manifest.yaml"])


def test_only_a_copy_may_keep_a_file_name_other_than_its_app_id(tmp_path: Path) -> None:
    """my_house heeft app_id ``smart-home``; de kopie houdt de bronnaam. Een eigen manifest met zo'n naam faalt."""
    assert _load("my_house.manifest.yaml")["app_id"] == "smart-home"
    eigen = tmp_path / "manifests"
    eigen.mkdir()
    data = _load("gotify.manifest.yaml")
    (eigen / "mijn-gotify.manifest.yaml").write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    shutil.copy(mf.MANIFEST_DIR / "my_house.manifest.yaml", eigen / "my_house.manifest.yaml")
    leeg = eigen / mf.UITZONDERINGEN.name
    leeg.write_text("kopieen: {}\nhiaten: {}\n", encoding="utf-8")
    fouten = {u.bestand: u.afwijkingen for u in mf.controleer(_validator(), eigen) if not u.in_orde}
    assert fouten == {"mijn-gotify.manifest.yaml": ["bestandsnaam hoort gotify.manifest.yaml te zijn"]}, fouten


def test_manifestcontrole_weigert_een_gewijzigd_digestteken(tmp_path: Path) -> None:
    map_ = shutil.copytree(mf.MANIFEST_DIR, tmp_path / "manifests")
    hub = map_ / "ai-server-manager.manifest.yaml"
    tekst = hub.read_text(encoding="utf-8")
    digest = yaml.safe_load(tekst)["image"]["digest"]
    assert mf.DIGEST_RE.fullmatch(digest)
    ander = digest[:-1] + ("0" if digest[-1] != "0" else "1")
    hub.write_text(tekst.replace(digest, ander, 1), encoding="utf-8")
    proef = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "manifesten.py"), "--map", str(map_),
         "--validator", str(_validator()), "--json"],
        capture_output=True, text=True, check=False,
    )
    assert proef.returncode == 1, proef.stderr
    fouten = [u for u in json.loads(proef.stdout) if not u["in_orde"]]
    assert [u["bestand"] for u in fouten] == [hub.name]
    assert fouten[0]["strict_exit"] == 0
    assert any("wijkt af van de gepinde sha256" in a for a in fouten[0]["afwijkingen"])


def test_upstream_digests_are_the_measured_ones() -> None:
    for pad in mf.manifesten():
        m = _load(pad.name)
        if m["install"]["method"] != "custom_app" or m["image"]["repository"].startswith("ghcr.io/lvos04/"):
            continue
        ref = f"{m['image']['repository']}:{m['image']['tag']}"
        assert DIGESTS.get(ref) == m["image"]["digest"], ref
        assert m["version"] == m["image"]["tag"]


def test_authentik_catalog_pin_and_image_digests_documented() -> None:
    m = _load("authentik.manifest.yaml")
    assert m["catalog"] == {"train": "community", "app": "authentik", "version": "1.3.64"}
    text = (mf.MANIFEST_DIR / "authentik.manifest.yaml").read_text(encoding="utf-8")
    assert "2026.8.5@sha256:602227a86455d6772e3d16b7d852713c4f864f40df5df894abd1285bb53979a5" in text
    assert m["values"]["authentik"]["mount_docker_socket"] is False
    params = {p["name"]: p for p in m["parameters"]}
    assert params["db_password"]["source"] == params["secret_key"]["source"] == "generated"
    for name in ("data_path", "templates_path", "certs_path", "postgres_path"):
        assert params[name]["source"] == "dataset_picker" and params[name]["type"] == "path"


@pytest.mark.parametrize("bestand", [p.name for p in mf.manifesten()])
def test_own_rules_independent_of_the_validator(bestand: str) -> None:
    m = _load(bestand)
    assert mf.eigen_controles(m) == []
    text = (mf.MANIFEST_DIR / bestand).read_text(encoding="utf-8")
    body = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "docker.sock" not in body and "/var/run" not in body
    assert not re.search(r"\b(tank|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+)\b", body), "voorbeeldwaarde"
    for p in m["parameters"]:
        if p["type"] == "path":
            assert p["source"] == "dataset_picker", p["name"]
        if p["source"] in ("wizard", "dataset_picker", "generated", "secret"):
            assert "default" not in p, p["name"]
    if m["install"]["method"] == "custom_app":
        assert "ports" not in m["custom_app"], "contract 1.2 §9: poorten alleen in network.ports"
        for env in m["custom_app"]["env"]:
            assert not env["name"].startswith("HUB_"), "HUB_* geeft de Hub zelf mee bij app.install"
    assert "joins_platform_network" not in m["network"]


def _translate(validator: Path, bestand: str, params: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    pfile = tmp_path / "params.json"
    pfile.write_text(json.dumps(params), encoding="utf-8")
    res = subprocess.run(
        [str(validator), "translate", str(mf.MANIFEST_DIR / bestand), "--params", str(pfile),
         "--truenas-version", "25.10.8", "--ix-app-version", "1.4.8"],
        capture_output=True, text=True, check=False,
    )
    out: dict[str, Any] = json.loads(res.stdout)
    return out


def test_i12_catalogusformulier_is_begrensd_tot_het_proefadres(tmp_path: Path) -> None:
    bestand = "adguard-home.manifest.yaml"
    m = _load(bestand)
    adres = str(IPv6Address(1))  # Loopback, uitsluitend voor de lokale formuliervertaling.
    paden = {naam: f"/mnt/simpool/adguard/{naam}" for naam in ("config", "work")}
    out = _translate(_validator(), bestand, {
        "pilot_adres": adres, "config_path": paden["config"], "work_path": paden["work"],
        "timezone": "UTC", "rpo": "P1D", "rto": "PT4H",
    }, tmp_path)
    assert out["ready_for_install"] is True, out
    formulier = out["payload"]
    assert (formulier["catalog_app"], formulier["train"], formulier["version"]) == (
        "adguard-home", "community", "1.3.24",
    )
    netwerk = formulier["values"]["network"]
    assert netwerk["host_network"] is netwerk["dhcp_enabled"] is False
    assert netwerk["additional_ports"] == netwerk["networks"] == []
    assert netwerk["dns_port"] == {"bind_mode": "published", "port_number": 30553, "host_ips": [adres]}
    assert netwerk["web_port"] == {"bind_mode": "published", "port_number": 30004, "host_ips": [adres]}
    dns = [p for p in m["network"]["ports"] if p["name"] != "web"]
    assert {(p["container_port"], p["host_port"], p["protocol"]) for p in dns} == {
        (53, 30553, "tcp"), (53, 30553, "udp"),
    }
    assert set(m["privileges"]["cap_add"]) == {"NET_BIND_SERVICE", "CHOWN", "FOWNER", "DAC_OVERRIDE"}
    assert m["backup"]["db_export"]["method"] == "stopped_snapshot"
    assert set(m["backup"]["snapshot_datasets"]) == set(paden)
    for naam, pad in paden.items():
        assert formulier["values"]["storage"][naam]["host_path_config"] == {"acl_enable": False, "path": pad}


@pytest.mark.parametrize(("versie", "foutcode"), [
    (None, "required_field_missing"), ("latest", "mutable_version_forbidden"),
])
def test_i12_validator_verplicht_een_vaste_versie(versie: str | None, foutcode: str, tmp_path: Path) -> None:
    m = _load("adguard-home.manifest.yaml")
    if versie is None:
        del m["catalog"]["version"]
    else:
        m["catalog"]["version"] = versie
    pad = tmp_path / "adguard-home.manifest.yaml"
    pad.write_text(yaml.safe_dump(m), encoding="utf-8")
    res = subprocess.run([str(_validator()), "validate", "--strict", "--format", "json", str(pad)],
                         capture_output=True, text=True, check=False)
    assert res.returncode == 1, res.stdout
    assert [(f["path"], f["code"]) for f in json.loads(res.stdout)["findings"] if f["severity"] == "error"] == [
        ("catalog.version", foutcode),
    ]


@pytest.mark.parametrize("veld", ["dhcp_enabled", "host_network", "NET_RAW", "NET_ADMIN"])
def test_i12_manifestcontrole_weigert_extra_netwerkrechten(veld: str) -> None:
    m = _load("adguard-home.manifest.yaml")
    assert mf.eigen_controles(m) == []
    if veld in m["values"]["network"]:
        m["values"]["network"][veld] = True
    else:
        m["privileges"]["cap_add"].append(veld)
    assert any(veld in fout for fout in mf.eigen_controles(m))


@pytest.mark.parametrize("bestand", ["gotify.manifest.yaml", "uptime-kuma.manifest.yaml", "beszel-hub.manifest.yaml",
                                     "beszel-agent.manifest.yaml", "node-red.manifest.yaml"])
def test_custom_app_translation_is_the_standard_form_with_digest_tag(bestand: str, tmp_path: Path) -> None:
    validator = _validator()
    m = _load(bestand)
    params = dict(SIM_PARAMS)
    for p in m["parameters"]:
        if p["type"] == "path":
            params[p["name"]] = f"/mnt/simpool/apps/{m['app_id']}"
    params = {k: v for k, v in params.items() if k in {p["name"] for p in m["parameters"]}}
    out = _translate(validator, bestand, params, tmp_path)
    assert out["ready_for_install"] is True, out
    payload = out["payload"]
    assert payload["catalog_app"] == "ix-app" and payload["train"] == "stable" and payload["custom_app"] is False
    assert "custom_compose_config" not in payload and "custom_compose_config_string" not in payload
    values = payload["values"]
    assert values["image"]["tag"] == f"{m['image']['tag']}@{m['image']['digest']}"
    assert values["run_as_custom_user"] is True and values["run_as"] == {"user": 568, "group": 568}
    assert values["privileged"] is False and values["host_network"] is False and values["capabilities"]["add"] == []
    assert values["restart_policy"] == "unless-stopped"
    assert out["digest_readback"]["expected_digest"] == m["image"]["digest"]
    # vaste omgevingsvariabelen komen letterlijk in het formulier (Node-RED: FLOWS draagt de beveiliging)
    vaste_env = {e["name"]: e["value"] for e in m["custom_app"]["env"] if "value" in e}
    assert vaste_env.items() <= {e["name"]: e["value"] for e in values["envs"]}.items()
    assert values["entrypoint"] == [] and values["command"] == []


def test_zoekmanifest_vertaalt_naar_een_gepinde_custom_app_zonder_extra_rechten(tmp_path: Path) -> None:
    bestand = "zoeken-en-persoonlijke-ai.manifest.yaml"
    manifest = _load(bestand)
    params = {"timezone": SIM_PARAMS["timezone"], "appdata_path": "/mnt/simpool/apps/zoeken"}
    uitkomst = _translate(_validator(), bestand, params, tmp_path)
    assert uitkomst["ready_for_install"], uitkomst["findings"]
    formulier = uitkomst["payload"]["values"]
    assert uitkomst["payload"]["catalog_app"] == "ix-app"
    assert mf.DIGEST_RE.fullmatch(manifest["image"]["digest"])
    assert formulier["image"]["tag"] == f"{manifest['image']['tag']}@{manifest['image']['digest']}"
    assert formulier["host_network"] is False and formulier["privileged"] is False
    assert formulier["capabilities"]["add"] == []
    assert manifest["privileges"]["gpu"] == "none" and manifest["privileges"]["devices"] == []


@pytest.mark.parametrize("variant", ["privileged", "cap_add", "docker_socket"])
def test_node_red_variants_with_extra_rights_are_refused_by_the_validator(variant: str, tmp_path: Path) -> None:
    """Negatief (S-P2-410): dezelfde Node-RED-installatie met extra rechten wordt door de validator van de eigenaar van
    de standaard geweigerd (``--strict``), niet alleen door de eigen controles. Per variant precies de verwachte
    foutcode (R-MANIFEST-1): zonder die regel in de validator wordt de test rood, ook als een andere regel de variant
    toevallig weigert. De socketvariant laat daarom de bestaande opslag ``data`` naar de socket wijzen (één wijziging,
    geen tweede fout zoals ``storage_unknown_reference``)."""
    validator = _validator()
    tekst = (mf.MANIFEST_DIR / "node-red.manifest.yaml").read_text(encoding="utf-8")
    vervang, code = {
        "privileged": (("  privileged: false\n", "  privileged: true\n"), "privileged_forbidden"),
        "cap_add": (("  cap_add: []\n", "  cap_add: [SYS_ADMIN]\n"), "capability_forbidden"),
        "docker_socket": (("      host_path: {param: data_path}\n", "      host_path: /var/run/docker.sock\n"),
                          "docker_socket_forbidden"),
    }[variant]
    assert tekst.count(vervang[0]) == 1, vervang[0]
    pad = tmp_path / "node-red.manifest.yaml"
    pad.write_text(tekst.replace(vervang[0], vervang[1]), encoding="utf-8")
    res = subprocess.run([str(validator), "validate", "--strict", "--format", "json", str(pad)],
                         capture_output=True, text=True, check=False)
    assert res.returncode != 0, res.stdout
    uitslag = json.loads(res.stdout)
    fouten = {f["code"] for f in uitslag["findings"] if f["severity"] == "error"}
    assert uitslag["strict_valid"] is False and fouten == {code}, uitslag["findings"]
    goed = subprocess.run([str(validator), "validate", "--strict", str(mf.MANIFEST_DIR / "node-red.manifest.yaml")],
                          capture_output=True, text=True, check=False)
    assert goed.returncode == 0, goed.stdout  # alleen de wijziging maakt het verschil


@pytest.mark.parametrize(("tag", "met_digest", "hostnetwerk", "fout"), [
    ("26.10.28", True, False, None),
    ("latest", True, False, "mutable_tag_forbidden"),
    ("26.10.28", False, False, "required_field_missing"),
    ("26.10.28", True, True, "capability_forbidden"),
], ids=["controle", "latest", "zonder-digest", "hostnetwerk"])
def test_i11_imagepin_en_netwerkrechten(
    tmp_path: Path, tag: str, met_digest: bool, hostnetwerk: bool, fout: str | None,
) -> None:
    """Isoleer de I11-image en het rechtenprofiel in een tijdelijke kopie van een geldig manifest."""
    proef = _load("gotify.manifest.yaml")
    proef.update(app_id="netalertx", name="NetAlertX", version="26.10.28")
    proef["image"] = {"repository": "ghcr.io/netalertx/netalertx", "tag": tag}
    if met_digest:
        proef["image"]["digest"] = "sha256:ebce55cdbccc0f71544e6997541fe81db803b8c8bec3079435b8cd0a40d49b7e"
    proef["privileges"]["cap_add"] = ["NET_ADMIN", "NET_RAW"]
    proef["privilege_reason"] = (
        "De Python-interpreter vereist NET_ADMIN en NET_RAW in de bounding set. "
        "Zonder no-new-privileges kan een setuid-programma binnen de container root worden."
    )
    proef["network"]["host_network"] = hostnetwerk
    if hostnetwerk:
        proef["network"]["host_network_reason"] = "Directe passieve waarneming op de LAN-interface."
    pad = tmp_path / "netalertx.manifest.yaml"
    pad.write_text(yaml.safe_dump(proef, allow_unicode=True), encoding="utf-8")
    res = subprocess.run([str(_validator()), "validate", "--strict", "--format", "json", str(pad)],
                         capture_output=True, text=True, check=False)
    uitslag = json.loads(res.stdout)
    assert res.returncode == (0 if fout is None else 1), uitslag
    assert uitslag["strict_valid"] is (fout is None)
    fouten = {f["code"] for f in uitslag["findings"] if f["severity"] == "error"}
    assert fouten == ({fout} if fout else set())


def test_authentik_translation_is_blocked_until_the_executor_fills_secrets(tmp_path: Path) -> None:
    """Eerlijk: de vertaling van appstore-en-fork geeft geheimen nooit via app.create-waarden door. Sinds de vaste
    validatorcommit (``ASF_COMMIT``, C1.3-ASF-14, ADR-0015 van appstore-en-fork) zet de vertaling op de plek van een
    geheim alleen de verwijzing ``vault://app/authentik/<parameter>``; de executor vult de waarde in. Een opgegeven
    waarde voor een geheim wordt geweigerd (``parameter_value_not_allowed``, met het pad). Getoetst op codes en paden,
    niet op de meldtekst; een geheime waarde komt nooit in de uitvoer terug. Er wordt nooit een voorbeeldgeheim
    gebruikt (de waarden in ``SIM_PARAMS`` zijn herkenbare simulatorwaarden)."""
    validator = _validator()
    m = _load("authentik.manifest.yaml")
    geheim = {p["name"] for p in m["parameters"] if p.get("secret") or p.get("source") in ("generated", "secret")
              or p["type"] == "secret_ref"}
    assert geheim == {"db_password", "secret_key"}
    params = {k: v for k, v in SIM_PARAMS.items() if k in {p["name"] for p in m["parameters"]}}
    for p in m["parameters"]:
        if p["type"] == "path":
            params[p["name"]] = f"/mnt/simpool/apps/authentik/{p['name'].removesuffix('_path')}"
    # 1. met een waarde voor een geheim: geweigerd, en de waarde staat nergens in de uitvoer
    out = _translate(validator, "authentik.manifest.yaml", params, tmp_path)
    assert out["ready_for_install"] is False and out["payload"] is None
    errors = {(f["code"], f["path"]) for f in out["findings"] if f["severity"] == "error"}
    assert errors == {("parameter_value_not_allowed", "values.authentik.db_password"),
                      ("parameter_value_not_allowed", "values.authentik.secret_key")}
    assert "sim-gegenereerd" not in json.dumps(out)  # het geheim komt niet in de uitvoer terug
    # 2. zonder waarde: op de plek van elk geheim alleen de eigen vault-verwijzing, nooit een waarde
    zonder = {k: v for k, v in params.items() if k not in geheim}
    out = _translate(validator, "authentik.manifest.yaml", zonder, tmp_path)
    assert not [f for f in out["findings"] if f["severity"] == "error"], out["findings"]
    assert out["ready_for_install"] is True and out["payload"] is not None
    refs = {(r["path"], r["parameter"], r["ref"]) for r in out["vault_refs"]}
    assert refs == {(f"values.authentik.{n}", n, f"vault://app/authentik/{n}") for n in geheim}
    for naam in geheim:
        assert out["payload"]["values"]["authentik"][naam] == f"vault://app/authentik/{naam}"
    assert "sim-gegenereerd" not in json.dumps(out)


# S-P5-86: optionele model-apps (contract §2 en §9 E-003; ADR-0019). `mt` volgt na S-P5-103 (nog geen image).
MODEL_APPS = {"stt": "stt", "tts": "tts", "ollama": "llm"}
MODEL_DIGESTS = {
    "stt": "sha256:ac3fdbdb4d6d7c5899634a63cfe4bac78634d27c7a1b061b2bb5d8f1054853b5",
    "tts": "sha256:333622ab9e4bcd00c80a37219b90a1a9d6aa3fd1ad34e0a6e3bddd36ee999efd",
    "ollama": "sha256:7e8c7ba387b11b09dcce1eff1118b1ab433564ed263434a7730c209f2ee346f4",
}
# stt en tts spreken Wyoming (TCP): alleen het ontbrekende HTTP-monitorplan is een bekend hiaat (overgang-1.3.yaml).
BEKEND_HIAAT = {"healthcheck_monitor_missing"}


def _valideer(validator: Path, *paden: Path) -> tuple[int, dict[str, Any]]:
    res = subprocess.run([str(validator), "validate", "--strict", "--format", "json", *map(str, paden)],
                         capture_output=True, text=True, check=False)
    # Bij meerdere bestanden staan er meerdere JSON-documenten achter elkaar: voeg de bevindingen samen.
    docs, i, dec = [], 0, json.JSONDecoder()
    while i < len(res.stdout):
        d, i = dec.raw_decode(res.stdout, i)
        docs.append(d)
        i += len(res.stdout[i:]) - len(res.stdout[i:].lstrip())
    return res.returncode, {"findings": [f for d in docs for f in d["findings"]]}


def _codes(uitslag: dict[str, Any], ernst: str) -> set[str]:
    return {f["code"] for f in uitslag["findings"] if f["severity"] == ernst}


def test_model_app_manifests_are_optional_off_without_gpu_or_egress() -> None:
    for app_id, kind in MODEL_APPS.items():
        m = _load(f"{app_id}.manifest.yaml")
        assert m["model_app"] == {"kind": kind, "default_enabled": False, "allow_egress": False, "gpu_required": False}
        assert m["image"]["digest"] == MODEL_DIGESTS[app_id] and m["image"]["tag"] != "latest"
        assert m["privileges"]["gpu"] == "none" and m["custom_app"]["gpu"] == "none"
        assert m["privileges"]["privileged"] is False and m["privileges"]["devices"] == []
        assert m["custom_app"]["resources"]["cpus"] and m["custom_app"]["resources"]["memory_mib"]
        assert any(c["id"] == "model-sha256" for c in m["post_install_checks"])
    assert not (mf.MANIFEST_DIR / "mt.manifest.yaml").exists()  # wacht op S-P5-103


def test_model_apps_pass_the_validator_alone_and_together() -> None:
    validator = _validator()
    paden = [mf.MANIFEST_DIR / f"{a}.manifest.yaml" for a in MODEL_APPS]
    for pad in paden:
        _, uitslag = _valideer(validator, pad)
        assert _codes(uitslag, "error") == set(), uitslag["findings"]
        assert _codes(uitslag, "warning") <= (BEKEND_HIAAT if pad.stem.split(".")[0] != "ollama" else set())
    _, samen = _valideer(validator, *paden)
    assert _codes(samen, "error") == set(), samen["findings"]


def _kopie(tmp_path: Path, bron: str, naam: str, vervang: tuple[str, str] | None = None) -> Path:
    tekst = (mf.MANIFEST_DIR / f"{bron}.manifest.yaml").read_text(encoding="utf-8")
    if vervang:
        assert tekst.count(vervang[0]) == 1, vervang[0]
        tekst = tekst.replace(*vervang)
    pad = tmp_path / f"{naam}.manifest.yaml"
    pad.write_text(tekst, encoding="utf-8")
    return pad


def test_model_app_with_a_gpu_request_is_refused(tmp_path: Path) -> None:
    pad = _kopie(tmp_path, "stt", "stt", ("  gpu: none\n  run_as", "  gpu: intel_render\n  run_as"))
    pad.write_text(pad.read_text(encoding="utf-8").replace("  gpu: none\n  devices", "  gpu: intel_render\n  devices")
                   .replace("  devices: []\n  gpu: none", "  devices: []\n  gpu: intel_render"), encoding="utf-8")
    code, uitslag = _valideer(_validator(), pad)
    assert code != 0 and _codes(uitslag, "error") & {"model_app_gpu_zonder_d08", "model_app_gpu_niet_verklaard"}, \
        uitslag["findings"]


def test_a_second_manifest_of_the_same_model_kind_is_refused(tmp_path: Path) -> None:
    eerste = mf.MANIFEST_DIR / "ollama.manifest.yaml"
    tekst = eerste.read_text(encoding="utf-8").replace("app_id: ollama", "app_id: ollama-twee")
    tweede = tmp_path / "ollama-twee.manifest.yaml"
    tweede.write_text(tekst, encoding="utf-8")
    code, uitslag = _valideer(_validator(), eerste, tweede)
    assert code != 0 and "model_app_tweede_producent" in _codes(uitslag, "error"), uitslag["findings"]


def test_model_app_without_a_digest_is_refused(tmp_path: Path) -> None:
    digest = MODEL_DIGESTS["tts"]
    pad = _kopie(tmp_path, "tts", "tts", (f'  digest: "{digest}"\n', "  digest: null\n"))
    code, uitslag = _valideer(_validator(), pad)
    assert code != 0 and "model_app_digest_ontbreekt" in _codes(uitslag, "error"), uitslag["findings"]


def test_repo_gate_refuses_a_second_stt_producer(tmp_path: Path) -> None:
    kopie = tmp_path / "manifests"
    shutil.copytree(mf.MANIFEST_DIR, kopie)
    tekst = (kopie / "stt.manifest.yaml").read_text(encoding="utf-8").replace("app_id: stt", "app_id: stt-twee")
    (kopie / "stt-twee.manifest.yaml").write_text(tekst, encoding="utf-8")
    hiaten = (kopie / "overgang-1.3.yaml").read_text(encoding="utf-8")
    blok = hiaten.split("  stt:\n", 1)[1].split("  tts:\n", 1)[0]
    (kopie / "overgang-1.3.yaml").write_text(hiaten.replace(blok, blok + "  stt-twee:\n" + blok, 1), encoding="utf-8")
    res = subprocess.run([sys.executable, str(ROOT / "tools" / "manifesten.py"), "--map", str(kopie),
                          "--validator", str(_validator())], capture_output=True, text=True, check=False)
    assert res.returncode != 0 and "model_app_tweede_producent" in res.stdout + res.stderr, res.stdout
