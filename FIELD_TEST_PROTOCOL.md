# Protocollo di misura radio sul campo

Obiettivo: raccogliere prove positive **e negative** ripetibili per validare il modello nelle Dolomiti.
Una riga del dataset descrive una direzione di trasmissione; una tratta bidirezionale richiede quindi
almeno due righe con lo stesso `test_id` e direzioni opposte.

## 1. Preparazione

1. Usare per tutti i dispositivi lo stesso preset radio e annotare firmware, modello radio e antenna.
2. Verificare frequenza, larghezza di banda, spreading factor, coding rate e potenza TX prima di partire.
3. Sincronizzare gli orologi in UTC. Caricare le batterie e disabilitare cambi automatici del preset.
4. Preparare un cavalletto/palo graduato. L'altezza è quella del centro elettrico dell'antenna sopra il
   terreno o il piano del terrazzo, non la quota GPS.
5. Creare una copia di `data/field_measurements_template.csv`; non modificare i nomi delle colonne.

## 2. Posizionamento di ogni stazione

Registrare coordinate WGS84 con almeno cinque decimali, quota del terreno, altezza antenna, polarizzazione,
azimut e tilt. Fotografare antenna e orizzonte, annotando nel campo `notes` i nomi dei file. Tenere persone,
veicoli e strutture metalliche ad almeno 3 m dall'antenna quando possibile.

Se si prova il micro-siting, assegnare un nuovo `test_id` a ogni posizione e misurare le coordinate reali:
non sostituire a posteriori la posizione nominale del sito.

## 3. Sequenza per ciascuna direzione

1. Il ricevitore entra in ascolto sul preset concordato e registra l'ora di inizio.
2. Il trasmettitore invia almeno 30 pacchetti numerati durante almeno 10 minuti, rispettando sempre il
   duty cycle applicabile. Annotare in `packets_sent` il numero effettivamente trasmesso.
3. Il ricevitore registra per ogni pacchetto ora, numero progressivo, RSSI e SNR. Nel dataset principale
   inserire conteggio ricevuti e mediane; conservare il log grezzo accanto al CSV.
   Dopo il controllo locale impostare `receiver_check=passed`.
4. Invertire TX e RX senza cambiare posizione o antenna e ripetere la sequenza.
5. Ripetere l'intera coppia se cambiano meteo, orientamento, altezza o hardware.

Una misura positiva richiede almeno un pacchetto ricevuto e valori RSSI/SNR. Una misura negativa valida
richiede zero pacchetti ricevuti, ricevitore verificato funzionante subito prima o dopo con un pacchetto
locale, orari sovrapposti e parametri radio identici. Un test interrotto o ambiguo va marcato `invalid`,
non `negative`.

## 4. Ordine delle prove Santa Fosca

1. Fertazza–Thule, entrambe le direzioni, poi una posizione alternativa entro il raggio di micro-siting.
2. Col Mat–Fertazza, entrambe le direzioni, soltanto dopo aver confermato il primo salto.
3. Per ogni sito provare almeno una coppia prevista come non collegabile entro 60 km: i negativi sono
   indispensabili per misurare i falsi positivi del modello.

## 5. Siti vicini a trasmettitori

Se il sito è a meno di 300 m da un traliccio con antenne broadcast o di telefonia, o se il planner lo
segnala con "rischio di sordità", ripetere la ricezione dello stesso trasmettitore lontano in tre
condizioni, con lo stesso numero di pacchetti:

1. accanto al traliccio, senza filtro;
2. accanto al traliccio, con un filtro passa-banda a 869 MHz tra antenna e radio;
3. ad almeno 200–300 m dal traliccio, fuori dal fascio delle antenne, senza filtro.

Annotare in `notes` la distanza dal traliccio e la presenza del filtro. Se c'è un SDR (anche una chiavetta
RTL-SDR), salvare uno screenshot dello spettro 780–960 MHz sul posto. Una ricezione molto peggiore in (1)
che in (2) o (3) indica desensibilizzazione.

## 6. Controllo e consegna

Validare il file prima di importarlo:

```bash
.venv/bin/python -m mcplan.measurements data/misure_campo.csv
```

Il comando fallisce se trova timestamp senza fuso, conteggi incoerenti, parametri fuori intervallo o una
misura positiva/negativa priva delle evidenze minime. Versionare CSV, log grezzi e foto solo dopo aver
controllato che non contengano coordinate o metadati che si desidera mantenere riservati.


## 7. Prova in solitaria: nodo, telefono e bot di casa

Quando si sale da soli, l'altro capo è un **ripetitore fisso** di cui si ha l'accesso amministratore e
il bot a casa fa da registro. In vetta non serve il PC:

- la misura principale è il **trace** dal telefono, che dà l'SNR nei due sensi;
- il bot conserva ora e percorso dei pacchetti arrivati.

Limiti da tenere presenti:

- il bot registra SNR e RSSI solo dell'**ultimo salto** verso la propria radio, mai quelli della tratta
  in prova (salvo che senta la vetta direttamente);
- un pacchetto mancato non è un negativo valido: manca il controllo del ricevitore (§3). Una prova senza
  risposte va segnata `invalid`, a meno di un controllo locale con un secondo nodo portato in vetta.

### A casa, prima di partire

- [ ] Ripetitore fisso acceso e raggiungibile; password amministratore a portata di mano. Annotare
      altezza, antenna e perdita reali.
- [ ] Nodo da portare:
  - [ ] stesso preset radio del ripetitore fisso, potenza 22 dBm;
  - [ ] identificativi di percorso (hash) di almeno 2 byte;
  - [ ] nome di prova anonimo (es. `TEST-VS`);
  - [ ] firmware e antenna annotati;
  - [ ] batteria carica.
- [ ] Ripetitore fisso **salvato nei contatti** del nodo (farlo da casa, mentre lo si sente) e un trace
      di prova riuscito.
- [ ] Sul nodo, il canale che il bot ascolta.
- [ ] Asta per l'antenna, possibilmente all'altezza assunta dal modello (3 m), e metro.
- [ ] Telefono: GPS attivo, ora automatica, spazio per gli screenshot, powerbank.
- [ ] Meteo e neve; ramponcini; rientro con la luce.
- [ ] Scheda del sito stampata (sotto), con l'azimut del capo fisso.

### In vetta

1. [ ] Annotare l'ora di arrivo. UTC = ora locale − 1 h d'inverno, − 2 h d'estate.
2. [ ] Mettersi sul lato rivolto al capo fisso, entro il raggio di micro-siting. Screenshot delle
       coordinate (almeno 5 decimali).
3. [ ] Foto dell'antenna montata e dell'orizzonte verso il capo fisso.
4. [ ] Memo vocale: altezza e orientamento dell'antenna, meteo, temperatura, persone o metallo entro 3 m.
5. [ ] Un advert in flood; annotare l'ora. Il bot salva i percorsi con cui è arrivato: il primo salto di
       ognuno è un ripetitore che sentiva la vetta direttamente.
6. [ ] 10 trace verso il ripetitore fisso in circa 10 minuti. Screenshot di ogni risposta; contare
       quelli senza risposta.
7. [ ] 30 messaggi numerati (`VS 01` … `VS 30`) sul canale del bot, uno ogni 20 s. Annotare ora di inizio
       e di fine.
8. [ ] Facoltativo: spostarsi di 20–30 m e ripetere il punto 6, con nuove coordinate, nuove foto e un
       nuovo `test_id`.
9. [ ] Annotare l'ora di fine.

### A casa, entro 2 giorni

Il bot conserva i pacchetti grezzi per circa 3 giorni (verificato il 2026-12-07): oltre si perdono i
percorsi.

- [ ] Estrarre dal bot i messaggi del nodo di prova nella finestra della prova e i percorsi dell'advert.
      Primi salti solo con hash di almeno 2 byte che corrispondono a un solo ripetitore. Lo fa
      `mcplan.fieldbot`, che scrive anche una bozza del CSV con il log grezzo accanto:

      ```bash
      .venv/bin/python -m mcplan.fieldbot --name TEST-VS --start 2026-12-14T09:30Z \
          --end 2026-12-14T10:30Z --fixed 0221f1 --csv data/misure_vallon_scuro.csv
      ```

      Nella bozza la direzione vetta → ripetitore conta come ricevuti solo i messaggi arrivati con
      percorso = solo il ripetitore fisso. Il controllo del ricevitore è `passed` se nella finestra il
      bot ha sentito il ripetitore inoltrare altri pacchetti. Senza messaggi diretti l'esito è
      `invalid`, mai `negative`.
- [ ] Compilare il CSV con una riga per direzione:
  - [ ] SNR di andata e di ritorno dai trace;
  - [ ] `packets_received` dai messaggi registrati dal bot. È un limite inferiore se il percorso ha più
        di un salto.
- [ ] Togliere i metadati GPS dalle foto prima di versionarle.
- [ ] Validare con `mcplan.measurements` (§6).

### Scheda: Cima Vallon Scuro (primo test)

Dati dalla web app del planner (motore 1.1, 2026-12-07). Catena calcolata:
Mirano → **Cima Vallon Scuro** → Piz del Corvo → Santa Fosca.

| voce | valore |
|---|---|
| vetta | 46.00181, 12.14379 — 1281 m, prato, senza croce di vetta |
| accesso | 68 min a piedi, +455 m, 6 m fuori sentiero |
| capo fisso | ripetitore Mirano (`0221…`), 57 km, quasi a sud (~182°) |
| previsione | vista libera (spazio libero minimo 0,9 × 1ª zona di Fresnel), margine 14,2 dB |
| incertezza | in pianura il modello sbaglia con dev. std ~12 dB: il margine non è una garanzia |
| tratta successiva | Piz del Corvo, 50,8 km, ~354°, margine 14,7 dB (serve un nodo là) |
| solare | 21 h/anno spento col P1-Pro all'aria, 0 h in box isolato |
