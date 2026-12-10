"""EX23 · Hub en monitoring. Bereikbaarheid vanaf een externe host.

Alleen in de praktijk uit te voeren; de runner slaat dit over met de reden.
"""

SCENARIO = {
    "eigenaar": "Hub en monitoring", "groepen": ("praktijk",), "soort": "Echt",
    "blokkade": "NIET GEVALIDEERD (echte NAS)",
    "toelichting": "Vraagt een externe host buiten het thuisnetwerk en de echte NAS (N-P6-04).",
    "verwachting": "De externe controle meldt uitval van de NAS en herstel, zonder open beheerpoorten.",
}
