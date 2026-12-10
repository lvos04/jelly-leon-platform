"""Jelly Leon (image ``jelly-leon:p6``) inrichten met synthetische proefmedia (EX36, EX38).

Wizard, beheerder, twee korte proeffilms met een vaste leeftijdskeuring in een NFO, een extern Nederlands
ondertitelspoor, een kinderprofiel met ouderlijk toezicht en een server-API-sleutel voor de zoekdienst. Geen online
metadata (geen internet in het testnet), alleen gegenereerd beeld en verzonnen titels.
"""

from __future__ import annotations

import secrets
import time
import uuid
from collections.abc import Callable
from typing import Any

import httpx

CLIENT = 'MediaBrowser Client="integrale-proef", Device="proef", DeviceId="jlp-integraal-proef", Version="1.0"'
MEDIA = "/config/proefmedia"
FFMPEG = "/usr/lib/jelly-leon/lane/ffmpeg"
# Gedeeld woord "Lantaarn": een telling mag voor het kind niet verraden dat er een tweede titel is.
VRIJ = ("Lantaarn in de Tuin", 2020, "AL", "De kabouter zoekt zijn lantaarn tussen de bloemen.")
GEBLOKKEERD = ("Lantaarn van de Nacht", 2021, "16", "Een donkere vuurtorenwachter in de storm.")
SCENE = "vuurtorenwachter roept de storm"  # alleen in de ondertitel van de geblokkeerde film

Uitvoer = Callable[[list[str]], str]


def maak_media(uitvoer: Uitvoer) -> None:
    """Twee films van 2 s met NFO en (alleen bij de geblokkeerde) een ondertitel, als app-gebruiker 568."""
    for titel, jaar, keuring, plot in (VRIJ, GEBLOKKEERD):
        map_ = f"{MEDIA}/{titel} ({jaar})"
        basis = f"{map_}/{titel} ({jaar})"
        nfo = (f"<?xml version=\"1.0\" encoding=\"utf-8\"?><movie><title>{titel}</title><year>{jaar}</year>"
               f"<mpaa>{keuring}</mpaa><plot>{plot}</plot></movie>")
        script = (f'mkdir -p "{map_}" && printf "%s" \'{nfo}\' > "{basis}.nfo" && '
                  f'{FFMPEG} -hide_banner -loglevel error -y -f lavfi -i color=c=black:s=64x64:d=2 '
                  f'-c:v mpeg4 "{basis}.mkv"')
        if keuring == "16":
            srt = f"1\n00:00:00,500 --> 00:00:01,800\nDe {SCENE}.\n"
            script += f' && printf "%s" \'{srt}\' > "{basis}.nl.srt"'
        uitvoer(["sh", "-c", script])


class JellyLeon:
    def __init__(self, client: httpx.Client):
        self.http = client
        self.http.headers["Authorization"] = CLIENT

    def doe(self, methode: str, pad: str, **kwargs: Any) -> Any:
        antwoord = self.http.request(methode, pad, **kwargs)
        antwoord.raise_for_status()
        return antwoord.json() if antwoord.content else None

    def wizard(self) -> str:
        """Startwizard; geeft het beheerderswachtwoord terug (alleen in het geheugen van de proef)."""
        wachtwoord = secrets.token_urlsafe(18)
        for poging in range(90):  # de server meldt zich al voordat de startwizard aanspreekbaar is
            try:
                self.doe("POST", "/Startup/Configuration", json={"UICulture": "nl", "MetadataCountryCode": "NL",
                                                                 "PreferredMetadataLanguage": "nl"})
                break
            except (httpx.TransportError, httpx.HTTPStatusError):
                if poging == 89:
                    raise
                time.sleep(2)
        self.doe("GET", "/Startup/User")
        self.doe("POST", "/Startup/User", json={"Name": "proefbeheer", "Password": wachtwoord})
        self.doe("POST", "/Startup/RemoteAccess", json={"EnableRemoteAccess": False,
                                                        "EnableAutomaticPortMapping": False})
        self.doe("POST", "/Startup/Complete")
        self.login("proefbeheer", wachtwoord)
        return wachtwoord

    def login(self, naam: str, wachtwoord: str) -> str:
        auth = self.doe("POST", "/Users/AuthenticateByName", json={"Username": naam, "Pw": wachtwoord})
        self.http.headers["Authorization"] = CLIENT + f', Token="{auth["AccessToken"]}"'
        return str(auth["User"]["Id"])

    def gebruiker(self, naam: str, beleid: dict[str, Any]) -> tuple[str, str]:
        wachtwoord = secrets.token_urlsafe(18)
        uid = self.doe("POST", "/Users/New", json={"Name": naam, "Password": wachtwoord})["Id"]
        huidig = self.doe("GET", f"/Users/{uid}")["Policy"]
        self.doe("POST", f"/Users/{uid}/Policy", json={**huidig, **beleid})
        return uid, wachtwoord

    def bibliotheek(self) -> None:
        opties = {"EnableRealtimeMonitor": False, "SaveLocalMetadata": False, "EnableChapterImageExtraction": False,
                  "ExtractChapterImagesDuringLibraryScan": False, "EnableTrickplayImageExtraction": False,
                  "ExtractTrickplayImagesDuringLibraryScan": False, "PathInfos": [{"Path": MEDIA}],
                  "MetadataSavers": [], "SubtitleDownloadLanguages": [],
                  "TypeOptions": [{"Type": "Movie", "MetadataFetchers": [], "MetadataFetcherOrder": [],
                                   "ImageFetchers": [], "ImageFetcherOrder": []}]}
        self.doe("POST", "/Library/VirtualFolders",
                 params={"name": "Proeffilms", "collectionType": "movies", "refreshLibrary": "true"},
                 json={"LibraryOptions": opties})

    def films(self, **params: Any) -> list[dict[str, Any]]:
        q = {"recursive": "true", "includeItemTypes": "Movie", "fields": "OfficialRating,MediaStreams", **params}
        return list(self.doe("GET", "/Items", params=q)["Items"])

    def wacht_op_scan(self) -> list[dict[str, Any]]:
        einde, klaar = time.monotonic() + 300, {}
        while time.monotonic() < einde:
            films = self.films()
            klaar = {f["Name"]: f.get("OfficialRating") for f in films}
            if klaar == {VRIJ[0]: VRIJ[2], GEBLOKKEERD[0]: GEBLOKKEERD[2]}:
                return films
            time.sleep(3)
        raise AssertionError(f"Bibliotheekscan zonder beide films met keuring: {klaar}")

    def jl(self, methode: str, pad: str, body: Any = None, etag: str | None = None) -> httpx.Response:
        """Jelly Leon-beheerroute: elke wijziging met Idempotency-Key, en If-Match waar de route dat vraagt."""
        headers = {"Idempotency-Key": str(uuid.uuid4())} if methode != "GET" else {}
        if etag:
            headers["If-Match"] = etag
        return self.http.request(methode, f"/media/v1/{pad}", json=body, headers=headers)

    def module_aan(self, slug: str) -> None:
        etag = self.jl("GET", "modules").raise_for_status().headers["ETag"]
        self.jl("PUT", f"modules/{slug}", {"enabled": True}, etag).raise_for_status()

    def api_sleutel(self, app: str) -> str:
        self.doe("POST", "/Auth/Keys", params={"app": app})
        sleutels = [k["AccessToken"] for k in self.doe("GET", "/Auth/Keys")["Items"] if k.get("AppName") == app]
        assert len(sleutels) == 1, "precies één API-sleutel voor de proef verwacht"
        return str(sleutels[0])

    def richt_in(self, uitvoer: Uitvoer) -> dict[str, Any]:
        """Volledige inrichting; geeft gebruikers-id's van beheer en kind en het kindwachtwoord terug."""
        self.wizard()
        maak_media(uitvoer)
        self.bibliotheek()
        films = self.wacht_op_scan()
        kind, kindwachtwoord = self.gebruiker("proefkind", {"MaxParentalRating": 6, "BlockUnratedItems": ["Movie"]})
        return {"films": films, "kind": kind, "kindwachtwoord": kindwachtwoord}
