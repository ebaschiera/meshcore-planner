# Piano: collegamenti a lunga distanza

Scritto il 2026-12-08 (motore 3.2). Passi A e B fatti il 2026-12-10 (motore 4.0, vedi "Stato" in
fondo). Obiettivo dichiarato: collegare due punti qualsiasi in Europa attraverso
la rete MeshCore esistente, anche a centinaia di km, nella web app (container con `mem_limit: 2g`) e in
tempi di minuti.

## Dove si rompe oggi

Misura su IT-VEN-Sospirolo-L → companion a Brunico (75 km in linea d'aria, reti più vicine a 68 km),
cache OSM calda:

| Nodi nuovi al massimo | Tempo | Link calcolati | Catene elencate | Memoria |
|---|---|---|---|---|
| 3 | 80 s | — | — | 0,8 GB |
| 4 | 281 s | 459 mila | 300 mila (limite) | 2,24 GB nel processo principale |
| 5 | fermato a 6 min | — | — | 2,4 GB e in crescita |

Con 4 il risultato peggiora: l'elenco si ferma al limite di 300 mila prima di arrivare alla catena a
2 nodi nuovi trovata con 3. Per ora la web app rifiuta partenza e arrivo oltre 120 km.

Le cause, in ordine di peso:

1. **Si elencano tutte le catene** (`find_chains`, funzione `extend`) e poi si ordinano. Ogni nodo
   nuovo in più moltiplica le catene per circa 30. Il limite `MAX_CHAINS` tronca l'elenco in un ordine
   qualsiasi, non in ordine di qualità.
2. **Si calcolano molti link inutili.** L'espansione a strati collega tutta la frontiera a tutti i
   relay entro 60 km, in ogni direzione, anche verso il lato opposto all'arrivo.
3. **Ogni link resta in memoria per intero e due volte** (`LinkResult` con 5 dizionari, nei due versi):
   circa 2,6 KB per coppia di siti (misurato), cioè 1,2 GB per le 459 mila coppie del caso a 4 nodi.
4. **La zona dei siti è un rettangolo** con area massima di 1 grado quadrato, scelto a partire dalla sola
   coppia di repeater più vicina fra le due reti. Su 200 km in diagonale un rettangolo è quasi tutto
   inutile, mentre un tetto di 1 grado quadrato taglia la strada.

## Cosa cambia

### 1. Cercare la catena migliore invece di elencarle tutte

Ricerca a etichette (Dijkstra multi-criterio) sul grafo dei siti:

- Ogni nodo tiene le etichette non dominate su **(costo, margine del salto peggiore)**. Il costo è
  quello di oggi: nodi nuovi più salti deboli solo previsti. È un intero piccolo, quindi per nodo
  restano poche etichette: al massimo una per ogni valore di costo.
- Sui primi criteri della graduatoria (costo, classe e margine del salto peggiore) il risultato è
  **esatto**, senza limite di nodi nuovi né di catene.
- I criteri secondari (dormienti, rischio RF, siti non discreti, cammino a piedi, aggancio, margini
  successivi) servono a rompere le parità fra etichette. Non sono garantiti esatti: le prime N catene
  trovate si riordinano con `chain_score` com'è oggi.
- Partenze e arrivi multipli entrano come oggi. Tutti i repeater della rete di partenza sono sorgenti,
  con il loro costo d'aggancio (salti deboli verso la rete verificata). Tutti i repeater della rete
  dell'arrivo sono destinazioni, con il costo del loro tratto fino a B. Così sparisce anche la scelta
  della "coppia più vicina": la ricerca prova tutte le coppie.
- **Alternative.**
  - La frontiera di Pareto (nodi nuovi contro margine peggiore) è direttamente l'insieme delle
    etichette all'arrivo.
  - La coppia ridondata si cerca con una seconda ricerca che esclude i relay della prima, o con
    Suurballe se serve l'ottimo.
  - La varietà, cioè altre catene con siti diversi, si ottiene con poche ricerche ripetute escludendo
    a turno un sito della migliore (alla Yen).

### 2. Link calcolati solo quando servono

- Il link u→v si calcola quando u esce dalla coda della ricerca, non prima. Ci si arriva solo se u
  può ancora migliorare la soluzione.
- **Ricerca diretta (A\*).** Il limite inferiore dei nodi ancora necessari è la distanza dalla rete
  dell'arrivo divisa per la tratta massima. I siti lontani dalla direzione dell'arrivo non si
  espandono finché non servono.
- **Prima un controllo grossolano.** Profilo DEM a passo largo (200 m invece di 30 m) e calcolo
  completo solo se il link può superare il margine minimo. Da misurare: quanto si risparmia e quanto
  spesso il controllo grossolano scarta un link buono (deve essere mai, con un margine di sicurezza).
- **Memoria compatta.** Per la ricerca bastano margine, distanza e verdetto: tre numeri per coppia in
  array `float32`, in un verso solo. Il `LinkResult` completo si ricalcola solo per le catene mostrate
  nel report, che già rifà i profili.
- Controllo della memoria del processo durante il calcolo. Vicino al limite il calcolo si ferma con
  un messaggio, invece di essere ucciso dal kernel.

### 3. Corridoio a nastro e dati a tratti

- La zona dei siti è una fascia lungo il segmento fra le due reti, larga 2 × il raggio di ricerca. Al
  posto del rettangolo da 1 grado quadrato, la si copre con i riquadri OSM fissi da 0,25° che
  `osm.ways_tiles` usa già.
- **Siti costruiti e salvati per riquadro** (`cache/sites/<riquadro>-<versione>.json`), con accesso a
  piedi, copertura del suolo, aree protette e RF. Ogni riquadro si elabora da solo, con un bordo di
  qualche km per i sentieri che lo attraversano, così la memoria non cresce con la lunghezza del
  corridoio. Un secondo calcolo nella stessa zona riusa i riquadri già pronti.
- I filtri dello scenario (tempo a piedi, difficoltà, bosco, discreto) si applicano dopo la cache,
  quindi riquadri uguali servono scenari diversi.
- Se il segmento diretto passa su una zona senza siti (laghi, pianura senza rilievi), si allarga la
  fascia solo in quel tratto.

### 4. Due livelli, se il resto non basta

Su 300 km i siti accessibili possono essere decine di migliaia. In quel caso:

- prima una ricerca su un sottoinsieme diradato, cioè i 2–3 siti migliori per quota e prominenza in
  ogni cella di 3 km, per trovare la strada;
- poi una seconda ricerca con tutti i siti, in una fascia stretta attorno a quella strada.

Questo passo si fa solo se le misure dei passi 1–3 lo chiedono.

## Ordine di lavoro

Ogni passo si chiude con test, scenari Santa Fosca confrontati e una misura su casi lunghi.

| Passo | Contenuto | Cambia le catene? | Verifica |
|---|---|---|---|
| A ✓ | Link compatti in memoria, controllo della memoria con stop pulito | no | Brunico a 4 nodi sotto 2 GB |
| B ✓ | Ricerca a etichette accanto a `find_chains` (`[search].engine`), alternative ricalcolate | sì, motore 4.0 | uguale a `find_chains` sui criteri esatti in migliaia di grafi casuali (come per la 2.1); Santa Fosca e Brunico uguali o migliori |
| C | Espansione pigra con A\* e controllo grossolano dei link | no, se il controllo non scarta link buoni | stessi risultati di B, link calcolati e tempi a confronto |
| D | Corridoio a nastro, cache dei siti per riquadro, via il tetto di 1 grado quadrato | sì | casi da 150, 200 e 300 km; tempi con cache fredda e calda |
| E | Limite della web app alzato per gradi (120 → 200 → 300 km) e via il "nodi nuovi al massimo" | — | ogni gradino misurato nel container |
| F | Due livelli (passo 4 sopra) | sì | solo se D non basta |

Casi di prova lunghi, tutti su repeater pubblici della mappa: Sospirolo → Brunico (75 km, il
riferimento attuale), Belluno → Bolzano (circa 110 km), Veneto → Innsbruck (circa 150 km), Veneto →
Lubiana (circa 200 km). Oltre i 200 km vanno scelti dove la mappa ha reti a entrambi i capi.

## Limiti che il piano non risolve

- **Dati del bot solo nel Nord-Est** (43,5–47,2 N, 10,5–14,2 E). Altrove le reti si leggono dalla mappa
  e i link esistenti sono solo previsti dal modello: niente "visto dal bot". Servirebbero altri bot o
  un'altra fonte di percorsi.
- **Taratura solo in pianura veneta.** Su catene lunghe in montagna l'errore del modello si somma salto
  per salto. Il report dovrebbe dire quanti salti sono solo previsti e quanto vale il caso peggiore
  dell'intera catena, non solo del salto peggiore.
- **Primo calcolo in una zona nuova.** Scaricare OSM per un corridoio di 300 km da Overpass può
  richiedere decine di minuti. Con la cache per riquadro succede una volta sola per zona.
- **Rete e latenza.** Molti salti allungano i tempi di consegna e moltiplicano i punti di guasto. Va
  verificato quanti salti regge in pratica un messaggio MeshCore instradato su una catena lunga.

## Decisioni da prendere

- ~~Il passo B cambia il motore di ricerca: lo teniamo accanto al vecchio (scelto da configurazione) per
  un po', o lo sostituiamo appena i confronti sono puliti?~~ Tenuto accanto: `labels` è il default,
  `enum` resta per i confronti finché i passi C e D cambiano il calcolo dei link.
- Larghezza della fascia del corridoio di default: il raggio di ricerca attuale (10–45 km) o un valore
  fisso?

## Stato

### 2026-12-10: passi A e B (motore 4.0)

- **A.** `search.Link` (margine, distanza, Fresnel; un oggetto per coppia nei due versi) al posto di due
  `LinkResult`; il risultato completo si ricalcola per le sole catene mostrate. Invece di array
  `float32` resta un dizionario di tuple in doppia precisione: con `float32` le parità fra margini
  potevano cambiare la graduatoria, e il dizionario costa già circa 0,3 KB per coppia invece di 2,6.
  `check_memory` ferma il calcolo all'85% del limite (memoria anonima del cgroup, o
  `MCPLAN_MEM_LIMIT_MB`).
- **B.** `label_chains`: ricerca di Pareto in avanti e all'indietro sui link già noti, unione a ogni
  relay. Etichette non dominate su tutte le parti della graduatoria fino al margine peggiore, non solo
  su (costo, margine): con soli due criteri un sito vicino a un trasmettitore o non discreto con
  margine migliore avrebbe nascosto la catena giusta. Il limite di nodi nuovi e di relay resta, perché
  il calcolo dei link (ricerca a strati) dipende ancora da quei limiti fino al passo C.
- Misure in `PLAN.md` (2026-12-10). Brunico a 4 nodi: 184 s, 361 mila link, 0,71 GB nel processo
  principale, catena a 2 nodi nuovi ritrovata. Il tempo è quasi tutto nei link: 2,1 ms per link a
  passo 30 m su un worker, di cui 1,6 ms per il profilo DEM; a passo 200 m 0,65 ms (base per il
  controllo grossolano del passo C).
