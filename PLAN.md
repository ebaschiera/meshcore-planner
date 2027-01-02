# MeshCore planner — piano

Obiettivo: dati due punti (tipicamente in montagna), trovare il **minimo numero di repeater
MeshCore solari nuovi** che, appoggiandosi alla **rete esistente**, li collegano con margine
robusto, scegliendo siti **facilmente accessibili** e che **reggono l'inverno** a energia solare.

Caso guida: casa Mirano (VE) → Santa Fosca (Selva di Cadore, BL).

Stato: piano approvato 2026-11-23, sviluppo non iniziato.

---

## Decisioni prese

| Tema | Decisione |
|---|---|
| Rete esistente | Ci si appoggia ai repeater altrui (costo ~0 nel grafo, pesati per affidabilità) |
| Hardware nuovi siti | SenseCAP Solar Node P1-Pro (default) oppure autocostruito con parametri equivalenti/configurabili |
| Endpoint Santa Fosca | Terrazzo rivolto a ovest del Residence Genziana, Centro Turistico Thule (OSM node 3296632966, 46.44574, 12.06120) |
| Accessibilità | Criterio di primo livello nella scelta dei siti nuovi (vedi Fase 2) |
| Forma | CLI Python in `~/meshcore-planner` (venv, niente sudo) + report HTML/Leaflet; web app solo se serve |

### Parametri default (configurabili)

**SenseCAP Solar Node P1-Pro** (dalla pagina Seeed, 2026-11-23):
- nRF52840 + SX1262, TX 22 dBm
- antenna stilo 2 dBi su RP-SMA con cavo RG316 30 cm (sostituibile: 3 dBi a 868; le 7/8 dBi vendute sono 900-930 MHz, NON adatte a 868)
- pannello 5 W, 4×18650 3350 mAh ≈ 49.6 Wh nominali
- scarica −40…60 °C, **carica solo 0…50 °C** ← vincolo critico in quota
- staffa a snodo + fascetta per palo Ø70-100 mm
- consumi: Seeed pubblica un xlsx "Consumption Test and Battery Life Calculation" → da leggere in Fase 3

**Radio (preset MeshCore EU)**: 869.618 MHz, BW 62.5 kHz, SF8, CR8 — da verificare con
`get radio` sul repeater Mirano. Sottobanda 869.4–869.65: max 500 mW ERP, duty cycle 10%
(22 dBm + 2 dBi ≈ 22 dBm ERP, ampiamente dentro).
Sensibilità stimata ~−129.5 dBm (SX1262 SF7/BW125 −124, +2.5 dB per SF, +3 dB per dimezzamento BW) → da confermare in taratura.

**Endpoint Thule**: antenna sul terrazzo ovest, altezza dal suolo da stimare (default 6 m);
l'edificio blocca il semipiano est → l'endpoint ha un **settore utile di azimut ~180°–360°**
(i link fuori settore vengono penalizzati o scartati).

**Endpoint Mirano**: il repeater "Mirano" esistente (45.4893, 12.1175) è già nella rete.

---

## Scoperta che orienta il progetto

La mappa pubblica (`https://map.meshcore.io/api/v1/nodes`, JSON ~57 MB, ~74k nodi, type 2 = repeater)
ha **98 repeater** nel box 45.3–46.7 N / 11.6–12.6 E: pianura fitta, Prealpi coperte
(Cesen, Monte Tomba, Valmorel, Alpi BL, Feltre), Valbelluna (Belluno, Sospirolo, Meano, Limana, Sommaval).
Vicino alla meta:
- `Repeatercoda` 46.4613, 12.0280 (~3 km NW di Thule) — ultimo advert **2026-03-29** (dormiente?)
- `Federico Repeater 01` 46.3921, 12.1020 (verso Zoldo) — ultimo advert 2026-08-21

⇒ Il problema reale è **trovare il buco** nella catena esistente (probabilmente Valbelluna →
Agordino/Zoldo/Val Fiorentina) e chiuderlo con il minimo di nodi nuovi.

---

## Fasi (ognuna con un gate: se fallisce, non si prosegue)

### Fase 0 — Inventario rete esistente
- Download nodi, filtro geografico + type=2, dedup (stessa chiave / stessa posizione, nomi gemelli tipo `VIGr`/`VIGr2`).
- Classe di freschezza da `last_advert`: attivo (<14 g), dormiente (<6 mesi), morto; gestire timestamp futuri/1970.
- Incertezze note: posizioni auto-dichiarate (a volte offuscate), altezza antenna ignota (default prudente: 3 m
  su terreno, con flag), nodi che spariscono.
- **Gate**: tabella pulita nodi + affidabilità, visualizzabile su mappa.

### Fase 1 — Motore link punto-punto (il cuore)
- DEM: **Copernicus GLO-30** (DSM, include in parte la vegetazione: utile nei boschi di montagna);
  TINITALY 10 m (INGV) come upgrade se le valli strette lo richiedono. Cache locale delle tile.
- Profilo con curvatura terrestre (k=4/3), clearance prima zona di Fresnel (target ≥60%).
- Path loss **ITM/Longley-Rice** (`itmlogic`), più modello di confronto a lame (Deygout) per i link diffrattivi.
- Classificazione: LOS pulito / LOS con Fresnel parziale / diffrattivo (= **bassa confidenza**:
  ITM in montagna è inaffidabile proprio lì).
- Link budget: TX 22 dBm, guadagni antenna, perdite cavo/connettori (default 1 dB per lato), sensibilità.
  Soglia **margine ≥10 dB** (neve/ghiaccio su antenne, fading, invecchiamento).
- **Gate di taratura** contro link reali misurati:
  - vicini + SNR del repeater Mirano (admin remoto via meshcli, vedi memoria repeater Mirano)
  - percorsi/SNR visti da meshcore-bot (`~/docker/meshcore-bot`)
  - trace dal repeater Mirano verso Cesen / un nodo bellunese
  - Attenzione al bias: si misurano quasi solo link che esistono; il "non si sentono" va verificato apposta.
  - Criterio: il modello prevede correttamente link/no-link sulla stragrande maggioranza dei casi
    misurati, errore SNR riportato. Se non passa → si corregge il modello (altezze, clutter, k) qui.

### Fase 2 — Siti candidati, accessibilità, ricerca della catena
**Candidati**
- repeater esistenti (costo ~0, penalità crescente se dormienti);
- OSM: `natural=peak`, `tourism=alpine_hut|wilderness_hut`, malghe (`building=farm`/`alp`), bivacchi,
  `man_made=mast|tower|communications_tower` (infrastruttura e permessi più facili);
- opzionale: punti di cresta/massimi locali dal DEM entro un corridoio attorno al buco.

**Accessibilità (criterio di primo livello)** — punteggio per sito:
- tempo di accesso a piedi dal punto più vicino raggiungibile in auto (OSM `highway` carrabile, rispettando
  `access`/`motor_vehicle`), calcolato sui sentieri OSM con funzione di Tobler sul DEM (dislivello conta);
- difficoltà: `sac_scale` ≤ `mountain_hiking` (T2) di default, esclusi `via_ferrata` e alpinistici;
- accesso **invernale**: bonus per impianti (`aerialway`) e rifugi aperti d'inverno; malus per strade chiuse
  d'inverno / zone valanghive se ricavabili;
- bonus forte per strutture con gestore (rifugio, malga, traliccio) dove chiedere ospitalità;
- vincoli configurabili: es. max 1h30 a piedi, max 600 m D+.

**Altri filtri**: aree protette (Parco Naz. Dolomiti Bellunesi, Natura 2000) come penalità, non esclusione.

**Ricerca**
- grafo: nodi = endpoint + esistenti + candidati; archi = link sopra soglia (peso = 1/margine, confidenza);
- obiettivo lessicografico: (1) min # nodi nuovi, (2) max margine del link peggiore,
  (3) max accessibilità dei nuovi, (4) min dipendenza da nodi dormienti;
- **k alternative** (il sito migliore potrebbe non essere ottenibile);
- calcolo link lazy + cache (non tutte le coppie: corridoio + raggio max ~150 km).
- **Gate**: sul caso Mirano→Thule le catene proposte devono avere senso alla lettura della carta.

### Fase 3 — Verifica solare dei nodi nuovi
- PVGIS `SHScalc` (off-grid, orizzonte da DEM: verificato funzionante) per ogni sito nuovo:
  pannello 5 W, batteria ~49.6 Wh, cutoff, consumo giornaliero → % giorni batteria piena/vuota per mese.
- Consumo repeater: dalle misure Seeed (xlsx) o default prudente ~1 Wh/giorno.
- **Vincolo carica 0 °C**: PVGIS non lo modella → con la TMY oraria PVGIS (irraggiamento + T2m) stimare la quota
  di energia solare che arriva con T < 0 °C (persa per le 18650 Li-ion), e rifare il bilancio.
  Se è alta: LiFePO4 non risolve (anche lei ≥0 °C); opzioni LTO (carica fino a −30 °C), riscaldatore,
  box che si scalda al sole, sovradimensionare batteria/pannello.
- Note manuali: neve sul pannello (montaggio verticale/ripido rivolto a sud), orizzonte reale vs DEM.
- Criterio: 0% giorni a batteria vuota in dic/gen dopo la correzione temperatura.

### Fase 4 — Output
- Report HTML con mappa Leaflet: catena scelta + alternative, nodi esistenti per freschezza,
  profilo di ogni salto (terreno, Fresnel, margine, confidenza), scheda di ogni sito nuovo
  (accesso: tempo/dislivello/difficoltà/inverno; solare: tabella mensile).
- Export CSV/GeoJSON e righe di configurazione per i nodi nuovi.

---

## Rischi
- Predizione dei link diffrattivi poco affidabile → gate di taratura obbligatorio, confidenza esplicita.
- Nodi esistenti con posizione/altezza incerta o che spariscono → segnalare catene che ne dipendono.
- Permessi sui siti in quota (proprietari, Regole, Parco) → lo strumento può solo preferire siti con
  gestore/infrastruttura; la trattativa resta manuale.
- Carica sotto zero delle 18650 in inverno → Fase 3 dedicata.

## Passo pratico subito (senza sviluppo)
Dal repeater Mirano: trace verso `QDP RPT 1 Cesen TV` e verso un nodo bellunese
(es. `IT-VEN-Belluno VIGr2 LR`). Se passa, metà del percorso è dimostrata e il buco è più a nord.
Verificare anche se `Repeatercoda` (vicino a Thule) è ancora vivo.

## Misure 2026-11-23 (passo pratico eseguito)

Accesso radio: il companion WiFi 192.168.20.238 non esiste più. Si usa l'Heltec V4 del meshcore-bot
(fermando il bot qualche minuto) con un container temporaneo `mcli-tmp` (meshcore-cli in python:3.12-slim),
`--device /dev/ttyACM0` (il path by-id contiene `:` e docker lo rifiuta).

**Catena Mirano → Belluno: ESISTE ed è usata.** Advert di MEANO_OSSERVATORE ricevuto dal bot con path
`7f→22→10→02` = Sommaval_BL (46.155,12.148) → Sospirolo-L (46.137,12.085) → APOLLO 26 (45.942,12.028, zona Cesen)
→ Mirano. Anche Cesen (`cfa4`) inoltra direttamente a Mirano.

**Vicini di Mirano** (`rn Mirano`, SNR in ricezione a Mirano) → `data/measured_links_2026-11-23.csv`.
Notevoli: APOLLO 26 51 km +6.5 dB, Argo 73 km +5.0, Cesen 50 km −1.0, Dioniso 73 km −10.25,
IT-FVG-PN-PALA 105 km −7.5, IT-EMR-BO Corazzata 130 km −7.0. → primo set di taratura per la Fase 1
(solo link esistenti: mancano esempi negativi).

**Trace**: `trace 02` (Mirano a/r) ok, +12.0/+12.25 dB. Trace oltre Mirano (verso Cesen, APOLLO,
catena Belluno; hash 1 e 2 byte) → **timeout**. Causa non chiarita: possibile asimmetria (Mirano TX 18 dBm
non sentito dai nodi in quota), firmware dei repeater remoti, o ambiguità hash. Da indagare; implica che
il planner deve ragionare per **direzione** del link (TX diversi ai due capi).

**Nodi a nord di Belluno**: nessuno dei tre (Repeatercoda, Federico Repeater 01, NiK-BL-Repeater) è tra i vicini
di Mirano né nel DB del bot (13 h di dati). Lo stato "dormiente" sulla mappa può voler dire solo "non osservato":
in Val Fiorentina/Zoldo potrebbero mancare nodi che caricano dati sulla mappa.
⇒ Il buco da chiudere è **Valbelluna (Sommaval/Sospirolo) → Agordino/Zoldo → Thule**, ~30–35 km tra le Dolomiti.

## Fase 1 — stato (2026-11-23): motore fatto, taratura preliminare superata con riserva

Codice: `mcplan/dem.py` (Copernicus GLO-30 da AWS open data, cache `cache/dem/`), `mcplan/link.py`
(profilo, Fresnel con k=4/3, Bullington P.526 + ITM `itmlogic`, link budget nei due versi),
`mcplan/nodes.py` (mappa MeshCore, cache 24 h), `mcplan/observed.py` (archi dal DB del bot),
`mcplan/calibrate.py`, `tests/test_link.py`. Venv in `.venv` (numpy, rasterio, itmlogic, pytest).

Uso:
```
.venv/bin/python -m mcplan.link LAT1 LON1 LAT2 LON2 [--h1 M --h2 M] [--json]
.venv/bin/python -m mcplan.calibrate            # SNR misurati (vicini di Mirano)
.venv/bin/python -m mcplan.calibrate --edges    # esistenza link osservati dal bot
.venv/bin/python -m pytest -q tests
```

Scelte di modello emerse dalla taratura:
- **Clutter agli estremi** (`clutter_r_m=60`): antenna sopra il massimo DSM entro 60 m, profilo ignorato
  entro 60 m dai capi. Senza, i link lunghi risultavano ostruiti da alberi/edifici a <100 m dal nodo remoto
  (posizioni dichiarate imprecise): Argo −27 → +17 dB.
- **Bullington = modello primario.** ITM coincide in LOS, ma in ombra profonda dà valori estremi
  (−62/−77 dB) poco credibili; resta come diagnostica.
- **Perdita di sistema empirica 15 dB** (`Radio.system_loss_db`): i link LOS puliti verso Mirano
  sono misurati 5–22 dB sotto la previsione (TX/antenne ignote, rumore urbano a Mirano).
- **Verdetto** su margine corretto: ≥10 dB `reliable`, 0–10 `marginal`, <0 `no`.

Risultati (`data/calibration_*_2026-11-23.txt`):
- SNR assoluti a Mirano: dev.std ~12 dB, non spiegabile dal terreno — stessi siti con hardware diverso
  differiscono di 11–15 dB (3QFH vs 3QFH_G3, Argo vs Dioniso). L'SNR assoluto non è prevedibile
  senza conoscere l'hardware remoto: il planner ragiona per **fattibilità con margine**, non per SNR.
- Esistenza link (25 archi univoci dal bot, hash ≥2 byte): **17 reliable, 6 marginal, 2 no**.
  I 2 "no" sono visti 1–2 volte: S.Gallo→Mirano dietro il Montello (basta spostare S.Gallo di
  <1 km sul colle a 410 m per renderlo quasi LOS → errore di posizione), Amon Ra–IU4AZC (−0.8, al limite).
  Visti anche archi a 140–260 km (scartati >150 km): collisioni di hash o propagazione anomala
  (inversioni invernali in pianura) — **mai pianificare su questi**.

Limiti ancora aperti (gate superato "con riserva"):
- **Mancano i negativi**: tutti i dati sono link esistenti. TODO: dopo ~1 settimana di dati del bot,
  coppie di repeater attivi entro 60 km mai osservati adiacenti = negativi deboli → verificare che il
  modello non dia "reliable" a link che non esistono.
- Nessun dato di taratura in **Dolomiti** (valli strette): i dati sono pianura↔Prealpi. Il primo link
  pianificato in montagna andrà verificato sul campo prima di comprare il resto.
- Posizioni dei nodi esistenti incerte: valutare in Fase 2 un raggio di tolleranza di posizione.

### 2026-12-06: negativi deboli dal bot (riserva della Fase 1)
Codice: `mcplan/negatives.py`. Uso: `.venv/bin/python -m mcplan.negatives [--h 3 --max-km 60 --out F --csv F]`
(~80 s). Ricostruisce gli archi dai percorsi degli advert (hash ≥2 byte, risolti solo se univoci) anche
per il salto origine → primo ripetitore. Coppie di repeater "ben osservati" (≥5 percorsi in ≥3 giorni)
entro 60 km mai adiacenti = negativi **deboli**: per la deduplicazione del flood un repeater inoltra
solo la prima copia, quindi un link funzionante può restare invisibile. Si misura quindi la
**discriminazione** (la frazione osservata deve crescere col margine), non un tasso di falsi positivi.

Risultati (`data/calibration_negatives_2026-12-06.txt`, coppie in `data/observed_pairs_2026-12-06.csv`):
- 1624 coppie, 346 osservate. Frazione osservata per margine: <0 dB 6%, 0–10 22%, 10–20 42%,
  20–30 54%, ≥30 77%. Per classe: clear 65%, partial 41%, obstructed 11%.
- AUC del margine 0,83 (0,85 senza S.Gallo, **0,90 con entrambi i nodi tra Prealpi e Dolomiti**).
  Insensibile all'altezza ipotizzata (3 m o 8 m: 0,83).
- "reliable" mai visti: 50% (62% in montagna). È solo un limite superiore: anche sopra 30 dB un quarto
  delle coppie non compare mai adiacente. I falsi positivi veri si misurano solo sul campo.
- Falsi negativi forti (osservati ma <0 dB): 54/346. S.Gallo da solo ne fa 15 (posizione, già noto);
  poi Valmorel, Galileo, Meano, Cesen (Cesen–Sommaval −20 dB ma visto 5 volte, mentre APOLLO 26 a 1 km
  dà +3,4: posizione o altezza dichiarata di Cesen probabilmente sbagliata).
- **Il modello è pessimista sulle tratte diffrattive prealpine**: APOLLO 26–Sospirolo +1,3 dB (visto 60
  volte), APOLLO–Sommaval +3,4 (39), APOLLO–Feltre +4,1 (34). Errore conservativo: fa perdere opzioni,
  non propone catene false. Le tratte della catena Santa Fosca sono invece LOS/Fresnel liberi.
- Scoperto un bug di Fase 0: `last_advert` è l'orologio del nodo. 40 repeater su 146 nell'area hanno
  RTC al 2024/1970 e risultano "dead" pur essendo attivi (`updated_date` della mappa recente e visti dal
  bot), compreso `IT-VEN-Sospirolo-L`.
- Correzione: `nodes.last_heard()` usa `updated_date` (ricezione lato server) e ricade su `last_advert`
  solo se manca. Backbone Santa Fosca da 28 a 34 repeater. Con la regola vecchia la prima catena si
  agganciava a `IT-VEN-BL Tambre` invece che a Sospirolo, con lo stesso link peggiore (18,0 dB
  Col Mat → traliccio Fertazza). Prima catena ora: Sospirolo → Col Mat → traliccio Fertazza → Thule;
  discreta invariata (APOLLO 26 → Col Mat → Monte Pore → Thule, 16,6 dB).
- Spareggio (`search.chain_score`): a parità di chiavi, catene confrontate sugli altri margini dal più
  debole in su. Le catene che condividono il collo di bottiglia Col Mat → Fertazza ora partono da
  `IT-VEN-BL Tambre` (10 km, 29,2 dB verso Col Mat) invece che da Sospirolo (23 km, 21,9 dB); idem la
  discreta (Tambre invece di APOLLO 26). Riserva: Tambre è collegato alla rete (advert visti via
  Conan_BL, Meano, Lamon) ma compare in soli 4 percorsi in 13 giorni, contro 60 di Sospirolo; la
  deduplicazione per insieme di relay nasconde l'alternativa Sospirolo dalla lista.
- Evidenza dell'aggancio (`search.anchor_evidence`): prima dello spareggio sui margini, il repeater
  d'aggancio ben osservato dal bot (≥5 percorsi in ≥3 giorni, come in `mcplan.negatives`) batte quello
  visto di rado, che batte quello mai visto. Fra due ben osservati decide il margine. Ogni catena
  conserva fino a 3 agganci alternativi per gli stessi siti nuovi (testo e report). Risultato: prima
  catena **Sommaval_BL → Col Mat → traliccio Fertazza → Thule** (49 percorsi, 24,2 dB verso Col Mat;
  link peggiore 18,0 dB), alternative Sospirolo (54 percorsi, 21,9 dB) e Meano; discreta
  Sommaval → Col Mat → Monte Pore → Thule (16,6 dB). Tambre (4 percorsi) non è più fra i primi.
  Report ripubblicati il 2026-12-06.

### 2026-12-06: trasmettitori vicini e rischio di sordità
Segnalazione di radioamatori: i tralicci broadcast/telefonia irradiano centinaia di W o kW a poche decine
di MHz da 869 (LTE 800 791–821, GSM/LTE 900 925–960, DVB-T fino a 694, FM). Le schede LoRa non hanno
preselettore: a decine di metri il bloccaggio può costare decine di dB e far perdere proprio i link
deboli e lunghi. Ordine di grandezza: 1 kW ERP a 50 m nel fascio ≈ −3 dBm all'antenna.
- `mcplan/rf.py`: tralicci OSM classificati da `communication:*` (alta potenza: TV, radio, telefonia;
  basso rischio: solo ponti radio; sconosciuto) + voci manuali in `config/transmitters.toml`.
  Raggi di rischio 300 m (alta), 150 m (sconosciuto), 50 m se `hardware.p1pro.rx_filter = true`.
- Penalità di default (`ChainScore.rf_risk`, dopo i salti previsti e prima del tempo a piedi e del
  margine); `[rf].exclude = true` scarta i siti. Avviso nel testo, nella scheda del sito e sulla catena.
  I tralicci non sono più preferiti ai rifugi nella deduplicazione dei siti.
- Traliccio Cima Fertazza: OSM dice solo "communication". Foto dell'8 marzo 2026: traliccio di
  telefonia mobile (pannelli settoriali in cima e lungo il fusto) con decine di ponti radio, più due pali
  VHF/UHF entro ~60 m → registrato come alta potenza. Ristoro Belvedere (192 m) è dentro il raggio.
  Bande e potenze restano ignote: le mappe delle celle degli operatori possono dire quali bande servono.
- Nuova prima catena, uguale nei due scenari: **Sommaval_BL → Col Mat → Monte Pore → Thule**,
  link peggiore 16,6 dB. La catena via traliccio Fertazza (18,0 dB) scende al 4° posto con avviso.
- Dati del bot: l'unico repeater MeshCore a ridosso di un traliccio TV mappato (Gabonzo, 25 m) non è
  sordo: sente nodi fino a 32 km, anche un link previsto a 11,5 dB. Un caso solo, forse un ripetitore TV
  di bassa potenza: non smentisce il rischio per i grandi siti.

### 2026-12-06: siti discreti come prima scelta
Decisione: preferire cime e dossi senza strutture. Installare su un traliccio esistente richiede un
contratto privato con il proprietario (tower company, gestore impianti): l'ospitalità è pensata per
gli operatori, con canone, progetto, verifiche e lavori in quota fatti da personale abilitato. In più
c'è il rischio di sordità.
- `search.discreet_issues`: stessi criteri della modalità discreta (tipo cima/dosso, ≥300 m da
  strutture, fuori dalle aree protette). `[discreet].prefer` (default true, anche nella web app) conta
  i siti non discreti come chiave di graduatoria dopo il rischio RF; `[discreet].enabled` resta il filtro
  rigido. Lo scenario normale genera ora anche i dossi dal DSM.
- Scenario normale ora: 1° Sommaval → Col Mat → Monte Pore → Thule (16,6 dB), 2°–3° via Eagle e
  Monte Mondeval, 4° la catena via traliccio Fertazza (18,0 dB) come ripiego. Monte Pore e Monte
  Mondeval hanno la croce di vetta: nodo qualche decina di metri sotto, fuori vista.
- Iter amministrativo (ricerca web, da verificare con il Comune; non è consulenza legale):
  - radio: 869,4–869,65 MHz è di libero uso per apparati a corto raggio (art. 105 Codice comunicazioni
    elettroniche); secondo gli ispettorati MIMIT nessun adempimento per il possessore;
  - paesaggio: sopra 1600 m nelle Alpi le montagne sono aree tutelate per legge (art. 142 c. 1 lett. d
    D.Lgs. 42/2004), quindi Col Mat e Monte Pore richiedono l'autorizzazione paesaggistica salvo
    esoneri del DPR 31/2017. L'esonero per le antenne (All. A, A.5) riguarda gli edifici; per un palo
    removibile chiedere all'ufficio paesaggio se basta la procedura semplificata (All. B);
  - consenso del proprietario del terreno (Comune, Regole, privati), eventuale incidenza Natura 2000
    e area Dolomiti UNESCO;
  - un rifugio che accetta un'antenna sull'edificio, in posizione poco visibile, potrebbe essere la
    strada più semplice (proprietario + forse esonero A.5): buon ripiego se lontano dai tralicci.

### 2026-12-06: report più leggibile (intestazione, mappa, robustezza)

Revisione del report sezione per sezione (lettori: autore e amici radioamatori, il gergo tecnico resta).

- Intestazione: frase d'apertura con la conclusione (nodi nuovi, aggancio, tratta più lunga da provare);
  tre cifre utili (repeater nuovi, salto più debole con soglia, cammino più lungo) al posto dei
  conteggi di calcolo.
- Mappa: rilievo allargato in orizzontale, inquadratura sulla catena selezionata, etichette dal lato
  opposto alla catena, repeater esistenti più piccoli con nome al passaggio del mouse; legenda raggruppata.
- Robustezza: un'unica tabella "Quanto è solida la catena N" sotto le tratte (caso peggiore, nominale,
  favorevole, antenne 4 e 6 dBi); i parametri radio in una sezione chiusa.
- **Soglia del caso peggiore da 10 a 0 dB**: lo scenario pessimistico somma già k = 1, antenne −1 m,
  +3 dB di perdite e la posizione peggiore; chiedergli anche i 10 dB di riserva del nominale marcava
  "sperimentale" ogni catena. Ora basta che il link chiuda. Non cambia l'ordine delle catene (la
  robustezza è solo nel report): sulle 4 catene Santa Fosca il caso peggiore resta positivo
  (catena 1: 3.3 dB), quindi tutte "reggono anche nel caso peggiore".
- Catene: criteri d'ordine in una lista apribile, sulle schede solo il salto più debole (colorato
  per esito) e gli avvisi; aggancio in una riga con gli agganci alternativi in tabella; dettagli
  radio di ogni tratta spostati in "Dettagli radio e provenienza degli input".
- Siti: accesso in una frase (con la distanza dall'impianto di risalita, utile per salire d'estate);
  per ogni soluzione di batteria una riga "N h/anno spento, da X a Y", ordinate dalla migliore; tabella
  delle ore spento limitata ai mesi in cui almeno una soluzione si spegne (prima i 12 mesi non stavano
  nella scheda e novembre-dicembre restavano nascosti dallo scorrimento); temperatura e produzione in
  una sezione chiusa.
- Note finali rinominate "Ipotesi e limiti" (margine, taratura, accesso, rete esistente, batterie);
  definizione del margine apribile accanto alla cifra in testa; le opzioni con box isolato portano un
  asterisco perché il riscaldamento al sole è stimato, non misurato.

## Fase 2 — stato (2026-11-23): fatta, primo risultato sul caso Santa Fosca

Codice: `mcplan/osm.py` (Overpass + cache 30 gg), `mcplan/access.py` (rete OSM, Dijkstra multi-sorgente da
strade carrozzabili, Tobler sul DSM, fuori-sentiero 1.5 km/h + 300 m/h di salita; esclusi via ferrata e
sac_scale > T2), `mcplan/candidates.py` (cime, rifugi, bivacchi, ripari, tralicci telecom, stazioni impianti;
dedup 120 m; aree protette con shapely), `mcplan/search.py`, `config/scenario_santa_fosca.toml`.
Tile DEM convertite in `.npy` mappate in memoria (RAM di mussu2: 4 worker condividono la page cache).

Uso: `.venv/bin/python -m mcplan.search config/scenario_santa_fosca.toml [--top N]` → `out/*.txt`, `out/*.geojson`

Per pianificare tra due punti, aggiungere una sezione `[source]` al TOML con gli stessi campi
obbligatori di `[target]`: `name`, `lat`, `lon`, `h_agl` e `hardware`. Ogni punto può
indicare un profilo hardware distinto e un proprio `sector_deg`. Impostare `[gap].bbox` per
includere i siti intermedi da valutare. La ricerca parte dalle coordinate indicate e può
riutilizzare repeater esistenti nell'area come intermedi. Il limite attuale è di due intermedi.
Nella web app la stessa modalità si seleziona con **Partenza → Punto sulla mappa**.
(~20 s: 690 siti accessibili, ~18k link).

Risultato:
- Dal terrazzo di Thule (settore 180–360°) solo **13 siti** hanno link; **nessuno** vede direttamente la rete
  esistente ⇒ **servono 2 nodi nuovi**: uno "di valle" sopra Santa Fosca + uno "di tratta lunga".
- Nodo di valle: area **Fertazza/Col Fioret** (2.0–2.8 km, margine ~40 dB): stazione impianto Col Fioret,
  Ristoro Belvedere–Cima Fertazza, e un **traliccio telecom esistente** (46.42416, 12.04347) — tutti a 40–50 min
  a piedi e serviti dagli impianti (accesso invernale, probabile corrente).
- Tratta lunga, migliore con aggancio VERIFICATO: **Sospirolo → Col Mat (46.20889, 12.36964, 1973 m,
  66 min, D+487) → Fertazza**, link peggiore 18 dB. Alternativa: APOLLO 26 → Monte Penna (2172 m, 118 min)
  → Piz de Guda → Thule, 13.6 dB. Con aggancio solo presunto: Eagle repeater → Monte Mondeval;
  Goldrake_BL → Spiz de San Piero.
- `Repeatercoda` (ultimo advert marzo, escluso come "dead") non servirebbe comunque: −2.8 dB verso Thule.

Limiti noti:
- Strade OSM senza divieti taggati contano come carrozzabili (es. Monte Rite risulta a 8 min: in realtà
  strada chiusa/navetta). Rivedere a mano l'accesso dei siti scelti.
- Accesso invernale solo come distanza dagli impianti; chiusure invernali delle strade non modellate.
- Il backbone "presunto" = repeater attivi sulla mappa non osservati nei path del bot.
- Ricerca limitata a ≤2 nodi nuovi e relay "di tratta lunga" agganciati direttamente al backbone.

## Fase 3 — stato (2026-11-23): fatta

Codice: `mcplan/solar.py` — simulazione oraria 2016–2023 (8 inverni): PV da PVGIS `seriescalc`
(SARAH3, orizzonte da DEM, 1 kWp riscalato), temperatura da Open-Meteo archive (ERA5 ridotto alla quota del
sito: la T2m di PVGIS è su griglia ~30 km, troppo calda in vetta). Batteria: carica solo in
[0, 50] °C, capacità derated al freddo, efficienza PV→batteria 0.65, carico default 1 Wh/g.
Temperatura batteria = aria + k_sun·G/1000, filtrata con costante tau_h. Cache in `cache/solar/`.

Uso: `.venv/bin/python -m mcplan.solar NOME LAT LON [--k-sun 25 --tau-h 8 --charge-min-c -20 ...]`;
confronto varianti: `solar.compare(...)` → `out/solar_santa_fosca.txt`.

Risultato chiave: **l'energia non manca, manca la temperatura.** Con pannello 5 W a 70° sud arrivano
8–12 Wh/g anche a dicembre (carico ~1 Wh/g), ma a ~2000 m il blocco di carica sotto 0 °C butta via il
90–98% della produzione di dic–feb se la batteria sta all'aria.

| sito | A P1-Pro nudo | B box isolato al sole | C LTO autocostruito | D = B + 0.6 Wh/g |
|---|---|---|---|---|
| Col Mat (tratta lunga, 1973 m) | 1108 h/anno off | 85 h | 0 | 17 h |
| Traliccio Fertazza (valle) | 329 h | 0 | 0 | 0 |
| Col Fioret impianto (valle) | 268 h | 0 | 0 | 0 |
| Monte Penna (alternativa) | 1138 h | 0 | 0 | 0 |
| Thule terrazzo O verticale | 141 h | 142 h | 0 | 0 |

- B dipende da un'ipotesi termica NON verificata (k_sun 25 °C a 1000 W/m², tau 8 h); con k_sun 15/tau 3
  Col Mat fa 55 h/anno off. Da misurare: il P1-Pro riporta la tensione batteria (status del repeater) →
  installare il nodo di valle per primo e guardare l'andamento invernale.
- **Raccomandazione**: nodo di valle (Fertazza/Col Fioret) = P1-Pro in box isolato, scuro, al sole;
  nodo di tratta lunga (Col Mat) = **autocostruito con LTO** (carica fino a −20/−30 °C) o batteria
  riscaldata col surplus PV, perché lì un blackout invernale vuol dire 66 min a piedi nella neve.
- Thule: terrazzo ovest in conca = 1.6 Wh/g a dicembre, la coibentazione non aiuta (poco sole):
  alimentare da rete/USB dell'appartamento se possibile, altrimenti LTO.
- Non modellati: neve/galaverna su pannello e antenna (tilt 70–90° aiuta), albedo della neve
  (favorevole su pannelli ripidi), degrado delle celle.

## Fase 4 — stato (2026-11-23): fatta

Codice: `mcplan/report.py` + `mcplan/report_template.html`. Pagina unica autosufficiente (~0.8 MB):
rilievo ombreggiato in Web Mercator generato dal DSM Copernicus (JPEG data URI, niente tile esterne),
Leaflet 1.9.4 da cdnjs con CSS incorporato (`cache/web/`), catene cliccabili, profilo SVG di ogni tratta
(terreno con curvatura, linea di vista, 1ª zona di Fresnel), schede dei siti nuovi con accesso e tabella
solare mensile per le 4 varianti, scheda Thule.

Uso: `.venv/bin/python -m mcplan.report config/scenario_santa_fosca.toml` → `out/scenario_santa_fosca.html`
(~70 s; ricalcola la ricerca, i dati solari sono in cache).
Pubblicato come artifact privato: https://claude.ai/artifact/SYQy1Y5AD9RQckAyZ3xcjQ (ripubblicare lo stesso
file per aggiornarlo).

Prossimi passi possibili:
- negativi deboli dal bot dopo ~1 settimana (chiudere la riserva di Fase 1);
- prova sul campo quando i siti torneranno accessibili: nodo portatile a Fertazza ↔ Thule, poi Col Mat ↔ Fertazza;
- verificare a mano accesso reale (strade chiuse) e permessi di Col Mat e del traliccio di Fertazza.

## Modalità "discreta" (2026-11-23)

Scenario `config/scenario_santa_fosca_discreto.toml`, sezione `[discreet]`: solo `peak` e `dem_point`
(dossi/spalle senza nome = massimi locali del DSM su 900 m con ≥40 m di rilievo), esclusi parchi/aree
protette mappate in OSM, ≥300 m da rifugi/impianti/tralicci/bivacchi, flag croce di vetta (cima frequentata).
Nuovo `mcplan/landcover.py` (ESA WorldCover 10 m via COG remoto, cache `cache/landcover/`):
`max_tree_frac = 0.3` scarta i siti nel bosco (antenna sotto le chiome) — applicato anche allo scenario
normale, dove ha tolto Col Fioret.

Risultato: **APOLLO 26 (verificato) → Col Mat → Monte Pore (2397 m, 63 min) → Thule**, link peggiore 16.6 dB.
Monte Pore sostituisce Fertazza come nodo di valle; ha croce di vetta → metterlo sotto la cima, fuori vista.
Solare Monte Pore: 1255 h off col P1-Pro nudo, 1 h in box isolato, 0 con LTO.
Report: https://claude.ai/artifact/NJPTyH8DYWceitxr4QpRdy

Limiti: le aree Natura 2000 in OSM sono incomplete → verificare sul geoportale regionale; "nessuna
struttura" non vuol dire terreno senza proprietario (Comune, Regole, privati).

## Web app (2026-11-23): versione minima, solo per uso personale in LAN

- `mcplan/webapp.py` (FastAPI) + `mcplan/web/index.html` (Leaflet + OpenTopoMap): clic sul punto da
  collegare, parametri (antenna, settore, raggio di ricerca, tempo a piedi, difficoltà T1–T3, 1–2 nodi
  nuovi, modalità discreta) → calcolo in coda (uno alla volta) → report `/r/<id>` = stesso template
  dell'artifact. Storico persistente in `out/jobs/<id>/` (params, config, log, state, report).
- La configurazione si genera dai parametri (`make_cfg`): zona di ricerca = cerchio di raggio R attorno al
  punto, agganciata a una griglia di 0.05° per riusare la cache; backbone = repeater attivi in un riquadro
  allargato verso sud; aggancio "verificato" = lista di default + nodi visti negli archi del bot.
- Rete sentieri OSM scaricata a riquadri fissi da 0.25° (cache 30 gg): una zona nuova costa ~1 min per
  riquadro (Overpass è lento), le zone vicine riusano i riquadri.
- Docker: `~/docker/meshcore-planner/docker-compose.yaml`, build da `~/meshcore-planner`, porta 8099,
  mem_limit 2g, volumi `cache/`, `out/` e DB del meshcore-bot (letto con mode=ro).
- Il pool di processi usa `spawn` (fork da un thread del server può bloccarsi).
- Gotcha sviluppo: non usare `pkill -f "uvicorn mcplan..."` dalla shell di Claude, il pattern
  matcha la shell stessa; usare `ps | grep "[.]venv/bin/uvicorn"`.

### 2026-11-24: messa in servizio + connettività del backbone
- Container avviato (`docker compose up -d --build` in `~/docker/meshcore-planner`). Il Dockerfile
  installa `libexpat1`, richiesta dal wheel di rasterio e assente in python:slim. Job Thule: ~4.5 min
  a cache fredda, ~50 s con solare in cache, picco ~800 MB.
- **Bug trovato al primo job**: il riquadro allargato della web app (fino a 46.95 N) includeva il cluster
  Pusteria/Alto Adige, e la ricerca trattava *ogni* repeater attivo come già collegato alla rete. Risultato
  falso: 1 nodo nuovo agganciato a `IT-BZ-Bruneck-Sambock`, ma nessun arco osservato supera 46.3 N.
- Fix: `search.connected_backbone` = BFS dai nodi verificati (lista + archi del bot) su archi osservati +
  link previsti (verdetto ≠ "no"); i non raggiungibili vengono scartati e scritti nel log (`backbone.require_connected`,
  default true). Sul caso Thule: 95 → 49 nodi (via Alto Adige, Austria, 2 vicentini isolati), +4 s;
  risultato di nuovo Sospirolo → Col Mat → Fertazza (18.1 dB, verificato), coerente con la CLI.
- Limite: un collegamento "previsto" fra due repeater esistenti resta un'ipotesi (hardware/altezze ignoti).
- Report: `info["reach"]` = {how: proven|observed|predicted, src (lista/bot), via, km, margin, depth};
  `search.run` restituisce anche gli scartati (`data["isolated"]`). Nel report: popup di ogni repeater con
  il percorso fino ai verificati (tratteggiato blu sulla mappa all'apertura), riquadro "Aggancio alla rete"
  sopra le tratte della catena selezionata, pill "aggancio presunto · N salti previsti", scartati in grigio
  tratteggiato. Verifica visiva: chrome-headless-shell di Playwright in `~/.cache/ms-playwright/`
  (`--dump-dom` / `--screenshot` su una copia del report con uno script iniettato).
- Artifact SYQy1… e NJPTy… rigenerati e ripubblicati il 24/11 (con aggancio alla rete). Catene invariate;
  scenari CLI: 30 repeater collegati, escluso solo `QDP 12 RPT BB TV`.

### 2026-12-06: job Falcade ucciso per memoria (OOM)
- Job web "Falcade" (46.360 N, 11.879 E, raggio 30 km) interrotto dopo ~2 min: il kernel ha ucciso
  uvicorn al limite di 2 GB del container (anon-rss 2.09 GB, exit 137), Docker l'ha riavviato e il job è
  finito in "interrotto da un riavvio del servizio".
- Causa: `access.build` univa i 15 riquadri sentieri (2.55 M elementi, 2.1 M nodi: Dolomiti fitte) in
  un'unica lista di dict Python prima di costruire il grafo. Picco della sola fase: 2.63 GB.
- Fix: `osm.ways_tiles` restituisce un riquadro alla volta, `access._parse_network` lo riduce subito ad
  array numpy (dedup fra riquadri con lo stesso ordine di prima apparizione); id→indice con
  `searchsorted` invece di un dict; grafo liberato prima di KD-tree e pickle, scritto in streaming.
  Picco della fase 2.63 GB → 0.84 GB; modello di accessibilità identico bit per bit (lat, lon, z,
  minuti, dislivello) al codice precedente.
- Job completo in locale: picco processo + worker 1.53 GB a cache fredda, 1.3 GB con accessibilità in
  cache (fase link). Risultato: 2 nuovi nodi, GODZILLA Test → Col della Boia → Cima Venegiotta →
  Falcade, peggiore 20.6 dB.

### 2026-12-06: versione del motore di calcolo
- `ENGINE_VERSION` in `mcplan/__init__.py`, partenza da **1.0**, cioè il motore com'è oggi.
  Compare nell'intestazione del report, nella prima riga dell'output testuale della CLI e nella web
  app. Ogni job la salva in `state.json` all'avvio; l'elenco dei calcoli segnala quelli fatti con un
  motore diverso (o "precedenti alla 1.0", senza versione), da ricalcolare con "Riusa parametri".
- Si incrementa solo per modifiche che possono cambiare le catene (regola in CLAUDE.md), con una riga
  nella tabella "Versioni del motore" del README: serve a capire se un suggerimento implementato ha
  cambiato il motore sotto ai report già condivisi.

### 2026-12-06: verificato dal bot solo con osservazioni regolari (motore 1.1)
- Job web Santa Fosca (riquadro fino a 46,9 N): 1° catena con 1 nodo nuovo agganciato a
  `IT-BZ-Bruneck-Sambock`, "verificato". Il bot non ha mai ricevuto un suo advert (0 percorsi): era
  bastata una sola coppia di hop Sambock → Kaltern vista il 2026-12-01, dentro un pacchetto arrivato a
  Mirano via Madrutta → Monte Gaggia → MastroPiccolo (Parma, 146 km) → Reggio2 → Corazzata BO.
  Ogni nodo presente in una coppia osservata diventava un seme della BFS di `connected_backbone`, e
  così l'isola altoatesina rientrava nonostante la correzione del 2026-11-24.
- Dati del bot 2026-11-23 → 12-06: advert ricevuti da 286 repeater, fino a Roma e alla Liguria (6–8 hop,
  di solito 1 advert in 13 giorni); **nessuno** dall'Alto Adige.
- Fix: seme "bot" solo se `well_observed` (stesse soglie di `negatives`: ≥ 5 percorsi di advert in ≥ 3
  giorni), la stessa usata da `anchor_evidence`. Gli archi osservati restano validi per la BFS.
- Confronto: scenari CLI Santa Fosca (normale e discreto) identici. Job web: backbone collegato 89 → 57,
  scartati 10 → 42 (tutto l'Alto Adige); 1° catena ora Sommaval → Col Mat → Monte Pore → Thule, 2 nodi
  nuovi, 16,6 dB, aggancio visto dal bot in 50 percorsi; 2°–3° via Eagle repeater (15,5 dB).

### 2026-12-06: primo campione di taratura dall'analyzer MeshCore Italia
- Fonti nuove esaminate: live map (https://livemapnew.meshcoreitalia.it, meshcore-mqtt-live-map: archi
  osservati da ~90 osservatori MQTT, peer a 24 h, nessun SNR) e analyzer (https://analyzer.meshcoreitalia.it,
  CoreScope: 439 osservatori, ~500k pacchetti/giorno, RSSI/SNR per ricezione, noise floor per
  osservatore, grafo dei vicini con SNR medio). L'API pacchetti conserva solo ~10 minuti.
- Campione di 2 ore (15 scaricamenti): 42 383 ricezioni flood → dopo i filtri (hash >= 2 byte univoci,
  osservatore posizionato e sul preset EU, DEM disponibile, niente segnali sopra lo spazio libero)
  197 tratte, 15 596 ricezioni, 49 osservatori. Riepilogo: `data/calibration_analyzer_2026-12-06.txt`.
- Errori di dati prima che di modello: osservatori a 433 MHz, posizioni dichiarate false (-23 dBm a
  "2,8 km"); 34 tratte su 231 più forti dello spazio libero.
- Risultato (Bullington, tratte previste > -120 dBm, n = 123): modello ottimista di 13,8 dB in mediana
  oltre ai 15 dB di perdita di sistema, dev. std 19 dB, Spearman +0,28 (+0,47 sulle tratte in vista).
  Dipende dalla distanza: -17 dB sotto 10 km (osservatori urbani), -4 dB a 30-60 km (n = 18, dev. std 13).
- Non basta per ritoccare il modello: poche tratte lunghe, posizioni e stazioni non verificate, 2 ore.
  Indica però che sulle tratte brevi in città 15 dB sono pochi, e che il margine "affidabile" di 10 dB
  sulle tratte lunghe potrebbe valere qualche dB in meno.
- Inconveniente: un controllo dei tile ha chiamato `dem._tile_path`, che scarica: +20 tile DEM
  (N37-N47, E07-E15), cache da 1,3 a 2,9 GB. Tenuti per le prossime raccolte su scala nazionale.

### 2026-12-07: la verifica del bot scade dopo 7 giorni di silenzio (motore 1.2)
- Caso: Eagle repeater (46.021, 12.134, a ~2 km da Cima Vallon Scuro), aggancio delle catene 2ª–3ª del
  job web del 2026-12-06. Il bot lo vedeva ogni giorno dal 2026-11-26 e l'ultima volta il 2026-12-01
  15:03; sulla mappa l'ultima ricezione è del 2026-12-03. Con 19 percorsi su 7 giorni restava "ben
  osservato" per sempre: la soglia del motore 1.1 non guardava quanto fossero recenti le osservazioni.
- Fix: `well_observed` richiede anche un'osservazione del bot negli ultimi 7 giorni (`bot_recent_days`
  in `[backbone]`). Vale per i semi verificati e per `anchor_evidence`. La freschezza usa la data più
  recente fra mappa e bot. Il bot è usato anche nelle catene punto-punto (prima solo con il backbone).
  I report segnalano "il bot non lo sente dal …" e il testo aggiunge una riga ATTENZIONE.
- Effetto oggi: repeater ben osservati 113 → 110 (silenziosi: IT-Ven-Monti-Vicenza-Do dal 2026-11-25,
  IT-EMR-MOL2-BO-Rep dal 2026-11-27, IW3HDB RPT Oriago dal 2026-11-28). Eagle scade il 2026-12-08.
  Scenari CLI Santa Fosca (normale e discreto) identici.

### 2026-12-07: un salto solo previsto verso la rete verificata conta come un nodo (motore 2.0)
- Problema (ROADMAP Fase 3): la graduatoria metteva al primo posto il numero di nodi nuovi e i salti
  solo previsti fra aggancio e rete verificata solo come criterio di spareggio. Una catena con 1 nodo
  e aggancio presunto batteva quindi una con 2 nodi e aggancio verificato.
- Regola: un salto solo previsto sotto `predicted_hop_strong_db` (30 dB, sezione `[backbone]`) conta
  come `predicted_hop_cost` nodi nuovi (1): se non funziona serve un nodo per colmarlo. Il primo
  criterio diventa "nodi nuovi + salti deboli"; a parità vince la catena con meno salti deboli, poi
  quella con meno nodi nuovi. I salti previsti sopra 30 dB non costano un nodo ma restano spareggio.
- Soglia di 30 dB dai negativi deboli del bot (`data/calibration_negatives_2026-12-06.txt`): coppie
  viste adiacenti 42% a 10–20 dB, 54% a 20–30, 77% oltre 30. Sono limiti inferiori (deduplicazione del
  flood): da rivedere con la taratura dell'analyzer e le prove sul campo.
- Limite: il percorso verso la rete verificata è quello della BFS di `connected_backbone` (meno salti),
  non quello con meno salti deboli. Un repeater raggiunto con 1 salto previsto può avere anche un
  percorso più lungo di soli link osservati, che la regola non vede.
- Confronto: scenari CLI Santa Fosca (normale e discreto) e job web Santa Fosca del 2026-12-07
  (raggio 30 km) identici. Nessuna catena in classifica usava un aggancio presunto: in quei job
  nessun sito vede insieme il target e il backbone, e l'Alto Adige è escluso dalla 1.1.

### 2026-12-07: ricerca multi-hop con link calcolati su richiesta (motore 2.1)
- `search.find_chains` sostituisce i tre casi fissi (0, 1, 2 relay). Limiti: `max_new_nodes` e
  `max_relays` (nuovo, default nodi nuovi + 1) in `[constraints]`. La graduatoria non cambia.
- Algoritmo: due ricerche a strati, una dagli agganci e una dalla destinazione, sui link sopra il
  margine minimo. Si espande il lato con la frontiera più piccola (link fra quei nodi e tutti i
  relay entro 60 km) finché le due profondità sommano `max_relays`, poi si collegano i nodi raggiunti
  dai due lati. Le coppie che supererebbero i nodi nuovi ammessi non si calcolano. Infine
  un'enumerazione in profondità con limiti inferiori (nodi nuovi e relay mancanti fino alla
  destinazione) elenca tutte le catene valide.
- Errore trovato e corretto durante lo sviluppo: la potatura usava il costo minimo noto al momento
  dell'espansione; un percorso più lungo ma con meno nodi nuovi, scoperto dopo, poteva lasciare non
  calcolato un link necessario (4 casi su 5400 nei grafi casuali). Ora ogni nodo si rispande quando
  uno strato più profondo ne abbassa il costo. Verifica: 15 600 grafi casuali (8–9 relay, fino a 5
  relay e 4 nodi nuovi) identici all'enumerazione completa; il caso che falliva è nei test.
- Confronto: con `max_relays = 2` le catene degli scenari Santa Fosca e del job web del 2026-12-07
  sono identiche alla 2.0 (cambiano solo i percorsi del bot, 50 → 51). Con il default (3 relay)
  anche: senza repeater riutilizzabili utili un terzo relay costerebbe un terzo nodo nuovo.
  Tempi: scenario normale 17 → 20 s, discreto 12 s, job web 26 → 30 s.
- Job web Santa Fosca con più nodi nuovi: 3 nodi → 38 s, 36k link, 1193 catene; 4 nodi → 78 s,
  112k link, 43k catene. Memoria del processo ~900 MB in tutti i casi (DEM e OSM, non i link). Le
  prime catene a 3 nodi (#6–#9, via GODZILLA Test) hanno il salto peggiore a 18,6–23,1 dB contro i
  16,6 della migliore a 2 nodi: alternative più robuste al costo di un nodo in più. Web app portata a 3 nodi al massimo.

### 2026-12-07: alternative Pareto, soluzione ridondata e percorso verso la rete (motore 2.2)
- Percorso verso la rete verificata (limite segnato nella 2.0): `connected_backbone` non usa più la
  BFS per numero di salti. Calcola tutti i link fra repeater del backbone entro 60 km (esclusi quelli
  già osservati dal bot) e cerca con Dijkstra il percorso con meno salti previsti sotto 30 dB, poi
  meno salti previsti, meno salti, salto previsto più debole più solido. L'insieme dei repeater
  collegati non cambia (stessa connettività), cambia solo il percorso registrato in `reach`.
  Costo: scenario CLI 592 link (~1 s), job web 2017 link; tempi totali invariati (17 s e 23 s).
- Alternative (`search.alternatives`), scelte fra tutte le catene trovate e non solo fra quelle che
  la regola di varietà lascia in graduatoria:
  - frontiera di Pareto su nodi nuovi (con i salti deboli come nella graduatoria), siti problematici
    (trasmettitori vicini, non discreti), margine del salto peggiore a dB interi, cammino a scaglioni
    di 15 minuti. Il criterio dei siti problematici serve: senza, la catena #4 via traliccio di
    Fertazza (18,0 dB, rischio RF) dominava la #1 consigliata (16,6 dB) e la frontiera aveva solo lei;
  - margine massimo e accesso più facile, presi dalla frontiera;
  - soluzione ridondata: due catene senza relay in comune (nuovi o riutilizzati), con meno nodi in
    tutto, poi agganci diversi, poi salto peggiore più solido. Ricerca a maschere di bit per livello
    di costo: 2 s su 149 mila catene (4 nodi nuovi); verificata contro la ricerca esaustiva su 400
    insiemi casuali.
- Risultati, scenario Santa Fosca normale: graduatoria identica alla 2.1. Frontiera #1 e #4; margine
  massimo #4. Ridondata #1 + #2 (Sommaval–Col Mat–Monte Pore e Eagle–Monte Mondeval–quota 2492):
  4 nodi nuovi, salto peggiore 15,5 dB, agganci diversi. Discreto: frontiera solo #1, stessa coppia.
- Con 3 nodi nuovi (CLI): margine massimo #5, GODZILLA Test–Col di Luna–quota 2367–Monte Pore,
  19,6 dB contro 16,6 al costo di un nodo. Con 4: frontiera di 5 catene, fino a 22,1 dB.
- Job web Santa Fosca del 2026-12-07: con 2 nodi identico alla 2.1; con 3 nessuna catena cambia posto,
  ma la frontiera aggiunge due catene via Sommaval–Col Mat–Cima di Coldai (18,7 e 18,5 dB) che la
  regola di varietà nascondeva. Nessun aggancio ha cambiato percorso: il beneficio del nuovo
  percorso resta potenziale, su questi dati.
- Limiti: la ridondata non evita guasti di zona (neve, fulmini sulla stessa cresta) né l'aggancio se
  è lo stesso; la resilienza di una singola catena (agganci alternativi) non entra nella frontiera.

### 2026-12-08: collegare due punti attraverso la rete esistente (motore 3.0)

Nuova direzione del progetto (ROADMAP, "Direzione"): dati A e B, dire se la rete esistente li collega
già e, se no, dove mettere il minimo di repeater solari nuovi. Fatto il passo 1.

- Partenza e arrivo possono essere un **repeater della mappa** (`repeater = "<prefisso chiave>"`) o un
  **punto**. Un punto senza hardware è un **companion basso**: 1,5 m sul DSM, 2 dBi, nessun raggio per
  scavalcare tetti e alberi (`COMPANION_HW`). Il repeater di partenza conta come verificato
  ("raggiunto dal tuo nodo").
- Con una partenza esplicita la rete di partenza non è più solo il punto A: sono i repeater attivi
  che A raggiunge (`connected_backbone` con A come unico seme), con link osservati dal bot o previsti
  ≥ 10 dB e **senza limite di salti**. Prima un percorso di soli repeater esistenti contava nei
  `max_relays` (3 con 2 nodi nuovi) e oltre non veniva trovato. I link del companion A non contano
  come salti previsti della rete (ogni catena da A ne ha uno). I repeater che A non raggiunge restano
  relay utilizzabili.
- Un link fra due repeater **visto dal bot** vale anche come salto di catena, con almeno il margine
  minimo, qualunque sia la previsione. Prima valeva solo per costruire la rete verificata.
- **Copertura**: se l'arrivo è già raggiunto da un aggancio senza salti deboli solo previsti (costo 0),
  nessun nodo nuovo può fare meglio e la ricerca dei siti (OSM, la parte lenta) non parte. Il report
  dice "già collegati" in testa. Con salti deboli la ricerca parte comunque e le due cose si
  confrontano nella graduatoria.
- Il solare dell'arrivo si calcola solo se è una stazione propria ("nodo fisso"), non per un companion
  o un repeater della mappa.
- Web app: partenza "rete verificata", "repeater che raggiungo" o "punto (companion)"; arrivo
  "companion basso", "nodo fisso" o "repeater"; i repeater si scelgono cliccandoli. La rete esistente
  si legge in un riquadro attorno ai due capi (±0,3°), più largo della zona dei siti nuovi.
- Scenari Santa Fosca: graduatoria e agganci identici al motore 2.2 sugli stessi dati (verificato
  rilanciando la 2.2 sui dati di oggi; gli agganci alternativi diversi dal file precedente vengono
  dall'aggiornamento di mappa e bot). Ora l'output dice "la rete esistente non raggiunge l'arrivo".
- Prove reali (configurazione della web app):
  - Feltre Repeater → companion a Belluno centro: già collegati in 9 s, aggancio IT-VEN-Conan_BL
    (35,3 dB) raggiunto da Feltre con due link osservati (via APOLLO 26), siti nuovi non cercati.
  - IT-VEN-Sospirolo-L → companion a Thule: non collegati; 40 repeater raggiunti dalla partenza;
    #1 Sommaval–Col Mat–Monte Pore–Thule, 16,6 dB, come nello scenario Santa Fosca anche con il
    companion a 1,5 m invece del P1-Pro sul terrazzo. 73 s.
- Prossimo (passo 2): il grappolo di B e il corridoio fra i due grappoli come zona dei siti nuovi.

### 2026-12-08: la rete dell'arrivo e il corridoio fra le due reti (motore 3.1)

Passo 2 della nuova direzione.

- **Rete dell'arrivo**: i repeater attivi fuori dalla rete di partenza che raggiungono B, con la stessa
  ricerca della rete di partenza (`connected_backbone` con B come seme, percorso in `reach_b`). Le due
  reti sono disgiunte per costruzione: un repeater raggiunto da entrambe vorrebbe dire "già
  collegati". In modalità rete verificata ci entrano anche le isole scartate, se raggiungono B.
- `find_chains` accetta `exits`: una catena può finire su un repeater della rete dell'arrivo, poi
  prosegue sul suo percorso fino a B (tratte esplicite, con profilo nel report). I salti deboli solo
  previsti di quel tratto contano come nodi nuovi (`ChainScore.weak_predicted` somma i due lati); il
  link del companion B non conta. La regola di varietà (al massimo 2 catene per sito) ignora i
  repeater della rete dell'arrivo, spesso uno solo vicino a B.
- Scenari di incertezza e antenne: un salto visto dal bot non viene ricalcolato e passa sempre, come
  nella graduatoria (prima poteva segnare "nel caso peggiore non chiude" su un link reale).
- **Corridoio** (`[gap].auto`, attivo nella web app): la zona dei siti nuovi è il riquadro fra i due
  repeater più vicini delle due reti, allargato del raggio; oltre 1 grado quadrato (l'area del vecchio
  cerchio da 45 km) viene ridotto attorno al centro con un avviso.
- Report: rete dell'arrivo in verde acqua con il percorso verso B nel popup, distanza minima fra le
  reti nel testo e nel messaggio "nessuna catena", pill "uscita presunta" se il tratto finale ha salti
  solo previsti.
- Scenari Santa Fosca: invariati (nessun repeater raggiunge Thule fuori dalla rete verificata).
- Prova reale: IT-VEN-Sospirolo-L → companion a Brunico. La rete altoatesina (3 repeater) raggiunge
  Brunico; reti più vicine fra Sommaval e IW2HGL RPT a 68 km, corridoio ridotto a 1 grado quadrato.
  #1 Eagle repeater → Monte Mondeval → Megón → IT-BZ-Bruneck-Sambock → Brunico, 2 nodi nuovi, 15,5 dB
  (salto peggiore Eagle–Mondeval 48,9 km, che nel caso peggiore non chiude). Tutte e 6 le catene
  finiscono sulla rete dell'arrivo. 293 s con OSM da scaricare, 80 s con la cache; picco 0,8 GB nel
  processo principale.

### 2026-12-08: via le ipotesi venete dalla web app (motore 3.2)

Passo 3 della nuova direzione.

- La modalità "rete verificata" della web app non usa più la lista fissa di 10 repeater veneti né il
  riquadro spostato verso la pianura. `[backbone].auto`: i semi sono i repeater che il bot sente con
  regolarità (più l'eventuale lista), e la rete si legge nel riquadro fra l'arrivo e il verificato più
  vicino, allargato di 0,3°. Oltre 150 km il calcolo si ferma con un messaggio (prima, con un arrivo
  in Norvegia, il riquadro arrivava dal Veneto e il calcolo non finiva).
- Prova: arrivo a Thule in modalità rete verificata, nodo fisso a 3 m con settore 180–360: verificato
  più vicino IT-VEN-Sommaval_BL a 33 km, 38 repeater collegati, #1 Sommaval–Col Mat–Monte Pore–Thule
  16,6 dB, come lo scenario con la lista a mano. 96 s.
- Coordinate della web app: tutta Europa (34–72 N, 25 O–45 E). La mappa si apre sull'ultimo calcolo.
- Il pannello solare verticale a ovest per l'arrivo era il default di ogni calcolo senza partenza (il
  terrazzo di Thule): ora vale solo con `solar_west_wall = true`, dichiarato nei due scenari Santa Fosca.
- Testi del report: la perdita di sistema è "tarata sui link ricevuti da un meshcore-bot in pianura
  veneta", la taratura manca "in alta montagna e in altre regioni".
- Resta veneto: il bot si legge solo nel riquadro di default di `nodes.repeaters()` (Nord-Est).

### 2026-12-08: limite di 120 km fra partenza e arrivo, piano per le distanze lunghe

- Misura su Sospirolo → Brunico con cache calda alzando i nodi nuovi: 3 → 80 s, 0,8 GB; 4 → 281 s,
  459 mila link, limite di 300 mila catene raggiunto, 2,24 GB nel processo principale (oltre il
  `mem_limit` di 2 GB del container) e risultato peggiore: la catena a 2 nodi nuovi (Eagle–Mondeval–
  Megón–Sambock, 15,5 dB) non compare più, la migliore trovata ne usa 3. Con 5 fermato a 6 minuti e
  2,4 GB. I link completi pesano 2,6 KB per coppia (misurato): 1,2 GB in quel caso.
- Web app: nodi nuovi restano al massimo 3; partenza e arrivo oltre 120 km in linea d'aria rifiutati
  (anche nel modulo), e la rete verificata più vicina deve stare entro 120 km. Nessun cambio di motore.
- Piano per collegare punti a centinaia di km in `LONG_RANGE_PLAN.md`: ricerca a etichette al posto
  dell'elenco delle catene, link calcolati solo quando servono e salvati compatti, corridoio a nastro
  con siti in cache per riquadro.

TODO versione generale: due punti qualsiasi senza rete esistente (ricerca multi-hop con link pigri),
solare su richiesta dalla scheda del sito, eventuale esposizione via traefik con autenticazione.

## Struttura prevista
```
meshcore-planner/
  PLAN.md
  pyproject.toml          # venv locale
  mcplan/
    nodes.py              # Fase 0: fetch/pulizia rete esistente
    dem.py                # tile Copernicus/TINITALY + cache
    link.py               # Fase 1: profilo, Fresnel, ITM, link budget
    calibrate.py          # confronto con link misurati
    candidates.py         # Fase 2: OSM (Overpass) + accessibilità
    search.py             # grafo + ricerca lessicografica + k alternative
    solar.py              # Fase 3: PVGIS SHScalc + TMY temperatura
    report.py             # Fase 4: HTML/Leaflet
  config/
    hardware.yaml         # P1-Pro, autocostruito, ...
    scenario_santa_fosca.yaml
  cache/                  # DEM, OSM, nodi, PVGIS
```

### 2026-12-09: raccolta di 48 ore dall'analyzer MeshCore Italia
- Raccolta dal 2026-12-07 07:58 al 2026-12-09 07:58 UTC: 360 scaricamenti ogni 8 minuti, nessun errore
  né buco. 989 952 ricezioni flood con RSSI/SNR (23 volte il campione di 2 ore). Stessi filtri e metodo
  del 2026-12-06. Riepilogo: `data/calibration_analyzer_2026-12-09.txt`.
- Le tratte distinte crescono poco: 367 utilizzabili (231 in 2 ore), 321 dopo il filtro spazio libero
  (46 escluse), 56 osservatori. La rete è stabile: in 2 ore si vedono già quasi tutte le tratte attive,
  e più tempo aggiunge ricezioni, non tratte nuove. Su questa strada le tratte lunghe non aumentano.
- Risultato (Bullington, tratte previste > -120 dBm, n = 181): modello ottimista di 14,0 dB in mediana
  oltre ai 15 dB di perdita di sistema, dev. std 19 dB, Spearman +0,28. È lo stesso valore del campione
  di 2 ore (13,8 dB): il dato è stabile. In vista -10 dB (Spearman +0,48), Fresnel parziale -17 dB.
- Per distanza: -15 dB sotto 10 km, -17 dB a 10-30 km, -3 dB a 30-60 km (n = 24, IQR -14..+12).
  ITM: -6 dB a 30-60 km (n = 28), +1 dB a 60-150 km (n = 8). Le tratte lunghe sono quasi tutte fra
  repeater ben piazzati, e lì i 15 dB reggono. Le tratte brevi passano da osservatori urbani o al chiuso.
- La stazione ricevente pesa quanto il percorso: lo scarto mediano dei 13 osservatori con almeno 5
  tratte va da -37 a +18 dB, e a parità di osservatore lo Spearman medio è solo +0,19.
- Proposta: lasciare invariati perdita di sistema (15 dB) e margine "affidabile" (10 dB). Il dato aggiuntivo
  conferma che per la pianificazione fra repeater, a 30 km e oltre, la perdita è giusta entro pochi dB.
  Per tarare davvero servono posizioni e stazioni verificate degli osservatori o prove sul campo, non
  altre ore di raccolta passiva.

### 2026-12-10: l'analyzer MeshCore Italia verifica i repeater lontano dal bot (motore 3.3)
- Domanda: la raccolta dall'analyzer può estendere la zona in cui il planner trova una rete verificata?
  Il bot sente solo il Nord-Est: 111 repeater verificati (93 nel Nord-Est, 10 al Centro, 6 fra
  Lombardia ed Emilia, nessuno a Nord-Ovest o al Sud). Fuori di lì la web app si fermava con "repeater
  verificato più vicino oltre 120 km" (Matera: 468 km).
- Fonti esaminate. Il grafo dei vicini (`/api/analytics/neighbor-graph`) copre solo la finestra di ~10
  minuti dei pacchetti: 215 archi fra repeater, 3,5% dei 4 654 della raccolta di 48 ore, distanza mediana
  6 km contro ~31 km di bot e raccolta (probabile risoluzione degli hash corti per vicinanza). Non usabile
  per gli archi. La lista nodi (`/api/nodes`, ~750 KB) è persistente: tutti i nodi sentiti negli ultimi
  7 giorni con first_seen, last_heard e advert_count, 1 430 repeater con posizione, 107 dei 111
  verificati dal bot. Le posizioni sono quelle dichiarate, identiche alla mappa MeshCore per 1 274 su
  1 281: l'analyzer prova che un repeater trasmette, non dove sta.
- Ritmo: fra due liste a 37 ore di distanza ~3-4% di ricambio al giorno; il 65% dei repeater è sentito
  entro 24 ore, il 78% entro 48. Basta un'istantanea al giorno: `mcplan/analyzer.py` tiene uno storico
  (`cache/analyzer_nodes/history.json`, 14 giorni) dei giorni in cui ogni repeater è stato sentito; la web
  app lo aggiorna con un thread ogni 24 ore, la riga di comando al bisogno. Avviato con gli advert della
  raccolta del 2026-12-06/09 più due liste: oggi 1 427 repeater sentiti, 674 in almeno 3 giorni.
- Regola (motore 3.3): verificato dall'analyzer se sentito in almeno 3 giorni degli ultimi 7 (la regola
  del bot, con giorni al posto dei percorsi), solo oltre 100 km da ogni repeater verificato dal bot
  (`analyzer_min_bot_km`). Vicino al bot conta solo il bot, che definisce la nostra rete: i 36 repeater
  altoatesini che vede solo l'analyzer stanno fra 31 e 93 km dai verificati del bot, e con un raggio
  minore la correzione del motore 1.1 sarebbe saltata. Nel report l'origine compare come "analyzer".
- Effetto oggi: 402 repeater verificati in più (Nord-Ovest 223, Sud e isole 97, Centro 81,
  Lombardia/Emilia 1, Nord-Est 0). Matera trova una rete verificata a 68 km, Cuneo a 27 km (8 repeater
  verificati nel riquadro); Bolzano resta sul bot (Monte Gaggia, 51 km). Scenari CLI Santa Fosca
  (normale e discreto) identici con e senza analyzer: cambia solo la riga informativa sull'aggancio.
- Limiti: la prova è più debole del bot (sentito da un osservatore qualsiasi, non collegato alla nostra
  rete); 112 repeater presenti solo sull'analyzer (74 al Sud) non entrano ancora come nodi; gli archi
  dell'analyzer richiedono un raccoglitore continuo, da concordare con MeshCore Italia.

### 2026-12-10: link compatti e ricerca a etichette (motore 4.0)

Passi A e B di `LONG_RANGE_PLAN.md`.

- **Link compatti** (passo A). La ricerca tiene di ogni link solo margine, distanza e Fresnel
  (`search.Link`, simmetrici: un oggetto per coppia nei due versi) invece di due `LinkResult`
  completi. Il risultato completo si ricalcola solo per i salti e gli agganci alternativi delle catene
  mostrate (`full_hops`). Graduatoria identica: il margine resta in doppia precisione.
- **Stop pulito per memoria.** `check_memory` legge la memoria anonima del cgroup (nel container,
  `mem_limit` 2 GB) o, con `MCPLAN_MEM_LIMIT_MB`, quella del processo e dei worker; oltre l'85% del
  limite il calcolo si ferma con un messaggio in italiano, che la web app mostra come errore del job.
  La cache di file non conta: i riquadri DEM mappati da ogni worker gonfiano l'RSS (1,1 GB per worker
  nella misura di base) ma sono pagine condivise e recuperabili, non fanno scattare l'OOM.
- **Ricerca a etichette** (passo B, `[search].engine = "labels"`, default). Sugli stessi link noti
  della ricerca a strati, due ricerche di Pareto (Martins), in avanti dagli agganci e all'indietro
  dalle destinazioni, tengono a ogni relay le etichette non dominate su (dormienti, salti deboli,
  nodi nuovi, salti previsti, trasmettitori, non discreti, cammino, margine peggiore, relay). Unite
  relay per relay danno la catena migliore attraverso ogni relay e tutta la frontiera di Pareto.
  `Ranker` scompone `chain_score` in parti per aggancio, relay, salto e uscita sulla rete dell'arrivo;
  l'ordine finale resta quello di `chain_score`.
- Verifiche: le etichette coincidono con l'insieme di Pareto calcolato a forza bruta su tutti i
  cammini (150 grafi; togliendo un criterio dalla dominanza il test fallisce). Su 2000 grafi casuali
  con agganci presunti, dormienti, siti vicini a trasmettitori o non discreti e uscite sulla rete
  dell'arrivo, la catena migliore coincide con l'elenco completo su tutti i criteri fino al margine
  peggiore e la frontiera di Pareto è la stessa: 49 mila catene candidate contro 1,3 milioni elencate.
- Scenari Santa Fosca (normale e discreto): testo identico, report HTML identico byte per byte.
- Sospirolo → companion a Brunico (75 km, cache calda, stessa macchina):

  | Nodi nuovi | Motore | Tempo | Link | Catene | RSS processo principale |
  |---|---|---|---|---|---|
  | 3 | 3.3 elenco | 149 s | 267 mila | tutte | 1,13 GB |
  | 3 | 4.0 etichette | 143 s | 267 mila | 928 candidate | 0,71 GB |
  | 4 | 3.3 elenco | 206 s | 361 mila | 300 mila (limite) | 1,92 GB |
  | 4 | 4.0 etichette | 184 s | 361 mila | 2974 candidate | 0,71 GB |

  Con 4 nodi nuovi il vecchio elenco si fermava al limite e proponeva Sospirolo–Col Mat–Monte Pore–
  Störes–Sambock (3 nodi nuovi, 16,6 dB); la ricerca a etichette ritrova Eagle–Monte Mondeval–quota
  2214–Sambock (2 nodi nuovi, 15,5 dB), la stessa catena trovata con 3. La memoria anonima di tutti i
  processi resta sotto 0,6 GB. Con 3 nodi nuovi le prime 8 catene e le alternative sono identiche ai
  due motori; cambia solo la posizione di due catene di Pareto (#17 e #22 diventano #14 e #18). Il
  tempo ora è quasi tutto nel calcolo dei link (passo C); la ricerca a etichette dura meno di 4 s.

### 2026-12-10: controllo rapido dei link e limite geometrico (motore 4.1)

Passo C di `LONG_RANGE_PLAN.md`.

- **Controllo rapido dei link.** `link.analyze(stride=7)` usa un campione ogni ~200 m dello stesso
  profilo a 30 m (`dem.profile(stride)`: stesse posizioni, stessi valori). La perdita di Bullington
  non cala mai aggiungendo punti di terreno: i due segmenti di pendenza massima non scendono, e il
  punto di Bullington ha il parametro di Fresnel-Kirchhoff più alto di ogni punto del profilo. Quindi
  il margine rapido è un limite superiore di quello completo. Sotto il margine richiesto meno 0,05 dB
  (solo arrotondamenti) il link resta "sotto" senza profilo completo (`Link.coarse`); il profilo
  completo si calcola solo per i link che possono passare. Su 3000 coppie casuali in montagna fino a
  60 km nessuna violazione, con passo 4, 7 e 10. Costo 0,52 ms contro 1,55 ms per il profilo
  completo. Test anche su terreno sintetico.
- **Limite geometrico (A\*).** `hop_bounds`: da ogni relay, il minimo di nodi nuovi e di relay che una
  catena deve ancora attraversare per raggiungere l'altro capo, se ogni tratta misura al massimo
  `max_link_km` (⌈d / tratta⌉ − 1 nodi nuovi per ogni tratto senza repeater esistenti, Dijkstra sui
  repeater esistenti). Le coppie che nessuna catena entro i limiti può usare non si calcolano, né
  verso la rete di partenza e l'arrivo né nell'espansione a strati. Il limite non supera mai il bisogno
  reale (test su grafi casuali). Su grafi larghi 0,8° con tratte di 25 km, le catene trovate sono
  identiche alla forza bruta, con meno link calcolati.
- **Correzione.** `find_chains` costruiva le adiacenze fra relay solo dai link calcolati al suo interno
  e saltava le coppie già presenti in `L`. I link fra due repeater esistenti calcolati da
  `connected_backbone` per la rete dell'arrivo non entravano mai in una catena come salto fra relay.
  Ora le adiacenze partono dai link noti. Può aggiungere catene con una partenza esplicita: per
  questo il motore passa alla 4.1.
- **Budget adattivo** (`[search].extra_new`, facoltativo, per ora non usato dalla web app). Il numero di
  nodi nuovi sale dal limite geometrico finché compare una catena, poi la ricerca prosegue fino a
  `extra_new` nodi in più, senza superare `max_new_nodes`. I link già calcolati si riusano da un
  livello all'altro.
- Scenari Santa Fosca (normale e discreto): testo e report HTML identici alla 4.0. Tempo dello
  scenario normale da 18 a 13 s.
- Sospirolo → companion a Brunico (75 km, cache calda, stessa macchina, 4 worker):

  | Nodi nuovi | Motore | Tempo | Link | Scartati dal controllo rapido | RSS processo principale |
  |---|---|---|---|---|---|
  | 3 | 4.0 | 139 s | 267 mila | — | 0,72 GB |
  | 3 | 4.1 | 69 s | 267 mila | 241 mila (90%) | 0,71 GB |
  | 4 | 4.0 | 183 s | 361 mila | — | 0,72 GB |
  | 4 | 4.1 | 87 s | 361 mila | 331 mila (92%) | 0,72 GB |
  | 4, `extra_new = 1` | 4.1 | 74 s | 267 mila | 241 mila | 0,72 GB |
  | 6, `extra_new = 1` | 4.1 | 74 s | 267 mila | 241 mila | 0,72 GB |
  | 4, `extra_new = 0` | 4.1 | 44 s | 137 mila | 127 mila | 0,72 GB |

  Prime 8 catene e alternative identiche fra 4.0 e 4.1, sia con 3 sia con 4 nodi nuovi. Con
  `extra_new = 1` il risultato è quello della ricerca completa a 3 nodi, qualunque sia il massimo:
  la catena più economica ha 2 nodi nuovi. Con `extra_new = 0` restano solo le catene a 2 nodi. Si
  perdono le alternative a 3 nodi: margine massimo a 18,2 dB e accesso più facile. Il numero di catene
  candidate varia di poche unità fra due esecuzioni dello stesso codice (parità rotte in ordine
  diverso), le catene mostrate no.
- Qui il limite geometrico non scarta nulla. Le due reti distano 68 km e ogni sito sta a due tratte da
  60 km da entrambe: serve sui corridoi lunghi del passo D. Il tempo ora è diviso fra controlli rapidi
  (circa 0,5 ms per link) e la parte fissa di 12 s per caricare reti e siti.

### 2026-12-10: siti per riquadro e corridoio a nastro (motore 4.2)

Passo D di `LONG_RANGE_PLAN.md`.

- **Siti per riquadro.** `candidates.tile_sites` costruisce i siti di un riquadro OSM fisso da 0,25° e li
  salva in `cache/sites/` (circa 170 KB per riquadro). Dentro ci sono tutti i tipi, DEM compresi, senza
  le regole dello scenario. Per ogni riquadro si leggono anche i dintorni: elementi OSM fino a 0,1°
  (distanze da rifugi e impianti, tralicci), rete sentieri fino a 0,12°/0,16° (~13 km) per l'accesso.
  Il rischio RF si calcola al caricamento, con i trasmettitori OSM del riquadro e quelli verificati a
  mano. La memoria resta quella di un riquadro, qualunque sia la lunghezza del corridoio.
- **Accesso per riquadro** (`access.build_box`). I riquadri di sentieri OSM restano in memoria come
  array compatti (ultimi 16) e il grafo si taglia alla zona richiesta. Sulla stessa zona i tempi a
  piedi sono identici al vecchio `access.build` su 400 punti interni, in metà tempo (2,2 s contro
  4,6). Le cache per rettangolo (`cache/access_*.pkl`, `cache/landcover/wc_*` dei rettangoli) non si
  usano più.
- **Punti DEM su griglia fissa.** La griglia dei massimi locali partiva dal bordo nord della zona:
  bastava cambiare zona per spostare i punti di ~100 m e sul bordo comparivano falsi massimi (per
  esempio a 11,800° esatti nello scenario Santa Fosca). Ora è ancorata a multipli fissi del passo.
- **Corridoio a nastro** (`search.ribbon`). La fascia di `pad_km` attorno al tratto fra le due reti, come
  riquadri da 0,25° che la toccano, con i soli siti dentro la fascia. Niente più tetto di 1 grado
  quadrato.
- Scenari Santa Fosca (rettangolo fisso, 9 riquadri): stesse catene. Cambiano l'impianto più vicino a Col
  Mat (11,3 km invece di 12,6: l'impianto sta appena fuori dal vecchio rettangolo) e un punto DEM
  della catena #2, spostato di 55 m sulla stessa cima (quota 2499 invece di 2492, stesso margine).
  Siti accessibili 423 invece di 432: le differenze sono punti DEM spostati o tolti dal bordo e la
  scelta fra due elementi OSM dello stesso rifugio. Primo calcolo con i riquadri da costruire 158 s
  (Overpass e WorldCover per riquadro), poi 13 s come prima.
- Casi lunghi da IT-VEN-Sospirolo-L, companion all'arrivo, al massimo 4 nodi nuovi, `extra_new = 1`,
  4 worker, cache dei siti fredda (riquadri OSM dei sentieri in parte già scaricati):

  | Arrivo | Distanza | Reti più vicine | Riquadri | Siti (freddo) | Ricerca | Siti | Risultato | RSS max |
  |---|---|---|---|---|---|---|---|---|
  | Innsbruck | 136 km | 135 km | 33 | 777 s | 80 s | 1822 | 4 nodi nuovi, 15,5 dB, via Bruneck-Sambock | 0,88 GB |
  | Innsbruck, cache calda | | | | 0,6 s | 80 s | | identico | 0,75 GB |
  | Salisburgo | 199 km | 126 km | 32 | 891 s | 105 s | 1665 | 4 nodi nuovi, 14,4 dB, da Tricesimo | 0,98 GB |
  | Graz | 276 km | 1 km | 11 | 520 s | 11 s | 541 | 1 nodo nuovo + 5 salti previsti deboli | 0,89 GB |

  Graz è già raggiunta dalla rete di partenza attraverso la Carinzia, ma solo con salti previsti
  deboli: la zona dei siti nuovi è attorno all'arrivo. A Innsbruck la catena passa per due repeater
  esistenti altoatesini (Bruneck-Sambock e Gantkofel nelle alternative). Il budget adattivo parte da
  0 nodi nuovi perché i repeater esistenti fra le due reti le avvicinano più di 60 km per tratta.
- Tempo a freddo: 20-50 s per riquadro, quasi tutto rete (Overpass per siti, sentieri e aree protette;
  finestra WorldCover del riquadro). Resta sequenziale per non caricare gli Overpass pubblici.

### 2026-12-10: web app fino a 300 km, budget di nodi nuovi adattivo (motore 4.3)

Passo E di `LONG_RANGE_PLAN.md`, misurato nel container (limite 2 GB, 4 worker).

- La web app non chiede più "nodi nuovi al massimo": tetto 6 (`MAX_NEW_NODES`) con
  `[search].extra_new = 1`. La ricerca alza i nodi nuovi finché trova la catena più economica e cerca
  alternative con un nodo in più. Un `max_new_nodes` esplicito nella richiesta API è ancora rispettato.
- Partenza e arrivo fino a 300 km (`MAX_ENDPOINT_KM`), anche per il repeater verificato più vicino.
- Il log del job dice, prima di preparare i siti, quanti riquadri mancano e quanti minuti servono
  (~30 s a riquadro). Se Overpass rifiuta, l'errore dice quanti riquadri sono già in cache: un nuovo
  tentativo riparte da lì.
- Overpass: i server pubblici rispondevano 502 su quasi ogni riquadro a nord di 48° N (Linz, quattro
  tentativi falliti). Il server europeo (`ovp.dresel.systems`), finora usato solo fra 35 e 48° N e 6 e
  19° E, copre tutta l'Europa (provato con il conteggio delle strade a Reykjavik, Lisbona, Madrid,
  Dublino, Oslo, Helsinki, Atene e Linz): ora è il primo tentativo in 34-72° N, 25° O-45° E
  (`osm.EUROPE_BBOX`). Con questo Linz è passato al primo colpo.
- Casi da IT-VEN-Sospirolo-L, companion all'arrivo, job lanciati dall'API con il container appena
  riavviato. "Anon max" è la memoria dei processi campionata ogni 5 s; il picco del cgroup comprende
  la cache dei file, che il kernel libera prima di un OOM.

  | Arrivo | Distanza | Reti più vicine | Riquadri | Durata job | Risultato | Anon max | Picco cgroup |
  |---|---|---|---|---|---|---|---|
  | Innsbruck (riquadri pronti) | 136 km | 135 km | 33 | 201 s | 4 nodi nuovi, 16,6 dB | 0,58 GB | 0,77 GB |
  | Salisburgo (riquadri pronti) | 199 km | 126 km | 32 | 246 s | 4 nodi nuovi, 14,4 dB | 0,54 GB | 1,06 GB |
  | Zurigo est | 290 km | 177 km | 41 (20 da fare) | 359 s* | 5 nodi nuovi, 10,7 dB | 0,71 GB | 1,19 GB |
  | Linz | 293 km | 113 km | 27 (6 da fare) | 734 s* | 3 nodi nuovi, 12,4 dB | 0,86 GB | 1,93 GB |

  \* secondo tentativo: il primo si era fermato su Overpass dopo 19 riquadri (Zurigo, 9 minuti) e 21
  riquadri (Linz, tre tentativi). A freddo un caso da 300 km è quindi 15-25 minuti in tutto.
- Innsbruck migliora rispetto alla 4.2 (16,6 dB invece di 15,5) perché la catena più economica ha 4
  nodi nuovi e il budget adattivo cerca fino a 5, con più relay esistenti ammessi: la catena passa da
  Gantkofel e Plose. Zurigo est è il primo caso fra reti davvero separate (177 km): 5 nodi nuovi, 13
  salti, salto peggiore 10,7 dB. La ricerca a 6 nodi nuovi ha richiesto 4,5 minuti e 0,7 GB: il passo F
  (due livelli) non serve ancora.
- Scenari Santa Fosca: invariati (la riga di comando non usa il budget adattivo, l'endpoint Overpass
  era già quello europeo).

### 2026-12-11: revisione dei testi del report

Riletti tutti i testi del report HTML su cinque casi (due scenari Santa Fosca, tre job della web app).
Solo testi e presentazione, catene identiche (motore invariato, 4.3).
- Terminologia unica: "tratta" per il collegamento fra due nodi (niente più "salto"/"link"), "repeater
  nuovo" per il conteggio, "sito" per le proprietà del luogo. Verdetti "promettente / marginale / non
  chiude" senza "(modello)" ripetuto in ogni pillola.
- Corretti: "senza passare da la partenza", "a Alleghe" ("ad"), il consiglio del filtro passa-banda
  anche quando l'hardware il filtro ce l'ha già, le soglie scritte a mano (ora da `minMargin`, perdita
  di sistema e soglia SNR nei dati).
- Più chiari: apertura ("il repeater raggiungibile più vicino all'arrivo" invece di "le due reti" quando
  dal lato dell'arrivo non c'è rete), Fresnel in percentuale con spiegazione, provenienza degli input con
  altezza e guadagno reali, criteri d'ordine riscritti (quello dei siti discreti solo quando conta),
  riquadro delle alternative senza ripetizioni, caso peggiore con "antenne 1 m più basse".
- Tolti: la riga terreno/propagazione ripetuta in ogni tratta, il doppione del paragrafo sul margine,
  la pillola "nel caso peggiore non chiude" quando vale per tutte le catene (una sola avvertenza sopra).
- Aggiunti: definizione di "dormiente", numero di catene trovate quando non sono tutte mostrate,
  descrizione delle quattro alimentazioni (in ordine fisso), sezione "Prossimi passi".
- Problema emerso: nei job verso un repeater d'arrivo con posizione incerta (Urbino) lo scenario
  "favorevole" esce peggiore del nominale (−9,2 contro 16,1 dB). Corretto subito dopo (motore 4.4).

### 2026-12-11: scenari di incertezza con lo stesso modello della ricerca (motore 4.4)

`report._scenario_hop` ricalcolava ogni tratta con `clutter_r_m = 0`: un repeater della mappa (raggio
60 m nella ricerca) finiva sul terreno grezzo del punto dichiarato. Verso il repeater di Urbino il punto
dichiarato è 14 m sotto il massimo nel raggio (617 contro 631 m) e la tratta quota 726 → Urbino perdeva
35 dB (da 20,1 a −14,7), così anche il caso favorevole risultava "non chiude". Ora gli scenari usano il
raggio di ogni stazione, come la ricerca. La graduatoria non usa gli scenari: catene invariate.
- Urbino, catena 1: favorevole 19,1 / 23,1 dB (prima 19,1 / −9,2). Il caso peggiore resta sotto zero
  (−5,4 dB) per un motivo reale: il repeater è sul bordo di un rilievo visto da quota 726; spostato di
  60 m a sud la tratta scende a 4,1 dB, di 60 m a est a 0,0 dB. Curvatura e antenne più basse non
  cambiano nulla (20,1 dB). La posizione dichiarata va verificata prima di contarci.
- Santa Fosca (entrambi gli scenari): stesse catene e stessi margini nominali; caso peggiore della prima
  tratta da 3,3 a 21,1 dB (Sommaval → Col Mat) e da 9,2 a 12,5 dB (Eagle → Monte Mondeval). Il caso
  peggiore di catena è ora la tratta Col Mat → Monte Pore (13,6 dB), non più l'aggancio.

### 2026-12-12: accessi impegnativi segnalati, alpinistici penalizzati (motore 5.0)

Due cime proposte negli ultimi report, Figlio della Jolanda e Cima di Coldai, sono alpinistiche
(imbragatura e casco, segnalazione dal campo), ma il report le dava a 76 e 97 minuti a piedi senza
avvisi. Motivo: oltre la fine dei sentieri ammessi il modello percorre in linea retta gli ultimi metri.
- **Figlio della Jolanda**: il sentiero T2 finisce 84 m prima; la via meno ripida fino in cima tocca 54°.
- **Cima di Coldai**: l'ultimo tratto in OSM c'è ed è T3, scartato dal limite T2; il modello lo
  sostituiva con 73 m fuori sentiero. Il DSM a 30 m dà solo 32°, il terreno a 10 m ne dà 50.

**Fonti provate.** Camptocamp (API aperte): quasi vuoto in zona, Coldai è una bozza senza itinerari e
Figlio della Jolanda non c'è. Mapterhorn (terreno nudo da fonti aperte, TINITALY a 10 m in Veneto,
5 m in Trentino, 2,5 m in Alto Adige): adottato per la sola pendenza; tratte radio e tempi a piedi
restano su GLO-30, su cui è fatta la taratura.

**Validazione** sui sentieri OSM di tre riquadri dolomitici (90° percentile della pendenza del versante
lungo il sentiero), quota oltre 45° con terreno fine / DSM a 30 m:

| | T1 | T2 | T3 | T4 | T5 | T6 | ferrata |
|---|---|---|---|---|---|---|---|
| sentieri | 472 | 1909 | 519 | 112 | 43 | 20 | 115 |
| ≥ 45° | 3/1% | 9/5% | 35/19% | 48/32% | 28/26% | 70/65% | 81/50% |

Il T5 non si separa dal T3 (43 sentieri): la pendenza da sola non basta, serve anche il grado OSM.

**Regole** (`access.hard_access`): "impegnativo" da T3 o 40°, "probabilmente alpinistico" da T4, ferrata
o 45°. Lo stesso giudizio vale con limite T2 e T3: su un tratto finale T3 si misura la pendenza lo
stesso. Nel riquadro di Coldai, su 161 siti entro 120 minuti e 150 m fuori sentiero, 11 impegnativi e 12
alpinistici.

**Motore 5.0.** I siti alpinistici pesano in graduatoria subito dopo nodi nuovi e classe della tratta
peggiore. Le ferrate mappate come `highway=path` (es. Costantini, 4+) escono dalla rete a piedi; la
scala 0 (sentiero con qualche punto assicurato) resta, trattata come T3.
- Scenari Santa Fosca: catene e margini identici a parità di dati (il vecchio motore rilanciato lo
  stesso giorno dà lo stesso testo).
- Job Spiz Zuel, Santa Fosca, Crot: prime tre catene invariate; le due cime escono da quelle mostrate.
  A Spiz Zuel al loro posto entrano fra le altre Rifugio Coldai (18,9 dB) e Passo Duran.
- Riquadri dei siti da ricalcolare (`SITES_VERSION` 2, `access.CACHE_VERSION` 3), con i dati OSM già in
  cache: ~5 s per riquadro più il terreno fine.
- Link OSM del report sul livello topografico (`layers=P`, Tracestrack Topo): isoipse quotate e
  difficoltà dei sentieri.

### 2026-12-12: altezza dei repeater nuovi e bosco vicino (motore 5.1)

Segnalazione: nel job Spiz Zuel la catena 3 passa da quota 1694 (46,10125, 12,48016), che dal satellite
sembra bosco. Seconda osservazione: 3 m dal suolo sono difficili da realizzare in cima.

**Quota 1694** è una radura stretta sul crinale. Alberi secondo WorldCover: 5% entro 30 m (il raggio del
filtro `max_tree_frac`), 40% entro 100 m, 58% entro 200 m. Confermato da foto aerea (Esri) e mappa delle
chiome a 1 m (Meta/WRI). Con chiome e terreno fine (Mapterhorn), da 1 a 3 m di antenna:
- verso Monte Pore le chiome restano almeno 12° sotto la linea di vista;
- verso Sommaval solo 0,6-0,9° sotto (alberi di 17 m a circa 300 m): passa, con poco agio;
- gli alberelli a sud arrivano a circa 20° sull'orizzonte, come il sole di mezzogiorno a dicembre: il
  calcolo solare (PVGIS, solo terreno) non li vede;
- la cresta vera è circa 20 m più a est e 7 m più alta del punto scelto sul DSM a 30 m.

**Altezza.** I 3 m dei repeater nuovi erano fissi in `webapp.make_cfg`; il modulo regolava solo l'arrivo.
Ora `repeater_h_agl`, default 1,5 m. Job Spiz Zuel con arrivo e repeater nuovi alla stessa altezza,
margine peggiore in dB:

| Catena | 3 m | 2 m | 1,5 m | 1 m |
|---|---|---|---|---|
| Monte Mondeval | 15,5 | 15,5 | 15,5 | 15,5 |
| Col Mat → Monte Pore | 16,6 | 16,6 | 16,6 | 16,6 |
| quota 1694 → Monte Pore | 11,9 | 11,4 | 11,2 | 11,0 |

Sulle cime aperte l'altezza quasi non conta. Il modello non vede cespugli e neve: a 1 m il rischio è
reale. Scenari Santa Fosca: stesse catene e margini a 3 m e a 1,5 m; i file restano a 3 m.

**Avviso "bosco vicino"** (`report._woods`): alberi su almeno il 30% del suolo entro 100 m, esclusi
tralicci e pali. Calcolato dalla finestra WorldCover già in cache, senza rifare i riquadri dei siti. Non
entra in graduatoria. Nel job Spiz Zuel segnala solo quota 1694, negli scenari Santa Fosca nessun sito.

### 2026-12-12: OpenStreetMap in locale

Overpass era la parte più lenta e meno affidabile di un calcolo in una zona nuova. Ora `osm_local.py`
scarica gli estratti Geofabrik (nord-est, nord-ovest, Austria, Slovenia, Svizzera: 2,9 GB) e li divide una
volta sola nei riquadri da 0,25° già usati dal planner. `osm.py` legge da lì dove la zona chiesta è
coperta per intero, altrimenti passa a Overpass come prima.

- Archivio: 451 riquadri coperti (15 sono mare), 7,3 milioni di vie, 1,2 GB. Preparazione 14 min 48 s,
  2,7 GB di RAM. Restano a Overpass i riquadri sul bordo esterno e quelli del Liechtenstein.
- Confronto con le risposte Overpass in cache, su 216 riquadri e 2,77 milioni di vie: 2.013 vie in più,
  175 in meno, 2.074 con nodi diversi. Nei due riquadri con più differenze le vie nuove sono tutte
  successive alla copia Overpass: sono aggiornamenti della mappa. Siti: 5 in meno e 15 in più su 113.032.
- Scenari Santa Fosca con i siti rifatti da zero dall'archivio: testo identico. Motore invariato (5.1).
- Riquadro da zero: ~5 s con WorldCover e terreno in cache, 8-17 s in zone nuove (prima 20-50 s).
- Cache Overpass scaduta: se nessun endpoint risponde si usano i dati vecchi, con un avviso, invece di
  interrompere il calcolo. I siti costruiti così valgono un giorno invece di 30.

**Difetto trovato nel confronto, non ancora corretto**: le aree protette mappate come relazione non sono
mai state considerate (dettagli e misura in `ROADMAP.md`, fase 4). L'archivio ne ha la geometria, ma per
ora `osm.protected_areas` le scarta come fa Overpass, per non cambiare le catene insieme alla fonte dati.
Nessun sito delle catene Santa Fosca attuali cade in quelle aree.

### 2026-12-13: aree protette mappate come relazione (motore 5.2)

Correzione del difetto trovato il giorno prima. Erano quattro problemi insieme:
- la query Overpass (`out geom tags`) non dava la geometria delle relazioni: ora `out geom`;
- i contorni divisi in più linee non venivano ricuciti, e una linea aperta veniva chiusa con una corda,
  creando un'area inesistente: ora `osm_local.area_polygon` unisce le linee, toglie i buchi e scarta
  ciò che non si chiude;
- un riquadro tutto interno a un'area non la trovava, perché la ricerca guarda solo il confine: ora
  `is_in` con Overpass, intersezione del poligono nell'archivio locale;
- un'area oltre il bordo degli estratti ha il contorno incompleto e viene ignorata. Nei riquadri coperti
  capita a Grande Sassière, Nagelfluhkette e al santuario marino Pelagos.

Contano tutte le aree `protected_area` e `national_park`, come già per quelle a linea singola: parchi,
riserve, Natura 2000, tutela del paesaggio. Nessuna area UNESCO o idrica nei riquadri calcolati.

**Siti**: su 14.406 confrontati, in area protetta passano da 812 a 3.271; nessuno perde la protezione.
I riquadri dei siti vanno ricalcolati (`SITES_VERSION` 3).

**Catene**, motore 5.1 contro 5.2 sugli stessi nodi:

| Calcolo | Prima catena | Cosa cambia |
|---|---|---|
| Santa Fosca, Santa Fosca discreto | invariata | niente |
| Crot, anche solo siti discreti | invariata | niente |
| Spiz Zuel | invariata, anche la seconda | escono quota 1694 (era terza) e Monte Pavione; entra Cima delle Vacche, quarta |
| Spiz Zuel, solo siti discreti | invariata, anche la seconda | esce quota 1694 (era terza); entra Cima delle Vacche, quarta |
| Mirano → Alleghe | invariata | quota 1694 (era seconda) lascia il posto a Cima delle Vacche |
| Mirano → Santa Fosca | invariata | esce quota 1694 (era seconda); entra Cima delle Vacche, quarta |
| Mirano → Urbino | invariata | stesse 11 catene; Sasso Simone (settima) ora risulta in riserva naturale |

Quota 1694 è nell'Area Wilderness Croseraz-Val Bona, Monte Pavione nel Parco Nazionale Dolomiti
Bellunesi. Controprova con i dati OSM nuovi e le vecchie aree: le due uscite dipendono solo dalla
correzione. A Spiz Zuel esce anche una catena per Monte Rite (era nona), per i dati OSM più recenti.

### 2026-12-13: Italia centrale nell'archivio OSM

Aggiunto l'estratto `italy/centro` (Toscana, Umbria, Marche, Lazio) a quelli di default, perché i calcoli
verso Urbino e Bergamasco dipendevano da Overpass per i riquadri sull'Appennino e fallivano quando non
rispondeva. Estratti tutti aggiornati al 2026-12-12.

- Archivio: 624 riquadri coperti (568 con strade o sentieri), 8,7 milioni di vie.
- Mirano → Urbino riesce: 11 catene, le stesse del motore 5.1. Tempo 6 min 23 s al primo calcolo.
- Mirano → Bergamasco: stesse 10 catene ottenute con Overpass, in 73 s invece di 8 minuti (in parte per
  i riquadri già pronti). Scenari Santa Fosca invariati.
- San Marino non è in nessun estratto Geofabrik: i riquadri che lo toccano restano a Overpass.
- Sul bordo sud i parchi nazionali del Gran Sasso e d'Abruzzo hanno il contorno incompleto e vengono
  ignorati: i siti lì dentro possono non risultare protetti. Servirebbe anche l'estratto `italy/sud`.

### 2026-12-13: Italia del Sud, riquadri pronti in anticipo, aggiornamento mensile

- Aggiunto l'estratto `italy/sud`. Archivio: 741 riquadri con strade o sentieri, 9,9 milioni di vie, 1,6 GB.
  I parchi del Gran Sasso e d'Abruzzo ora hanno il contorno completo e contano. Sicilia e Sardegna restano
  fuori.
- `mcplan.prepare` costruisce in anticipo i siti di 566 riquadri: 105.807 siti, nessun riquadro fallito e
  nessuna richiesta a Overpass, meno di 40 minuti in tutto con tre processi. Copertura del suolo 5,4 GB,
  terreno 9,7 GB, terreno fine 2,1 GB.
- Restano ai singoli calcoli 175 riquadri su costa e confini: la rete sentieri di un riquadro si calcola
  con i vicini, che lì l'archivio non copre.
- Mirano → Urbino: 51 s invece di 6 min 23 s. Scenari Santa Fosca, Spiz Zuel, Crot, Mirano → Santa Fosca e
  Mirano → Urbino: catene e margini identici. Motore invariato (5.2).
- Cron sull'host il giorno 1 di ogni mese (`scripts/update_local_data.sh`). I siti valgono 35 giorni
  invece di 30, per coprire un mese intero.
- I file in cache si scrivono con un nome temporaneo unico (`files.replacing`): più processi, o l'host e il
  container, possono scaricare lo stesso file senza rovinarlo. Un riquadro costruito senza il terreno fine
  vale un giorno solo.
- `max_tasks_per_child` di `ProcessPoolExecutor` blocca il pool in Python 3.12.3 quando i processi
  arrivano al limite: la prima preparazione si è fermata così dopo 120 riquadri. Non usarlo.

### 2026-12-13: calcoli privati e condivisi nella web app

- Per aprire la web app ad altri su Google Cloud (guida in `infra/README.md`, tappa 3) ogni calcolo ha un
  proprietario, nasce privato e si può condividere con gli altri utenti invitati. Un calcolo privato di un
  altro risponde 404, come uno inesistente. Limiti: 1 alla volta e 10 al giorno per persona, 3 in tutto.
- L'identità viene dal token firmato di IAP, verificato dall'app. In casa l'utente resta uno solo, senza
  limiti, e vede anche i calcoli già fatti.
- I nomi scritti da altri compaiono nei report: prova con 59 nomi contenenti codice, nessuno eseguito. In più
  il report è servito isolato (`Content-Security-Policy: sandbox`), così non può usare la sessione di chi lo apre.
- Motore invariato (5.2): nessuna modifica alla ricerca. Non ancora in servizio, né in casa né su Google Cloud.

### 2026-12-13: il calcolo della web app in un processo separato

- Il calcolo non gira più dentro la web app ma in un comando, `python -m mcplan.jobs ID`, avviato come processo in
  casa e come Cloud Run Job nel cloud. Il planner non cambia (motore 5.2).
- Santa Fosca con l'immagine nuova, stessi dati e nessuna rete: report identico byte per byte a quello precedente.
- La web app non carica più il planner in memoria: 52 MB all'avvio. Se il calcolo finisce la memoria, la web app
  resta in piedi e lo segna come errore.
- Fermando il servizio, il calcolo in corso si chiude con un errore chiaro e non restano processi.
- Nel cloud: Santa Fosca in 67 s (117 s dalla richiesta alla fine), report identico byte per byte a quello di casa.
  L'avvio dalla web app verso Cloud Run è provato solo con risposte simulate: si prova col passo 3.4.

### 2026-12-13: la web app su Google Cloud, su invito

- La web app è in servizio su Cloud Run dietro IAP, per ora con un solo account invitato. Primo calcolo avviato
  dalla pagina: 11 s dalla richiesta all'avvio, 137 s di calcolo, report aperto dal browser. La firma di Google è
  verificata con un accesso vero; il secondo calcolo contemporaneo viene rifiutato.
- L'elenco dei repeater (60 MB) si legge una volta e resta in memoria ridotto: 8 ms a richiesta invece di 0,9 s, e
  picco di 0,3 GB invece di 0,6. Stessi repeater in tutta Europa. Vale anche in casa.
- Corretti dopo la prova e in servizio (immagine `tappa34b`): l'elenco dei calcoli leggeva i file uno alla volta (da 0,91
  a 0,23 s di mediana) e la zona guardata sulla mappa finiva nei log con i bordi esatti (ora riquadri di 0,25 gradi).
  L'avvio di un calcolo resta lento: 3,3 s contro 3,8 s.
- Visto nei log di un calcolo: due punti con le stesse coordinate danno una tratta lunga zero e un margine non valido
  (NaN). La tratta viene scartata e il report non contiene valori non validi. Difetto precedente, annotato in `ROADMAP.md`.
- Nel cloud ci sono solo i dati della zona di Santa Fosca (passo 3.5). Motore invariato (5.2).

### 2026-12-14: i dati delle altre zone nel cloud

- Caricati 19,6 GiB in 23.762 file con `scripts/upload_cloud_cache.sh`: 566 riquadri pronti, gran parte dell'Italia
  continentale. Costo dello spazio 0,36 € al mese, IVA esclusa. Mancano Sicilia, Sardegna, Valle d'Aosta e tratti di costa.
- Santa Fosca nel cloud dà lo stesso risultato di prima del caricamento; tempi 167 s contro 140 (due misure).
- La pagina avvisa quando attorno all'arrivo i dati non sono pronti, con una stima del tempo in più, e a richiesta mostra
  sulla mappa dove lo sono. Vale anche in casa. Motore invariato (5.2).
- Madonna di Campiglio nel cloud: stessa catena e stesso margine (17,0 dB) di casa, 111 s contro 72.
- L'elenco dei riquadri pronti impiegava 16 s su un server appena avviato: caricava le librerie geografiche. Ora sta in
  `tilestore.py`, senza librerie, con le versioni dei riquadri (`SITES_VERSION`, `CACHE_VERSION`). In servizio con la
  prossima immagine.

### 2026-12-14: cancellazione automatica dei calcoli nel cloud

- Un calcolo dura 120 giorni, condiviso o no: regola del bucket più controllo nell'app, con lo stesso numero
  (`keep_days`). In casa non scade niente. La condivisione sta ora in `sharing.json`, perché riscrivere lo stato ne
  allungava la vita. In servizio su Google Cloud con l'immagine `tappa36`; la prima cancellazione vera sarà dal
  2027-04-12. Motore invariato (5.2).
- La stessa regola vale per `solar/` nella cache: i nomi dei file contengono coordinate esatte, anche di un arrivo fisso.
- Informativa in servizio (`/privacy`), testo approvato. Il contatto sta in `terraform.tfvars`, fuori dal repository.
- Primo invitato, e condivisione provata tra due account: funziona, e un calcolo reso di nuovo privato non si apre più
  nemmeno dal link. La tappa 3 è finita.
- L'elenco dei riquadri pronti, su un server appena avviato, impiega ora 0,6-0,8 s nel cloud (erano 16).
- Il dominio proprio è rimandato: il collegamento diretto a Cloud Run è in anteprima e Google non dice se funziona con
  IAP; il bilanciatore costa circa 16,60 € al mese. Meglio un dominio dedicato al planner.

### 2026-12-14: copia mensile dei dati nel cloud

- Dopo l'aggiornamento del giorno 1, `scripts/update_local_data.sh` copia i dati nel bucket (`MCPLAN_CLOUD_CACHE` nella
  riga di cron). Usa un service account senza chiavi che scrive solo nel bucket della cache.
- `solar/` non si copia più: i nomi dei file contengono coordinate esatte, e la copia mensile avrebbe rimesso ciò che il
  bucket cancella dopo 120 giorni.
- Copia provata a mano con la nuova identità; il primo giro automatico è il 2027-01-01. Motore invariato (5.2).

### 2026-12-14: dati del bot nel cloud, ogni giorno

- `mcplan.botextract` prepara l'estratto del database del bot (0,5 MB su 38) e `scripts/upload_bot_data.sh` lo carica. Non
  escono di casa messaggi, chiavi dei canali e chiavi pubbliche dei nodi che non sono repeater della mappa.
- Santa Fosca, i due scenari: report identici con il database intero e con l'estratto.
- Nuovo avviso nel log e nel report quando il bot non registra nulla da più di 2 giorni: prima i dati vecchi cambiavano le
  catene senza dirlo. Motore invariato (5.2): la ricerca è la stessa.

### 2026-12-14: lettura giornaliera dell'analyzer nel cloud

- Nel cloud l'elenco dell'analyzer si leggeva solo con un calcolo, e si perdevano giorni: del 2026-12-13 risultavano 713
  repeater sentiti, in casa 797. Ora c'è un job avviato ogni giorno da Cloud Scheduler (`infra/analyzer.tf`).
- Un errore nel leggere lo storico non passa più per uno storico vuoto: il salvataggio successivo avrebbe cancellato i
  giorni raccolti. Motore invariato (5.2).

### 2026-12-14: avviso quando un aggiornamento del cloud si ferma

- Ogni sera il job dell'analyzer controlla anche l'età dell'estratto del bot e dei siti pronti (`mcplan/watch.py`). Se sono
  vecchi scrive un errore nel log, e Google Cloud manda un'email. Motore invariato (5.2).
### 2026-12-15: calcoli più veloci, stessi risultati

Profilo dello scenario Santa Fosca (report 34 s in locale): verifica solare 14,5 s, calcolo dei link 7,8 s, lettura
della mappa dei nodi 5 s, rilievo ombreggiato 2,9 s, ricerca per prefisso 1,2 s. Tre interventi:

- La mappa dei nodi (58 MB) si decodificava per intero cinque volte a calcolo: ora `nodes.repeaters()` usa l'elenco
  ridotto che già serviva alla web app, letto una volta. Gli hash dei percorsi del bot si cercano con un indice per
  prefisso (`nodes.PrefixIndex`) invece di 4.356 scansioni dell'elenco.
- Verifica solare: le quattro varianti di un sito rileggevano gli stessi file PVGIS e Open-Meteo. Ora i dati del sito
  si preparano una volta (`solar.site_series`), e il ciclo orario lavora su numeri Python invece che su valori numpy.
- I processi del calcolo dei link si avviano una volta per calcolo invece che a ogni gruppo di link (6-8 volte,
  circa 0,8 s ciascuna, e ogni volta con le cache del terreno vuote). `search.run` li chiude alla fine; dopo un
  errore si chiudono subito scartando il lavoro in coda.

| Misura (in locale, cache calda) | Prima | Dopo |
|---|---|---|
| `search` Santa Fosca | 14,8 s | 6,1 s |
| `search` Santa Fosca discreto | 11,0 s | 3,3 s |
| `report` Santa Fosca | 29,0 s | 12,3 s |
| `report` Santa Fosca discreto | 23,8 s | 9,4 s |
| Job web Mirano → Santa Fosca (configurazione del 2026-12-13) | 60 s | 37 s |
| Memoria massima di `search`, processi dei link compresi (RssAnon) | 590 MB | 542 MB |

Nel job web la verifica solare passa da 18 a 6 s, la ricerca delle catene da 38 a 27 s. Testo, GeoJSON e HTML dei
due scenari e il report del job sono identici byte per byte: motore invariato (5.2). Misura nel cloud più sotto
(immagine `veloce1`).


### 2026-12-15: il codice Terraform diventa due moduli (tappa 5.1)

- Per avere dev e prod con lo stesso codice, `infra/` ora ha due moduli (`project`, `planner`) e una cartella per
  ambiente; per ora c'è solo `envs/prod`. Dev sarà un progetto GCP separato; GitHub Actions arriverà fino al `plan`, gli
  `apply` restano a mano.
- Lo spostamento non ricrea nulla: con i blocchi `moved` il `plan` dice 0 da aggiungere, cambiare e distruggere, 38 risorse
  spostate nello stato. Motore invariato (5.2).

### 2026-12-15: ambiente dev in un progetto separato (tappa 5.2)

- `meshcore-planner-dev` usa gli stessi moduli di prod, le immagini del registro di prod e lo stesso bucket per lo stato.
  Fermo non costa nulla: niente dati (si copiano da prod solo per provare un calcolo), niente soft delete, la lettura
  serale dell'analyzer in pausa, nessun avviso. Web app aperta con il proprio account.
- L'account di fatturazione accettava 5 progetti: per collegare dev ne è stato scollegato uno non più usato.

### 2026-12-15: GitHub Actions senza chiavi (tappa 5.3)

- Test e `plan` di prod e dev su ogni pull request, immagine nel registro dopo il merge; gli `apply` restano a mano. Le
  identità si prendono con Workload Identity Federation, solo da questo repository; quella dell'immagine solo da `main`.
- Il `plan` non usa il ruolo Viewer: dà la lettura di tutti gli oggetti dei bucket, quindi dei calcoli degli utenti. Al suo
  posto un ruolo con i soli permessi di lettura delle risorse. I valori di `terraform.tfvars` stanno in Secret Manager, e
  nel log gli indirizzi delle persone sono mascherati.
- Su una copia pulita del repository due test fallivano: il report leggeva il CSS di Leaflet da `cache/web/`, mai
  versionato. Ora è in `mcplan/web/`, identico; report invariati, motore invariato (5.2).
- Sulla PR #5 test e `plan` di prod e dev passano, con `No changes`, al secondo giro: al ruolo di sola lettura mancava un
  permesso del pool di identità. Nessun indirizzo di persona nel log.

### 2026-12-15: i calcoli più veloci nel cloud (immagine `veloce1`)

Santa Fosca da Mirano nel cloud, con l'immagine dei calcoli più veloci: **108 s** di calcolo invece di 140-167 (due misure
del 2026-12-14), 19 s di attesa prima che Cloud Run avvii il job. Stessa catena del job di prova in casa dello stesso
giorno: IT-VEN-BL-Meano-L → Col Mat → Monte Pore → Santa Fosca, 2 nodi nuovi, 16,6 dB. L'immagine costruita poi da
GitHub Actions (`ad03989`) cambia solo da dove il report legge il CSS di Leaflet: la misura vale anche per lei.

| Fase | Casa | Cloud |
|---|---|---|
| Mappa dei nodi | 1 s | 2 s |
| Primi link (rete di partenza 2290, verso l'arrivo 6) | circa 1 s | 32 s |
| Siti nuovi (7 riquadri su 17 da costruire) | 0 s | 4 s |
| Link verso i siti nuovi (27 mila) | 6 s | 10 s |
| Espansione a 3 relay (96 mila link) | 16 s | 24 s |
| Verifica solare | 6 s | 10 s |
| Rilievo ombreggiato e report | 4 s | circa 15 s |

- I primi link sono pochi ma nel cloud costano 32 s. Probabilmente è la prima lettura dei file del terreno, che passano
  da gcsfuse (da verificare). Con il rilievo ombreggiato, che rilegge il terreno su tutta la zona, fanno circa 40 s dei 108.
- Le fasi di solo calcolo sono circa 1,5 volte più lente che in casa: CPU più lente.

### 2026-12-16: terreno letto da una cache di gcsfuse nel cloud

Il 2026-12-15 una traccia dei file aperti da un calcolo in casa ha confermato il sospetto: le fasi lente nel cloud sono
quelle che aprono per la prima volta i riquadri del terreno. I `.npy` si leggono a piccoli pezzi tramite memory map, e
attraverso gcsfuse ogni pezzo è una richiesta al bucket. Un calcolo Santa Fosca legge 1,25 GB: 593 MB di terreno (12
riquadri), 469 MB di GeoTIFF aperti solo per la georeferenziazione, circa 190 MB di altri file.

- Il job di calcolo monta il bucket `cache` con la cache dei file di gcsfuse, 2 GB in un volume in memoria: un file letto
  a pezzi si scarica intero, in parallelo. Memoria del job da 4096 a 6400 MiB; il limite del planner resta 4096 (PR #8).
- `dem._tile` tiene la georeferenziazione in un `.geo.json` accanto al `.npy` e non apre più il GeoTIFF: la cache lo
  avrebbe scaricato intero per quattro numeri. In casa testo, GeoJSON e HTML dei due scenari Santa Fosca restano
  identici byte per byte. Motore invariato (5.2).
- In servizio con l'immagine `d8f63c4`, prima in dev (montaggio provato con un calcolo inesistente) poi in prod.

Santa Fosca da Mirano nel cloud, stessa catena e stesso margine (16,6 dB). Il primo calcolo ha scritto i `.geo.json` dei
12 riquadri, il secondo li ha usati: nessuna differenza misurabile.

| Fase | 2026-12-15 | Primo calcolo | Secondo calcolo |
|---|---|---|---|
| Mappa dei nodi | 2 s | 2 s | 2 s |
| Primi link (rete di partenza, verso l'arrivo) | 32 s | 7 s | 5 s |
| Siti nuovi | 4 s | 2 s | 2 s |
| Link verso i siti nuovi (27 mila) | 10 s | 7 s | 9 s |
| Espansione a 3 relay (96 mila link) | 24 s | 18 s | 25 s |
| Verifica solare | 10 s | 11 s | 10 s |
| Rilievo ombreggiato e report | circa 15 s | circa 16 s | circa 10 s |
| **Totale** | **108 s** | **71 s** | **71 s** |

Il guadagno viene quasi tutto dai primi link. Ogni esecuzione è una macchina nuova, quindi la cache parte vuota ogni volta:
quei 5-7 s sono il download dei riquadri. Dalla richiesta all'avvio passano ancora 18 s. Il resto del distacco da casa (37 s)
è calcolo su CPU più lente: espansione, verifica solare e rilievo.

### 2026-12-16: la web app si prepara ad aprirsi a ogni account Google

Deciso di aprire il servizio a chiunque abbia un account Google invece di passare all'accesso anonimo: IAP accetta
`allAuthenticatedUsers`, e proprietario dei calcoli e limiti per persona restano come sono.

- La condivisione diventa un link con una chiave segreta (`/?calcolo=ID&chiave=…`). Prima un calcolo condiviso compariva
  a tutti gli invitati: aperto il servizio, sarebbe stato visibile a chiunque, con le coordinate di partenza e arrivo.
  Reso privato, il link muore; una nuova condivisione ne crea un altro. I calcoli condivisi prima tornano privati.
- Tetto giornaliero per tutto il servizio (`max_total_per_day`, 30 di default) accanto ai limiti per persona.
- In Terraform `open_to_all_google_accounts` (spento di default) aggiunge il permesso a `allAuthenticatedUsers`.
- Informativa aggiornata: chi riceve il link vede il calcolo, e il servizio dice se è su invito o aperto.

Motore invariato (5.2): nessuna catena cambia. 222 test passano. Prossimi passi in `infra/README.md`, tappa 6.

In servizio lo stesso giorno. In dev il primo link si apriva (il server rispondeva 200) ma la pagina lo nascondeva dietro
il calcolo in corso: ora un link valido porta dritto al report. Prod aperto con l'immagine `107bd01`, che ringrazia anche
MeshCore Italia in fondo alla pagina. Un account non invitato è entrato in prod.

### 2026-12-17: uso in produzione dopo l'apertura, invito a provare dal report condiviso

Dati dal bucket `jobs` e dai log di Cloud Run, dal 2026-12-13 al 2026-12-17. Su 13 calcoli, 9 sono del proprietario e 1
è la prova `testcloud1`. Solo 2 altri account hanno lanciato calcoli (3 in tutto). Il calcolo condiviso il 2026-12-16
l'hanno aperto 12 account, e 10 di loro non hanno fatto altro. IP distinti al giorno: 2, 3, 2, 7, 14. La cache in cloud
occupa 21,4 GB (circa 0,45 $ al mese).

Chi apre un link guarda il report e si ferma lì. Ora, a chi non l'ha fatto, il report condiviso mostra in cima un riquadro
"Prova con il tuo punto". Il link (`/?riusa=ID`) apre l'app con le impostazioni di quel calcolo e l'arrivo vuoto, da
scegliere sulla mappa. È un link semplice, senza script, perché il report resta isolato nella sandbox. Al proprietario
e in casa il riquadro non compare. Motore invariato (5.2). 224 test passano. Da ricontrollare fra una settimana quanti
calcoli partono da un link.

Il modulo di calcolo si accorcia: in vista restano partenza, arrivo e altezza dell'antenna d'arrivo, e il pulsante
"Calcola collegamento" sale da fondo pagina a metà schermo. Il resto sta in tre sezioni chiuse ("Nuovi repeater e
ricerca dei siti", "Antenne e orizzonte dell'arrivo", "Repeater esistenti"). Ognuna dice quanti valori sono diversi dai
predefiniti, così i parametri riusati da un altro calcolo non passano inosservati. Gli stessi campi e valori predefiniti
di prima.

### 2026-12-19: link alle immagini satellitari, punti di quota fuori dai tetti (motore 5.3)

Cercando "Monte Linzone" su Google Maps si finiva sul parco di tralicci a 1 km dalla vetta. Ogni sito del report ha ora un
link "satellite" a Google Maps sulle coordinate esatte, con il segnaposto (branch `satellite-link`).

Nel calcolo Mirano → Milano a 45 km "quota 202" era il tetto di un capannone a Castelli Calepio, su un terrazzo dell'Oglio.
I punti di quota sono massimi locali del DSM Copernicus GLO-30, che include edifici e alberi: in pianura il punto più alto
di un rilievo vero è spesso un tetto. Nel calcolo a 45 km 5 punti di quota su 6 erano su suolo edificato.

Prima prova: spostare sul terreno aperto più alto entro 150 m i punti su area edificata. Quota 202 diventava quota 195 su
prato, 7 m più in basso, e la sua catena con Monte Linzone scendeva da 17,7 a 10,5 dB: il tetto valeva circa 7 dB di margine.
Ma quota 195 restava fra i capannoni (30% di costruito entro 150 m), con un ostacolo a 30–90 m verso Monte Linzone. Il DSM a
30 m appiattisce gli edifici e non vede quelli costruiti dopo il 2015, e l'antenna è a 1,5 m: lì il modello è ottimista.

Regola adottata: un punto di quota resta dov'è se la classe dominante entro 30 m non è edificato e il costruito entro 100 m
non supera il 20% (ESA WorldCover 2021). Altrimenti si sposta sul punto più alto entro 150 m che rispetta le stesse condizioni
(entro 30 m almeno metà prato, coltivo, arbusti, suolo nudo o muschi e al massimo un quinto costruito), oppure viene
scartato. Il report lo spiega fra le ipotesi e ricorda che il terreno è quasi sempre privato.

- `SITES_VERSION` 5 (la 4, con la sola prima prova, non è mai stata pubblicata): `mcplan.prepare` ha rifatto i 566
  riquadri in 21 minuti con tre processi, nessuno fallito. Dei 27.779 punti di quota ne cambiano o escono 1.632 (630 sotto
  i 300 m, 917 fra 300 e 800, 85 sopra); ne restano 27.114. Gli altri 78.028 siti sono identici.
- Scenari Santa Fosca (normale e discreto): identici a parte il numero del motore.
- Mirano → Milano (45 km), rifatto sull'host: prime due catene invariate (torre a 631 m sui colli di Bergamo, 14,0 e 15,0
  dB). Quota 202 esce; Monte Linzone sale al terzo posto, con un nodo nuovo passando da IZ2RLX_RPTR_Castelleone (14,4 dB).
  La rete nel frattempo è cambiata di poco (repeater collegati da 64 a 61).
- Mirano → Bergamasco, provato con la prima regola: catene diverse, ma il riferimento è del 2026-12-13 e la rete è
  cambiata (repeater collegati da 120 a 125): non è un confronto pulito.
- Restano fuori le chiome degli alberi, che il DSM vede allo stesso modo, e le altezze degli edifici nel profilo delle
  tratte (OSM le ha solo in parte).
- Prima di dare al cloud un'immagine con motore 5.3 vanno caricati i riquadri `v5_a3` con
  `scripts/upload_cloud_cache.sh`, altrimenti il cloud li rifà uno a uno.

225 test passano.


In servizio lo stesso giorno. Sull'host il container rifatto da `main` (`64c64fe`) calcola Mirano → Masaryk a 45 km in
88–90 s: torre a 631 m sui colli di Bergamo (1 nodo nuovo, 14,0 dB), poi Monte Linzone terzo (14,4 dB). Caricati i 566
riquadri `v5_a3` in `gs://meshcore-planner-cache`. Immagine `64c64fe` in dev (PR #22) e in prod (PR #23). In dev lo
stesso calcolo è stato fermato dopo 30 minuti: il bucket di cache di dev non ha riquadri preparati né l'archivio OSM, e
i 32 riquadri della zona si costruivano da Overpass, circa un minuto l'uno. In prod, con i riquadri pronti, 173 s e le
stesse prime catene dell'host. Il primo `terraform apply` in prod non aveva cambiato nulla perché la copia sull'host non
aveva ancora il merge: prima dell'apply serve `git pull`.

### 2026-12-20: dev solo per le modifiche che in casa non si provano

In cinque giorni ogni immagine è passata da dev prima di prod: 12 commit su `infra/envs/dev`, una PR e un `apply` in più a
rilascio. Dev ha trovato un solo difetto, il link di condivisione nascosto dietro il calcolo in corso (2026-12-16), che in
casa non si vede perché c'è un solo utente. I calcoli di prova valgono poco: il bucket di dev non ha i riquadri preparati
(il 2026-12-19 Mirano → Masaryk si è fermato a 30 minuti).

Deciso: le immagini con solo codice del planner si provano sul container dell'host e vanno direttamente in prod. Dev resta,
fermo e senza costi, per Terraform, IAP e condivisione, avvio dei job, gcsfuse e variabili solo del cloud (elenco
all'inizio di `infra/README.md`). Cosa fare dell'infrastruttura GCP si decide se il planner passa sulla VPS di MeshCore
Italia, che lo vorrebbe senza account Google. Motore invariato (5.3).

### 2026-12-20: raccolta continua dei collegamenti dall'analyzer MeshCore Italia

MeshCore Italia offre una VPS (4 vCPU, 4 GB, 80 GB, Ubuntu 24.04, `planner.meshcoreitalia.it`) e consente di interrogare
l'API dell'analyzer in modo continuo, con un carico ragionevole.

- Confronto con la raccolta di 48 ore (2026-12-07/09), pacchetti flood, hash di almeno 2 byte univoci sulla mappa, archi
  entro 150 km: l'analyzer ritrova 327 dei 343 archi del bot attivi in quella finestra (95%; 253 su 263 di quelli con
  almeno 5 osservazioni) e nella stessa zona ne trova 976. Un arco condiviso è sentito in mediana da 40 osservatori.
  Dei 16 archi visti solo dal bot, i 6 più osservati partono da Mirano, il repeater vicino al bot: è l'ultimo tratto di
  rete intorno al bot, che nessun osservatore sente. La finestra del bot è approssimata (archi il cui intervallo di
  osservazione copre le 48 ore) e gli hash sono risolti con la mappa di oggi.
- `mcplan.edgecollect`: una richiesta a `api/packets` ogni 8 minuti con 2 minuti di sovrapposizione, ricezioni
  deduplicate per id. Salva in `cache/analyzer_edges/edges.db` coppie di hash per giorno (conteggio e ore), osservatori
  per coppia, segnale dell'ultimo salto per osservatore e giorno, posizioni degli osservatori ogni 6 ore e ogni
  richiesta, così i buchi oltre la finestra dell'API restano noti. Dopo un errore la pausa raddoppia fino a un'ora.
- In servizio sull'host dal 2026-12-20 20:33 UTC (`scripts/mcplan-edges.service`). Prima richiesta: 264 pacchetti, 3 667
  ricezioni, 1 554 coppie di hash, 449 osservatori. Il server non comprime le risposte: 2-3 MB a richiesta, circa
  500 MB al giorno. Con la compressione attiva sul loro Caddy sarebbero circa 10 volte meno; il raccoglitore la chiede già.
- Il motore non usa ancora questi dati. Motore invariato (5.3). 233 test passano.

### 2026-12-25: PVGIS fermo, il report esce anche senza verifica solare

In prod 12 calcoli su 14 finiti in errore nello stesso giorno. PVGIS è fuori servizio fino al 3 gennaio 2027 compreso e
reindirizza a una pagina HTML con stato 200. La ricerca delle catene finiva, poi la verifica solare interrompeva il
calcolo. In più `solar._get` salvava la risposta prima di leggerla: 7 pagine HTML in
`gs://meshcore-planner-cache/solar/` avrebbero fatto fallire quei siti anche a servizio ripristinato.

- In cache entrano solo risposte JSON con i dati attesi; un file non valido già presente viene riscaricato.
- Se PVGIS o Open-Meteo non rispondono il report esce lo stesso, con una nota sui siti senza verifica. Dopo il primo
  guasto si usano solo i dati già in cache, senza altre richieste. Un sito rifiutato (HTTP 400) non ferma gli altri.
- Attese più corte: 2 tentativi da 90 s invece di 3 da 300 s (un calcolo aveva perso 7 minuti).
- Prova sul container dell'host con PVGIS fermo, zona Cinque Torri: report completo in 21 s. Catene e motore invariati
  (5.3). 242 test passano.

### 2026-12-25: guasti degli altri servizi esterni

Dopo PVGIS, rivisti tutti i servizi esterni. Il più esposto era la mappa MeshCore: passate 24 ore dall'ultimo
scaricamento, un suo guasto faceva fallire ogni calcolo anche con la copia vecchia sul disco, e una pagina HTML con stato
200 la sovrascriveva.

- **Mappa dei repeater**: la risposta entra in cache solo se è una lista con almeno un repeater. Altrimenti si usa la copia
  vecchia, senza limite di età, con un avviso nel report; si richiede dopo 10 minuti. Senza alcuna copia l'errore è chiaro.
- **Leaflet**: servito dalla web app e incluso nei report (circa 150 kB in più ciascuno), non più da cdnjs. Nei report
  vecchi viene inserito quando si aprono dalla web app.
- **Mapterhorn e Copernicus**: una risposta che non è un'immagine o un GeoTIFF non viene salvata; un riquadro Mapterhorn non
  valido già in cache si riscarica. Copernicus ha un timeout (60 s): prima un collegamento bloccato teneva fermo il calcolo.
- **WorldCover**: un collegamento fermo da 30 s viene chiuso. Se manca il terreno o il suolo di una zona nuova il calcolo si
  ferma e dice quanti riquadri sono già pronti.
- Prova su Santa Fosca: catene e siti identici prima e dopo, e anche con la mappa che risponde HTML e la copia di 3 giorni.
  Pagina e report si vedono senza Internet (manca solo lo sfondo OpenTopoMap). Motore invariato (5.3). 256 test passano.

### 2026-12-25: motore 5.4, repeater spostati

"Salzano In Test" (`678b66`) è rimasto accanto al bot di Mirano fino alle 12:00 di oggi (advert diretti a circa -19 dBm),
poi è stato portato a Salzano, a 1,5 m dal suolo. La mappa lo dà già a Salzano, quindi il motore gli attribuiva lì
cinque link visti da Mirano, compreso QDP RPT 1 Cesen a 46,7 km, e lo contava come repeater ben osservato
(1 493 percorsi in 8 giorni).

- `config/moved_repeaters.toml`: chiave e ora dello spostamento. Le osservazioni del bot precedenti non contano, né come
  link osservati né come verifica del repeater. Una riga del bot rivista dopo lo spostamento torna valida.
- Sul database del bot: archi da 759 a 754, repeater osservati da 202 a 201; cambia solo Salzano.
- Scenari Santa Fosca (normale e discreto): identici, a parte il numero di versione. 260 test passano.
- Da fare con il repeater sul tetto (circa 6 m): confronto dei vicini e degli SNR prima e dopo. A 1,5 m i link visti sono
  validi, quelli non visti non dimostrano nulla.

### 2026-12-29: misure ripetibili della ricerca (P0.1 ridotto)

Primo passo di `MESHCORE_ITALIA.md`. Motore invariato (5.4).

- `python -m mcplan.bench`: otto casi fissi (`config/bench.toml`), ognuno in un processo suo. Misura coppie, siti, tempo,
  memoria di picco e catena, e confronta con una misura salvata avvisando se mappa o link osservati sono cambiati.
- Riferimento in `data/bench_2026-12-29.json`, corridoio di 15 e 30 km, 4 processi radio. A 30 km: Santa Fosca 21,1 s,
  Brunico 29,9 s, Innsbruck 75,5 s. Memoria al massimo 0,77 GB a dati pronti.
- Con 15 km Santa Fosca, Brunico e Ferrara mantengono costo e margine. Mantova → Cremona passa da costo 5 a 7, Cremona →
  Alessandria da 2 a 5 e Sospirolo → Innsbruck non trova più nulla (a 30 km 4 nodi nuovi, 15,5 dB). Il raggio
  iniziale resta 30 km: per restringerlo serve una regola che allarghi anche quando la catena trovata è costosa.
- 265 test passano.

### 2026-12-29: quante osservazioni servono a un link del bot (P0.3, misure)

- Nuova sezione facoltativa `[observed]` degli scenari: `min_count` e `max_age_days`. Default come prima, motore 5.4.
- Su 787 coppie il modello mette sotto 0 dB il 42% di quelle viste una volta e il 20% di quelle viste almeno 10 volte.
- Sette regole su otto casi fissi e due scenari Santa Fosca: stessi siti nuovi, costi e margini. Cambia solo l'aggancio di
  Mirano → Santa Fosca (web), da Tambre (link visti 2 e 1 volte) a GOLDRAKE One (15 e 10), con almeno 3 osservazioni
  o con 2 negli ultimi 14 giorni. Tabella in `MESHCORE_ITALIA.md`. 266 test passano.
- I primi dieci casi contenevano pochi link osservati, quindi prova ripetuta su 24 collegamenti del Nord-Est, 10 dei quali
  poggiano su link osservati. Con almeno 3 osservazioni costi e margini restano uguali e tre percorsi fragili passano a
  link più visti (Belluno → Sappada da 1 a 10, Rovigo → Bologna da 1 a 12, Chioggia → Ravenna da 2 a 7). Con almeno 5, o 2
  negli ultimi 14 giorni, Tarvisio perde 5 dB. Quattro casi aggiunti a `config/bench.toml`.

### 2026-12-29: motore 5.5, almeno 3 osservazioni per un link del bot

- Un link visto dal bot una o due volte non alza più il margine a 10 dB: vale la previsione. `OBSERVED_MIN_COUNT` in
  `search.py`, modificabile con `[observed].min_count`. Il report mostra volte, versi e ultima ricezione di ogni tratta.
- Scenari Santa Fosca (normale e discreto): testo e GeoJSON identici, a parte il numero di versione.
- Dodici casi fissi (`data/bench_2026-12-29_5.5.json`): costi e margini invariati. Mirano → Santa Fosca (web) si aggancia a
  GOLDRAKE One invece di Tambre, Chioggia → Ravenna passa da link visti almeno 7 volte invece di 2.
- Brunico cambia un sito nuovo, ma per la mappa scaricata nel frattempo: con la regola vecchia il risultato è lo stesso. La
  coppia di repeater più vicina ora arriva a IT-BZ-Versciaco-Mirko e sposta la fascia. È la fragilità di P2.4.
- 24 collegamenti del Nord-Est: 23 catene identiche, cambia Chioggia → Ravenna. 267 test passano.

### 2026-12-29: motore 5.6, corridoio adattivo nella web app

- `[gap].auto.start_km` (web app: 15 km): prima la fascia stretta, poi `pad_km` se la catena migliore costa più di 2 o manca
  una coppia senza relay in comune (`search.narrow_is_enough`). I link già calcolati si riusano.
- Scelta della regola: 32 collegamenti a 10, 15, 20 e 30 km. Dei 14 con costo 1 o 2 a 15 km nessuno migliora a 30, degli altri 12
  migliorano 6.
- Dodici casi fissi (`data/bench_2026-12-29_5.6.json`): stesse catene, Santa Fosca da 21,9 a 6,8 s, Brunico da 25 a 29 s. 24
  collegamenti: costi invariati, 28% di coppie in meno, cambia Bologna → Rimini (11,3 dB invece di 12,2).
- Scenari Santa Fosca identici (non usano `start_km`). 271 test passano.
- Trovato un limite preesistente, non corretto: `max_relays` cresce con i nodi nuovi e a Maniago → Longarone esclude la catena da 2
  nodi nuovi con 6 relay (P1.8 in `MESHCORE_ITALIA.md`).

### 2026-12-29: motore 5.7, meno nodi nuovi con più repeater esistenti

- Il limite ai relay cresceva con i nodi nuovi (uno in più): Maniago → Longarone proponeva 3 nodi nuovi, ne bastano 2 con 6 relay.
  Ora, trovata una catena da N nodi nuovi, si prova N−1 con al massimo 6 relay (`search.SAVING_RELAYS`).
- Provati 6 e 8 relay sui collegamenti di prova: 3% e 12% di coppie in più, stesso unico caso risolto. Alzare il limite per
  tutte le ricerche costava molto di più, senza altri vantaggi.
- Tredici casi fissi (`data/bench_2026-12-29_5.7.json`) e scenari Santa Fosca: nessun'altra catena cambia. 273 test passano.
- GCP aggiornato alla 5.6 (PR #36).

### 2026-12-29: i calcoli sopravvivono a un riavvio

- All'avvio la web app rimette in coda i calcoli rimasti in attesa, nell'ordine originale. Quello che era in corso riparte
  per primo, una volta sola; alla seconda interruzione va in errore.
- Un calcolo viene fermato con tutti i suoi processi dopo 30 minuti (`MCPLAN_JOB_TIMEOUT_S`), come già su GCP. Il più lungo
  nello storico di casa è durato 214 s.
- La pagina mostra quanti calcoli ci sono prima del proprio: prima contava anche quelli arrivati dopo.
- Provato in un container separato: arresto normale, kill e tempo scaduto. 275 test passano. Il motore resta alla 5.7.

### 2026-12-29: accesso senza account

- Nuova modalità `MCPLAN_ACCESS=anonymous` (`mcplan/sessions.py`): l'utente è un cookie casuale, salvato solo come impronta. Nasce al
  primo calcolo, nome o link aperto. Casa e GCP non cambiano modalità.
- Limiti per IP (in memoria, con una chiave che cambia ogni giorno) e per tutto il servizio, cancellazione dopo 365 giorni,
  pulsante «Elimina tutti i miei dati», informativa dedicata. Se manca una variabile necessaria il servizio non parte.
- Per tutti: report salvati compressi (`report.html.gz`, i vecchi si aprono ancora), pulsante «Scarica», avviso sui report
  con più di 60 giorni.
- Provato in un container separato con due profili Chromium isolati: calcolo, download, link, eliminazione. Un IP falsificato
  in `X-Forwarded-For` non aggira il limite. 298 test passano. Il motore resta alla 5.7.

### 2026-12-29: avvisi sui link osservati che il modello esclude

- Il report segnala in cima alla catena i link visti dal bot con margine previsto sotto 0 dB (`mcplan/doubts.py`), e i repeater
  con almeno 5 link osservati di cui il 70% sotto 0 dB: probabilmente non sono dove dice la mappa. Solo avvisi: motore 5.7,
  stesse catene, 0,1-0,3 s in più per report.
- Fra i 556 link visti almeno 3 volte sono sotto 0 dB il 30% di quelli in un solo verso (99 su 326) e il 13% di quelli nei due
  versi (30 su 230). Il verso mancante è quindi un indizio più forte di quanto si pensasse.
- Casi trovati: QDP RPT 2 S.Gallo ha 19 link su 21 sotto 0 dB. Mirano → Santa Fosca (calcolo web) si aggancia a GOLDRAKE One tramite un
  link con WPT-IRK Mestre a −38 dB, visto 10 volte in un solo verso. Chioggia → Ravenna passa per Mirano → Hathor a −26 dB, visto 7
  volte in un solo verso.
- Aperto: nella graduatoria questi link contano ancora 10 dB. Cambiarlo richiede una nuova versione del motore.

### 2026-12-29: misura di una regola più severa per i link osservati

- Provate tre regole che tolgono la qualifica di "osservato" ai link in contrasto con il modello, su 24 collegamenti
  (`config/bench_routes.toml`) e 13 casi fissi. Dati in `data/observed_rules_2026-12-29.json`. Nessuna è attiva: motore 5.7.
- Oggi la prima catena usa link osservati sotto 0 dB in 9 collegamenti su 24.
- Con le tre regole cambia la prima catena in 3 collegamenti su 24. Chioggia → Ravenna resta senza catena: il suo unico passaggio è
  Mirano → Hathor, −26 dB, visto 7 volte in un solo verso. Mirano → Ravenna non risulta più collegata senza salti deboli.
- Mirano → Santa Fosca cambia aggancio, con gli stessi siti nuovi, lo stesso costo e lo stesso margine (16,6 dB).
- Alternativa da misurare: tenere questi link, ma contarli come salti deboli.

### 2026-12-29: motore 5.8, i link visti in un solo verso e molto sotto la previsione non contano

- Caso che ha deciso: Mirano → Hathor (96 km, −26 dB) era "osservato" con 7 osservazioni. Nei percorsi salvati sono 4 pacchetti, 3 nella
  notte fra il 25 e il 26 dicembre, sempre da Hathor verso Mirano. Tre trace `0221,afd0,0221` del 29 dicembre: Mirano li ha ritrasmessi,
  da Hathor nessuna risposta. Probabile propagazione eccezionale.
- Regola: visto in un solo verso **e** previsto sotto −10 dB (`search.ONE_WAY_MIN_DB`). Un link visto nei due versi conta sempre.
- I giorni diversi non separano i link: in un solo verso sono sotto 0 dB il 30% di quelli visti in 1 giorno e il 30% di quelli
  visti in 5-9 giorni. Hathor ne conta 3. Aggiungere almeno 2 giorni non cambia nessuno dei 24 collegamenti; con 3 giorni cambiano 7
  catene e Mirano → Agordo richiede un nodo in più; con 5 ne cambiano 10. Dati in `data/observed_rules_days_2026-12-29.json`.
- Effetti: riga 5.8 della tabella "Versioni del motore" nel README. Tredici casi fissi in `data/bench_2026-12-29_5.8.json`. 303 test passano.

### 2026-12-30: il report mostra la catena completa, dalla partenza

- Segnalazione su Mirano → Dalla Teresa: l'avviso diceva "Mirano → 567a1959" e la catena cominciava dall'aggancio (Bepo Gobo),
  senza Mirano. Il codice era l'inizio della chiave di SPV_RipeVal: il nome si cercava solo fra i siti delle catene.
- Ora ogni catena si legge dalla partenza (`report.full_path`): sotto il titolo, nelle schede, nell'elenco dei calcoli della web app e
  in un riquadro con distanza, margine e stato di ogni tratta. La mappa inquadra tutto il percorso.
- I margini riassuntivi valgono dall'aggancio in poi, e ora il testo lo dice: qui 20,2 dB, ma Mirano → SPV_RipeVal è a −1,5 dB.
- "Prossimi passi" chiedeva sempre due nodi portatili. Ne basta uno se all'altro capo c'è un repeater già in funzione, due solo
  se non ce n'è nessuno. Se la catena usa tratte osservate ma escluse dal modello, consiglia un trace.
- Solo presentazione: motore 5.8, stesse catene. 304 test passano.

### 2027-01-02: due settimane di archi dall'analyzer, primo confronto con il bot

Comando `scripts/compare_edges.py` (circa 30 s, sola lettura), riepilogo in `data/analyzer_edges_vs_bot_2027-01-02.txt`. Hash di almeno
2 byte univoci fra i repeater della mappa nel riquadro 35–48,5 N, 6–19,5 E. "Robusto" = visto in almeno 3 giorni e da almeno 2 osservatori.

- **Raccolta**: 13 giorni, 2,4 ore perse. 12 998 archi senza direzione entro 150 km, 7 935 robusti, 5 228 robusti nei due versi.
  Dei robusti dei primi 6 giorni interi l'87% lo è anche nei 6 successivi.
- **Accordo con il bot** (riquadro del bot): ritrovati 368 dei 380 archi con almeno 3 osservazioni visti l'ultima volta durante la
  raccolta (97%). Degli 11 mancanti più osservati, i 10 elencati partono tutti da Mirano o da Salzano: l'ultimo tratto verso il bot.
- **Archi in più** (riquadro del bot): 1 096 robusti, di cui 529 (48%) mai visti dal bot. Fuori dal Nord-Est il bot non vede quasi
  nulla: 5 433 archi robusti a Nord-Ovest, 524 al Centro, 548 fra Sud e isole.
- **Qualità**: previsti sotto 0 dB il 31% dei robusti nel riquadro, contro il 25% degli archi del bot con almeno 3 osservazioni (soglia
  attuale del motore). Chiedendo anche i due versi si scende al 26%, con 7 giorni al 23%. Collisioni casuali stimate al 2% al massimo.
- I 427 archi robusti oltre 150 km partono soprattutto da siti in quota (Slavnik, Beigua, Generoso, Tomatico), mediana 180 km: in parte
  possono essere collegamenti reali. Restano esclusi dalla pianificazione.
- **Rete**: gli archi robusti nei due versi collegano 1 245 repeater in una componente che contiene 115 dei 119 verificati dal bot; 956
  degli altri stanno oltre 100 km. Nel Sud e nelle isole restano due reti separate, di 88 e 25 repeater.
- Limiti: gli hash sono risolti con la mappa di oggi; il 26% delle coppie di hash non trova un repeater sulla mappa; il margine del
  modello usa antenne a 3 m ed è un confronto fra gruppi, non una prova sul singolo link.
- Proposta, da decidere a metà gennaio: usare gli archi visti in almeno 3 giorni, da almeno 2 osservatori e nei due versi, in aggiunta
  al bot e non al suo posto. Motore invariato (5.8). 304 test passano.
