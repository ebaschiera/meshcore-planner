# CLAUDE.md

Istruzioni per Claude Code su questo repository. Panoramica del progetto in [README.md](README.md),
storia e risultati in [PLAN.md](PLAN.md), lavoro aperto in [ROADMAP.md](ROADMAP.md).

## Comandi

- Test: `.venv/bin/python -m pytest -q tests` (~13 s, nessun accesso di rete). Lanciarli dopo ogni modifica.
- Scenari: `.venv/bin/python -m mcplan.search config/<scenario>.toml` (testo + GeoJSON, ~6 s) e
  `.venv/bin/python -m mcplan.report config/<scenario>.toml` (HTML, ~12 s; +6 s se la mappa dei nodi va
  riscaricata). `report` non riscrive `out/*.txt`: per aggiornare entrambi lanciare tutti e due.
- Usare sempre il venv `.venv/bin/python`; niente `pip install` globali né sudo.

## Convenzioni

- Documentazione, testi del report e della web app, messaggi all'utente: **italiano**.
  Codice, commenti, docstring e messaggi di commit: **inglese**.
- Dopo un risultato rilevante aggiornare `PLAN.md` (diario datato, cifre reali) e spuntare/annotare
  `ROADMAP.md`. Le date sono assolute (AAAA-MM-GG).
- I risultati di taratura vanno in `data/` con la data nel nome; `cache/` e `out/` non si versionano.
- Le conoscenze sul campo sui tralicci (foto, sopralluoghi) vanno in `config/transmitters.toml`, non nel
  codice né in un singolo scenario. Il Dockerfile copia quel file nell'immagine.
- Quando un repeater cambia posto aggiungerlo a `config/moved_repeaters.toml` con data, ora e fuso: la mappa dà solo la
  posizione attuale e il bot conserva i link visti da quella vecchia.
- Le decisioni di modello (soglie, perdite empiriche, ordine delle chiavi di ricerca) cambiano la
  catena raccomandata: dopo averle toccate rigenerare gli scenari Santa Fosca e confrontare con la
  versione precedente, spiegando nel commit o in `PLAN.md` cosa è cambiato e perché.
- Ogni modifica che può cambiare le catene raccomandate incrementa `ENGINE_VERSION`
  (`mcplan/__init__.py`) e aggiunge una riga alla tabella "Versioni del motore" del README. Grafica,
  testi e ottimizzazioni con risultati identici non la toccano.
- I test non devono usare la rete: simulare `nodes.repeater_index`, `cand_mod.build`, `compute_links`, il DB
  del bot (SQLite temporaneo) con `monkeypatch`, come nei test esistenti.

## Trappole note

- `last_advert` della mappa è l'orologio del nodo (spesso 2024/1970): la freschezza usa
  `nodes.last_heard()` (`updated_date`). Non tornare a `last_advert`.
- Gli hash dei percorsi del bot sono prefissi della chiave pubblica: usare solo hop ≥ 2 byte che
  corrispondono a **un solo** repeater mappato. Hash a 1 byte e ambigui vanno scartati.
- Le coppie "mai viste adiacenti" dal bot sono negativi **deboli** (deduplicazione del flood): non
  presentarle come falsi positivi certi.
- Archi osservati oltre 150 km sono collisioni di hash o propagazione anomala: mai pianificarci sopra.
- I pool di processi usano il contesto `spawn` (il fork da un thread del server web può bloccarsi);
  le funzioni passate ai worker devono essere a livello di modulo.
- Non usare `pkill -f "uvicorn mcplan..."`: il pattern corrisponde anche alla shell che lo lancia.
  Cercare il processo con `ps aux | grep "[.]venv/bin/uvicorn"`.
- Se cambiano le regole dell'accessibilità, incrementare `tilestore.CACHE_VERSION` invece di cancellare
  `cache/`: riscaricare i dati da Overpass costa molti minuti.
- Dopo un riavvio i calcoli web tornano in coda; quello in corso riparte una volta sola (`launch.MAX_RESTARTS`). Allo
  spegnimento `launch.Local` usa SIGKILL e non SIGTERM: con SIGTERM il calcolo si segna fallito e non riparte.
- Modalità anonima: un `GUEST` non ha sessione. Prima di salvare qualcosa per lui passare da `auth.remembered_user`, e solo
  dopo i controlli: altrimenti visite e robot creano file. Mai scrivere un indirizzo IP su file o nei log.
- Il container ha `mem_limit: 2g`. Un job web che finisce in "interrotto da un riavvio del servizio"
  senza traceback è quasi sempre un OOM: controllare `journalctl -k | grep -i oom`. Nelle zone di
  montagna la rete sentieri supera i 2 milioni di nodi: elaborare i dati OSM un riquadro alla volta
  (`access._tile_arrays`, `access.build_box`), mai tutti insieme come dict Python. I siti candidati
  si costruiscono e si salvano per riquadro (`candidates.tile_sites`, `cache/sites/`): se cambia cosa
  contiene un riquadro, incrementare `tilestore.SITES_VERSION`.
- Nella zona coperta da `cache/osm_local/` (`osm_local.covers`) i dati OSM vengono da lì, non da Overpass:
  se cambia una selezione nelle query di `osm.py` va cambiata anche in `osm_local.py`, e l'archivio va
  rifatto con `python -m mcplan.osm_local --no-download` (sull'host, mai nel container).
- `scripts/update_local_data.sh` gira da cron il giorno 1 di ogni mese dalla copia di lavoro, non dal
  container: rifà l'archivio e i siti (`mcplan.prepare`). Dopo aver incrementato `SITES_VERSION` o
  `tilestore.CACHE_VERSION` rilanciare `python -m mcplan.prepare`, altrimenti i riquadri si rifanno uno a uno.
- Terraform (`infra/`): i comandi si lanciano in `infra/envs/prod` o `infra/envs/dev`, il codice comune è in
  `infra/modules/`. Dopo aver cambiato un `terraform.tfvars` lanciare `infra/push_tfvars.sh prod|dev`, altrimenti il
  `plan` di GitHub Actions usa i valori vecchi. Se quel `plan` fallisce con `Permission denied`, il permesso mancante va
  in `infra/modules/plan_reader/main.tf`, mai il ruolo Viewer (legge i calcoli degli utenti nel bucket `jobs`).
- Overpass è lento e a volte rifiuta: `osm.py` ha failover tra endpoint, non aggiungere retry aggressivi.

## Messa in servizio

Dopo modifiche che cambiano i risultati o l'interfaccia, se l'utente lo chiede:

1. Container della web app (LAN, porta 8099): `docker compose up -d --build` in
   `~/docker/meshcore-planner`. Verificare con `docker ps` e una chiamata a `/api/repeaters`.
2. Immagine nel cloud: dal 2026-12-20 il digest va direttamente in `infra/envs/prod`, dopo la prova sul container
   dell'host. Passa prima da `infra/envs/dev` solo se la modifica tocca Terraform, IAP e condivisione, l'avvio dei
   job o gcsfuse, cose che in casa non girano (elenco all'inizio di `infra/README.md`).
3. I report non si pubblicano più come artifact claude.ai (eliminati il 2026-12-08): restano in `out/`
   e nella web app.
4. Controllo visivo del report senza browser: `chrome-headless-shell` di Playwright in
   `~/.cache/ms-playwright/` con `--dump-dom` o `--screenshot`.

## Privacy

Il repository ha un remote GitHub. Non aggiungere dati personali (indirizzi, nomi, email) oltre a
quelli già presenti negli scenari. Prima di versionare misure sul campo controllare coordinate e
metadati delle foto (vedi `FIELD_TEST_PROTOCOL.md`).
