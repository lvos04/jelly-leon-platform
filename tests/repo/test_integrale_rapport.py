"""Het integrale e2e-rapport (S-P6-22) en de EX-regels in EVIDENCE blijven eerlijk."""

from __future__ import annotations

import json
import re

from e2e.integral import run
from e2e.integral.project import MAP, ROOT

RAPPORTEN = sorted((ROOT / "docs/platform-v2/bewijs").glob("integrale-e2e-*.json"))
SOORT = {s.id: s.soort for s in run.catalogus(MAP / "scenarios") if s.id != "rook"}
EVIDENCE = {r["id"]: r for r in json.loads((ROOT / "docs/platform-v2/EVIDENCE.json").read_text(encoding="utf-8"))}
VERBODEN = re.compile(r"\b(Geslaagd|Gereed)\b")


def test_rapport_dekt_alle_ex_rijen_zonder_verboden_status() -> None:
    rapport = json.loads(RAPPORTEN[-1].read_text(encoding="utf-8"))
    assert set(rapport["scenarios"]) == set(SOORT) == {f"EX{n:02d}" for n in range(1, 51)}
    assert not VERBODEN.search(json.dumps(rapport, ensure_ascii=False))
    for rid, rij in rapport["scenarios"].items():
        assert rij["uitkomst"] in {"Sim-geslaagd", "Sim-mislukt", "overgeslagen", "proeffout"}, rid
        assert rij["eigenaar"] and rij["datum"] and rij["bewijs"].endswith(f"/{rid}/proef.json"), rid
        if rij["uitkomst"] != "Sim-geslaagd":
            assert rij.get("reden"), f"{rid}: zonder Sim-geslaagd hoort er een reden bij"
        if SOORT[rid] == "Echt":  # een praktijkrij wordt nooit gesimuleerd en dus nooit Sim-geslaagd
            assert rij["uitkomst"] == "overgeslagen", rid


def test_echt_rij_komt_nooit_als_sim_geslaagd_in_evidence() -> None:
    for rid in (r for r, soort in SOORT.items() if soort != "Sim"):
        rij = EVIDENCE[rid]
        waarden = rij["validatie"].split("; ")
        assert rij["status"] == "Geblokkeerd" and rij["blokkade"], rid
        assert any(w.startswith("NIET GEVALIDEERD (") for w in waarden), rid
        if SOORT[rid] == "Echt":
            assert not {"Sim-geslaagd", "Sim-mislukt"} & set(waarden), rid
