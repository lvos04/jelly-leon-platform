# CLAUDE.md: jelly-leon-platform

Algemene regels: de CLAUDE.md van de werkmap (repo orchestrator).

## Wat dit is

Lifecycle van apps: plannen voor installeren, updaten, terugzetten en verwijderen of verhuizen (B08-003/004/006). De
dienst voert zelf niets uit op de NAS: plan, dan voorstel aan de Hub, dan de executor. Bevat ook de installeerbare
manifesten (o.a. Node-RED), de TrueNAS-simulator, simulators voor derden en de integrale E2E. Python 3.12, FastAPI,
Alembic, PostgreSQL 16.

## Mappen

- `apps/api/src/lifecycle/`: planner, `verwijderen.py`, `geheimbestand.py`, Hub-koppeling (`enrollment.py`, `outbox.py`,
  `hubread.py`, `hublink.py`); migraties en tests in `apps/api`.
- `e2e/`: `simulators/` (`truenas`, `hub`, `arr`, `authentik`, `sabnzbd`, `qbittorrent`, `zigbee`, ...), `conformance/`,
  `integral/run.py` (integrale E2E).
- `install/` (`manifests`, `node-red`, `checklists`, `truenas/INSTALLATIE.md`), `deploy/`, `tools/` (kopie- en
  manifestcontroles), `tests/` (`conformance`, `repo`, `ui`), `docs/` (`adr`, `openapi`, `platform-v2`), `release/`, `schemas/`.

## Commando's (zoals de CI, `.forgejo/workflows/ci.yml`)

- `make lint` (`ruff check .`), `make typecheck` (mypy strict, ook op simulators en tools).
- `make test` (pytest in `apps/api`: lifecycle, migraties up/down/up, drift), `make test-sim` (TrueNAS- en derden-simulators),
  `make test-repo`, `make test-conformance` (contract 1.3 tegen een Hub-simulator), `make test-conformance-hub` (echte Hub-bron).
- `make manifesten` (strikte validatie met de gepinde validator, kopiecontroles), `make nodered`, `make openapi` (meecommitten).
- UI: `make test-ui`, `make ontwerpreview`. Integraal: `make test-integraal`, `make rooktest`.
- CI controleert ook workflows met actionlint en shellcheck (`.forgejo/ci/workflowlint.sh`) en draait `pip-audit`.

## Zwaar (stackslot)

Alles met PostgreSQL (`make test`, conformiteit), `make test-integraal` en `make rooktest`, `make image` en `make sim-image`
(docker), de image-E2E met upgrade en herstel (`.forgejo/ci/dockerproef.sh`), en `make test-ui` (Chromium).
Via `.lokaal/stackslot nice -n 10 <cmd>`. `integrale-kern.yml` draait alleen handmatig en gebruikt flock-locks.

## Interfaces (deel 2 van het projectoverzicht)

- **Hub:** enrollment, outbox, events; leest `GET /api/v1/apps`, `GET /api/v1/apps/{id}`, `GET /api/v1/catalog/availability`
  (`hubread.py`); plannen gaan als voorstel naar de Hub. Conformiteit met contract 1.3.
- **Pins:** `ASF_COMMIT` (validator uit appstore-en-fork, zowel in `ci.yml` als in `Makefile`) en `ASM_COMMIT` (gepinde
  Hub, in de job met de rooktest). Een wijziging moet in alle plekken gelijk blijven; bijwerken is een
  orchestratiestap (skill `contractkopie-pins`).
- **Kopieën:** contract 1.3, Peil, manifest en beleid (`tools/*_kopie.py`); nooit lokaal aanpassen.
- De Hub-CI pint deze repo (jobs `planner` en `keten`): een wijziging in plannen of API kan die proef breken.
- De derden-simulators en `tests/repo` lezen de bronnen van media-source-optimizer, my_house, media-guard-ultimate en
  zoeken-en-persoonlijke-ai (CI haalt ze op met `BRON_LEESTOKEN`); een wijziging daar kan deze proeven raken.
- Node-RED wordt hier als Custom App beheerd (`install/manifests/node-red.manifest.yaml`); HCH gebruikt de flows.

## Valkuilen

- `app.delete` ruimt Docker named volumes altijd op; alleen gemeten bindmounts blijven behouden (`lifecycle/verwijderen.py`,
  planner). Risicovol; elke wijziging vraagt een voor/na-proef.
- Geheimbestanden: ACL-detectie en rechten aanscherpen (`geheimbestand.py`), een van vijf uiteengelopen varianten.
- De keten plan, Hub, executor is alleen met stand-ins getest; de echte Hub mist nog routes.
- Niets op een echte NAS gevalideerd; alleen de TrueNAS-simulator.
- Simulator-gedrag is niet gelijk aan echt TrueNAS-gedrag; markeer wat alleen simulatie is.

## CI-belasting

- `.forgejo/workflows/ci.yml`: bij een push naar een taakbranch (`ccr-*`, `rol/*`) draaien alleen `test` en
  `conformiteit-hub`. De zware jobs `statuspagina`, `image` en `rooktest` draaien bij een PR, een push naar `main` of
  `hotfix-*`, tags en `workflow_dispatch`. Ze blijven verplicht groen voor merge en release.
- Afvinkroute: definitief afvinken op ccr vereist de volledige set: `.lokaal/forgejo/ci.sh start jelly-leon-platform
  ccr-c133d7a0-kuz1cv ci.yml` en daarna `VOLLEDIG=1 .lokaal/forgejo/ci.sh wacht jelly-leon-platform <getoonde tip-sha>`
  (een push annuleert die run niet), of de groene PR. Nooit `release.yml` dispatchen.
- `[skip ci]` alleen bij commits zonder code- of configwijziging (bijvoorbeeld alleen tekst in docs die geen test
  leest). Bij twijfel geen `[skip ci]`.
