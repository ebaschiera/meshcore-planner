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

