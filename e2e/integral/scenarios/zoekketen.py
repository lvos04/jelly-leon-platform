"""Zoekdienst achter de echte Hub: gebruikers, koppeling, app-poort en bronnen (EX36, EX43, EX44, EX49).

Alles wat een gebruiker doet, loopt via de Hub-routes (``/api/v1/zoeken``, ``/api/v1/spraak``). Alleen het
bronbeheer heeft (nog) geen Hub-route; dat gaat met een kortlevende gebruikers-JWT uit ``/api/v1/auth/service-jwt``
van de Hub rechtstreeks naar de dienst, zoals de bronwizard van de dienst dat ook doet.
"""

from __future__ import annotations

import secrets
import uuid
from pathlib import Path
from typing import Any

import httpx

from e2e.integral.scenarios.conftest import Kern, wacht
from e2e.integral.scenarios.hubveiligheid import appfixture, vernieuw

APP = "zoeken-en-persoonlijke-ai"
SIM = (Path(__file__).resolve().parent / "sim_nas_diensten.py").read_text()


class Gebruiker:
    def __init__(self, kern: Kern, naam: str, rol: str):
        wachtwoord = "Integraal-" + secrets.token_urlsafe(24)
        self.id = kern.wijzig("POST", "/api/v1/users", json={"username": naam, "password": wachtwoord,
                                                              "role": rol}).json()["id"]
        self.hub = kern.client("hub", 30400)
        login = self.hub.post("/api/v1/auth/login", json={"username": naam, "password": wachtwoord})
        self.hub.headers["X-CSRF-Token"] = login.raise_for_status().json()["csrf_token"]

    def schrijf(self, methode: str, pad: str, body: Any = None, **kwargs: Any) -> httpx.Response:
        return self.hub.request(methode, pad, json=body, headers={"Idempotency-Key": str(uuid.uuid4())}, **kwargs)

    def zoek(self, q: str) -> dict[str, Any]:
        uitkomst: dict[str, Any] = self.hub.get("/api/v1/zoeken", params={"q": q}).raise_for_status().json()
        assert uitkomst["status"] == "ok", uitkomst
        return dict(uitkomst["resultaat"])


def beheerder(kern: Kern) -> Gebruiker:
    """De beheerder uit de kernsetup, met dezelfde sessie als ``kern.hub``."""
    g = Gebruiker.__new__(Gebruiker)
    g.hub = kern.hub
    g.id = kern.hub.get("/api/v1/auth/me").raise_for_status().json()["user"]["id"]
    return g


def nas_app(kern: Kern, naam: str, poort: int, *, image: str | None = None) -> None:
    """Publiceer een containerpoort als app-poort van de test-NAS en laat de Hub de inventaris opnieuw meten."""
    kern.net.project.compose("exec", "-T", "-d", "truenas", "python", "-c", SIM, "doorgeef", str(poort), naam,
                             str(poort))
    app = appfixture(image or naam)
    app["values"]["image"]["repository"] = f"ghcr.io/lvos04/{image or naam}"
    app["values"]["ports"] = [{"port_number": poort, "container_port": poort}]
    kern.sim.post("/_sim/fixtures", json={"apps": [app]}).raise_for_status()
    vernieuw(kern)


def koppel_zoekdienst(kern: Kern) -> httpx.Client:
    grant = kern.wijzig("POST", "/api/v1/services/enrollment-tokens", json={"app_id": APP}).json()
    kern.net.project.start(("zoeken",), INTEGRAAL_ZOEKEN_ENROLLMENT=grant["enrollment_token"],
                           INTEGRAAL_ZOEKEN_AFDRUK=grant["keyset_fingerprint"])
    zoek = kern.client("zoeken", 30450)
    wacht("gekoppelde zoekdienst",
          lambda: zoek.get("/readyz").json().get("hub_link", {}).get("state") == "gekoppeld", 300)
    nas_app(kern, "zoeken", 30450, image=APP)
    return zoek


class Zoekdienst:
    def __init__(self, kern: Kern):
        self.kern = kern
        self.api = koppel_zoekdienst(kern)
        self.beheer = beheerder(kern)
        tekst = self.api.get("/search/v1/consent-text", headers=self.jwt(self.beheer)).raise_for_status().json()
        self.versie = tekst["version"]
        self.scopes = tekst["scopes_per_kind"]

    def jwt(self, wie: Gebruiker) -> dict[str, str]:
        antwoord = wie.hub.post("/api/v1/auth/service-jwt", json={"audience": APP}).raise_for_status()
        return {"Authorization": f"Bearer {antwoord.json()['token']}"}

    def muteer(self, wie: Gebruiker, methode: str, pad: str, body: Any) -> Any:
        headers = {**self.jwt(wie), "Idempotency-Key": str(uuid.uuid4())}
        return self.api.request(methode, pad, json=body, headers=headers).raise_for_status().json()

    def bron(self, eigenaar: Gebruiker, soort: str, naam: str, *, rollen: tuple[str, ...], kind: bool = False,
             sleutel: str | None = None, **velden: Any) -> str:
        """Bron aanmaken (beheerder), sleutel, leesrecht per rol, toestemming van de eigenaar via de Hub, indexeren."""
        body = {"kind": soort, "name": naam, "owner_sub": eigenaar.id, "classification": "internal",
                "kid_allowed": kind, **velden}
        bron = str(self.muteer(self.beheer, "POST", "/search/v1/sources", body)["id"])
        if sleutel:
            self.muteer(self.beheer, "PUT", f"/search/v1/sources/{bron}/api-key", {"api_key": sleutel})
        for rol in rollen:
            self.muteer(self.beheer, "POST", f"/search/v1/sources/{bron}/access",
                        {"principal_type": "role", "principal_id": rol})
        scopes = [s for s in self.scopes[soort] if s != "embeddings.local"]  # geen embeddings: BG-06
        toestemming = eigenaar.schrijf("POST", f"/api/v1/zoeken/bronnen/{bron}/toestemming",
                                       {"scopes": scopes, "consent_text_version": self.versie, "bevestiging": True})
        assert toestemming.raise_for_status().json()["status"] == "ok"
        self.muteer(self.beheer, "POST", "/search/v1/reindex", {"source_id": bron})
        wacht("eerste indexrun", lambda: self.laatste_run(bron) == "succeeded", 180)
        return bron

    def laatste_run(self, bron: str) -> str | None:
        runs = self.api.get(f"/search/v1/sources/{bron}/runs", headers=self.jwt(self.beheer)).raise_for_status()
        laatste = runs.json()["laatste_indexrun"]
        status = laatste["status"] if laatste else None
        assert status not in {"failed", "capability_unavailable"}, laatste
        return status

    def dekking(self) -> dict[str, Any]:
        """Privacydekking (beheerder): per bron de aantallen afgeleide data."""
        antwoord = self.api.get("/search/v1/privacy/coverage", headers=self.jwt(self.beheer)).raise_for_status()
        return dict(antwoord.json())
