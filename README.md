# MeshCore Planner

Pianificatore di collegamenti [MeshCore](https://meshcore.co.uk). Dati due punti A e B, dice se la
**rete esistente li collega già** e, se no, cerca il **minimo numero di repeater solari nuovi** che
li collegano con un margine radio robusto, preferendo siti **isolati, facili da raggiungere a piedi**
e capaci di **reggere l'inverno** a energia solare.

A è un repeater esistente che il proprio nodo raggiunge, un punto qualsiasi (un companion basso) o la
rete verificata (dal meshcore-bot e, lontano dal bot, dall'analyzer MeshCore Italia). B è un punto (companion basso o nodo fisso) o un repeater esistente.

Caso guida: rete esistente del Veneto (Mirano, Valbelluna) → Santa Fosca, Val Fiorentina (BL).

> **Lo strumento fa preselezione, non progetto esecutivo.** Riduce centinaia di siti possibili a
> poche alternative sensate e ne rende esplicite le incertezze. Una tratta "promettente" va sempre
> provata sul campo prima di comprare e installare l'hardware (vedi
> [FIELD_TEST_PROTOCOL.md](FIELD_TEST_PROTOCOL.md)).

## Cosa produce

Per ogni scenario:

- una graduatoria di **catene** (repeater esistente d'aggancio → nodi nuovi → destinazione), con il
  margine di ogni tratta, il livello di evidenza dell'aggancio alla rete e gli agganci alternativi;
- le **alternative** scelte fra tutte le catene trovate: margine massimo, accesso più facile, la
  frontiera di Pareto e una **soluzione ridondata** (due catene senza repeater in comune);
- per ogni **sito nuovo**: tempo e dislivello a piedi dal parcheggio più vicino, difficoltà, distanza
  dagli impianti di risalita, copertura del suolo, aree protette, croci di vetta, e un link alle
  immagini satellitari sulle coordinate esatte;
- **avvisi** sui siti (accesso impegnativo o probabilmente alpinistico, bosco vicino, trasmettitori
  vicini) e sui dati (bot o analyzer assenti, bot che non registra nulla da più di 2 giorni);
- una **simulazione solare invernale** ora per ora per i siti nuovi e per la destinazione;
- un **report HTML autosufficiente** con mappa in rilievo, profilo del terreno e zona di Fresnel di
  ogni tratta, scenari pessimistico/nominale/favorevole e sensibilità all'antenna;
- esportazioni testuali e GeoJSON.

## Come funziona

```
mappa MeshCore ──► rete esistente (freschezza, aggancio verificato dal bot)
                              │
OSM + DEM ──► siti candidati ──► accessibilità a piedi ──► filtri (bosco, aree protette, ...)
                              │
                 motore radio punto-punto (profilo DEM, Fresnel, Bullington, ITM)
                              │
                 ricerca della catena (multi-hop, lessicografica)
                              │
                 verifica solare ──► report HTML / testo / GeoJSON
```

1. **Rete esistente** (`nodes.py`, `observed.py`, `search.py`). Scarica i repeater dalla mappa
   pubblica MeshCore e li classifica per freschezza in base all'ultima ricezione registrata dalla mappa.
   L'orologio del nodo non viene usato perché molti repeater lo hanno fermo al 2024 o al 1970.
   Un repeater è "verificato" se compare in una lista configurata o se un
   [meshcore-bot](https://github.com/agessaman/meshcore-bot) locale ne riceve i pacchetti con
   regolarità (almeno 5 percorsi di advert in almeno 3 giorni diversi). Oltre 100 km da ogni
   repeater verificato dal bot vale anche l'[analyzer MeshCore Italia](https://analyzer.meshcoreitalia.it):
   verificato se i suoi osservatori l'hanno sentito in almeno 3 giorni degli ultimi 7 (`analyzer.py`,
   storico giornaliero della lista nodi). Vicino al bot conta solo il bot: definisce la *nostra* rete,
   e l'Alto Adige, che il bot non sente con regolarità, sta fra 31 e 93 km dai suoi verificati. Gli altri valgono solo se
   raggiungibili dai verificati con link osservati o previsti. Le isole scollegate vengono scartate.
   Per ogni repeater si sceglie il percorso verso i verificati con meno salti deboli solo previsti
   (sotto 30 dB), poi con meno salti previsti, meno salti e il salto previsto più debole più solido:
   una catena di link osservati batte un solo salto previsto debole.
2. **Siti candidati** (`candidates.py`, `osm.py`, `landcover.py`). Cime, rifugi, bivacchi, tralicci
   per telecomunicazioni, stazioni degli impianti. Con `[discreet].dem_points` (attivo negli scenari
   Santa Fosca e nella web app) anche **punti di quota** senza nome: massimi locali del DEM.
   Il DSM Copernicus vede i tetti, e in pianura il punto più alto di un rilievo è spesso un
   capannone. Per questo un punto di quota su area edificata (classe dominante ESA WorldCover entro
   30 m) o con più del 20% di costruito entro 100 m si sposta sul terreno aperto più alto entro
   150 m, altrimenti viene scartato (motore 5.3). La modalità "discreta" (`[discreet].enabled`)
   tiene solo cime e punti di quota lontani da strutture e fuori dalle aree protette.
   I siti vicini a **trasmettitori potenti** (`rf.py`) vengono penalizzati, o esclusi se lo scenario
   lo chiede. Broadcast e telefonia, a poche decine di MHz da 869, possono saturare il ricevitore LoRa,
   che non ha filtri d'ingresso, e renderlo sordo ai link deboli. I tralicci sono classificati dai tag
   OSM `communication:*`; le verifiche fatte a mano stanno in `config/transmitters.toml`.
   I siti si costruiscono e si salvano **per riquadro** di 0,25° (`candidates.tile_sites`,
   `cache/sites/`, 35 giorni), con tutti i tipi e senza le regole dello scenario. Ogni riquadro
   guarda anche i dintorni: ~10 km per distanze da rifugi e impianti e per i tralicci, ~13 km di rete
   sentieri per l'accesso. I filtri (tempo a piedi, bosco, discrezione, trasmettitori noti) si
   applicano dopo, quindi scenari diversi riusano gli stessi riquadri. I massimi locali del DEM
   stanno su una griglia fissa: non si spostano con la zona richiesta.
3. **Accessibilità** (`access.py`). Rete stradale e sentieristica OSM: Dijkstra multi-sorgente dalle
   strade carrozzabili (rispettando `access`/`motor_vehicle`), velocità a piedi con la funzione di
   Tobler sul DEM, fuori sentiero a velocità ridotta, esclusione di vie ferrate e `sac_scale` oltre la
   soglia configurata. Il grafo di ogni riquadro di siti è la rete sentieri del riquadro allargato,
   tagliata al bordo (`access.build_box`); i riquadri OSM vicini restano in memoria in forma
   compatta mentre si scorre un corridoio.
   **Accessi impegnativi** (`access.hard_access`). Il report segnala i siti nuovi con un avvicinamento
   difficile. "Impegnativo": tratto T3, o almeno 40° fuori sentiero. "Probabilmente alpinistico": T4 o
   più, via ferrata, o almeno 45° fuori sentiero o su un tratto finale T3; questi siti sono anche
   **penalizzati** nella ricerca (a parità di nodi nuovi vince la catena che si raggiunge camminando).
   Conta anche il sentiero che arriva al sito ma è scartato perché oltre `max_sac`. La pendenza è
   quella del percorso meno ripido fino al sito, per tratti fra 20 e 400 m, sul modello del terreno
   più fine disponibile (Mapterhorn; il DSM a 30 m se non risponde). L'assenza di avviso non vuol dire
   facile: OSM spesso non indica la difficoltà (il report lo scrive) e può sottostimarla, e i singoli
   salti di roccia non si vedono.
4. **Motore radio** (`link.py`, `antennas.py`, `dem.py`). Vedi sotto.
5. **Ricerca** (`search.py`). Grafo con endpoint, repeater esistenti e siti nuovi. Ordine
   lessicografico: meno nodi nuovi, contando come nodo nuovo ogni salto solo previsto sotto 30 dB fra
   l'aggancio e la rete verificata; qualità del link peggiore; meno siti con accesso probabilmente
   alpinistico; meno nodi dormienti; meno salti deboli
   solo previsti (a parità, un nodo nuovo in più batte un aggancio presunto); meno salti previsti;
   meno siti vicini a trasmettitori; meno siti non discreti (rifugi, impianti, tralicci, aree
   protette); tempo a piedi; margine del link peggiore; aggancio più osservato dal bot; margini
   restanti. La ricerca è multi-hop: fino a `max_relays` nodi intermedi (default: nodi nuovi + 1),
   con i link fra relay calcolati solo quando servono. Parte dai due capi (agganci e destinazione),
   espande il lato con la frontiera più piccola e scarta le coppie che supererebbero il numero di
   nodi nuovi ammesso. Con 2 nodi nuovi calcola pochi link in più della vecchia ricerca a 0/1/2
   relay; con 3 nel job web Santa Fosca servono ~40 s, con 4 ~80 s.
   Due scorciatoie che non cambiano il risultato (motore 4.1). Un **limite geometrico** (A\*): ogni
   tratta è lunga al massimo `max_link_km`, quindi da ogni relay servono almeno ⌈d / tratta⌉ − 1 nodi
   nuovi per coprire d km senza repeater esistenti. Le coppie di siti che non possono stare in una
   catena entro i limiti, qualunque sia il terreno, non si calcolano. Un **controllo rapido** dei link:
   prima un profilo con un campione ogni ~200 m, cioè un sottoinsieme dei campioni a 30 m. La perdita
   di Bullington non cala mai aggiungendo punti di terreno, quindi un link sotto il margine richiesto
   con pochi campioni lo è anche con tutti. Il profilo completo si calcola solo per i link che
   possono passare.
   Con `[search].extra_new` il numero di nodi nuovi si alza per gradi: si parte dal limite
   geometrico, ci si ferma alla catena più economica e si cercano al massimo `extra_new` nodi in più
   per le alternative, senza superare `max_new_nodes`. Senza `extra_new` la ricerca arriva sempre a
   `max_new_nodes`.
   Sui link noti le catene si cercano con una **ricerca a etichette** (`[search].engine = "labels"`,
   dal motore 4.0). Una ricerca in avanti dagli agganci e una all'indietro dalle destinazioni tengono,
   a ogni relay, le etichette che nessun'altra batte su tutte le parti della graduatoria fino al
   margine peggiore (algoritmo di Martins). Unendole relay per relay si ottiene la catena migliore
   attraverso ogni relay. Il risultato è esatto sui criteri fino al margine del salto peggiore e
   sulla frontiera di Pareto delle alternative, senza limite al numero di catene; varietà, coppia
   ridondata e agganci alternativi si scelgono fra queste candidate. La vecchia ricerca per elenco
   completo (`engine = "enum"`, fino a 300 mila catene) resta per confronto. Il calcolo si ferma con
   un messaggio se la memoria supera l'85% del limite del container (o di `MCPLAN_MEM_LIMIT_MB`).
   **Alternative** (`alternatives`): fra tutte le catene trovate, anche quelle che la graduatoria
   nasconde per varietà, il report mostra la frontiera di Pareto su quattro criteri (nodi nuovi
   contati come sopra, siti alpinistici, vicini a trasmettitori o non discreti, margine del salto peggiore a dB
   interi, cammino a scaglioni di 15 minuti) e, fra queste, la catena col margine massimo e quella
   con l'accesso più facile. La **soluzione ridondata** è la coppia di catene senza relay in comune
   con meno nodi in tutto; a parità preferisce agganci diversi alla rete, poi il salto peggiore più
   solido. Un solo repeater guasto non isola la destinazione, salvo l'aggancio se è lo stesso.
6. **Solare** (`solar.py`). Simulazione oraria su più inverni con il vincolo di carica delle
   batterie Li-ion sopra 0 °C. In quota l'energia basta, ma spesso la batteria è troppo fredda per
   caricarsi.
7. **Report** (`report.py`, `report_template.html`). Ogni sito ha un link "satellite" a Google Maps
   sulle coordinate esatte: cercarlo per nome può portare altrove (Monte Linzone porta al parco di
   tralicci a 1 km dalla vetta).

### Modello radio

| Aspetto | Scelta |
|---|---|
| Terreno | Copernicus GLO-30 (DSM a 30 m: include in parte edifici e vegetazione) |
| Geometria | profilo ogni 30 m, curvatura terrestre con fattore `k` (default 4/3), 1ª zona di Fresnel |
| Perdita di tratta | **Bullington (ITU-R P.526)** come modello primario; ITM/Longley-Rice (`itmlogic`) come diagnostica |
| Ostacoli locali | antenna sopra il massimo DSM entro un raggio dagli estremi (default 60 m per i nodi esistenti, la cui posizione è dichiarata e imprecisa) |
| Link budget | potenza TX, guadagno e perdite per lato, limite ERP 500 mW della sottobanda 869,4–869,65 MHz, diagramma verticale opzionale (HPBW + tilt), perdita di sistema empirica 15 dB |
| Radio | preset MeshCore EU: 869,618 MHz, BW 62,5 kHz, SF8, CR8; soglia di demodulazione SX1262 per SF |
| Verdetto | margine ≥ 10 dB *promettente*, 0–10 *marginale*, < 0 *no* (nel caso peggiore dei due versi) |
| Incertezza | scenari pessimistico/nominale/favorevole su altezza antenna, `k`, incertezza di posizione e micro-siting |

La perdita di sistema e le soglie vengono da una **taratura** su link reali, descritta in
[PLAN.md](PLAN.md):

- SNR misurati dal repeater di Mirano (`calibrate.py`);
- esistenza dei link nei percorsi del bot (`calibrate.py --edges`);
- **negativi deboli** (`negatives.py`): coppie di repeater ben osservati mai visti adiacenti.

Sui dati di dicembre 2026 il margine previsto separa i link osservati da quelli mai visti con AUC 0,83
(0,90 fra Prealpi e Dolomiti). Il modello tende a sottostimare le tratte diffrattive prealpine. Il tasso
di falsi positivi si potrà misurare solo con prove sul campo.

### Versioni del motore

Il motore di calcolo ha un numero di versione (`ENGINE_VERSION` in `mcplan/__init__.py`), scritto
nell'intestazione di ogni report, nell'output testuale della riga di comando e nella web app. Ogni
calcolo della web app registra la versione con cui è stato fatto; quelli fatti con un motore diverso
dall'attuale sono segnalati nell'elenco e si ricalcolano con "Riusa parametri".

La versione cambia solo quando una modifica può cambiare le catene raccomandate: soglie, perdite
empiriche, criteri e ordine della ricerca, regole su candidati, accessibilità o modello radio. Cambia
la prima cifra per criteri nuovi o un modello fisico diverso, la seconda per parametri ritoccati.
Grafica, testi e ottimizzazioni con risultati identici non la cambiano. I dati sul campo in
`config/transmitters.toml` e `config/moved_repeaters.toml` non sono parte del motore: aggiungere una voce
non cambia la versione.

| Versione | Data | Modifiche |
|---|---|---|
| 1.0 | 2026-12-06 | Prima versione numerata: il motore descritto in questa pagina. I calcoli precedenti risultano "precedenti alla 1.0". |
| 1.1 | 2026-12-06 | Un repeater è verificato dal bot solo se ne riceve i pacchetti con regolarità (5 percorsi in 3 giorni), non più se compare una volta in un percorso. Esclude le isole collegate solo da passaggi rari, come l'Alto Adige. |
| 1.2 | 2026-12-07 | La verifica del bot scade dopo 7 giorni di silenzio (`bot_recent_days`): un repeater che il bot non sente più non conta come verificato né come aggancio ben osservato. La freschezza usa la data più recente fra mappa e bot. Anche le catene punto-punto ricevono i dati del bot. I report segnalano i repeater silenziosi. |
| 2.0 | 2026-12-07 | Nuovo criterio di graduatoria: ogni salto solo previsto sotto 30 dB fra l'aggancio e la rete verificata conta come un nodo nuovo (`predicted_hop_strong_db`, `predicted_hop_cost`). A parità di conto vince la catena con meno salti deboli: 2 nodi nuovi con aggancio verificato battono 1 nodo con aggancio presunto. Scenari Santa Fosca invariati. |
| 2.1 | 2026-12-07 | Ricerca multi-hop al posto dei casi fissi 0/1/2 relay: fino a `max_relays` nodi intermedi (default nodi nuovi + 1), link calcolati su richiesta. Stessa graduatoria; possono comparire catene con più relay riutilizzati o più di 2 nodi nuovi (web app fino a 3). Scenari Santa Fosca invariati. |
| 2.2 | 2026-12-07 | Il percorso di ogni repeater verso la rete verificata è quello con meno salti deboli solo previsti, non più quello con meno salti: un aggancio può risultare verificato o meno penalizzato. Nuove alternative accanto alla graduatoria: frontiera di Pareto, margine massimo, accesso più facile e soluzione ridondata senza relay in comune. Graduatoria degli scenari Santa Fosca invariata. |
| 3.0 | 2026-12-08 | Partenza e arrivo possono essere repeater della mappa; un punto senza hardware è un companion basso (1,5 m). Con una partenza esplicita contano tutti i repeater attivi che la partenza raggiunge, con link osservati o previsti e senza limite di salti, e ognuno può fare da aggancio. Un link visto dal bot vale anche come salto di catena. Se l'arrivo è già raggiunto senza salti deboli, la ricerca di siti nuovi non parte e il report dice "già collegati". Scenari Santa Fosca invariati. |
| 3.1 | 2026-12-08 | Rete dell'arrivo: i repeater attivi fuori dalla rete di partenza che raggiungono l'arrivo (link osservati o previsti, senza limite di salti). Una catena può finire su uno di loro e proseguire sui suoi link; i salti deboli solo previsti di quel tratto contano come nodi nuovi, come dal lato della partenza. Nella web app la zona dei siti nuovi è il corridoio fra i repeater più vicini delle due reti, allargato del raggio (al massimo 1 grado quadrato). Scenari Santa Fosca invariati. |
| 3.2 | 2026-12-08 | Web app senza ipotesi regionali: la rete verificata è quella che il meshcore-bot sente con regolarità, letta attorno all'arrivo e al repeater verificato più vicino (al massimo 150 km), senza lista fissa; coordinate accettate in tutta Europa. Il pannello verticale a ovest per l'arrivo vale solo se lo scenario lo dichiara (`solar_west_wall`). Scenari Santa Fosca invariati. |
| 3.3 | 2026-12-10 | Seconda fonte di verifica: oltre 100 km da ogni repeater verificato dal bot (`analyzer_min_bot_km`) è verificato anche un repeater che l'analyzer MeshCore Italia ha sentito in almeno 3 giorni degli ultimi 7 (`proven_from_analyzer`). La web app trova una rete verificata in Nord-Ovest, Centro e Sud (402 repeater in più il 2026-12-10), dove prima si fermava. Scenari Santa Fosca invariati. |
| 4.0 | 2026-12-10 | Ricerca a etichette al posto dell'elenco di tutte le catene (`[search].engine`): esatta sulla graduatoria fino al margine peggiore e sulla frontiera di Pareto, senza il limite di 300 mila catene che con 4 nodi nuovi faceva perdere la catena migliore (Sospirolo → Brunico: 2 nodi nuovi a 15,5 dB invece di 3). I link restano in memoria in forma compatta e il calcolo si ferma con un messaggio vicino al limite di memoria. Scenari Santa Fosca invariati (report identico). |
| 4.1 | 2026-12-10 | Correzione: i link fra due repeater esistenti già calcolati per le due reti ora valgono anche come salto fra relay di una catena; prima la ricerca li ignorava (con una partenza esplicita poteva perdere catene attraverso repeater fuori dalle due reti). Controllo rapido dei link e limite geometrico sulle coppie da calcolare, senza effetto sui risultati: Sospirolo → Brunico in metà tempo (69 s invece di 139 con 3 nodi nuovi, 87 invece di 183 con 4). Budget di nodi nuovi adattivo a scelta (`[search].extra_new`). Scenari Santa Fosca invariati (testo e report identici). |
| 4.2 | 2026-12-10 | Siti candidati costruiti e salvati per riquadro di 0,25°, con i dintorni di ogni riquadro, invece che per il rettangolo della zona: le distanze da impianti e rifugi non si fermano più al bordo della zona e spariscono i falsi massimi DEM sul bordo. Punti DEM su una griglia fissa. Nella web app la zona dei siti nuovi è una fascia lungo il tratto fra le due reti, senza il tetto di 1 grado quadrato: Sospirolo → Innsbruck (136 km) trova una catena con 4 nodi nuovi. Scenari Santa Fosca: stesse catene, un punto DEM spostato di 55 m sulla stessa cima. |
| 4.3 | 2026-12-10 | Web app: niente più "nodi nuovi al massimo". La ricerca alza il numero di nodi nuovi finché trova la catena più economica e cerca alternative con un nodo in più, fino a 6 (`extra_new = 1`). Possono comparire catene con più di 3 nodi nuovi, prima impossibili, e alternative con più relay esistenti (Sospirolo → Innsbruck: 4 nodi nuovi a 16,6 dB invece di 15,5). Partenza e arrivo fino a 300 km. Riga di comando e scenari Santa Fosca invariati. |
| 4.4 | 2026-12-11 | Correzione degli scenari di incertezza del report (caso peggiore e favorevole): ricalcolano le tratte con lo stesso raggio attorno a ogni stazione usato dalla ricerca, invece del terreno grezzo nel punto dichiarato. Prima un repeater della mappa poteva finire in un avvallamento accanto alla sua posizione: verso Urbino il caso favorevole usciva a −9,2 dB contro 16,1 del nominale. Graduatoria invariata. Scenari Santa Fosca: stesse catene, caso peggiore della prima tratta da 3,3 a 21,1 dB (Sommaval) e da 9,2 a 12,5 dB (Eagle). |
| 5.0 | 2026-12-12 | Nuovo criterio di graduatoria: a parità di nodi nuovi e con la tratta peggiore promettente, vince la catena con meno siti dall'accesso probabilmente alpinistico (T4 o più, ferrata, terreno da 45° in su). Le ferrate mappate come sentieri (`via_ferrata_scale` da 1 in su) escono dalla rete a piedi. Figlio della Jolanda e Cima di Coldai escono dalle catene mostrate nei calcoli per Spiz Zuel, Santa Fosca e Crot, con le prime tre catene invariate. Scenari Santa Fosca invariati. |
| 5.1 | 2026-12-12 | Web app: l'altezza dell'antenna dei repeater nuovi è un parametro del modulo, 1,5 m per default invece di 3 m fissi nel codice. Spiz Zuel: prime tre catene invariate, la terza scende da 11,9 a 11,2 dB; cambiano alcune alternative più in basso. Scenari Santa Fosca (altezza scritta nel file, 3 m): stesse catene e margini, anche rifatti a 1,5 m. Nuovo avviso nel report per i siti con bosco su almeno il 30% del suolo entro 100 m, senza effetto sulla graduatoria. |
| 5.2 | 2026-12-13 | Aree protette: contano anche quelle mappate in OSM come relazione (gran parte dei parchi), prima ignorate per un errore nella query, e i contorni divisi in più linee vengono ricuciti. Su 14.406 siti confrontati quelli in area protetta passano da 812 a 3.271. Scenari Santa Fosca e Crot: identici. Spiz Zuel, Mirano → Alleghe e Mirano → Santa Fosca: la prima catena non cambia; escono i siti ora riconosciuti come protetti, quota 1694 (Area Wilderness Croseraz-Val Bona) e Monte Pavione (Parco Nazionale Dolomiti Bellunesi), e al posto di quota 1694 entra Cima delle Vacche (14,4 dB invece di 11,2-11,9). Mirano → Urbino: stesse 11 catene, Sasso Simone ora segnalato come protetto. |
| 5.3 | 2026-12-19 | Punti di quota senza nome lontani dagli edifici: il modello Copernicus GLO-30 vede i tetti, e in pianura il punto più alto di un terrazzo era spesso un capannone. Un punto di quota su area edificata (ESA WorldCover, entro 30 m) o con più del 20% di costruito entro 100 m si sposta sul terreno aperto più alto entro 150 m che non ha né l'uno né l'altro, altrimenti è scartato. Sui 566 riquadri preparati cambiano o escono 1.632 punti di quota su 27.779 (630 sotto i 300 m, 917 fra 300 e 800, 85 sopra). Scenari Santa Fosca identici. Mirano → Milano (45 km): prime due catene invariate; esce quota 202, sul tetto di un capannone a Castelli Calepio, e Monte Linzone sale al terzo posto con un solo nodo nuovo (14,4 dB). |
| 5.4 | 2026-12-25 | Repeater spostati (`config/moved_repeaters.toml`): quello che il bot ha visto prima dello spostamento (repeater adiacenti, percorsi degli advert) non vale più per il posto nuovo. Prima il motore attribuiva alla posizione attuale sulla mappa link osservati altrove. Scenari Santa Fosca: identici. |
| 5.5 | 2026-12-29 | Un link fra repeater vale come osservato solo se il bot lo ha visto almeno 3 volte (`[observed].min_count`); prima ne bastava una. Gli altri valgono quanto prevede il modello. Il report dice quante volte, in quanti versi e quando il bot ha visto ogni tratta. Scenari Santa Fosca identici. Su 24 collegamenti del Nord-Est costi e margini invariati, cambia una catena (Chioggia → Ravenna, link visti almeno 7 volte invece di 2); nel caso web Mirano → Santa Fosca l'aggancio passa da Tambre a GOLDRAKE One. |
| 5.6 | 2026-12-29 | Web app: corridoio adattivo (`[gap].auto.start_km`, 15 km). I siti nuovi si cercano prima entro 15 km dal tratto fra le due reti; se la catena migliore costa più di 2, o manca una coppia di catene senza relay in comune, si allarga al raggio scelto (30 km) riusando i link già calcolati. Su 24 collegamenti 10 si fermano a 15 km con il 70% di coppie in meno, a costo invariato; una sola catena cambia (Bologna → Rimini, margine 11,3 dB invece di 12,2). Riga di comando e scenari Santa Fosca invariati. |
| 5.7 | 2026-12-29 | Web app: trovata una catena da N nodi nuovi, la ricerca controlla se ne bastano N−1 passando da più repeater esistenti (fino a 6 relay). Prima il limite ai relay cresceva solo con i nodi nuovi e poteva scartare la catena più economica. Su 26 collegamenti con siti nuovi ne cambia uno: Maniago → Longarone da 3 a 2 nodi nuovi. Con `max_relays` esplicito, da riga di comando e negli scenari Santa Fosca non cambia nulla. |
| 5.8 | 2026-12-29 | Un link visto dal bot in un solo verso, che il modello mette sotto −10 dB, non conta più come osservato (`[observed].one_way_min_db`). Su 24 collegamenti cambiano 3 catene: Belluno → Sappada guadagna 2 dB, Rovigo → Bologna cambia repeater, Chioggia → Ravenna resta senza catena. Mirano → Ravenna passa per un salto debole. Mirano → Santa Fosca (web) cambia aggancio, da GOLDRAKE One a IT-VEN-Sommaval_BL. Scenari Santa Fosca identici. |

## Dati esterni

| Fonte | Uso | Cache |
|---|---|---|
| [Mappa MeshCore](https://map.meshcore.io) `api/v1/nodes` | repeater esistenti, posizioni dichiarate, ultima ricezione | `cache/nodes.json`, 24 h; se la mappa non risponde vale la copia vecchia, con un avviso nel report |
| [Copernicus DEM GLO-30](https://registry.opendata.aws/copernicus-dem/) (AWS open data) | profili, quote, accessibilità, rilievo del report | `cache/dem/` |
| [Mapterhorn](https://mapterhorn.com/attribution) (terreno nudo da fonti aperte: TINITALY 10 m, LiDAR regionali e nazionali 1–5 m) | pendenza dell'ultimo tratto verso i siti | `cache/dem_fine/` |
| OpenStreetMap, estratti [Geofabrik](https://download.geofabrik.de/europe.html) (Italia senza le isole, Austria, Slovenia, Svizzera) | candidati, strade, sentieri, impianti, aree protette | `cache/osm_local/`, aggiornamento mensile con cron (vedi sotto) |
| OpenStreetMap via Overpass (più endpoint con failover) | gli stessi dati fuori dalla zona degli estratti | `cache/osm/`, 30 giorni; se Overpass non risponde valgono anche i dati scaduti |
| [ESA WorldCover 2021](https://esa-worldcover.org) (COG remoto) | copertura del suolo, esclusione dei siti nel bosco (entro 30 m), avviso di bosco vicino (entro 100 m), punti di quota lontani dal costruito | `cache/landcover/` |
| [PVGIS](https://re.jrc.ec.europa.eu/pvg_tools/) `seriescalc` (SARAH3, orizzonte da DEM) | produzione fotovoltaica oraria | `cache/solar/` |
| [Open-Meteo](https://open-meteo.com) archive (ERA5) | temperatura oraria riportata alla quota del sito | `cache/solar/` |
| DB SQLite del meshcore-bot (sola lettura) | percorsi reali dei pacchetti: link osservati, aggancio verificato | — |
| [Analyzer MeshCore Italia](https://analyzer.meshcoreitalia.it) `api/nodes` | repeater sentiti dagli osservatori italiani: verifica lontano dal bot | `cache/analyzer_nodes/history.json`, 1 scaricamento al giorno, 14 giorni di storico |
| [Analyzer MeshCore Italia](https://analyzer.meshcoreitalia.it) `api/packets` | collegamenti fra repeater sentiti dagli osservatori (per ora solo raccolti, il motore non li usa) | `cache/analyzer_edges/edges.db`, 1 richiesta ogni 8 minuti, solo aggregati |

Tutto viene scaricato al primo uso e messo in cache sotto `cache/` (non versionata). Una zona nuova
può richiedere qualche minuto: 8-17 s per riquadro di 0,25° con l'archivio OpenStreetMap locale, circa
25 s con Overpass (13 minuti per un corridoio di 135 km). I siti pronti restano in `cache/sites/`, un riquadro per
file.

### Archivio OpenStreetMap locale

```bash
.venv/bin/pip install -r requirements-osm.txt
.venv/bin/python -m mcplan.osm_local                 # scarica gli estratti e prepara i riquadri
.venv/bin/python -m mcplan.osm_local --no-download   # solo la preparazione, da cache/osm_pbf/
```

Dove l'archivio copre per intero la zona chiesta, il planner non interroga Overpass; altrove, e se
l'archivio manca, sì. Per aggiornare i dati si rilancia il comando, per esempio una volta al mese:
riscarica solo gli estratti cambiati e sostituisce l'archivio quando il nuovo è completo, senza fermare la
web app. I siti già pronti in `cache/sites/` restano validi
fino alla loro scadenza, o finché non li rifà `mcplan.prepare` (vedi sotto). Altre regioni con
`--regions`, usando i percorsi di Geofabrik sotto `europe/`: vanno elencate tutte, comprese quelle di
default, perché l'archivio viene rifatto da zero. Si lancia sull'host, non nel container, che non ha
né `pyosmium` né abbastanza memoria: la preparazione richiede circa 20 minuti, 2,7 GB di RAM e 5,5 GB di disco
(3,7 GB di estratti, 1,6 GB di archivio), più lo scaricamento. San Marino e Liechtenstein non sono negli
estratti: i riquadri che li toccano passano da Overpass.

### Preparazione in anticipo e aggiornamento mensile

```bash
.venv/bin/python -m mcplan.prepare       # siti candidati di tutti i riquadri dell'archivio
scripts/update_local_data.sh             # estratti, archivio e siti: quello che lancia cron
```

`mcplan.prepare` costruisce i siti dei riquadri mancanti, scaduti o più vecchi dell'archivio, e scarica una
volta sola terreno e copertura del suolo. Un calcolo che cade tutto lì dentro salta la preparazione. Se si
interrompe, riparte da dove era. Usa tre processi da circa 1 GB (`--workers`); da zero richiede 35-40 minuti. Non interroga mai
Overpass: lascia ai singoli calcoli i riquadri sulla costa e sui confini, che hanno bisogno di vicini non
coperti dall'archivio. Prepara la difficoltà dei sentieri di default (T2): con un'altra scelta nel
modulo i riquadri si calcolano al momento, sempre dall'archivio.

Aggiornamento automatico, nel crontab dell'utente sull'host (non nel container):

```
30 0 1 * * /percorso/meshcore-planner/scripts/update_local_data.sh
```

Scrive in `cache/update_local_data.log`. Se uno scaricamento fallisce resta in uso l'archivio precedente.
Con `MCPLAN_CLOUD_CACHE` copia poi i dati nel cloud (passo 4.1 di [infra/README.md](infra/README.md)).

### Raccolta dei collegamenti dall'analyzer

Dal 2026-12-20 `mcplan.edgecollect` interroga l'API dei pacchetti dell'analyzer MeshCore Italia ogni 8 minuti (l'API
conserva circa 10 minuti di pacchetti), con il loro consenso e con un carico limitato: una richiesta alla volta e pause
sempre più lunghe dopo un errore. Dei pacchetti tiene solo aggregati: coppie di hash consecutive nei percorsi flood
(hash di almeno 2 byte, risolti con la mappa solo in lettura), ore e osservatori in cui le ha viste, segnale dell'ultimo
salto verso ogni osservatore, e l'elenco delle richieste per sapere dove la raccolta ha dei buchi. Le chiavi dei
mittenti che non sono repeater non vengono salvate. Il motore non usa ancora questi dati.

Gira sull'host come servizio utente di systemd:

```bash
cp scripts/mcplan-edges.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now mcplan-edges
journalctl --user -u mcplan-edges -f              # registro
.venv/bin/python -m mcplan.edgecollect --stats    # riepilogo: richieste, archi, buchi
```

## Installazione

Serve Python 3.12. Non servono privilegi di root.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q tests
```

Il DB del bot si indica con `MCPLAN_BOT_DB` (default
`~/docker/meshcore-bot/data/databases/meshcore_bot.db`). Senza il DB lo strumento funziona lo
stesso, ma nessun aggancio risulta osservato e la verifica si basa solo sulla lista `proven` dello
scenario e sull'analyzer.

Altre variabili d'ambiente, tutte facoltative:

| Variabile | Default | Uso |
|---|---|---|
| `MCPLAN_BOT_TZ` | `Europe/Rome` | fuso orario degli orari del DB del bot, che li salva senza fuso |
| `MCPLAN_ANALYZER_HISTORY` | `cache/analyzer_nodes/history.json` | storico giornaliero dell'analyzer |
| `MCPLAN_EDGES_DB` | `cache/analyzer_edges/edges.db` | collegamenti raccolti dall'analyzer |
| `MCPLAN_CACHE` | `cache` | cartella in cui sta la cache del terreno (`dem/`); le altre cache restano in `cache/` |
| `MCPLAN_OUT` | `out` | cartella dei calcoli della web app (`jobs/`) |
| `MCPLAN_MEM_LIMIT_MB` | limite del container | memoria oltre la quale il calcolo si ferma (all'85%) |
| `MCPLAN_CONTACT` | vuoto | contatto mostrato nell'informativa sulla privacy (`/privacy`) |

Per aprire la web app al pubblico senza account (`MCPLAN_ACCESS=anonymous`, progetto in
[ANONYMOUS_ACCESS_PLAN.md](ANONYMOUS_ACCESS_PLAN.md)). Senza le variabili segnate con * il servizio non parte:

| Variabile | Default | Uso |
|---|---|---|
| `MCPLAN_ACCESS` | vuoto | `home` (un solo utente), `anonymous` (un cookie per browser) o `iap` (account Google); vuoto: `iap` se c'è `MCPLAN_IAP_AUDIENCE`, altrimenti `home` |
| `FORWARDED_ALLOW_IPS` * | | indirizzo del reverse proxy, l'unico di cui si crede l'IP del visitatore; `*` non è ammesso. Il proxy deve passare anche `Host` |
| `MCPLAN_CONTACT` *, `MCPLAN_HOSTING` * | | responsabile dei dati e chi ospita il server, mostrati nell'informativa |
| `MCPLAN_KEEP_DAYS` * | | giorni di vita di calcoli, sessioni e dati solari, poi cancellati |
| `MCPLAN_MAX_TOTAL_PER_DAY` * | | calcoli al giorno di tutto il servizio |
| `MCPLAN_MAX_ACTIVE` | 3 | calcoli in coda e in corso, di tutti |
| `MCPLAN_MAX_ACTIVE_PER_USER`, `MCPLAN_MAX_PER_DAY` | 1, 10 | per utente |
| `MCPLAN_MAX_IP_HOUR`, `MCPLAN_MAX_IP_DAY`, `MCPLAN_MAX_IP_SESSIONS` | 5, 20, 30 | per indirizzo IP: calcoli all'ora e al giorno, nuove sessioni al giorno |
| `MCPLAN_MIN_FREE_GB` | 5 | sotto questo spazio libero non si accettano calcoli |

Le variabili del servizio nel cloud (IAP, limiti, Cloud Run Job, cache nel bucket) sono in
[infra/README.md](infra/README.md).

## Uso

### Riga di comando

```bash
# ricerca della catena -> out/<scenario>.txt e out/<scenario>.geojson
.venv/bin/python -m mcplan.search config/scenario_santa_fosca.toml [--top 15]

# report HTML completo (ricerca + solare + mappa) -> out/<scenario>.html
.venv/bin/python -m mcplan.report config/scenario_santa_fosca.toml

# singola tratta punto-punto
.venv/bin/python -m mcplan.link LAT1 LON1 LAT2 LON2 [--h1 M --h2 M] [--json]

# simulazione solare di un sito
.venv/bin/python -m mcplan.solar NOME LAT LON

# taratura e validazione del modello
.venv/bin/python -m mcplan.calibrate            # SNR misurati
.venv/bin/python -m mcplan.calibrate --edges    # link osservati dal bot
.venv/bin/python -m mcplan.negatives --out data/calibration_negatives_AAAA-MM-GG.txt
.venv/bin/python -m mcplan.measurements data/misure_campo.csv   # valida un CSV di misure sul campo
# prova in solitaria: cosa ha registrato il bot (entro 2 giorni) + bozza CSV
.venv/bin/python -m mcplan.fieldbot --name TEST-VS --start 2026-12-14T09:30Z --end 2026-12-14T10:30Z \
    --fixed 0221f1 --csv data/misure_vallon_scuro.csv
.venv/bin/python -m mcplan.analyzer [--force]    # storico dell'analyzer (la web app lo aggiorna da sola ogni giorno)
.venv/bin/python -m mcplan.botextract OUT.db     # estratto del DB del bot per il cloud, senza messaggi né chiavi
```

### Web app

La stessa applicazione gira in casa, in LAN, e su Google Cloud per altri utenti (vedi sotto).
Partenza: la rete verificata (bot, lontano dal bot analyzer), un repeater esistente che
il proprio nodo raggiunge, o un punto (companion). Arrivo: un punto (companion basso o nodo fisso con
verifica solare) o un repeater esistente; i repeater si scelgono cliccandoli sulla mappa. In vista
restano partenza, arrivo e altezza dell'antenna d'arrivo. Gli altri parametri (repeater nuovi e
ricerca dei siti, antenne e orizzonte dell'arrivo, repeater esistenti) stanno in tre sezioni chiuse,
e ognuna dice quanti valori sono diversi dai predefiniti. Il numero di nodi nuovi non si
sceglie: la ricerca trova la catena che ne richiede meno e cerca alternative con un nodo in più, fino a
6 (`[search].extra_new = 1`, dal motore 4.3).
La pagina avvisa se attorno all'arrivo i siti non sono ancora pronti, con una stima del tempo in più.
Partenza e arrivo devono stare fra 1 e 300 km in linea d'aria (con la rete verificata: il repeater
verificato più vicino entro 300 km). Il primo calcolo in una zona nuova prepara i siti riquadro per
riquadro e il log del job dice quanti minuti servono; fra reti lontane 100-200 km sono 15-30 minuti.
Il calcolo gira in coda, uno alla volta, in un processo separato
(`python -m mcplan.jobs ID`). Il risultato è
lo stesso report della riga di comando, servito su `/r/<id>`. Lo storico è in `out/jobs/<id>/`.
Un thread della web app aggiorna una volta al giorno lo storico dell'analyzer MeshCore Italia anche se
non girano job: la regola "3 giorni su 7" ha bisogno di un'istantanea al giorno.

```bash
.venv/bin/uvicorn mcplan.webapp:app --host 0.0.0.0 --port 8099
```

In produzione gira in Docker (`Dockerfile` nel repository; compose fuori dal repository) con `cache/`,
`out/` e la cartella del DB del bot montati come volumi. Da sola non chiede nessun accesso: non esporla
fuori dalla rete locale senza un proxy con autenticazione davanti.

Con più utenti l'app gira su Cloud Run dietro IAP di Google Cloud e si accende `MCPLAN_IAP_AUDIENCE`. Ogni
calcolo gira come esecuzione di un Cloud Run Job (`MCPLAN_CLOUD_JOB`). Ha un proprietario, nasce privato e si
condivide con un link segreto (`/?calcolo=ID&chiave=…`): reso di nuovo privato, il link non vale più. Limiti nel
cloud (default di Terraform): 1 calcolo alla volta e 10 al giorno per persona, 3 contemporanei e 30 al giorno per
tutto il servizio; i calcoli si cancellano dopo 120 giorni. In casa non ci sono limiti e non scade niente.
L'informativa sulla privacy è su `/privacy`, solo dove ci sono più utenti. A chi apre un report condiviso il report
propone "Prova con il tuo punto" (`/?riusa=ID`): l'app si apre con le stesse impostazioni e l'arrivo da scegliere.
Si entra su invito oppure, con `open_to_all_google_accounts`, con qualunque account Google. Il servizio ha un
ambiente dev e uno prod, con lo stesso codice Terraform. Regole, variabili, job giornalieri (analyzer, estratto del
bot, avvisi) e messa in servizio sono in [infra/README.md](infra/README.md).

## Configurazione di uno scenario

Gli scenari sono file TOML in `config/`. Sezioni principali:

| Sezione | Contenuto |
|---|---|
| `[target]` (e `[source]` opzionale) | un repeater della mappa (`repeater` = prefisso della chiave pubblica, `name` opzionale) oppure un punto: nome, coordinate, altezza antenna, settore di azimut utile, profilo hardware (senza: companion basso; `companion = true` per dichiararlo con un hardware proprio), incertezza di posizione |
| `[network]` | con `[source]`: riquadro in cui leggere i repeater esistenti (default `[gap].bbox`) |
| `[coverage]` | `search_if_covered` (false): cerca siti nuovi anche se l'arrivo è già raggiunto senza salti deboli |
| `[gap].auto` | `pad_km`: la zona dei siti nuovi diventa la fascia larga 2 × `pad_km` attorno al tratto fra i repeater più vicini della rete di partenza e di quella dell'arrivo (`search.ribbon`), senza limite di lunghezza; `[gap].bbox` resta per i repeater dormienti |
| `[freshness]` | finestre relative in giorni: attivo, dormiente, tolleranza per orologi nel futuro |
| `[backbone]` | riquadro della rete esistente (oppure `auto`: attorno all'arrivo e al repeater verificato più vicino, `pad_deg` 0,3, `max_km` 150), classi di freschezza ammesse, lista `proven` di repeater verificati, uso dei dati del bot, uso dell'analyzer MeshCore Italia lontano dal bot (`proven_from_analyzer`, sì; `analyzer_min_bot_km`, 100), giorni di silenzio dopo cui il bot non verifica più (`bot_recent_days`, 7), margine sotto cui un salto solo previsto verso la rete verificata conta come nodo nuovo (`predicted_hop_strong_db`, 30 dB) e quanto conta (`predicted_hop_cost`, 1; 0 lo ignora) |
| `[gap]` | riquadro in cui cercare siti nuovi e repeater dormienti riutilizzabili. Con `auto` la zona dei siti nuovi è la fascia di `pad_km` attorno al tratto fra le due reti; con `start_km` si prova prima una fascia più stretta |
| `[constraints]` | tempo massimo a piedi, fuori sentiero, difficoltà `sac_scale`, distanza massima di tratta, nodi nuovi (`max_new_nodes`), nodi intermedi in tutto (`max_relays`, default nodi nuovi + 1), margine minimo, frazione di bosco |
| `[search]` | `engine`: `labels` (default, ricerca a etichette) o `enum` (elenco completo di tutte le catene, per confronto); `extra_new`: nodi nuovi oltre la catena più economica entro cui cercare le alternative (assente: fino a `max_new_nodes`) |
| `[observed]` | facoltativa: `min_count` osservazioni minime (default 3) e `max_age_days` età massima, contata dall'ultima osservazione del bot (default nessun limite), perché un link visto dal bot valga come osservato; gli altri restano previsti dal modello |
| `[rf]` | rischio di sordità vicino ai trasmettitori: raggi per classe (alta potenza 300 m, sconosciuto 150 m, con filtro 50 m), `exclude` per scartare invece di penalizzare, voci `known` aggiuntive |
| `[discreet]` | siti discreti: cime e punti di quota lontani da strutture e fuori dalle aree protette. `prefer` (attivo di default) li mette per primi in graduatoria, `enabled` scarta tutti gli altri, `dem_points` aggiunge ai candidati i punti di quota senza nome del DEM, `kinds`, `exclude_protected` e `min_infra_m` dicono cosa conta come discreto |
| `[hardware.*]` | profili radio: potenza, antenna (preset con provenienza), perdite, altezza, raggio di micro-siting, `rx_filter` (passa-banda a 869 MHz) |

`config/transmitters.toml` raccoglie i siti trasmittenti verificati a mano. Vale per tutti gli scenari
e per la web app e prevale sui tag OSM entro 50 m.

`config/moved_repeaters.toml` elenca i repeater spostati, con l'inizio della chiave pubblica e l'ora dello
spostamento: le osservazioni del bot precedenti vengono ignorate. Vale per tutti gli scenari e per la web app.

Senza `[source]` la catena parte dalla rete verificata (lista `proven`, bot e, oltre 100 km dal bot, analyzer). Con `[source]` parte da
A: contano come rete di partenza i repeater attivi che A raggiunge (link osservati dal bot o previsti,
senza limite di salti); gli altri repeater attivi possono fare da relay. In entrambi i casi il primo
risultato è la **verifica di copertura**: se l'arrivo è già raggiunto senza salti deboli solo previsti,
i siti nuovi non vengono cercati. Dall'altro lato, i repeater attivi fuori dalla rete di partenza che
raggiungono l'arrivo formano la **rete dell'arrivo**: una catena può finire su uno di loro e proseguire
sui suoi link.

## Struttura del repository

```
mcplan/
  nodes.py         rete esistente dalla mappa MeshCore, freschezza
  observed.py      link osservati dal meshcore-bot
  analyzer.py      repeater sentiti dall'analyzer MeshCore Italia, storico giornaliero
  edgecollect.py   raccolta continua dei collegamenti visti dall'analyzer (servizio dell'host)
  botextract.py    estratto del DB del bot per il cloud (solo percorsi e repeater adiacenti)
  dem.py           tile Copernicus GLO-30, profili
  link.py          motore radio punto-punto
  antennas.py      preset d'antenna e limite ERP
  osm.py           dati OSM: archivio locale, altrimenti Overpass con cache e failover
  osm_local.py     archivio OSM locale dagli estratti Geofabrik
  access.py        accessibilità a piedi
  landcover.py     ESA WorldCover
  candidates.py    siti candidati
  prepare.py       siti di tutti i riquadri dell'archivio, in anticipo
  tilestore.py     riquadri dei siti pronti e versioni delle cache (SITES_VERSION, CACHE_VERSION)
  files.py         scrittura sicura dei file in cache
  rf.py            trasmettitori vicini e rischio di desensibilizzazione
  search.py        ricerca e ordinamento delle catene
  solar.py         simulazione solare invernale
  report.py        report HTML (+ report_template.html)
  webapp.py        web app FastAPI (+ web/index.html, web/privacy.html)
  jobs.py          archivio dei calcoli della web app e comando che ne esegue uno
  launch.py        avvio di un calcolo: processo locale o Cloud Run Job
  auth.py          utente della web app: uno solo in casa, account Google dietro IAP
  watch.py         job giornaliero nel cloud: legge l'analyzer, controlla che i dati di casa siano recenti
  bench.py         misure ripetibili della ricerca su casi fissi (config/bench.toml)
  calibrate.py     taratura su SNR e link osservati
  negatives.py     negativi deboli dal bot, capacità discriminante
  measurements.py  validazione delle misure sul campo
  fieldbot.py      estrazione dal DB del bot di una prova sul campo in solitaria
scripts/           aggiornamento mensile dei dati locali e invio dei dati al cloud (cron), servizio della raccolta
infra/             Terraform di Google Cloud: moduli in modules/, ambienti in envs/prod e envs/dev
.github/workflows/ test e plan di Terraform su ogni pull request, immagine dopo il merge
config/            scenari TOML e trasmettitori verificati (transmitters.toml), repeater spostati (moved_repeaters.toml),
                   casi fissi delle misure (bench.toml)
data/              misure e risultati di taratura versionati
tests/             pytest (senza rete: le sorgenti esterne sono simulate)
cache/, out/       dati scaricati e risultati (non versionati)
```

## Documenti

- [PLAN.md](PLAN.md): piano originale, decisioni, diario delle fasi e risultati dettagliati.
- [ROADMAP.md](ROADMAP.md): percorso verso una web application affidabile, con i gate di ogni fase.
- [MESHCORE_ITALIA.md](MESHCORE_ITALIA.md): misure delle prestazioni, priorità e verifiche per il passaggio alla VPS.
- [ANONYMOUS_ACCESS_PLAN.md](ANONYMOUS_ACCESS_PLAN.md): progetto dell'accesso senza account per la VPS.
- [LONG_RANGE_PLAN.md](LONG_RANGE_PLAN.md): piano per i collegamenti a lunga distanza (motori 4.0-4.2).
- [infra/README.md](infra/README.md): servizio su Google Cloud, tappa per tappa, e operazioni.
- [FIELD_TEST_PROTOCOL.md](FIELD_TEST_PROTOCOL.md): protocollo di misura sul campo, positivi e negativi.

## Limiti principali

- Nessuna misura in montagna ancora: le soglie sono tarate su pianura e Prealpi.
- Posizione e altezza dei repeater esistenti sono quelle dichiarate sulla mappa, spesso imprecise.
- Strade senza divieti in OSM contano come carrozzabili; chiusure invernali non modellate.
- La soluzione ridondata evita relay in comune ma non i guasti di zona (neve, fulmini su una cresta)
  né l'aggancio, se le due catene ne usano lo stesso.
- Permessi, proprietà dei terreni e manutenzione restano verifiche manuali.

## Licenza

Copyright (C) 2026 ebaschiera (<https://github.com/ebaschiera>).

Il codice è distribuito con la licenza [GNU Affero General Public License v3.0](LICENSE): si può usare, modificare e
ridistribuire, anche per offrirlo come servizio web, a patto di pubblicare con la stessa licenza il codice della
versione modificata e di renderlo disponibile a chi la usa in rete.

La licenza vale per il codice e per le misure fatte per questo progetto. I file in `data/` ricavati da dati di altri
(mappa dei nodi MeshCore, analyzer MeshCore Italia, percorsi osservati dal meshcore-bot) restano soggetti alle
condizioni delle loro fonti; lo stesso vale per i dati scaricati durante il calcolo (OpenStreetMap con licenza ODbL,
modelli del terreno, PVGIS, Open-Meteo). Leaflet ha la sua licenza in `mcplan/web/leaflet-LICENSE.txt`.
