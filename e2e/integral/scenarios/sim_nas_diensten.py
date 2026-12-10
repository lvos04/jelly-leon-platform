"""Diensten op de test-NAS voor de zoek- en netwerkproeven; draait in de container van de TrueNAS-simulator.

- ``doorgeef <poort> <doel> <doelpoort>``: de gepubliceerde app-poort van de NAS (de Hub vindt een dienst via het
  NAS-adres en de gemeten hostpoort; hier is dat een TCP-doorgifte naar de container van de dienst).
- ``immich <poort> <sleutel>``: nagebootste Immich-API (alleen de vier metadataroutes van de adapter).
- ``netalertx <poort> <token>``: nagebootste NetAlertX-apparatenlijst; de officiële image kan in een intern
  testnet geen nieuw apparaat waarnemen (geen ARP-scan zonder hostnetwerk).

Elk verzoek komt als methode en pad (zonder query of headers) in ``/certificaat/<soort>-verzoeken.json``.
"""

from __future__ import annotations

import json
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

LOG = Path("/certificaat")
EIGENAAR = "immich-gebruiker-a"
ANDER = "immich-gebruiker-b"
SLOT = threading.Lock()


def albums() -> list[dict[str, object]]:
    def album(id_: str, naam: str, eigenaar: str, gedeeld: bool) -> dict[str, object]:
        return {"id": id_, "albumName": naam, "description": "Synthetische proefgegevens", "shared": gedeeld,
                "assetCount": 1, "updatedAt": "2026-01-02T03:04:05.000Z",
                "albumUsers": [{"role": "owner", "user": {"id": eigenaar}}]}

    return [album("album-prive", "Zeilvakantie Wadden", EIGENAAR, False),
            album("album-gedeeld", "Familiedag Strand", EIGENAAR, True)]


def assets() -> list[dict[str, object]]:
    return [{"id": "asset-prive", "ownerId": EIGENAAR, "isTrashed": False, "visibility": "timeline",
             "originalFileName": "zeilvakantie-wadden.jpg", "type": "IMAGE", "originalMimeType": "image/jpeg",
             "localDateTime": "2026-01-02T03:04:05.000Z", "updatedAt": "2026-01-02T03:04:05.000Z",
             "exifInfo": {"description": "Zeilvakantie Wadden"}},
            {"id": "asset-ander", "ownerId": ANDER, "isTrashed": False, "visibility": "timeline",
             "originalFileName": "zeilvakantie-van-b.jpg", "type": "IMAGE", "originalMimeType": "image/jpeg",
             "updatedAt": "2026-01-02T03:04:05.000Z"}]


class Sim(BaseHTTPRequestHandler):
    soort = ""
    geheim = ""

    def log_message(self, format: str, *args: object) -> None:
        pass  # Geen sleutel of pad in een serverlog.

    def antwoord(self, status: int, data: object) -> None:
        inhoud = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(inhoud)))
        self.end_headers()
        self.wfile.write(inhoud)

    def noteer(self) -> None:
        pad = LOG / f"{self.soort}-verzoeken.json"
        with SLOT:
            regels = json.loads(pad.read_text()) if pad.exists() else []
            pad.write_text(json.dumps([*regels, [self.command, self.path.split("?")[0]]]))

    def do_GET(self) -> None:
        self.verwerk()

    def do_POST(self) -> None:
        self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 65536))
        self.verwerk()

    def verwerk(self) -> None:
        self.noteer()
        pad = self.path.split("?")[0]
        if self.soort == "immich":
            if pad == "/api/server/version":
                return self.antwoord(200, {"major": 3, "minor": 4, "patch": 2})
            if self.headers.get("x-api-key") != self.geheim:
                return self.antwoord(401, {"message": "Invalid API key"})
            routes = {("GET", "/api/users/me"): {"id": EIGENAAR},
                      ("GET", "/api/albums"): albums(),
                      ("POST", "/api/search/metadata"): {"assets": {"items": assets(), "nextCursor": None}}}
        else:
            if self.headers.get("Authorization") != f"Bearer {self.geheim}":
                return self.antwoord(403, {"error": "Forbidden"})
            routes = {("GET", "/devices"): {"devices": [
                {"devMAC": "02:00:5e:10:00:01", "devIP": "192.0.2.23", "devStatus": "new",
                 "devName": "(unknown)", "devType": ""}]}}
        data = routes.get((self.command, pad))
        self.antwoord(200, data) if data is not None else self.antwoord(404, {"message": "Not found"})


def doorgeef(poort: int, doel: str, doelpoort: int) -> None:
    def pomp(bron: socket.socket, naar: socket.socket) -> None:
        try:
            while data := bron.recv(65536):
                naar.sendall(data)
        except OSError:
            pass
        finally:
            naar.close()
            bron.close()

    with socket.create_server(("", poort)) as server:
        while True:
            klant, _ = server.accept()
            try:
                achter = socket.create_connection((doel, doelpoort), timeout=10)
            except OSError:
                klant.close()
                continue
            achter.settimeout(None)
            for a, b in ((klant, achter), (achter, klant)):
                threading.Thread(target=pomp, args=(a, b), daemon=True).start()


if __name__ == "__main__":
    if sys.argv[1] == "doorgeef":
        doorgeef(int(sys.argv[2]), sys.argv[3], int(sys.argv[4]))
    else:
        Sim.soort, Sim.geheim = sys.argv[1], sys.argv[3]
        with ThreadingHTTPServer(("", int(sys.argv[2])), Sim) as server:
            server.serve_forever()
