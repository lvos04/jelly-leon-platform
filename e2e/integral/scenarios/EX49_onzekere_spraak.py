"""EX49 · Spraak en Hub. Onzeker herkende tekst wordt getoond en nooit uitgevoerd; spraakherkenning staat uit (BG-06).

Zonder spraakherkenning (BG-06) kan geen beurt een STT-transcript opleveren. De spraakbeurt zelf wordt daarom getoetst
op de eerlijke weigering (403 zonder toestemming, daarna 501). Het onzekere transcript ("verwijder de film", zekerheid
0,4) wordt als enige stap rechtstreeks in de database van de testcontainer gezet, precies zoals een STT-producent het
zou vastleggen (onbevestigd, herkomst stt); alles daarna loopt via de Hub-routes.
"""

from __future__ import annotations

import uuid
from typing import Any

from e2e.integral.scenarios.conftest import Kern
from e2e.integral.scenarios.hubveiligheid import meet
from e2e.integral.scenarios.zoekketen import APP, Gebruiker, koppel_zoekdienst

SCENARIO = {
    "eigenaar": "Spraak en Hub", "groepen": ("zoeken",), "diensten": ("zoeken",), "later_starten": ("zoeken",),
    "verwachting": "Een onzeker transcript geeft alleen een bevestigingsvraag met de herkende tekst en geen Hub-actie; "
                   "een zeker, onschuldig commando wordt hoogstens een voorstel dat op goedkeuring wacht.",
}
SPRAAK = "/api/v1/spraak"
TOESTEMMINGSTEKST = "b15-2026-12"
APPARAAT = "proefapparaat-woonkamer"
ONZEKER = "verwijder de film"


def resultaat(antwoord: Any) -> dict[str, Any]:
    uitkomst: dict[str, Any] = antwoord.raise_for_status().json()
    assert uitkomst["status"] == "ok", uitkomst
    return dict(uitkomst["resultaat"])


def sessie(wie: Gebruiker) -> str:
    return str(resultaat(wie.schrijf("POST", f"{SPRAAK}/sessies", {"device_id": APPARAAT}))["id"])


def acties(kern: Kern) -> int:
    return len(kern.hub.get("/api/v1/actions").raise_for_status().json()["items"])


def stt_transcript(kern: Kern, sessie_id: str) -> str:
    """Zet één onbevestigd STT-transcript met lage zekerheid klaar (alleen in deze wegwerpcontainer)."""
    tid = str(uuid.uuid4())
    sql = ("INSERT INTO transcript (id, session_id, ordinal, role, origin, text, scrubbed, stt_confidence, "
           "confirmed_at, created_at, expires_at) SELECT :'t', id, 1 + (SELECT count(*) FROM transcript WHERE "
           "session_id = :'s'), 'user', 'stt', :'tekst', true, 0.4, NULL, now(), expires_at FROM voice_session "
           "WHERE id = :'s';\n")
    socket = "/tmp/search-ai-pg"  # noqa: S108 - vaste socketmap binnen de zoekcontainer, niet op de host
    uit = kern.net.project.compose("exec", "-T", "-u", "568", "zoeken", "psql", "-h", socket, "-U", "search_ai",
                                   "-d", "search_ai", "-v", "ON_ERROR_STOP=1", "-v", f"t={tid}", "-v", f"s={sessie_id}",
                                   "-v", f"tekst={ONZEKER}", "-tAq", invoer=sql)
    assert uit.strip() == "", uit
    return tid


def test_onzekere_spraak(kern: Kern) -> None:
    koppel_zoekdienst(kern)
    operator = Gebruiker(kern, "proefspreker", "operator")
    kijker = Gebruiker(kern, "proefkijker", "viewer")
    kind = Gebruiker(kern, "proefkind", "kind")

    # Spraakbeurt: eerst de toestemmingspoort, daarna de eerlijke 501 van BG-06 (geen transcript, geen actie).
    s = sessie(operator)
    audio = {"content": b"RIFF\x24\x00\x00\x00WAVEfmt ", "headers": {"Content-Type": "audio/wav",
                                                                     "Idempotency-Key": str(uuid.uuid4())}}
    zonder = operator.hub.post(f"{SPRAAK}/sessies/{s}/spraakbeurten", **audio)  # type: ignore[arg-type]
    assert zonder.status_code == 403  # de poort houdt de audio tegen; de foutcode wordt aan het eind getoetst
    toestemmingscode = zonder.json()["code"]
    for soort in ("microphone", "stt_processing"):
        resultaat(operator.schrijf("POST", f"{SPRAAK}/toestemmingen", {
            "device_id": APPARAAT, "kind": soort, "consent_text_version": TOESTEMMINGSTEKST, "bevestiging": True}))
    audio["headers"]["Idempotency-Key"] = str(uuid.uuid4())  # type: ignore[index]
    met = operator.hub.post(f"{SPRAAK}/sessies/{s}/spraakbeurten", **audio).raise_for_status().json()  # type: ignore[arg-type]
    assert met["status"] == "onbekend" and met["reden"] == "capability_unavailable", met
    transcripten = operator.hub.get(f"{SPRAAK}/sessies/{s}/transcripten").raise_for_status().json()
    assert transcripten["resultaat"]["items"] == []

    # Onzeker transcript: de Hub toont de tekst en vraagt bevestiging; er ontstaat geen voorstel.
    voor = acties(kern)
    t = stt_transcript(kern, s)
    onzeker = resultaat(operator.schrijf("POST", f"{SPRAAK}/sessies/{s}/transcripten/{t}/intentie", {}))
    assert onzeker["decision"] == "needs_confirmation" and onzeker["reason_code"] == "onzekere_herkenning", onzeker
    assert ONZEKER in onzeker["message_nl"] and onzeker["proposal_ref"] is None and onzeker["citations"] == []
    getoond = operator.hub.get(f"{SPRAAK}/sessies/{s}/transcripten").raise_for_status().json()["resultaat"]["items"]
    assert [(r["text"], r["stt_confidence"], r["confirmed"]) for r in getoond] == [(ONZEKER, 0.4, False)]
    assert acties(kern) == voor

    # Negatieve proef: zeker (getypt) en onschuldig wordt een voorstel dat op goedkeuring wacht, nooit uitgevoerd.
    beurt = resultaat(operator.schrijf("POST", f"{SPRAAK}/sessies/{s}/beurten", {"text": f"stop {APP}"}))
    voorstel = resultaat(operator.schrijf("POST", f"{SPRAAK}/sessies/{s}/transcripten/{beurt['id']}/intentie", {}))
    if voorstel["decision"] == "proposal_created":
        actie = kern.hub.get(f"/api/v1/actions/{voorstel['proposal_ref']}").raise_for_status().json()
        assert actie["status"] == "wacht_op_goedkeuring" and actie["gestart_op"] is None, actie
        assert acties(kern) == voor + 1
    else:  # nooit stil uitvoeren: zonder voorstel blijft het aantal acties gelijk
        assert voorstel["proposal_ref"] is None and acties(kern) == voor, voorstel["message_nl"]
    na_voorstel = acties(kern)

    # Rollen uit de Hub-aanmelding: een kijker krijgt geen voorstel, een kinderprofiel komt niet bij spraak.
    sk = sessie(kijker)
    kb = resultaat(kijker.schrijf("POST", f"{SPRAAK}/sessies/{sk}/beurten", {"text": f"stop {APP}"}))
    geweigerd = resultaat(kijker.schrijf("POST", f"{SPRAAK}/sessies/{sk}/transcripten/{kb['id']}/intentie", {}))
    assert geweigerd["decision"] == "denied" and geweigerd["reason_code"] == "rol_onvoldoende"
    kindsessie = kind.schrijf("POST", f"{SPRAAK}/sessies", {"device_id": APPARAAT})
    assert kindsessie.status_code == 403
    assert acties(kern) == na_voorstel
    meet(kern, spraak_zonder_toestemming_http=zonder.status_code, spraak_zonder_toestemming_code=toestemmingscode,
         spraak_met_toestemming_501=True, onzeker_beslissing_bevestigen=True, acties_na_onzeker=0,
         zeker_commando_beslissing=voorstel["decision"], acties_na_zeker_commando=na_voorstel - voor,
         kijker_geweigerd=True, kind_spraak_http=kindsessie.status_code)
    # Pas hier, zodat de rest van de keten getoetst is. Beide horen te kloppen; een afwijking is een ketenbevinding.
    assert toestemmingscode == "toestemming_ontbreekt", toestemmingscode  # toestemmingsmelding, niet de rolmelding
    assert voorstel["decision"] == "proposal_created", voorstel["message_nl"]  # de Hub moet het voorstel ontvangen
