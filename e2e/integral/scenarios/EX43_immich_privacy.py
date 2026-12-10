"""EX43 · Zoeken en Immich. Een kijker vindt via de Hub niets van een privéalbum van een ander, ook geen miniatuur."""

from __future__ import annotations

import json
import secrets

from e2e.integral.scenarios.conftest import Kern
from e2e.integral.scenarios.hubveiligheid import meet
from e2e.integral.scenarios.zoekketen import SIM, Gebruiker, Zoekdienst

SCENARIO = {
    "eigenaar": "Zoeken en Hub", "groepen": ("zoeken",), "diensten": ("zoeken",), "later_starten": ("zoeken",),
    "verwachting": "Een kijker krijgt voor een privéalbum van een ander geen titel, telling of miniatuur; een gedeeld "
                   "album vindt hij wel en de eigenaar vindt zijn eigen album.",
}
METADATAROUTES = {("GET", "/api/server/version"), ("GET", "/api/users/me"), ("GET", "/api/albums"),
                  ("POST", "/api/search/metadata")}


def test_immich_privacy(kern: Kern) -> None:
    project = kern.net.project
    sleutel = secrets.token_urlsafe(24)
    # Nagebootste Immich op de test-NAS (synthetische albums, geen echte foto's of namen).
    project.compose("exec", "-T", "-d", "truenas", "python", "-c", SIM, "immich", "2283", sleutel)
    zoek = Zoekdienst(kern)
    eigenaar = Gebruiker(kern, "proeffotograaf", "operator")
    kijker = Gebruiker(kern, "proefkijker", "viewer")
    zoek.bron(eigenaar, "immich", "Proeffoto's", rollen=("operator", "viewer"), sleutel=sleutel,
              base_url="http://truenas:2283")

    prive_kijker = kijker.zoek("Zeilvakantie")
    gedeeld_kijker = kijker.zoek("Familiedag")
    prive_eigenaar = eigenaar.zoek("Zeilvakantie")
    assert prive_kijker["items"] == [] and prive_kijker["totaal"] == 0
    assert "Zeilvakantie" not in json.dumps(prive_kijker)
    assert {i["titel"] for i in gedeeld_kijker["items"]} == {"Familiedag Strand"}  # negatieve proef: zoeken werkt
    assert "Zeilvakantie Wadden" in {i["titel"] for i in prive_eigenaar["items"]}
    assert "zeilvakantie-van-b.jpg" not in json.dumps(prive_eigenaar)  # foto van een ander: niet geïndexeerd

    # Miniatuur: de zoekdienst heeft geen beeldbytes; ook met het document-id van de eigenaar krijgt de kijker niets.
    document = next(i["document_id"] for i in prive_eigenaar["items"] if i["titel"] == "Zeilvakantie Wadden")
    miniatuur = zoek.api.get(f"/search/v1/documents/{document}/thumbnail", headers=zoek.jwt(kijker))
    assert miniatuur.status_code == 501 and miniatuur.json()["code"] == "capability_unavailable"
    assert "Zeilvakantie" not in miniatuur.text

    verzoeken = {tuple(v) for v in json.loads(project.compose("exec", "-T", "truenas", "cat",
                                                              "/certificaat/immich-verzoeken.json"))}
    assert verzoeken <= METADATAROUTES, verzoeken  # nooit een miniatuur, origineel of gezicht opgehaald
    meet(kern, kijker_prive_totaal=prive_kijker["totaal"], kijker_gedeeld_treffers=len(gedeeld_kijker["items"]),
         eigenaar_prive_treffers=len(prive_eigenaar["items"]), miniatuur_http=miniatuur.status_code,
         immich_routes=len(verzoeken))
