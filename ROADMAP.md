# MeshCore Planner — roadmap verso una web application affidabile

Per le attività verso MeshCore Italia, vedi il [registro delle prestazioni e della migrazione VPS](MESHCORE_ITALIA.md).

Questa roadmap separa tre livelli che non vanno confusi:

1. **preselezione**: ridurre molti siti possibili a poche alternative sensate;
2. **validazione tecnica**: quantificare l'incertezza radio, energetica e logistica;
3. **produzione**: rendere il servizio generale, sicuro e operabile.

Il planner, finché non completa la Fase 2, va presentato come strumento di preselezione. Una tratta
"promettente" richiede sempre una prova radio sul posto.

## Direzione (2026-12-08): collegare due punti attraverso la rete esistente

Lo strumento risponde a una domanda generale: **come collego A e B?**

- **A** è un repeater esistente che il mio nodo raggiunge (vale come verificato, "dichiarato
  dall'utente"), oppure un punto qualsiasi: in quel caso è un **companion basso** (palmare, 1,5 m).
- **B** è un repeater esistente oppure un punto, anche lui un companion basso per default.
- Prima risposta: A e B sono **già collegati** dalla rete esistente? Con quale percorso e con quale
  evidenza (link osservati dal bot, previsti forti, previsti deboli)?
- Se no: dove mettere il **minimo numero di repeater nuovi**, solari e in luoghi isolati, per
  collegare quello che A raggiunge con quello che raggiunge B.

Il caso Santa Fosca (rete vista dal bot → Thule) resta un caso particolare: A è la rete verificata.

### Passo 1 — partenza e arrivo qualsiasi, verifica di copertura — fatto 2026-12-08 (motore 3.0)

- [x] Endpoint come repeater della mappa (chiave pubblica) o come punto; un punto senza hardware
  esplicito è un companion basso.
- [x] Con una partenza esplicita, il grappolo di A: i repeater attivi raggiungibili da A con link
  osservati dal bot o previsti, senza limite di salti, con lo stesso percorso "meno salti deboli"
  della rete verificata. Ogni repeater del grappolo può fare da aggancio; i salti dal companion A
  non contano come salti deboli della rete.
- [x] Un link osservato dal bot fra due repeater vale anche come salto di una catena, anche se il
  modello lo prevede debole.
- [x] Se B è già raggiungibile senza salti deboli, niente ricerca di siti nuovi: il report dice
  "già collegati" e mostra il percorso.
- [x] Web app: partenza e arrivo scelti anche cliccando un repeater sulla mappa; companion basso
  come default dei punti.

### Passo 2 — il grappolo di B e il ponte fra i due — fatto 2026-12-08 (motore 3.1)

- [x] Grappolo di B (repeater che raggiungono B); la ricerca collega i due grappoli e non solo
  un aggancio al punto B.
- [x] Zona dei siti nuovi: il corridoio fra i punti più vicini dei due grappoli, non un cerchio
  attorno all'arrivo.
- [x] Report "non collegati": i due grappoli sulla mappa e la distanza minima fra loro.
- [ ] Corridoio scelto sulla coppia di repeater più vicina: provare più coppie o la linea A–B quando
  le due reti sono lontane. Il tetto di 1 grado quadrato non c'è più (fascia a nastro, motore 4.2).

### Passo 3 — togliere le ipotesi venete — fatto 2026-12-08 (motore 3.2)

- [x] Niente lista `proven` fissa e niente riquadro della rete spostato verso sud-ovest nella web app:
  `[backbone].auto` legge la rete attorno all'arrivo e al repeater verificato dal bot più vicino.
- [x] Coordinate accettate in tutta Europa (preset EU a 869 MHz); la mappa parte dall'ultimo calcolo.
- [x] Pannello solare dell'arrivo su parete ovest solo se lo scenario lo dichiara.
- [x] Testi del report generali: la taratura è dichiarata come dato (bot in pianura veneta), non come area.
- [ ] Il bot si legge ancora solo nel riquadro 43,5–47,2 N, 10,5–14,2 E (`nodes.repeaters()` di
  default in `observed.edges` e `bot_activity`): fuori da lì niente link osservati né rete verificata.
  Allargarlo aumenta le collisioni dei prefissi a 2 byte (vedi Fase 3).

### Passo 4 — distanze lunghe

- [x] Limite di 120 km in linea d'aria fra partenza e arrivo nella web app (2026-12-08), in attesa
  della ricerca nuova. Misura su Sospirolo → Brunico (cache calda): 3 nodi nuovi 80 s, 0,8 GB;
  4 nodi 281 s, 459 mila link, limite di 300 mila catene raggiunto, 2,24 GB nel processo principale
  (oltre il `mem_limit` del container) e risultato peggiore (la catena a 2 nodi non compare più);
  5 nodi fermato a 6 minuti e 2,4 GB.
- [ ] Ricerca del percorso migliore diretta al posto dell'enumerazione delle catene, corridoio a nastro
  lungo A–B, dati OSM/DEM e link caricati a tratti: piano in `LONG_RANGE_PLAN.md`.
  - [x] Passo A: link compatti in memoria, stop pulito vicino al limite di memoria (2026-12-10).
  - [x] Passo B: ricerca a etichette (motore 4.0, 2026-12-10). Brunico a 4 nodi nuovi ritrova la
    catena a 2 nodi, 0,71 GB invece di 1,92 GB nel processo principale.
  - [x] Passo C: controllo rapido dei link e limite geometrico (A\*) sulle coppie da calcolare
    (motore 4.1, 2026-12-10): Brunico in metà tempo con risultati identici; budget di nodi nuovi
    adattivo a scelta (`[search].extra_new`).
  - [x] Passo D: corridoio a nastro, siti in cache per riquadro (motore 4.2, 2026-12-10). Sospirolo →
    Innsbruck (136 km) e → Salisburgo (199 km) trovano catene con 4 nodi nuovi sotto 1 GB; primo
    calcolo 13-15 minuti per i riquadri, poi 90 s.
  - [x] Passo E: limite della web app alzato a 300 km, budget di nodi nuovi adattivo (motore 4.3,
    2026-12-10). Misure nel container in `PLAN.md`.

## Fase 0 — correttezza immediata

- [x] Correggere il filtro OSM delle strade con accesso veicolare vietato.
- [x] Imporre 10 dB di margine minimo per default, evitando che una catena marginale vinca solo perché usa meno nodi.
- [x] Versionare la cache di accessibilità quando cambiano le regole di calcolo.
- [x] Aggiungere test per strade private, `motor_vehicle=no`, parcheggi e track.
- [x] Rigenerare gli scenari Santa Fosca e confrontare siti, tempi e graduatoria con i risultati precedenti.
- [x] Rendere sicuro l'inserimento dei dati JSON nel report HTML.
- [x] Eliminare date di cutoff assolute e introdurre finestre temporali relative/configurabili.
- [x] Calcolare la freschezza da `updated_date` della mappa (ora di ricezione) e non da `last_advert`
  (orologio del nodo): 40 repeater su 146 nell'area risultavano "dead" per un RTC fermo al 2024/1970,
  tra cui `IT-VEN-Sospirolo-L`, aggancio della catena Santa Fosca, visto 60 volte dal bot (2026-12-06).

**Gate:** suite automatica verde e nessun sito favorito da una strada esplicitamente privata o vietata.

Risultato del primo riesame (2026-11-24): nello scenario normale i candidati accessibili scendono da
circa 690 a 408, ma la prima catena resta Sospirolo–Col Mat–Fertazza–Thule con gli stessi tempi e un
margine minimo previsto di 18,1 dB. Anche la variante discreta resta APOLLO 26–Col Mat–Monte Pore–Thule.
La freschezza usa ora finestre relative configurabili (default 14/180 giorni), senza date di calendario
incorporate nel codice; gli advert con orologio futuro oltre la tolleranza restano classificati come ignoti.

## Fase 1 — linguaggio e incertezza esplicita — completata 2026-11-24

- [x] Evitare che il report presenti una previsione non validata come garanzia di affidabilità.
- [x] Esporre in web app guadagno e perdite d'antenna separati per endpoint e nuovi repeater.
- [x] Mostrare nel report la sensibilità del margine con antenne da 2, 4 e 6 dBi.
- [x] Aggiungere preset con provenienza ufficiale e controllo automatico del limite ERP.
- [x] Modellare un diagramma verticale parametrico (HPBW + tilt) quando disponibile.
- [x] Mostrare per ogni tratta quali input sono misurati, dichiarati, stimati o assunti.
- [x] Separare quota nominale, incertezza di posizione e micro-siting entro un raggio configurabile.
- [x] Calcolare scenari pessimistico, nominale e favorevole per altezza antenna e fattore `k`.
- [x] Penalizzare l'accumulo di salti soltanto previsti nel backbone.

**Gate:** ogni catena espone chiaramente il proprio livello di evidenza e il suo link più debole chiude
(margine ≥ 0 dB) anche nello scenario pessimistico configurato; altrimenti il report la segnala con
"nel caso peggiore non chiude". Fino al 2026-12-06 il caso pessimistico chiedeva gli stessi 10 dB del
nominale e marcava come "sperimentali" tutte le catene.

Verifica end-to-end (2026-11-24): con nuovi repeater configurati a 6 dBi e soglia esplorativa 0 dB,
il minimo assoluto era APOLLO 26–Monte Pore–Thule con un solo nodo ma appena 2,3 dB di margine. Con la
soglia prudente predefinita di 10 dB la proposta torna a due nodi e ogni salto previsto supera il gate.

## Fase 2 — validazione radio nelle Dolomiti

Le misure in quota sono sospese per la stagione invernale e riprenderanno quando i siti saranno
accessibili. È stato anticipato il primo lavoro della Fase 3: sorgente e destinazione configurabili.
Si può collaudare il protocollo su tratte accessibili, con ricezioni riuscite e mancate, per
verificare la raccolta e la validazione dei dati.

- [ ] Aggiungere preset basati su diagrammi realmente misurati a 869,6 MHz quando saranno disponibili file di misura del produttore o di laboratorio.
- [x] Definire un protocollo di misura ripetibile: hardware, potenza, antenna, quota, orientamento,
  meteo, RSSI/SNR e risultato positivo/negativo.
- [ ] Provare prima Fertazza–Thule, poi Col Mat–Fertazza.
- [ ] Prima prova in solitaria a Cima Vallon Scuro verso il ripetitore Mirano (checklist in
  `FIELD_TEST_PROTOCOL.md` §7): trace dal telefono più registro del bot, estratto con
  `mcplan.fieldbot`.
- [ ] Raccogliere anche coppie negative, non soltanto link osservati (negativi **deboli** dal bot
  fatti il 2026-12-06; mancano negativi verificati sul campo).
- [ ] Stimare errore, falsi positivi e falsi negativi per classe LOS/Fresnel/diffrazione (parziale:
  `mcplan.negatives`, vedi sotto; il tasso di falsi positivi resta solo un limite superiore).
- [ ] Calibrare soglie probabilistiche, senza usare una sola perdita empirica globale come garanzia.

Analyzer MeshCore Italia (2026-12-06, `data/calibration_analyzer_2026-12-06.txt`): 2 ore, 197 tratte con
RSSI misurato da 49 osservatori. Modello ottimista di ~14 dB oltre la perdita di sistema (dev. std 19 dB),
meno sulle tratte lunghe (-4 dB a 30-60 km, n = 18). Servono una raccolta di più giorni, concordata con
MeshCore Italia, e posizioni verificate degli osservatori prima di usarlo per tarare.
Raccolta di 48 ore (2026-12-09, `data/calibration_analyzer_2026-12-09.txt`): 989 952 ricezioni ma solo
321 tratte (la rete è stabile, più tempo non porta tratte nuove). Stesso risultato: -14,0 dB in mediana,
-3 dB a 30-60 km (n = 24). Proposta: perdita e margine invariati. Il passo utile ora sono osservatori verificati e
prove sul campo, non altre raccolte passive.

Negativi deboli (2026-12-06, `data/calibration_negatives_2026-12-06.txt`): 13 giorni di advert del bot,
109 repeater ben osservati, 1624 coppie entro 60 km (346 osservate). La frazione osservata cresce col
margine previsto (6% sotto 0 dB, 42% a 10–20, 77% sopra 30); AUC 0,83, 0,90 tra nodi Prealpi/Dolomiti.
Falsi negativi forti 54/346, concentrati su pochi nodi con posizione dubbia (S.Gallo 15) e su tratte
diffrattive prealpine che il modello sottostima (APOLLO 26–Sospirolo +1,3 dB, visto 60 volte).

**Gate:** dataset montano con positivi e negativi e metriche pubblicate; le etichette di confidenza
corrispondono a prestazioni misurate.

## Fase 3 — ottimizzazione generale

- [x] Modellare sorgente e destinazione come due endpoint configurabili.
- [ ] Generare candidati DEM anche nella modalità normale, con pruning progressivo.
- [x] Sostituire i casi speciali 0/1/2 relay con una ricerca multi-hop lazy sul grafo (2026-12-07,
  motore 2.1: `find_chains`, verificata contro l'enumerazione completa su grafi casuali).
- [x] Produrre alternative Pareto: minimo numero di nodi, massimo margine, accessibilità e resilienza
  (2026-12-07, motore 2.2: frontiera su nodi, siti problematici, margine e cammino; la resilienza è
  coperta dalla soluzione ridondata, non come criterio della singola catena).
- [x] Offrire una soluzione minima e una ridondata, evitando un singolo punto di guasto (2026-12-07,
  motore 2.2: coppia di catene senza relay in comune, agganci diversi se possibile).
- [x] Considerare verificato dal bot solo un repeater ricevuto con regolarità, non uno visto una volta
  come hop (2026-12-06, motore 1.1: escludeva per errore l'isola altoatesina).
- [x] Decidere quanto pesa un aggancio solo previsto rispetto a un nodo nuovo (2026-12-07, motore 2.0):
  ogni salto solo previsto sotto 30 dB fra aggancio e rete verificata conta come un nodo nuovo, e a
  parità vince l'aggancio verificato. Soglia da rivedere con la taratura della Fase 2.
- [x] Scegliere il percorso verso la rete verificata con meno salti deboli, non con meno salti
  (2026-12-07, motore 2.2: Dijkstra su tutti i link del backbone).
- [ ] Due punti con le stesse coordinate (visto il 2026-12-13): `link.analyze` divide per zero e dà margine NaN. La
  tratta viene scartata, salvo che il bot l'abbia osservata: in quel caso il NaN entra nell'ordinamento. Va deciso come
  trattarla, con una prova dedicata e una nuova versione del motore.
- [ ] Leggere gli archi del bot su un riquadro più ampio (oggi 10,5–14,2 E): i ponti via Emilia e Lombardia
  restano invisibili.
- [x] Verificare i repeater lontano dal bot con l'analyzer MeshCore Italia (2026-12-10, motore 3.3):
  sentiti in 3 giorni su 7, oltre 100 km dai verificati del bot; storico giornaliero della lista nodi.
- [x] Raccoglitore continuo degli archi dall'analyzer (2026-12-20, `mcplan.edgecollect`): consenso di MeshCore Italia
  all'interrogazione regolare dell'API. Solo aggregati in SQLite, servizio utente sull'host.
- [ ] Dopo qualche settimana di raccolta: confronto con il bot su dati continui, poi uso degli archi dell'analyzer nel
  motore (nuova `ENGINE_VERSION`; la regola dei 100 km dal bot va ripensata). Da decidere se il bot resta una fonte.
  Primo confronto il 2027-01-02 (`scripts/compare_edges.py`): ritrovato il 97% degli archi del bot, proposta di usarli in
  aggiunta al bot. Da ripetere a metà gennaio prima di toccare il motore.
- [ ] Usare come nodi anche i repeater presenti solo sull'analyzer (112 il 2026-12-10, 74 al Sud).
- [x] Tempi di calcolo senza cambiare i risultati (2026-12-15): mappa dei nodi letta una volta, verifica solare
  con i dati di un sito letti una volta per le quattro varianti, processi dei link avviati una volta per calcolo.
  Job web Santa Fosca da 60 a 37 s, report identico byte per byte.
- [ ] Salvare su disco i link già calcolati: oggi la voce più lunga di un calcolo (espansione a 3 relay: 16 s su
  37) rifà ogni volta le stesse coppie di siti. Da decidere come invalidarli (modello, DEM, parametri delle stazioni).
- [x] Letture da gcsfuse nel cloud (2026-12-16): il terreno letto a pezzi costava 32 s ai primi link. Con la cache dei
  file di gcsfuse e la georeferenziazione dei riquadri in un `.geo.json`, Santa Fosca da 108 a 71 s.
- [ ] Nel cloud restano 18 s dalla richiesta all'avvio del job: capire quanto pesa l'immagine e quanto Cloud Run.

**Gate:** il risultato è il minimo rispetto all'insieme di candidati e vincoli dichiarati, senza un limite
strutturale fisso a due relay.

## Fase 4 — energia e installabilità

- [ ] Validare temperatura del box, consumo reale e tensione batteria con telemetria invernale.
- [ ] Correggere il modello della capacità recuperabile dopo il riscaldamento della batteria.
- [ ] Aggiungere scenari neve/galaverna, degrado, orientamento e indisponibilità stagionale degli accessi.
- [ ] Trattare permessi, proprietà, aree protette e manutenzione come vincoli verificabili/manuali
  (avviato: preferenza per siti discreti; note sull'iter in PLAN.md, 2026-12-06).
- [x] Aree protette mappate in OSM come relazione (gran parte dei parchi): prima non contavano
  (motore 5.2, 2026-12-13; confronto in `PLAN.md`).
- [x] Penalizzare (o escludere a scelta) i siti vicini a trasmettitori potenti che possono rendere
  sordo il ricevitore LoRa; classificazione dai tag OSM e voci verificate in `config/transmitters.toml`.
- [x] Segnalare i siti con accesso impegnativo e penalizzare quelli alpinistici; ferrate fuori dalla rete
  a piedi (2026-12-12, motore 5.0: difficoltà OSM e pendenza sul terreno fine Mapterhorn).
- [x] Altezza dei repeater nuovi impostabile (1,5 m di default) e avviso "bosco vicino" entro 100 m
  (2026-12-12, motore 5.1).
- [x] Punti di quota lontani dagli edifici: su area edificata o con più del 20% di costruito entro 100 m si
  spostano sul terreno aperto più alto entro 150 m o vengono scartati (2026-12-19, motore 5.3). Da valutare: le chiome.
- [x] Link alle immagini satellitari sulle coordinate esatte di ogni sito del report (2026-12-19).
- [ ] Ombra degli alberi nel calcolo solare e chiome nelle tratte vicino ai siti: oggi PVGIS e GLO-30 non
  le distinguono; prova riuscita su quota 1694 con la mappa delle chiome a 1 m (Meta/WRI).
- [ ] Misurare sul campo la perdita di sensibilità vicino a un traliccio, con e senza filtro a 869 MHz,
  e tarare i raggi di rischio (oggi 300/150/50 m sono ipotesi).

**Gate:** ogni sito ha una distinta hardware e una scheda di installabilità, con ipotesi e verifiche residue.

## Fase 5 — web application di produzione

- [ ] Generalizzare testi, sorgente, target, orientamento e hardware nel report.
- [ ] Coda persistente con recupero, cancellazione e limiti di concorrenza/risorse.
- [ ] Autenticazione, autorizzazione, quote e protezione da input HTML/JavaScript.
  Pronto nel codice (2026-12-13): account Google su invito, calcoli privati o condivisi, limiti per persona,
  report isolati dall'app. In servizio su Google Cloud per un solo account: prima degli inviti mancano i passi
  3.5 e 3.6 di `infra/README.md`.
  Aperta a ogni account Google dal 2026-12-16 (tappa 6): condivisione con un link segreto, tetto giornaliero di
  tutto il servizio, informativa che dice chi può entrare.
- [ ] Versionare cache, dataset e parametri del modello per rendere riproducibile ogni risultato.
  Fatto in parte (2026-12-06): versione del motore (`ENGINE_VERSION`) nei report, nella web app e in
  ogni job. Mancano versioni o date dei dati (OSM, DEM, nodi, `transmitters.toml`).
- [ ] Aggiungere CI, copertura test, health check, logging strutturato e documentazione operativa.
  Avviato (2026-12-15): GitHub Actions esegue test e `plan` di Terraform su ogni pull request e costruisce l'immagine
  dopo il merge (`infra/README.md`, passo 5.3). Mancano copertura, health check e logging strutturato.

**Gate:** deployment riproducibile, aggiornabile e sicuro anche fuori dalla LAN.
