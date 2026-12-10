# Integrale E2E-omgeving

De runner start per scenario een eigen kern met de Hub, executor, TrueNAS-simulator en lifecycle-dienst.
Daar komen de diensten uit de geselecteerde profielen bij die het scenario nodig heeft. De testmatrix EX01–EX50
staat in `docs/platform-v2/05_TESTS/INTEGRALE_E2E_TESTMATRIX.md`. Compose dient hier voor ontwikkeling en CI.

> **Eerlijkheid:** een geslaagde run hier is **Sim-geslaagd** (validatie in EVIDENCE.json), nooit "Geslaagd". Status
> blijft `Bezig` of `Geblokkeerd` tot een echte run op de NAS (contract §11). Scenario's met echte hardware,
> accounts of clients zijn hier per definitie **NIET GEVALIDEERD**.

## Wat er nu (P0) al is

| Onderdeel | Pad | Status |
|---|---|---|
| TrueNAS-simulator (JSON-RPC 2.0/WebSocket, 25.04/25.10, apps/catalogus/snapshots/jobs, storingsinjectie) | `simulators/truenas/` | gebouwd + eigen tests (Sim-getest) |
| Hub-simulator volgens contract 1.2 (enroll exact §3.3, `services/self`, rotatie, dienst-JWT, `key-rotations`, inbox) — alleen voor geïsoleerde dienst-tests | `simulators/hub/hub_sim.py` | gebouwd, gebruikt in `tests/e2e`, `tests/conformance` en `apps/api/tests` |
| Conformiteitstests Hub ↔ dienst (contract 1.2, JP10): dezelfde tests tegen de simulator (CI) en tegen de echte Hub | `../tests/conformance/`, `conformance/echte_hub.py` | gebouwd; dezelfde tests draaien in Forgejo ook tegen de lokale Hub-branchekop |
| Dienst-E2E jelly-leon-platform (alles-in-één image + Hub-simulator) | `../tests/e2e/` | gebouwd (Sim-getest) |
| Simulators Beszel, Uptime Kuma, Gotify en Authentik (OIDC + beheer-API), met foutinjectie (P1) | `simulators/{beszel,uptime_kuma,gotify,authentik}/`, gedeeld `simulators/simkit/` | gebouwd + eigen tests (Sim-getest); protocol per README, overzicht `simulators/README.md` |
| Installatie-rooktest zonder YAML: Hub + executor als twee "Custom Apps" (`docker run`, één volume + één poort), wizard tegen de TrueNAS-simulator, plan/preview van een app (P1) | `../tests/rooktest/`, `tools/rooktest.py` | gebouwd; lokaal gedraaid (zie EVIDENCE.json I23-23-02) |
| Hub-stand-in fase P2 (inventaris, catalogusbeschikbaarheid, voorstel → beleid → goedkeuring → ondertekend verzoek), uitvoerder-stand-in en heartbeat-route §6.1 | `simulators/hub/{hub_p2,contract8,executor_sim}.py`, `simulators/hub/hub_sim.py` | gebouwd; ketentest `../apps/api/tests/integration/test_keten_plan_hub_executor_nas.py` (Sim-getest); voorlopige routes, zie `simulators/README.md` |
| Node-RED-proef: echte image op digest als 568:568 tegen de Hub-simulator (beveiliging, flowbundels, melding, actieaanvraag, hartslag, herstel, stoppen) | `../tools/nodered_rooktest.py` | gebouwd; lokaal gedraaid: `../docs/platform-v2/bewijs/nodered-rooktest-p2.json` (Sim-getest) |
| Integrale compose + scenariorunner | [Runner en gebruik](integral/README.md) | Kernprofiel, enrollment-rookproef en runbewijs gebouwd |

## Conformiteit met contract 1.2 (JP10)

`tests/conformance` controleert, met de eigen clientcode van deze dienst, of een Hub zich volgens §3.3–§3.8 en §4.5
gedraagt (422 zonder het token te verbruiken, één 401-code, volledige antwoordcontrole + vingerafdruk, toegestane
herhaling vóór het eerste gebruik, `services/self`, `self/rotate`, `jwks`, `key-rotations`), en koppelt daarna de eigen
worker echt met die Hub en gebruikt een door die Hub gemaakte gebruikers-JWT op de eigen API (pinning, `token_use`,
`jti`-replaycache, outbox naar de inbox).

- Tegen de **simulator**: `python -m pytest -q tests/conformance` (ook in CI).
- Tegen de **echte Hub** (naburige checkout `../ai-server-manager` met eigen `.venv`, lokale PostgreSQL):
  `python e2e/conformance/echte_hub.py`. Het script start de Hub met een wegwerp-datamap en een eigen
  `jlp_`-database, maakt het eerste beheerdersaccount met de setupcode uit de log, vraagt twee enrollment-tokens aan,
  draait dezelfde tests en ruimt alles op. De Forgejo-job `conformiteit-hub` gebruikt hiervoor een eigen PostgreSQL.

## Opbouw (P6)

```
e2e/
  integral/compose.yaml        # bouwt de alles-in-één images uit de naburige repo-mappen (INTEGRAAL_BRONMAP)
  integral/scenarios/EXnn_*.py # één pytest-bestand per scenario, met eigenaar, build/digest en bewijs
  integral/run.py              # draait een selectie, schrijft bewijs naar evidence/<run-id>/ en EVIDENCE-voorstellen in de runmap
  simulators/<naam>/           # één simulator per externe afhankelijkheid
```

**Images en bouwbronnen.** De bouw gebruikt de lokale repo-mappen onder `INTEGRAAL_BRONMAP`. Voor Jelly Leon
gebruikt de runner de lokale image uit S-P6-30. Ontbreekt die, dan slaat hij de afhankelijke scenario's over.

| Dienst in de E2E | Bron (build-context) | Poort | Rol in de test |
|---|---|---|---|
| `ai-server-manager` (Hub) | `../../ai-server-manager` | 30400 | echte Hub: policy, approvals, UI (Playwright 360/390/768/1440) |
| `ai-server-manager-executor` | `../../ai-server-manager` (executor-Dockerfile) | 30410 | echte executor → TrueNAS-simulator |
| `home-control-hub` | `../../home-control-hub` | 30420 | integraties B10/B11/B13/B14 |
| `appstore-en-fork` | `../../appstore-en-fork` | 30430 | manifesten, import, forks |
| `jelly-leon-platform` | `../..` (deze repo) | 30440 | lifecycle (install/update/rollback/uninstall vanaf P2) |
| `zoeken-en-persoonlijke-ai` | `../../zoeken-en-persoonlijke-ai` | 30450 | zoeken + spraak |
| `jelly-leon` | `jelly-leon:p6` (lokale image uit S-P6-30) | 8096→30460 | mediaserver-fork |
| `mediaguard` | `../../media-guard-ultimate` | eigen | bestaande app (echte image, testdata) |
| `media-source-optimizer` | `../../media-source-optimizer` (`deploy/allinone`) | 38081 | bestaande app |
| `my_house` | `../../my_house` | eigen | bestaande app (alleen met apparaat-simulators) |

**Simulators** (gebouwd = ✓; overige volgen in P6, telkens met README "afwijkingen mogelijk"):
✓ `truenas` · ✓ `hub` (alleen geïsoleerd) · ✓ `beszel` · ✓ `uptime_kuma` · ✓ `gotify` · ✓ `authentik` · ✓ `arr` (Sonarr/Radarr/Seerr en de Prowlarr-mock van MSO) · ✓ `sabnzbd` · ✓ `qbittorrent` ·
`gree` (lokaal UDP-protocol) · `homewizard` (P1/Energy Socket, alleen lezen) · `zigbee` · `immich` (alleen-lezen-API) ·
✓ `onedrive` (offsite-doel + herstel) · ✓ `credits` (inbegrepen tegoed en uitputting) · `stt` (onzekere transcriptie) ·
✓ `upstream-git` (Jellyfin-upstream met incompatibele commit). Officiële images (Node-RED, AdGuard Home, NetAlertX en —
naast de simulators — Uptime Kuma en Gotify) draaien op gepinde digest in de compose (alleen E2E).

Regels: geen echte credentials (alle keys uit de simulators), geen uitgaand internet tijdens scenario's
(`internal: true`-netwerk), alles op `127.0.0.1`, resources beperkt (deze bouwomgeving: 4 CPU / 15 GB gedeeld —
images één voor één bouwen, `nice`), opruimen na de run.

## Mapping EX01–EX50

Legenda uitvoerbaar: **Sim** = volledig met simulators; **Sim+** = met simulator, maar de kern vergt later een echte
run; **Echt** = alleen op echte NAS/hardware/clients/accounts (hier: Geblokkeerd / NIET GEVALIDEERD).

Uitkomst: volledige run van 2026-12-10, rapport `docs/platform-v2/bewijs/integrale-e2e-2026-12-10.json`
(per rij de reden bij Sim-mislukt). Sim-geslaagd zegt niets over de echte NAS.

| ID | Scenario | Betrokken | Simulator / fixture | Uitvoerbaar | Uitkomst 2026-12-10 |
|---|---|---|---|---|---|
| EX01 | MediaGuard offline | Hub, MSO, MediaGuard | container stoppen | Sim | Sim-mislukt |
| EX02 | MSO offline | MediaGuard, MSO | container stoppen + arr/sab-sim | Sim | Sim-mislukt |
| EX03 | Seerr-episode gerouteerd | MediaGuard, Seerr | arr-sim | Sim | Sim-geslaagd |
| EX04 | Anime-verzoek | MediaGuard | arr-sim (anime-instance) | Sim | Sim-geslaagd |
| EX05 | Verkeerd episodebestand | MediaGuard | testbestand + quarantaine | Sim | Sim-geslaagd |
| EX06 | MediaGuard-noodstop | MediaGuard, Hub, MSO | API-noodstop | Sim | Sim-mislukt |
| EX07 | Stilstaande A310-lane | MediaGuard, Hub | worker-stub | Sim+ (GPU echt) | Sim-mislukt; Geblokkeerd |
| EX08 | Playback tijdens AV1 | Jelly Leon, MediaGuard | — | Echt (GPU) | overgeslagen (NIET GEVALIDEERD) |
| EX09 | VMAF-fout | MediaGuard | foutinjectie | Sim | Sim-mislukt |
| EX10 | HDR/Dolby Vision | Jelly Leon, clients | — | Echt (clients) | overgeslagen (NIET GEVALIDEERD) |
| EX11 | ZFS-pool gedegradeerd | Hub, executor, **lifecycle** | truenas-sim `pool_degraded` | Sim | Sim-mislukt |
| EX12 | Back-up verouderd | Hub (B12), **lifecycle** | onedrive-sim + truenas-sim `cloudsync` | Sim | Sim-mislukt |
| EX13 | OneDrive-hersteltest | Hub (B12) | — (echt account) | Echt (account) | overgeslagen (NIET GEVALIDEERD) |
| EX14 | Snapshot-restore naar sandbox | executor, **lifecycle** | truenas-sim `pool.snapshot.clone` | Sim | Sim-mislukt |
| EX15 | DB-schema terugzetten | **lifecycle**, eigen apps | twee image-tags + migratie | Sim | Sim-geslaagd |
| EX16 | Credential verlopen | Hub | truenas-sim `key_revoked`, bestaande sessies en verse inventarismeting | Sim | Sim-geslaagd |
| EX17 | Prompt-injectie in log | Hub, logindex en incidentonderzoek | gecorreleerde logregel van een testdienst | Sim | Sim-geslaagd |
| EX18 | Policy-klasse vervalst | Hub policy | voorstel met R0-claim | Sim | Sim-geslaagd |
| EX19 | Approval-drift (digest) | Hub, executor, **lifecycle** | truenas-sim + digestwissel | Sim | Sim-geslaagd |
| EX20 | Approval-replay | Hub, executor | dubbele ExecutionRequest | Sim | Sim-geslaagd |
| EX21 | AI-credits op | Hub | Versie 1 telt netwerkpogingen met uitgeschakelde AI en toetst een poolregel. Tegoedwisseling volgt in versie 2. | Sim | Sim-geslaagd |
| EX22 | Hub offline | Uptime Kuma, Gotify | Hub stoppen | Sim+ (telefoon echt) | Sim-geslaagd; Geblokkeerd |
| EX23 | Volledige NAS offline | — | — | Echt (externe host) | overgeslagen (NIET GEVALIDEERD) |
| EX24 | Gree offline | my_house | gree-sim | Sim | Sim-geslaagd |
| EX25 | Gree shared-outdoor-conflict | my_house | gree-sim | Sim | Sim-geslaagd |
| EX26 | Afstandsbediening Gree OFF | my_house | gree-sim | Sim+ (apparaat echt) | Sim-geslaagd; Geblokkeerd |
| EX27 | Boiler-schakelverbod | my_house, Hub, Node-RED | homewizard-sim | Sim | Sim-geslaagd |
| EX28 | P1-meterreset + zomertijd | home-control-hub (B14) | homewizard-sim | Sim | Sim-geslaagd |
| EX29 | Zigbee-sensor stale | my_house | zigbee-sim | Sim | Sim-geslaagd |
| EX30 | Gree-firmware incompatibel | my_house | gree-sim (bind faalt) | Sim+ | Sim-geslaagd; Geblokkeerd |
| EX31 | Router-DNS-pilot | AdGuard, home-control-hub | AdGuard-image + testclient | Echt (router) | overgeslagen (NIET GEVALIDEERD) |
| EX32 | AdGuard DNS offline | AdGuard | container stoppen | Sim+ | Sim-geslaagd; Geblokkeerd |
| EX33 | Nieuw IoT-apparaat | NetAlertX, home-control-hub | NetAlertX-fixture | Sim+ | Sim-geslaagd; Geblokkeerd |
| EX34 | Tailscale/tunnel ingetrokken | — | — | Echt (account) | overgeslagen (NIET GEVALIDEERD) |
| EX35 | Jellyfin offline-profiel | Jelly Leon, clients | — | Echt (telefoon) | overgeslagen (NIET GEVALIDEERD) |
| EX36 | Kind-ACL in zoekindex | zoeken, Jelly Leon | testbibliotheek | Sim | Sim-geslaagd |
| EX37 | Anime absolute numbering | MediaGuard, Bazarr | arr-sim | Sim | Sim-geslaagd |
| EX38 | LiveTV DVR-overlap | Jelly Leon | tuner-fixture | Sim+ | Sim-geslaagd; Geblokkeerd |
| EX39 | MSO category `*` | MSO | sab-sim | Sim | Sim-geslaagd |
| EX40 | MSO providerfout | MSO | sab-sim (servers vallen uit) | Sim | Sim-geslaagd |
| EX41 | Private torrent | MSO | qbittorrent-sim | Sim | Sim-geslaagd |
| EX42 | Prowlarr-lus | MSO, Prowlarr | arr-sim | Sim | Sim-geslaagd |
| EX43 | Immich-privacy | zoeken, Hub | immich-sim | Sim | Sim-geslaagd |
| EX44 | Zoekbron intrekken | zoeken, Hub | alleen-lezen proefbestanden (`e2e/fixtures/zoeken`) | Sim | Sim-geslaagd |
| EX45 | Node-RED-flow privilege | Node-RED, Hub | flow-fixture | Sim | Sim-geslaagd |
| EX46 | Node-RED-event 5× | Hub inbox | dubbele events | Sim | Sim-geslaagd |
| EX47 | Ongeldig manifest (privileged/hostmount) | appstore, **lifecycle**, executor | manifest-fixture + truenas-sim `violations` | Sim | Sim-geslaagd |
| EX48 | Fork-upstream incompatibel | appstore (B08-005), jelly-leon | upstream-git-sim | Sim | Sim-geslaagd |
| EX49 | Onzekere STT "verwijder" | zoeken (B15), Hub | onzeker transcript in de wegwerpdatabase (BG-06: geen STT) | Sim | Sim-mislukt |
| EX50 | Migratie naar andere host | **lifecycle** (B08-006), Hub, my_house | twee truenas-sim-instanties (ander IP) | Sim+ | Sim-geslaagd; Geblokkeerd |

**lifecycle** = deze repo (jelly-leon-platform) is eigenaar of mede-eigenaar van het scenario. Per scenario komt in
P6 een testbestand met: eigenaar, datum, build/digest van alle images, geredigeerde request/response, en de
EVIDENCE.json-regel (`validatie: "Sim-geslaagd"`/`"Sim-mislukt"`).
