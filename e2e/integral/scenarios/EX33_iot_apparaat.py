"""EX33 · NetAlertX en Home Control Hub. Een nieuw IoT-apparaat verschijnt als nieuw en onbekend, zonder malwareclaim.

De apparatenlijst komt uit de nagebootste NetAlertX op de test-NAS (``sim_nas_diensten.py``, documentatienet): de
officiële image kan in een intern testnet geen apparaat waarnemen. Home Control Hub leest haar via de gewone bron.
"""

from __future__ import annotations

import json
import secrets
from typing import Any

from e2e.integral.scenarios.conftest import Kern, wacht
from e2e.integral.scenarios.hubveiligheid import meet
from e2e.integral.scenarios.opslag import beheerheaders
from e2e.integral.scenarios.zoekketen import SIM

SCENARIO = {
    "eigenaar": "NetAlertX en Home Control Hub", "groepen": ("netwerk",), "diensten": ("home-control-hub",),
    "later_starten": ("home-control-hub",), "soort": "Sim+",
    "blokkade": "NIET GEVALIDEERD (echte NAS); NIET GEVALIDEERD (hardware)",
    "toelichting": "Een echt IoT-apparaat in het thuisnetwerk met de echte NetAlertX staat in I12-12-03, I12-12-05 en "
                   "I12-12-06 (N-P6-07).",
    "verwachting": "Het nieuwe apparaat staat in de lijst met classificatie onbekend; er ontstaat geen "
                   "malwarebevinding en NetAlertX wordt alleen gelezen.",
}
HCH = "home-control-hub"
POORT = 20211
MAC = "02:00:5e:10:00:01"


def test_iot_apparaat(kern: Kern) -> None:
    project = kern.net.project
    token = secrets.token_urlsafe(24)
    project.compose("exec", "-T", "-d", "truenas", "python", "-c", SIM, "netalertx", str(POORT), token)
    grant = kern.wijzig("POST", "/api/v1/services/enrollment-tokens", json={"app_id": HCH}).json()
    project.start((HCH,), INTEGRAAL_HCH_HUB_URL="http://hub:30400", INTEGRAAL_HCH_ENROLLMENT=grant["enrollment_token"],
                  INTEGRAAL_HCH_AFDRUK=grant["keyset_fingerprint"])
    hch = kern.client(HCH, 30420)
    wacht("gekoppelde Home Control Hub",
          lambda: hch.get("/readyz").raise_for_status().json()["hub_link"]["state"] == "gekoppeld")
    hch.put("/integrations/v1/sources/netalertx", headers=beheerheaders(kern, HCH), json={
        "base_url": f"http://truenas:{POORT}", "enabled": True, "credential": token}).raise_for_status()

    def apparaten() -> dict[str, Any]:
        lijst: dict[str, Any] = hch.get("/integrations/v1/network/devices",
                                        headers=beheerheaders(kern, HCH)).raise_for_status().json()
        return lijst

    wacht("apparaat uit NetAlertX", lambda: len(apparaten()["items"]) == 1)
    lijst = apparaten()
    apparaat, = lijst["items"]
    assert apparaat["mac"] == MAC and apparaat["ip_address"] == "192.0.2.23" and apparaat["status"] == "online"
    assert apparaat["classification"] == "onbekend" and apparaat["first_seen"], apparaat
    assert lijst["source"]["status"] == "healthy", lijst["source"]
    bevindingen = hch.get("/integrations/v1/network/findings",
                          headers=beheerheaders(kern, HCH)).raise_for_status().json()["items"]
    assert not [b for b in bevindingen if b.get("category") == "malware"], bevindingen
    assert "malware" not in json.dumps(lijst).lower()
    verzoeken = {tuple(v) for v in json.loads(project.compose("exec", "-T", "truenas", "cat",
                                                              "/certificaat/netalertx-verzoeken.json"))}
    assert verzoeken == {("GET", "/devices")}, verzoeken  # alleen lezen
    meet(kern, apparaten=len(lijst["items"]), classificatie_onbekend=True, malwarebevindingen=0,
         bevindingen=len(bevindingen), netalertx_routes=len(verzoeken))
