"""EX13 · Back-up en Hub. OneDrive-back-up met een echt account.

Alleen in de praktijk uit te voeren; de runner slaat dit over met de reden.
"""

SCENARIO = {
    "eigenaar": "Back-up en Hub", "groepen": ("praktijk",), "soort": "Echt",
    "blokkade": "NIET GEVALIDEERD (account)",
    "toelichting": "Vraagt een echt OneDrive-account met testmap (N-P6-02).",
    "verwachting": "Een versleutelde back-up komt in de testmap en is terug te zetten; de sleutel verlaat de NAS niet.",
}
