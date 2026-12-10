"""EX44 · Zoeken en Hub. Na intrekken via de Hub is alle afgeleide indexdata weg en staat het origineel er nog."""

from __future__ import annotations

import uuid
from typing import Any

from e2e.integral.scenarios.conftest import Kern
from e2e.integral.scenarios.hubveiligheid import meet
from e2e.integral.scenarios.zoekketen import Gebruiker, Zoekdienst

SCENARIO = {
    "eigenaar": "Zoeken en Hub", "groepen": ("zoeken",), "diensten": ("zoeken",), "later_starten": ("zoeken",),
    "verwachting": "Intrekken verwijdert documenten, chunks, embeddings en transcripten van de bron; zoeken vindt "
                   "niets meer en de alleen-lezen bronbestanden zijn ongewijzigd.",
}
ORIGINELEN = "/bronnen/documenten"


def afgeleid(zoek: Zoekdienst, bron: str) -> dict[str, int]:
    rij: dict[str, Any] = next(i for i in zoek.dekking()["items"] if i["id"] == bron)
    return dict(rij["afgeleide_data"])


def test_bron_intrekken(kern: Kern) -> None:
    project = kern.net.project
    sha = ["exec", "-T", "zoeken", "sh", "-c", f"cd {ORIGINELEN} && sha256sum *"]
    zoek = Zoekdienst(kern)
    voor_bestanden = project.compose(*sha)
    eigenaar = Gebruiker(kern, "proefdocumenten", "operator")
    bron = zoek.bron(eigenaar, "files", "Proefdocumenten", rollen=("operator",), allowed_paths=[ORIGINELEN])

    voor = afgeleid(zoek, bron)
    gevonden = eigenaar.zoek("tuinkabouter")
    assert voor["documenten"] == 2 and voor["chunks"] >= 2
    assert voor["embeddings"] == 0  # BG-06: zonder lokaal model worden er geen embeddings gemaakt
    assert gevonden["totaal"] >= 2  # negatieve proef: de inhoud is vóór het intrekken vindbaar

    ingetrokken = eigenaar.schrijf("POST", f"/api/v1/zoeken/bronnen/{bron}/intrekken", {"reden": "integrale proef"})
    uitkomst = ingetrokken.raise_for_status().json()
    assert uitkomst["status"] == "ok", uitkomst
    opschoning = uitkomst["opschoning"]
    assert opschoning["gecontroleerd"] is True and opschoning["resterende_documenten"] == 0, opschoning
    assert set(opschoning["resterend"].values()) == {0}

    na = afgeleid(zoek, bron)
    leeg = eigenaar.zoek("tuinkabouter")
    assert na == {"documenten": 0, "chunks": 0, "embeddings": 0, "transcripten": 0}
    assert leeg["items"] == [] and leeg["totaal"] == 0
    opnieuw = zoek.api.post("/search/v1/reindex", json={"source_id": bron},
                            headers={**zoek.jwt(zoek.beheer), "Idempotency-Key": str(uuid.uuid4())})
    assert opnieuw.status_code == 409  # zonder toestemming wordt niets opnieuw gelezen
    na_bestanden = project.compose(*sha)
    assert na_bestanden == voor_bestanden and na_bestanden.count("\n") == 2
    meet(kern, documenten_voor=voor["documenten"], chunks_voor=voor["chunks"], embeddings_voor=voor["embeddings"],
         treffers_voor=gevonden["totaal"], documenten_na=na["documenten"], chunks_na=na["chunks"],
         treffers_na=leeg["totaal"], herindexeren_http=opnieuw.status_code, originelen=na_bestanden.count("\n"))
