"""EX38 · Jelly Leon LiveTV. Twee overlappende opnames op een tuner met één plek: het conflict staat vooraf vast."""

from __future__ import annotations

import datetime as dt
from typing import Any

from e2e.integral.scenarios.conftest import Kern
from e2e.integral.scenarios.hubveiligheid import meet
from e2e.integral.scenarios.jellyleon import JellyLeon, maak_media

SCENARIO = {
    "eigenaar": "Jelly Leon", "groepen": ("mediaserver",), "diensten": ("jelly-leon",),
    "soort": "Sim+", "blokkade": "NIET GEVALIDEERD (hardware)",
    "toelichting": "Tuner-fixture in de instellingen, geen echte tuner of opname op de NAS (N-P6-09).",
    "verwachting": "De overlapcontrole toont het conflict vóór het plannen, het plannen zelf wordt geweigerd en een "
                   "niet-overlappende opname gaat wel door.",
}
TUNER = "proeftuner"


def opname(start: dt.datetime, titel: str, kanaal: str, minuten: tuple[int, int]) -> dict[str, Any]:
    def tijd(m: int) -> str:
        return (start + dt.timedelta(minutes=m)).isoformat().replace("+00:00", "Z")

    return {"title": titel, "channel_id": kanaal, "tuner_id": TUNER, "start": tijd(minuten[0]), "end": tijd(minuten[1])}


def test_dvr_overlap(kern: Kern) -> None:
    project = kern.net.project
    jl = JellyLeon(kern.client("jelly-leon", 8096))
    jl.wizard()
    # Een opnamemap wordt zonder bibliotheek fail-closed geweigerd; daarom eerst de proefbibliotheek.
    maak_media(lambda argv: project.compose("exec", "-T", "-u", "568:568", "jelly-leon", *argv))
    jl.bibliotheek()
    jl.module_aan("livetv")
    etag = jl.jl("GET", "livetv/settings").raise_for_status().headers["ETag"]
    instellingen = {"recording_path": "/config/opnames", "quota_mb": 2048, "min_free_mb": 1, "retention_days": 7,
                    "gpu_lane_slots": 0, "tuners": [{"id": TUNER, "max_concurrent": 1}], "guide_url": None}
    jl.jl("PUT", "livetv/settings", instellingen, etag).raise_for_status()

    start = dt.datetime.now(dt.UTC).replace(microsecond=0) + dt.timedelta(hours=2)
    a = jl.jl("POST", "livetv/recordings", opname(start, "Proefjournaal", "kanaal-1", (0, 60))).raise_for_status()
    b = opname(start, "Proeffilm", "kanaal-2", (30, 90))
    vooraf = jl.jl("POST", "livetv/overlap-check", b).raise_for_status().json()
    assert vooraf["overlap"] is True and [c["id"] for c in vooraf["conflicts"]] == [a.json()["id"]]
    assert {"code": "tuner_capacity", "tuner_id": TUNER, "max": 1} in vooraf["constraints"]
    geweigerd = jl.jl("POST", "livetv/recordings", b)
    assert geweigerd.status_code == 409 and geweigerd.json()["details"]["reason"] == "recording_overlap"

    c = opname(start, "Proefnacht", "kanaal-2", (60, 90))  # sluit precies aan: negatieve proef
    los = jl.jl("POST", "livetv/overlap-check", c).raise_for_status().json()
    assert los == {"overlap": False, "conflicts": [], "constraints": []}
    jl.jl("POST", "livetv/recordings", c).raise_for_status()
    gepland = jl.jl("GET", "livetv/recordings").raise_for_status().json()["items"]
    assert sorted(o["title"] for o in gepland) == ["Proefjournaal", "Proefnacht"]
    assert all(o["status"] == "gepland" for o in gepland)
    meet(kern, conflicten_vooraf=len(vooraf["conflicts"]), plannen_overlap_http=geweigerd.status_code,
         aansluitend_conflicten=len(los["conflicts"]), gepland=len(gepland))
