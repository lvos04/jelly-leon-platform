"""EX32 · AdGuard Home. Valt de eerste resolver uit, dan lost een testclient via de tweede resolver toch op.

Twee onafhankelijke AdGuard Home-containers op de gepinde catalogusimage, elk met een eigen herschrijfregel voor
dezelfde proefnaam (andere documentatie-adressen), zodat zichtbaar is welke resolver antwoordde. De testclient is de
container van de TrueNAS-simulator met een resolv.conf zoals een thuisapparaat die van DHCP krijgt (twee DNS-servers).
"""

from __future__ import annotations

import secrets

from e2e.integral.scenarios.conftest import Kern, wacht
from e2e.integral.scenarios.hubveiligheid import meet

SCENARIO = {
    "eigenaar": "AdGuard Home", "groepen": ("netwerk",), "diensten": ("adguard", "adguard-reserve"),
    "soort": "Sim+", "blokkade": "NIET GEVALIDEERD (echte NAS); NIET GEVALIDEERD (hardware)",
    "toelichting": "Echte DNS-uitval met router en apparaten in het thuisnetwerk staat in I12-12-03, I12-12-05 en "
                   "I12-12-06 (N-P6-07).",
    "verwachting": "Met de eerste resolver gestopt antwoordt de tweede; zijn beide gestopt, dan faalt de naam "
                   "zichtbaar.",
}
NAAM = "proef.thuis"
ANTWOORD = {"adguard": "192.0.2.10", "adguard-reserve": "192.0.2.11"}


def richt_in(kern: Kern, dienst: str) -> None:
    installatie = kern.client(dienst, 3000)
    wacht(f"installatiewizard {dienst}",
          lambda: installatie.get("/control/install/get_addresses").raise_for_status().json()["dns_port"] == 53)
    gebruiker = ("proefbeheer", secrets.token_urlsafe(18))
    installatie.post("/control/install/configure", json={
        "web": {"ip": "0.0.0.0", "port": 80}, "dns": {"ip": "0.0.0.0", "port": 53},  # noqa: S104 - intern testnet
        "username": gebruiker[0], "password": gebruiker[1]}).raise_for_status()
    beheer = kern.client(dienst, 80)
    wacht(f"beheer {dienst}", lambda: beheer.get("/control/status", auth=gebruiker).raise_for_status()
          .json()["running"] is True)
    beheer.post("/control/rewrite/add", auth=gebruiker,
                json={"domain": NAAM, "answer": ANTWOORD[dienst], "enabled": True}).raise_for_status()


def klant(kern: Kern, script: str) -> str:
    return kern.net.project.compose("exec", "-T", "-u", "0", "truenas", "sh", "-c", script)


def los_op(kern: Kern) -> str:
    """Adres van de proefnaam volgens de resolvers van de client, of "" als geen resolver antwoordt."""
    return klant(kern, f"getent ahostsv4 {NAAM} | awk 'NR == 1 {{print $1}}'; true").strip()


def test_adguard_terugval(kern: Kern) -> None:
    for dienst in ANTWOORD:
        richt_in(kern, dienst)
    adressen = [klant(kern, f"getent hosts {d} | cut -d' ' -f1").strip() for d in ANTWOORD]
    klant(kern, "cp /etc/resolv.conf /etc/resolv.conf.proef && printf 'nameserver %s\\nnameserver %s\\n"
                f"options timeout:1 attempts:1\\n' {adressen[0]} {adressen[1]} > /etc/resolv.conf")
    try:
        beide = los_op(kern)
        kern.net.project.compose("stop", "-t", "2", "adguard")
        terugval = los_op(kern)
        kern.net.project.compose("stop", "-t", "2", "adguard-reserve")
        geen = los_op(kern)
    finally:
        klant(kern, "cat /etc/resolv.conf.proef > /etc/resolv.conf")
    assert beide == ANTWOORD["adguard"]  # normaal antwoordt de eerste resolver
    assert terugval == ANTWOORD["adguard-reserve"]  # eerste weg: geen volledige uitsluiting
    assert geen == ""  # negatieve proef: zonder resolver faalt de naam zichtbaar
    meet(kern, eerste_resolver=beide == ANTWOORD["adguard"], terugval_antwoord=terugval == ANTWOORD["adguard-reserve"],
         zonder_resolvers_leeg=geen == "")
