"""EX31 · AdGuard Home en router. DNS via de router naar AdGuard Home.

Alleen in de praktijk uit te voeren; de runner slaat dit over met de reden.
"""

SCENARIO = {
    "eigenaar": "AdGuard Home en router", "groepen": ("praktijk",), "soort": "Echt",
    "blokkade": "NIET GEVALIDEERD (echte NAS); NIET GEVALIDEERD (hardware)",
    "toelichting": "Vraagt de echte router en een apparaat in het thuisnetwerk; proef en terugzetten in I12-12-03 "
                   "en I12-12-05 (N-P6-07).",
    "verwachting": "Eén apparaat gebruikt AdGuard Home als resolver en de oude DNS-instelling is terug te zetten.",
}
