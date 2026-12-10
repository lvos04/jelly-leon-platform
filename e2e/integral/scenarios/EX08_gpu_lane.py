"""EX08 · Jelly Leon en MediaGuard. GPU-lane op de echte A310.

Alleen in de praktijk uit te voeren; de runner slaat dit over met de reden.
"""

SCENARIO = {
    "eigenaar": "Jelly Leon en MediaGuard", "groepen": ("praktijk",), "soort": "Echt",
    "blokkade": "NIET GEVALIDEERD (hardware)",
    "toelichting": "Vraagt de Intel Arc A310 in de NAS; alleen op de NAS uit te voeren (N-P6-09).",
    "verwachting": "Transcodes en encodes delen de GPU-lane volgens de ingestelde sleuven zonder vastlopen.",
}
