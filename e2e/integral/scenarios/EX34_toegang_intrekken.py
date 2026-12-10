"""EX34 · Tailscale en Cloudflared. Externe toegang intrekken.

Alleen in de praktijk uit te voeren; de runner slaat dit over met de reden.
"""

SCENARIO = {
    "eigenaar": "Tailscale en Cloudflared", "groepen": ("praktijk",), "soort": "Echt",
    "blokkade": "NIET GEVALIDEERD (echte NAS); NIET GEVALIDEERD (account)",
    "toelichting": "Vraagt de echte NAS en afzonderlijke testtoegang van T-22 (I21-21-04 en I21-21-06, N-P6-07).",
    "verwachting": "Na intrekken weigert de externe toegang en blijft de lokale terugweg werken.",
}
