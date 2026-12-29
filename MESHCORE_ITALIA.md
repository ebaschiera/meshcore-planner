# MeshCore Planner — prestazioni e passaggio a MeshCore Italia

Registro aperto il 29 dicembre 2026 sul motore 5.4, commit `9066e90`. Integra la
[roadmap](ROADMAP.md) e il [piano per le lunghe distanze](LONG_RANGE_PLAN.md).
Il servizio pubblico principale sarà sulla [VPS proposta da MeshCore Italia](#lista-di-verifica-per-la-vps),
senza richiedere aumenti di risorse. [GCP resta come riserva](#gcp-come-riserva) con l'accesso Google attuale.

**Ordine di lavoro.** P0.1 in forma ridotta, P0.3, P0.2, poi P0.4 e P0.6 con la versione minima di P1.3,
infine il collaudo sulla VPS. P0.3 e P0.2 cambiano le raccomandazioni: due versioni distinte del motore.

## Direzione di prodotto — il planner decide come cercare

**Nel percorso standard bastano partenza e arrivo.** La partenza può anche essere la rete
verificata. Chi conosce un vincolo reale, per esempio il tempo massimo a piedi o il settore
libero dell'antenna, può indicarlo. Il planner lo rispetta anche quando amplia la ricerca.

Il motore sceglie raggio, numero di nodi da provare, ordine delle espansioni e livello di
approfondimento. Evitare di aggiungere selettori di modalità o profili obbligatori.
Lasciare le regolazioni tecniche nelle opzioni avanzate o nell'API. Per riprodurre un
risultato conservare impostazioni effettive, dati utilizzati e motivo dell'arresto.

Mostrare subito se la rete arriva già a destinazione, poi una raccomandazione motivata e,
quando utile, un'alternativa che spieghi cosa si guadagna installando un nodo in più.
Distinguere risultato provvisorio, ricerca completata entro i limiti e ricerca interrotta.
Se manca copertura dei dati o tempo di calcolo, dirlo senza concludere che il percorso è impossibile.

Per aggiornare il registro, mantenere gli identificativi delle attività, spuntare le voci solo
quando la verifica descritta è superata e aggiungere in fondo data, risultato e riferimento
a test, misure o commit. Per i cambiamenti che incidono sulle raccomandazioni seguire le
[convenzioni del progetto](CLAUDE.md) su versione del motore e confronto degli scenari.

## Accesso pubblico senza account

**Decisione del 29 dicembre 2026.** Sulla VPS il Planner assegnerà automaticamente
un'identità anonima al primo utilizzo. Nessuna registrazione, email o password. Per ora
non sono previsti account. Su GCP resta attivo Google IAP.

Il server conserva lo storico privato e riconosce ogni browser tramite un cookie di sessione
persistente. Chi usa lo stesso profilo del browser può vedere i calcoli. All'apertura, se si
cancellano i cookie o scade la sessione, il recupero dello storico non è previsto. Spiegarlo in
«I miei calcoli» e offrire il download del report. L'associazione di altri dispositivi (P0.7)
arriva dopo l'apertura e permetterà di riassociare il browser da un dispositivo ancora autorizzato.

| Azione | Cosa permette | Come si revoca |
|---|---|---|
| Condividi report | Chi ha il link può leggere il singolo calcolo condiviso | Il proprietario disattiva il link. Una nuova condivisione genera una chiave diversa |
| Associa dispositivo (dopo l'apertura) | Un altro browser personale può leggere e gestire l'intero storico, compresi i calcoli futuri | Il proprietario revoca la singola sessione da «Dispositivi» |

### Associazione tramite QR code — dopo l'apertura

1. Dal browser già autorizzato si sceglie «Associa dispositivo». Il server genera un QR
   monouso a breve scadenza. Durata proposta per le prove di usabilità, 5 minuti.
2. Il nuovo dispositivo inquadra il QR e chiede l'associazione. Entrambi mostrano un codice
   di confronto. L'accesso resta sospeso fino alla conferma sul dispositivo di origine.
3. Dopo la conferma il server consuma la richiesta e crea una sessione indipendente
   per il nuovo browser. Il QR non contiene la sessione del proprietario.
4. Se il nuovo browser ha già calcoli propri, avvisare prima del cambio di spazio e consentire
   di annullare o scaricare i report. Evitare fusioni o cancellazioni automatiche.

## Misure di partenza

Prove locali con quattro processi radio, dati geografici già in cache, avvio di Python incluso.
Sono singole esecuzioni del motore, senza coda web, simulazione solare o generazione HTML.
Il numero di coppie è `len(L) // 2` a fine ricerca. Le due prove web usano gli stessi punti
e lo stesso hardware. Lo scenario TOML ha vincoli e rete di partenza diversi.

| Scenario | Coppie radio | Tempo | Catene candidate | Selezionate | Pareto | Coppia ridondata secondo il motore |
|---|---:|---:|---:|---:|---:|---|
| [Santa Fosca TOML](config/scenario_santa_fosca.toml) | 16.023 | 6,3 s | 45 | 4 | 2 | Sì |
| Mirano → Santa Fosca, web, `extra_new=1` | 94.573 | 23,6 s | 1.968 | 12 | 4 | Sì |
| Mirano → Santa Fosca, web, `extra_new=0` | 36.082 | 10,6 s | 280 | 8 | 2 | Sì |

In entrambe le prove web vince **IT-VEN-BL Tambre → Col Mat → Monte Pore → Santa Fosca**.
Fermarsi al primo budget utile ha ridotto il tempo del 55% e le coppie del 62%, dimezzando
le alternative Pareto. Con altri dati può cambiare anche la vincitrice, perché il punteggio
penalizza i salti deboli previsti e il budget limita anche il numero di relay.

Nel caso web standard la prima soluzione arriva dopo 11,1 s. La successiva espansione
dal lato della partenza valuta 58.229 coppie in 11,6 s. Tutte le chiamate a
`label_chains` insieme richiedono circa 0,20 s. Conviene intervenire prima sul numero
di [simulazioni radio](mcplan/search.py#L836) e sul loro riuso.

### Larghezza del corridoio e stabilità

Nuova prova sugli stessi punti web, quattro processi, cache calda e `extra_new=1` in entrambi
i casi. Il segmento tra le reti misura 31 km, da Nik-BL-Repeater all'arrivo. Il
[raggio](mcplan/webapp.py#L145) è la distanza dal segmento, oggi 10–45 km con valore iniziale
30 km. La [fascia](mcplan/search.py#L1771) è larga il doppio e ha estremità arrotondate.

| Raggio | Riquadri | Siti accessibili | Coppie | Tempo | Selezionate | Margine peggiore della prima | Miglior margine minimo tra le selezionate |
|---|---:|---:|---:|---:|---:|---:|---:|
| 15 km | 7 | 214 | 17.631 | 6,0 s | 6 | 16,6 dB | 18,7 dB |
| 30 km | 16 | 791 | 94.573 | 21,6 s | 12 | 16,6 dB | 19,4 dB |

La prima catena resta Tambre → Col Mat → Monte Pore → Santa Fosca. A 15 km il tempo
scende del 72% mantenendo la prova con un nodo aggiuntivo. Cambiano anche i repeater
riutilizzabili (22 contro 24), perché il raggio contribuisce a definire il riquadro iniziale.
Per isolare l'effetto della fascia ripetere a rete esistente fissata.

Aggiungere Cima di Coldai porta il margine minimo previsto da 16,6 a 18,7 dB. Il guadagno
di 2,1 dB da solo non dimostra maggiore disponibilità. Valutare tenuta nello scenario
pessimistico, evidenza dei link, autonomia invernale e manutenzione del nuovo sito.
La [graduatoria attuale](mcplan/search.py#L774) confronta prima il costo, inclusi i salti
deboli previsti. Cercare una catena più lunga la rende disponibile come alternativa.
Per raccomandarla occorre motivare il beneficio rispetto alla soluzione più economica.

### Verifica del corridoio su tre percorsi

Prova del 29 dicembre, `extra_new=1`, cache calda, tre calcoli in parallelo con due processi radio
ciascuno. I tempi non sono confrontabili con le tabelle precedenti, le coppie sì.

| Percorso (partenza → arrivo) | Coppie a 30 km | Coppie a 15 km | Riduzione | Prima catena |
|---|---:|---:|---:|---|
| Mirano → Santa Fosca | 94.506 | 17.574 | 81% | Uguale |
| 45,67 N 12,24 E → 46,54 N 12,137 E (zona di Cortina) | 167.853 | 24.689 | 85% | Uguale |
| 46,14 N 12,07 E → 46,796 N 11,936 E (zona di Brunico) | 147.883 | 25.993 | 82% | Cambia un sito |

Nel terzo caso Megón / I Migógn sostituisce un punto a quota 2499. Restano uguali i nodi nuovi (2) e il
margine minimo (15,5 dB), il cammino più lungo sale di una fascia da 15 minuti. I tre casi sono tutti
fra Veneto e Dolomiti: prima di cambiare il valore iniziale servono pianura e tratte lunghe.

I sei calcoli hanno usato circa 460 s di CPU per 478.000 coppie, cioè **circa 1 ms per coppia**
su questo computer, avvio e ricerca inclusi.

### Casi fissi: 15 km non bastano in pianura e sulle tratte lunghe

Misura di riferimento del 29 dicembre, motore 5.4, dati in cache, quattro processi radio, un caso alla
volta, una sola esecuzione. Dati completi in [data/bench_2026-12-29.json](data/bench_2026-12-29.json).
Il costo somma i nodi nuovi e le penalità per i salti deboli solo previsti.

| Caso | Coppie 15 / 30 km | Tempo 15 / 30 km | Costo 15 / 30 km | Margine minimo 15 / 30 km |
|---|---:|---:|---:|---:|
| Mirano → Santa Fosca | 17.579 / 94.511 | 6,1 / 21,1 s | 2 / 2 | 16,6 / 16,6 dB |
| Sospirolo → zona di Brunico | 25.993 / 147.883 | 7,2 / 29,9 s | 2 / 2 | 15,5 / 15,5 dB |
| Sospirolo → Mestre, già collegata | 2.082 / 2.082 | 3,0 / 2,9 s | 0 / 0 | 50,1 / 50,1 dB |
| Bassa padovana → Ferrara | 1.287 / 2.914 | 2,7 / 3,1 s | 2 / 2 | 14,0 / 14,0 dB |
| Mantova → Cremona | 8.996 / 41.857 | 4,0 / 10,7 s | **7 / 5** | 10,6 / 10,8 dB |
| Cremona → Alessandria | 7.320 / 27.383 | 4,0 / 8,8 s | **5 / 2** | 11,1 / 13,7 dB |
| Mantova → Cremona, un solo nodo nuovo | 816 / 2.206 | 2,6 / 3,2 s | nessuna / nessuna | – |
| Sospirolo → Innsbruck | 77.047 / 381.023 | 16,9 / 75,5 s | **nessuna / 4** | – / 15,5 dB |

- Allargare solo quando manca una soluzione **non basta**: a Cremona e ad Alessandria i 15 km trovano una
  catena, ma con costo più alto di 2 e 3. In entrambe compare almeno un salto debole solo previsto.
- Dove i 15 km bastano, il tempo cala del 71–76% in montagna. In pianura il guadagno assoluto è di pochi secondi.
- Memoria di picco del motore fra 0,41 e 0,77 GB a dati pronti, 1,05 GB scaricando i dati di Innsbruck.
  Con 4 GB sembra quindi possibile usare quattro processi radio, da confermare sulla VPS.
- Innsbruck a 30 km, con parte dei dati da scaricare, ha richiesto 478 s: fuori dall'archivio OSM
  locale pesa più la preparazione della ricerca.

### Corridoio adattivo: quando basta la fascia stretta

Confronto a 10, 15, 20 e 30 km su 32 collegamenti (casi fissi e campione del Nord-Est) a rete fissata.
In 26 servono siti nuovi.

| Migliore catena entro 15 km | Collegamenti | Costo più basso entro 30 km |
|---|---:|---:|
| Costo 1 o 2 | 14 | 0 |
| Costo 3 o più, o nessuna catena | 12 | 6 |

Regola del motore 5.6: ci si ferma a 15 km se la migliore costa al massimo 2 **ed** esiste una coppia di catene
senza relay in comune. Altrimenti si passa al raggio scelto, riusando i link già calcolati.

- Sui 24 collegamenti del Nord-Est 10 si fermano a 15 km, con il 70% di coppie in meno. Sull'intero campione il
  risparmio è del 28%. Quando si allarga, il lavoro in più arriva al 9%.
- Tempi: Santa Fosca da 21,9 a 6,8 s, Tarvisio da 15,6 a 6,5 s. Brunico, che allarga, passa da 25 a 29 s.
- Costi invariati ovunque. Bologna → Rimini perde 0,9 dB (11,3 invece di 12,2). Alcune alternative Pareto non compaiono.
- 10 km sono troppo pochi: Tarvisio costa 3 invece di 2 e Auronzo resta senza catena.
- I collegamenti difficili e lunghi non migliorano: per quelli serve P2.1 o P1.1.

### Link osservati: quante osservazioni servono

Margine previsto dal modello per le 787 coppie viste dal bot (29 dicembre, antenne e altezze standard).
Un margine sotto 0 dB indica un link che il modello ritiene impossibile: errore del modello o attribuzione sbagliata.

| Coppie | Numero | Margine mediano | Sotto 0 dB |
|---|---:|---:|---:|
| 1 osservazione | 137 | 9,4 dB | 42% |
| 2 osservazioni | 94 | 11,9 dB | 32% |
| 3–4 osservazioni | 90 | 11,4 dB | 34% |
| 5–9 osservazioni | 120 | 14,3 dB | 24% |
| 10 o più | 346 | 14,0 dB | 20% |
| Ultima oltre 14 giorni fa | 264 | 11,7 dB | 34% |
| 1 osservazione, oltre 14 giorni fa | 85 | 3,1 dB | 46% |

Sette regole (minimo 1, 2, 3 o 5 osservazioni; 1, 2 o 3 negli ultimi 14 giorni) provate sugli otto casi
e sui due scenari Santa Fosca, a dati identici. I siti nuovi, il costo e il margine della prima catena
non cambiano mai. Nel solo caso web Mirano → Santa Fosca, con almeno 3 osservazioni o con 2 negli
ultimi 14 giorni, l'aggancio passa da IT-VEN-BL Tambre a GOLDRAKE One. Tambre è legato alla rete da due
link, visti 2 volte (ultima il 1° dicembre) e 1 volta. GOLDRAKE One ne ha uno visto 15 volte e uno 10.

Quei dieci casi mettevano poco alla prova la regola: nessuna prima catena conteneva un salto osservato.
La prova è stata ripetuta su **24 collegamenti** nella zona ascoltata dal bot (12 dalla rete verificata, 12 fra
due località, da Verona a Trieste e da Tarvisio a Rimini). Dieci poggiano su link osservati, tre di questi
su link visti al massimo 2 volte.

| Regola | Prima catena cambiata | Costo cambiato | Margine peggiorato |
|---|---:|---:|---:|
| Almeno 2 osservazioni | 0 su 24 | 0 | 0 |
| Almeno 3 | 1 (Chioggia → Ravenna) | 0 | 0 |
| Almeno 5 | 2 (anche Tarvisio) | 0 | 1 (Tarvisio, da 21,8 a 16,8 dB) |
| Almeno 2 negli ultimi 14 giorni | 1 (Tarvisio) | 0 | 1 (Tarvisio, da 21,8 a 16,8 dB) |

Con almeno 3 osservazioni i percorsi fragili passano a link più visti, a parità di siti nuovi, costo e margine:

| Collegamento | Osservazioni del link più debole: oggi | Con almeno 3 |
|---|---:|---:|
| Chioggia → Ravenna | 2 | 7, con due relay esistenti in più |
| Belluno → Sappada | 1 | 10 |
| Rovigo → Bologna | 1 | 12 |

I quattro collegamenti più sensibili (Chioggia–Ravenna, Tarvisio, Belluno–Sappada, Rovigo–Bologna) sono ora
fra i casi fissi, che diventano dodici. Fuori dal Nord-Est il bot non ascolta e la regola non ha effetto.

### Come ripetere le misure

```bash
.venv/bin/python -m mcplan.bench --radius 30 --save out/prova.json --compare data/bench_2026-12-29_5.8.json
```

I casi sono in [config/bench.toml](config/bench.toml). Il confronto avvisa se mappa, link osservati o dati
OSM sono cambiati: per valutare una modifica al motore misurare le due versioni lo stesso giorno.
### Come ripetere il confronto web

Dalla radice del repository, con i dati locali disponibili, eseguire in Bash le tre combinazioni di raggio e nodi aggiuntivi.
Ogni variante parte in un processo nuovo. I tempi possono cambiare con la macchina,
la mappa, la freschezza dei nodi e lo storico delle osservazioni.

```bash
for prova in "30 0" "30 1" "15 1"; do
  read -r raggio extra <<< "$prova"
  .venv/bin/python -c '
import sys, time
start = time.perf_counter()
from mcplan.webapp import JobParams, make_cfg
from mcplan.search import run
cfg = make_cfg(JobParams(radius_km=int(sys.argv[2]), lat=46.44574, lon=12.06120,
                         source=dict(lat=45.48926, lon=12.11748)))
cfg["search"]["extra_new"] = int(sys.argv[1])
best, links, _, alt = run(cfg, workers=4)
print("raggio", sys.argv[2], "extra_new", sys.argv[1], "secondi", round(time.perf_counter()-start, 2),
      "coppie", len(links)//2, "selezionate", len(best), "Pareto", len(alt.pareto))
print([n.name for n in best[0][2]] if best else "Nessuna catena")
' "$extra" "$raggio"
done
```

### Oltre 300 km — perché esiste il limite

La web app ha portato il limite da 120 a 300 km con il motore 4.3, dopo le
[prove del 10 dicembre](PLAN.md#L924) con quattro processi e 2 GB di memoria.
Era la scala collaudata per il servizio. A freddo alcuni calcoli richiedevano 15–25 minuti
anche per preparare i dati OSM. Il costo dipende molto dalla distanza residua tra reti.

| Prova storica da Sospirolo | Distanza A–B | Distanza fra reti | Nuovi nodi | Picco memoria del container |
|---|---:|---:|---:|---:|
| Zurigo est | 290 km | 177 km | 5 | 1,19 GB |
| Linz | 293 km | 113 km | 3 | 1,93 GB |

- Il [browser](mcplan/web/index.html#L496) e il [backend](mcplan/webapp.py#L159)
  controllano la distanza in linea d'aria fra A e B. Con partenza dalla rete verificata
  il backend passa la stessa soglia alla [ricerca del verificato più vicino](mcplan/search.py#L321).
  Gestire separatamente i due casi. La CLI con estremi espliciti permette già prove più lunghe.
- I limiti web di **6 nuovi nodi** e **60 km per tratta prevista** sono indipendenti.
  In un vuoto senza relay riutilizzabili sette tratte coprono al massimo 420 km in linea
  retta. Già a 400 km restano solo 20 km complessivi per deviazioni. Terreno, margini e
  disponibilità di siti possono restringere ancora la portata. Con reti esistenti alle
  estremità la distanza A–B può invece superare 420 km.
- Il 29 dicembre una prova isolata del backend con due punti a 400,3 km ha confermato il
  rifiuto a 300 km e la creazione della configurazione con soglia temporanea di 450 km.
  Nessuna simulazione radio a 400 km eseguita. La soglia pubblica resta invariata.

## P0 — Prime verifiche e requisiti per l'apertura pubblica

- [ ] **P0.1 · Benchmark ripetibili.** Cominciare da una forma ridotta: pochi casi fissi, coppie,
  tempo, memoria di picco e catena consigliata. Estenderla poi al resto. Conservare configurazioni e versioni dei dati per
  rete già collegata, pianura, montagna, tratta lunga e nessuna soluzione. Misurare a cache
  fredda e calda coda, avvio, prima catena, radio, etichette, solare, HTML, memoria di picco
  e coppie calcolate o riusate. Pubblicare numero di prove, mediana e p95 con un campione adeguato.
  Confrontare anche punteggi, catena consigliata, Pareto e ridondanza.
- [ ] **P0.2 · Corridoio adattivo.** Provare raggi di 10, 15, 20, 25 e 30 km su P0.1.
  Le [prime misure](#casi-fissi-15-km-non-bastano-in-pianura-e-sulle-tratte-lunghe) escludono la regola
  «allargare solo se manca una soluzione». Prima ipotesi da provare: allargare anche quando la migliore
  ha salti deboli o più di 2 nodi nuovi. Partire in via sperimentale da 15 km e mantenere `extra_new=1`. Allargare progressivamente
  se mancano soluzioni o le migliori sono fragili, difficili da raggiungere o insufficienti
  d'inverno. Riusare i link compatibili, ricalcolare i limiti geometrici e rivalutare anche
  catene con meno nodi. Confrontare con la ricerca a 30 km e con casi fino a 45 km.
  Misurare risparmio, vincitrici perse e alternative escluse prima di scegliere la regola
  di arresto. Mostrare sulla mappa la fascia realmente esplorata oltre al cerchio iniziale.
- [x] **P0.3 · Qualità dei link osservati.** Portare conteggi, direzioni e ultima ricezione
  da [observed.edges](mcplan/observed.py#L66) fino a [search.observed_pairs](mcplan/search.py#L583)
  e al report. Distinguere osservazioni ripetute bidirezionali, unidirezionali, sporadiche o
  vecchie, sole previsioni e dati discordanti. Tenere separati margine fisico e valore usato
  in graduatoria. Fino al motore 5.4 una sola osservazione bastava a portare il margine di un link ad almeno 10 dB.
  Dal motore 5.5 servono almeno 3 osservazioni ([misure](#link-osservati-quante-osservazioni-servono)) e il
  report mostra conteggi, versi e ultima ricezione. Dal motore 5.8 non conta come osservato un link
  visto in un solo verso e previsto sotto −10 dB. Dal 2026-12-29 il report segnala i link osservati
  che il modello mette sotto 0 dB, il verso mai visto e i repeater con posizione dubbia sulla mappa.
  Partire da numero di osservazioni ed età: il verso mancante è un indizio debole, perché il bot
  scarta i duplicati del flood. Verificare con test una singola ricezione, un verso mancante e un link storico.
- [ ] **P0.4 · Identità anonima e proprietà.** [Progetto](ANONYMOUS_ACCESS_PLAN.md) approvato il 2026-12-29; codice fatto, da collaudare sulla VPS. Separare in [auth.py](mcplan/auth.py)
  le modalità domestica, pubblica anonima e IAP. Impedire che un servizio
  pubblico assegni a tutti l'identità locale. Usare sessioni revocabili lato server, cookie Secure,
  HttpOnly e SameSite e protezione CSRF. Conservare le sessioni come i [profili](mcplan/webapp.py#L395)
  attuali, in file JSON con la sola impronta del segreto: un sistema solo, valido anche su GCP, dove
  SQLite sul bucket montato come cartella non è adatto. Con due browser indipendenti verificare isolamento di
  storico, coordinate, parametri, log e report. Provare lettura tramite link, divieto di
  modifica da parte del destinatario, revoca e scadenza anche dopo riavvio.

Il 29 dicembre il bot locale restituisce 783 coppie dopo i filtri di `observed.edges()`.
Di queste, 137 hanno una sola osservazione, 549 una sola direzione e 264 l'ultima osservazione
più vecchia di 14 giorni. Le categorie si sovrappongono. La mancata osservazione di un verso
lascia aperta la verifica di quel verso. Questi conteggi riguardano il campione locale.

- [ ] **P0.5 · Percorso standard senza scelte tecniche.** Verificare che un nuovo utente
  possa ottenere la raccomandazione indicando solo gli estremi. Provare anche partenza dalla
  rete verificata e vincoli espliciti. Rendere consultabili ipotesi e area esplorata nel report.

- [ ] **P0.6 · Controllo degli abusi.** Codice fatto il 2026-12-29, da collaudare sulla VPS. Attivare le [quote](mcplan/webapp.py#L444) anche
  senza IAP. Cancellare i cookie azzera la quota personale: contano soprattutto il limite globale
  e quello per indirizzo IP. Limitare la frequenza delle
  richieste costose tenendo conto delle reti condivise. Imporre limiti globali a coda, CPU,
  memoria e durata dei job. Simulare creazione ripetuta di profili e saturazione della coda.
  Verificare che mappa e report restino accessibili anche quando i nuovi job sono sospesi.

## P1 — Riuso dei calcoli, servizio e affidabilità

- [ ] **P0.7 · Dispositivi associati.** Rinviato a dopo l'apertura, identificativo invariato. Condividere
  le quote fra i dispositivi dello stesso profilo. Provare il flusso QR tra computer e telefono,
  rifiuto, scadenza, doppia scansione e revoca selettiva. Controllare che la scansione
  da sola non dia accesso, che una sola sessione possa essere emessa per richiesta e che
  i segreti di sessione, associazione e condivisione restino fuori dai log.
- [ ] **P1.1 · Cache radio persistente.** Da valutare dopo P0.2, che riduce già molto le coppie. Provare SQLite in modalità WAL sul disco locale della VPS con letture
  in blocco e scritture raggruppate. Separare dove possibile propagazione e bilancio radio.
  Includere nella chiave coordinate, verso di campionamento, altezze, clutter, frequenza,
  parametri del modello, versione dei dati del terreno e parametri hardware pertinenti.
  Un limite superiore `coarse` può scartare un link solo se basta anche alla nuova soglia.
  Verificare parità con cache disabilitata, soglie diverse, invalidazione, spazio e tempi
  su richieste uguali e geograficamente sovrapposte. Definire un limite di spazio e pulizia.
- [ ] **P1.2 · Risultati progressivi.** Mostrare copertura esistente, prima soluzione
  provvisoria e infine alternative, verifica solare e report. Approfondire automaticamente quando utile
  riusando i link già calcolati. Se il solare è indisponibile, mantenere consultabili le
  catene e segnalare quali siti attendono la verifica.
- [ ] **P1.3 · Coda persistente.** Versione minima fatta il 2026-12-29 (passo A del [progetto](ANONYMOUS_ACCESS_PLAN.md)). Per l'apertura basta la versione minima: riaccodare al riavvio i
  calcoli in attesa, il cui stato è già su disco, e fermare quelli oltre un tempo massimo, oggi
  assente in locale. In seguito, se serve, separare FastAPI dal processo di calcolo e sostituire la
  [coda in memoria](mcplan/launch.py#L27) con job persistenti. Provare riavvio del web,
  interruzione del worker, recupero dei job accodati, timeout e cancellazione senza duplicati.
  Rendere configurabili processi radio, job simultanei e processi di preparazione.
- [ ] **P1.4 · Dati nazionali.** Estendere gli [estratti OSM](mcplan/osm_local.py) a Sicilia
  e Sardegna. Provare almeno un percorso per isola con riquadri pronti, senza chiamate a
  Overpass. Verificare aggiornamento e scadenza dei siti.
- [ ] **P1.5 · Ridondanza da A a B.** Distinguere siti nuovi disgiunti, relay disgiunti e
  percorsi completi indipendenti. Includere agganci e percorsi a monte nella verifica,
  segnalare nodi condivisi e copertura ignota. Testare due catene con agganci diversi
  che dipendono dallo stesso repeater. Precisare che la ricerca a etichette può omettere coppie.
- [ ] **P1.6 · Collaudo della VPS.** Completare le verifiche comuni e la lista della VPS. Confrontare
  con GCP qualità dei risultati, tempi in coda, memoria e ripristino prima di aprire il servizio.

- [ ] **P1.7 · Superare i 300 km per gradi.** Provare prima da CLI 300, 400 e 500 km
  con reti già unite, divario breve, divario lungo e nessuna soluzione. Misurare anche il
  costo della rete iniziale, che cresce con il riquadro A–B. Verificare prima la copertura
  esistente, poi stimare siti, coppie, riquadri mancanti e minimo geometrico di nuovi nodi.
  Fissare limiti di lavoro e memoria dai risultati sulla VPS. Se servono molte migliaia di
  siti o più di sei installazioni, provare la [ricerca a due livelli](LONG_RANGE_PLAN.md#L93).
  Prima del rilascio centralizzare la soglia nel backend, comunicarla al browser, aggiornare
  [test](tests/test_webapp.py) e README e provare entrambi i tipi di partenza ai confini del limite.

- [x] **P1.8 · Limite ai relay esistenti.** Il numero massimo di relay era legato ai nodi nuovi provati (uno in più)
  e poteva escludere la catena più economica. Dal motore 5.7, trovata una catena da N nodi nuovi, si cerca se
  ne bastano N−1 con al massimo 6 relay. Misure su 26 collegamenti con siti nuovi, rispetto al motore 5.6:

  | Regola | Coppie in più | Catene con meno nodi nuovi |
  |---|---:|---:|
  | Verifica mirata, 6 relay | 3% | 1 (Maniago → Longarone, da 3 a 2) |
  | Verifica mirata, 8 relay | 12% | 1 (la stessa, 2 dB in più ma 8 relay) |

  Alzare il limite per ogni ricerca dava lo stesso vantaggio a un costo molto maggiore: Chioggia → Ravenna da
  26.000 a 129.000 coppie con 6 relay, Innsbruck da 387.000 a 748.000 con 8.

## P2 — Migliorie da validare con esperimenti

- [ ] **P2.1 · Ridurre le coppie.** Provare l'espansione dal lato più isolato prima di
  calcolare tutti gli agganci alla rete. Confrontare con ricerca esaustiva su grafi piccoli
  e con P0.1 sui casi reali. Verificare che i tagli conservino le soluzioni ammissibili.
- [ ] **P2.2 · Motore numerico.** Profilare [analyze](mcplan/link.py#L177),
  [profile](mcplan/dem.py#L198), campionamento DEM e Bullington. Provare calcolo del solo
  margine, gruppi di coppie e meno allocazioni. Valutare compilazione solo sulle parti
  dominanti. Verificare anche i casi vicini alla soglia radio.
- [ ] **P2.3 · Precalcolo selettivo.** Nei periodi inattivi dare precedenza ai link tra
  repeater esistenti, poi siti vicini e corridoi frequenti. Misurare riuso e spazio occupato
  e sospendere il precalcolo quando arrivano richieste interattive.
- [ ] **P2.4 · Corridoi alternativi.** Provare automaticamente più coppie di aggancio
  e la direttrice A–B quando il corridoio più corto fallisce o produce siti difficili.
  Preparare un caso con un massiccio e un valico laterale. Mostrare l'area esplorata anche
  quando la ricerca fallisce.
- [ ] **P2.5 · Raccomandazione ed energia.** Confrontare investimento, affidabilità,
  manutenzione e ridondanza usando la frontiera di Pareto. Stimare prima l'esposizione
  invernale, simulare i finalisti e indicare il sito energeticamente più debole.
  Verificare un caso in cui il vincitore radio ha scarsa autonomia e uno con dati mancanti.
- [ ] **P2.6 · Grafo nazionale osservato.** Valutare i dati di [edgecollect](mcplan/edgecollect.py),
  distinguere osservatori, direzioni, stabilità e componenti scollegate. Riesaminare il
  riquadro regionale del bot, le collisioni dei prefissi e la soglia geografica di 100 km.
  Verificare che due reti isolate entrambe osservate restino distinguibili.
- [ ] **P2.7 · Prove sul campo.** Collegare il report al [protocollo](FIELD_TEST_PROTOCOL.md)
  con posizione effettiva, antenna, altezza, potenza, RSSI/SNR, pacchetti inviati e ricevuti
  nei due versi, inclusi tentativi falliti. Validare su tratte indipendenti per ambiente
  e classe radio prima di pubblicare probabilità di successo.

## P3 — Funzioni per MeshCore Italia

- [ ] **P3.1 · Prossima installazione.** Classificare i siti per componenti unite, nodi
  raggiunti, percorsi alternativi creati e manutenzione. Mostrare il confronto prima/dopo.
- [ ] **P3.2 · Simulazione guasti.** Rimuovere virtualmente un repeater e visualizzare
  porzioni isolate, percorsi residui e possibili interventi.
- [ ] **P3.3 · Sopralluogo offline.** Preparare una scheda mobile con GPX, accesso, azimut,
  profili e prove da eseguire. Verificarne l'uso senza connessione e il successivo invio dei dati.
- [ ] **P3.4 · Siti disponibili.** Consentire di proporre sedi autorizzate con alimentazione,
  accesso e referente. Definire chi può vedere e aggiornare le informazioni prima di usarle
  nella graduatoria.

## GCP come riserva

**Decisione del 29 dicembre 2026.** GCP resta in funzione come riserva, con Google IAP. Due servizi
pubblici richiederebbero due storici, due serie di aggiornamenti e un costo esposto ad accessi anonimi.

- [ ] Mantenere su GCP una versione del motore e dati utilizzabili, con scadenze e attività
  pianificate attive. Evitare raccolte doppie con la VPS.
- [ ] Provare il passaggio alla riserva: come avvisare gli utenti e quali calcoli restano sulla VPS.
  Chi usa la riserva ha bisogno di un account Google.
- [ ] Verificare che le modifiche a `auth.py` lascino invariato l'accesso IAP e che su Cloud Run
  l'avvio senza `MCPLAN_IAP_AUDIENCE` resti bloccato.

Aprire GCP senza login è un'ipotesi da riprendere solo se la VPS non basta. Togliere la variabile
fermerebbe il servizio e `open_to_all_google_accounts` richiede comunque un account Google. Servirebbero
una modalità pubblica esplicita, modifiche a [Terraform](infra/modules/planner/web.tf) provate in dev,
limiti di costo e una verifica con più istanze: oggi il servizio web ne ha al massimo una.

## Verifiche comuni prima dell'apertura

- [ ] Inventariare dati e configurazioni da trasferire, proprietari dei job, report condivisi
  e storico analyzer. Prima di spostare gli utenti sulla VPS permettere ai proprietari di scaricare i report.
  Per trasferire lo storico privato richiedere conferma dalla sessione IAP del proprietario
  e dallo spazio anonimo di destinazione. Escludere trasferimenti basati sul solo link condiviso.
- [ ] Concordare con MeshCore Italia durata di sessioni e calcoli, informativa e cancellazione
  dei dati. Sulla VPS una pulizia periodica fa il lavoro della regola di scadenza del bucket.
  Verificare che alla scadenza spariscano anche file, parametri e accessi tramite link.
- [ ] Se cambia il dominio, provare l'associazione al nuovo indirizzo mentre quello
  precedente è attivo. Verificare accesso allo storico e gestione dei link già distribuiti.
- [ ] Confrontare gli stessi scenari con dati allineati tra locale, VPS e GCP. Provare il
  ritorno al servizio precedente e stabilire come recuperare i job creati durante il passaggio.

## Lista di verifica per la VPS

Configurazione proposta da MeshCore Italia per `https://planner.meshcoreitalia.it`. Verificare
alla consegna IP pubblico statico, accesso SSH amministrativo e condizioni del provider
sul traffico illimitato. Il tipo di disco non è specificato.

| Risorsa | VPS proposta |
|---|---|
| Sistema operativo | Ubuntu 24.04 LTS |
| vCPU | 4 |
| RAM | 4 GB |
| Disco | 80 GB |

Prima prova con Docker Compose, reverse proxy, FastAPI e volumi persistenti.
Partire con **un calcolo alla volta e un processo radio**, poi provare presto 2 e 3 processi.

- [ ] Verificare P0.4, P0.6 e la versione minima di P1.3. Misurare il picco di RAM dell'intera VPS,
  la latenza in coda e la reattività del web. Provare 2, 3 e poi 4 processi radio solo
  se rimane memoria per sistema e servizi. Controllare eventuali processi terminati
  per memoria esaurita e confrontare i risultati con quelli di riferimento.
- [ ] Separare gli aggiornamenti pesanti dai calcoli. La [preparazione OSM](README.md#L242)
  richiede circa 2,7 GB di RAM. Con 4 GB totali prepararli sul server di casa,
  come oggi per GCP, e trasferire gli archivi pronti. Provare la sostituzione senza fermare i calcoli.
- [ ] Misurare lo spazio di picco durante gli aggiornamenti. La cache locale occupava
  circa 29 GB prima della cache radio. Limitare cache rigenerabili, log e immagini Docker,
  riservare spazio a report e dati persistenti e provare la pulizia prima della saturazione.
- [ ] Attivare per la VPS il trasferimento periodico di OSM e siti, storico analyzer, estratto del bot,
  raccolta degli archi e [controlli di freschezza](mcplan/watch.py). Evitare doppie raccolte
  durante la convivenza con GCP. Provare un avviso per aggiornamento mancante.
- [ ] Definire conservazione e backup dei dati persistenti, distinguere cache rigenerabili
  e storico da preservare. Eseguire un ripristino di prova.

### Obiettivi indicativi da verificare sulla VPS

| Operazione | Tempo desiderato |
|---|---:|
| Sola rete esistente, cache radio calda | 1–3 s |
| Prima soluzione regionale | 5–10 s |
| Prima soluzione con alto riuso dei link | 2–5 s |
| Ricerca regionale approfondita | 10–30 s |
| Percorso di 200–300 km | 30–90 s |

A circa 1 ms per coppia, con un solo processo Mirano → Santa Fosca richiederebbe intorno a 90 s con
raggio 30 km e 17 s con 15 km su questo computer. La VPS può essere più lenta. La ricerca regionale in
10–30 s dipende quindi da P0.2 o da più processi radio.

Misurare separatamente il tempo in coda e quello fino al report completo. Questi obiettivi
sono ipotesi di lavoro da rivedere dopo P0.1 sulla macchina di destinazione.

## Registro delle decisioni e verifiche

| Data | Attività | Risultato o decisione | Riferimento |
|---|---|---|---|
| 2026-12-29 | P0.1, P0.2 | Primo confronto locale. Stessa vincitrice, meno alternative in modalità rapida. Default invariato. | [Misure](#misure-di-partenza) |
| 2026-12-29 | P0.3 | Conteggio iniziale delle coppie del bot. Soglie ancora da calibrare. | [Verifiche iniziali](#p0--prime-verifiche-e-requisiti-per-lapertura-pubblica) |
| 2026-12-29 | P0.1 | Ripetuto il comando documentato. Rapida 10,52 s, approfondita 20,73 s. Confermati vincitrice, coppie e numero di alternative Pareto. | [Procedura](#come-ripetere-il-confronto-web) |
| 2026-12-29 | P0.2, P0.5 | Privilegiare la ricerca automatica. Provare prima un corridoio più stretto mantenendo il nodo aggiuntivo. | [Confronto](#larghezza-del-corridoio-e-stabilità) |
| 2026-12-29 | P1.7 | Verificata la soglia web di 300 km. Estensione subordinata a prove di carico e qualità. | [Prove storiche](PLAN.md#L924) |
| 2026-12-29 | P0.4, P0.6, P0.7 | Scelta l'identità anonima con associazione tramite QR code. Calcoli privati per impostazione predefinita e link revocabili. Nessun account in questa fase. | [Accesso pubblico](#accesso-pubblico-senza-account) |
| 2026-12-29 | P1.6 | Adattare il Planner alla VPS proposta da MeshCore Italia con 4 vCPU, 4 GB di RAM e 80 GB di disco. | [VPS](#lista-di-verifica-per-la-vps) |
| 2026-12-29 | P0.4, P1.6 | Mantenere GCP come opzione operativa e preparare l'accesso senza account Google. IAP resta attivo fino al collaudo e alla gestione dello storico. | [GCP](#gcp-come-riserva) |
| 2026-12-29 | P0.2 | Tre percorsi a 15 e 30 km. Coppie ridotte dell'81–85%, stessa prima catena in due casi su tre. Default invariato in attesa di pianura e tratte lunghe. | [Verifica](#verifica-del-corridoio-su-tre-percorsi) |
| 2026-12-29 | P1.6 | VPS come servizio principale, GCP come riserva con IAP. Sostituisce la preparazione di GCP senza account Google. | [GCP](#gcp-come-riserva) |
| 2026-12-29 | P0.7, P1.1, P1.3 | Associazione tramite QR rinviata a dopo l'apertura, cache radio dopo P0.2, coda in versione minima per l'apertura. | [P1](#p1--riuso-dei-calcoli-servizio-e-affidabilità) |
| 2026-12-29 | P0.1 | Forma ridotta pronta: `mcplan.bench`, otto casi fissi, coppie, tempo, memoria e catena. Mancano cache fredda, coda, solare, HTML e più ripetizioni. | [Casi](config/bench.toml), [test](tests/test_bench.py) |
| 2026-12-29 | P0.2 | Un corridoio fisso di 15 km peggiora tre casi su otto. Default a 30 km, serve una regola di allargamento basata sulla qualità. | [Misure](#casi-fissi-15-km-non-bastano-in-pianura-e-sulle-tratte-lunghe) |
| 2026-12-29 | P0.3 | Soglie `min_count` e `max_age_days` aggiunte senza cambiare il default. Sette regole provate su dieci casi: cambia solo un aggancio. Regola da scegliere. | [Misure](#link-osservati-quante-osservazioni-servono) |
| 2026-12-29 | P0.3 | Regole ripetute su 24 collegamenti del Nord-Est. Almeno 3 osservazioni: stessi costi e margini, link più solidi in tre casi. Quattro casi aggiunti ai benchmark. Regola proposta, da approvare. | [Misure](#link-osservati-quante-osservazioni-servono) |
| 2026-12-29 | P0.3 | Motore 5.5: almeno 3 osservazioni. Rilanciati dodici casi fissi, 24 collegamenti e scenari Santa Fosca. Nessun costo o margine cambiato. Brunico cambia un sito perché è cambiata la mappa: stesso risultato anche con la regola vecchia. | [Riferimento 5.5](data/bench_2026-12-29_5.5.json) |
| 2026-12-29 | P0.2 | Motore 5.6: corridoio adattivo da 15 km al raggio scelto. Costi invariati su tutti i casi, 10 collegamenti su 24 con il 70% di coppie in meno. Restano da provare raggi oltre 30 km e l'allargamento per autonomia invernale. | [Misure](#corridoio-adattivo-quando-basta-la-fascia-stretta) |
| 2026-12-29 | P1.8 | Trovato un limite preesistente: poche tratte fra repeater esistenti ammesse quando servono pochi nodi nuovi. | [P1.8](#p1--riuso-dei-calcoli-servizio-e-affidabilità) |
| 2026-12-29 | P1.6 | GCP aggiornato al motore 5.6 (PR #36), piano con sole 3 modifiche di immagine. | [GCP](#gcp-come-riserva) |
| 2026-12-29 | P1.8 | Motore 5.7: verifica mirata con 6 relay. Tredici casi fissi, tutti gli altri costi invariati. | [Riferimento 5.7](data/bench_2026-12-29_5.7.json) |
| 2026-12-29 | P0.4, P0.6, P1.3 | Scritto il progetto dell'accesso anonimo, con riaccodamento e durata massima dei calcoli. Approvato: dati tenuti 365 giorni. | [Progetto](ANONYMOUS_ACCESS_PLAN.md) |
| 2026-12-29 | P1.3 | Riaccodamento al riavvio e durata massima di 30 minuti, provati in un container separato con arresto, kill e tempo scaduto. | [Progetto](ANONYMOUS_ACCESS_PLAN.md#calcoli-riavvio-e-durata-massima) |
| 2026-12-29 | P0.4, P0.6 | Modalità anonima con cookie, limiti per IP e per servizio, cancellazione alla scadenza. Provata con due browser isolati; attiva solo con `MCPLAN_ACCESS=anonymous`. | [Progetto](ANONYMOUS_ACCESS_PLAN.md) |
| 2026-12-29 | P0.3 | Avvisi nel report sui link osservati sotto 0 dB e sui repeater forse fuori posto. Le catene non cambiano. | [Diario](PLAN.md) |
| 2026-12-29 | P0.3 | Motore 5.8: i link visti in un solo verso e previsti sotto −10 dB non contano come osservati. Le soglie sui giorni diversi non aiutano. | [Riferimento 5.8](data/bench_2026-12-29_5.8.json) |
