"""EX36 · Zoeken en Jelly Leon. Een kinderprofiel vindt geen geblokkeerde titel, scène of telling."""

from __future__ import annotations

from e2e.integral.scenarios.conftest import Kern
from e2e.integral.scenarios.hubveiligheid import meet
from e2e.integral.scenarios.jellyleon import GEBLOKKEERD, VRIJ, JellyLeon
from e2e.integral.scenarios.zoekketen import Gebruiker, Zoekdienst

SCENARIO = {
    "eigenaar": "Zoeken en Jelly Leon", "groepen": ("zoeken",), "diensten": ("jelly-leon", "zoeken"),
    "later_starten": ("zoeken",),
    "verwachting": "Een kinderprofiel ziet geen geblokkeerde titel of scène, ook niet in suggesties of aantallen; "
                   "een volwassen profiel vindt de titel wel.",
}


def titels(resultaat: dict[str, object]) -> set[str]:
    return {str(i["titel"]) for i in resultaat["items"]}  # type: ignore[attr-defined]


def test_kind_acl(kern: Kern) -> None:
    project = kern.net.project
    jl = JellyLeon(kern.client("jelly-leon", 8096))
    inrichting = jl.richt_in(lambda argv: project.compose("exec", "-T", "-u", "568:568", "jelly-leon", *argv))

    # Jelly Leon zelf: ouderlijk toezicht op lijst en suggesties (zoekhints) van het kinderprofiel.
    kind_jl = JellyLeon(kern.client("jelly-leon", 8096))
    kind_jl.login("proefkind", inrichting["kindwachtwoord"])
    lijst = kind_jl.films(userId=inrichting["kind"], searchTerm="Lantaarn")
    hints_kind = kind_jl.doe("GET", "/Search/Hints", params={"searchTerm": "Lantaarn", "userId": inrichting["kind"]})
    hints_beheer = jl.doe("GET", "/Search/Hints", params={"searchTerm": "Lantaarn"})
    assert [f["Name"] for f in lijst] == [VRIJ[0]]
    assert [h["Name"] for h in hints_kind["SearchHints"]] == [VRIJ[0]] and hints_kind["TotalRecordCount"] == 1
    assert hints_beheer["TotalRecordCount"] == 2  # negatieve proef: de geblokkeerde titel bestaat wel
    geblokkeerd_id = next(f["Id"] for f in inrichting["films"] if f["Name"] == GEBLOKKEERD[0])
    direct = kind_jl.http.get(f"/Users/{inrichting['kind']}/Items/{geblokkeerd_id}")
    assert direct.status_code in (403, 404)

    # Zoekdienst achter de Hub: de Jelly Leon-bron mag door kinderen doorzocht worden, per titel beslist de keuring.
    zoek = Zoekdienst(kern)
    eigenaar = Gebruiker(kern, "proefmediabeheer", "operator")
    kind = Gebruiker(kern, "proefkind", "kind")
    kijker = Gebruiker(kern, "proefkijker", "viewer")
    zoek.bron(eigenaar, "jellyfin", "Proeffilms", rollen=("operator", "viewer", "kind"), kind=True,
              sleutel=jl.api_sleutel("zoeken-proef"), base_url="http://jelly-leon:8096")

    gedeeld_kind, gedeeld_kijker = kind.zoek("Lantaarn"), kijker.zoek("Lantaarn")
    assert titels(gedeeld_kind) == {VRIJ[0]}
    assert gedeeld_kind["totaal"] == len(gedeeld_kind["items"])  # geen verborgen telling
    assert titels(gedeeld_kijker) == {VRIJ[0], GEBLOKKEERD[0]}  # negatieve proef
    assert gedeeld_kijker["totaal"] > gedeeld_kind["totaal"]

    titel_kind = kind.zoek("Nacht")
    scene_kind, scene_kijker = kind.zoek("roept"), kijker.zoek("roept")
    assert titel_kind["items"] == [] and titel_kind["totaal"] == 0
    assert scene_kind["items"] == [] and scene_kind["totaal"] == 0
    scene = [i for i in scene_kijker["items"] if i.get("tijdcode")]
    assert scene and {i["titel"] for i in scene} == {GEBLOKKEERD[0]}  # de scène bestaat in de ondertitel

    # De bronlijst van het kind toont geen adres of paden.
    status = zoek.api.get("/search/v1/sources", headers=zoek.jwt(kind)).raise_for_status().json()
    assert all(b["name"] == "Proeffilms" and "base_url" not in b for b in status["items"])
    meet(kern, kind_jl_lijst=len(lijst), kind_jl_hints=hints_kind["TotalRecordCount"],
         beheer_jl_hints=hints_beheer["TotalRecordCount"], kind_direct_http=direct.status_code,
         kind_gedeeld_totaal=gedeeld_kind["totaal"], kijker_gedeeld_totaal=gedeeld_kijker["totaal"],
         kind_titel_totaal=titel_kind["totaal"], kind_scene_totaal=scene_kind["totaal"],
         kijker_scene_treffers=len(scene))
