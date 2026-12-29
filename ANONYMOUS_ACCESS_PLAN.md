# Accesso anonimo per la VPS — progetto

Approvato il 2026-12-29. Copre P0.4, P0.6 e la versione minima di P1.3 di
[MESHCORE_ITALIA.md](MESHCORE_ITALIA.md). GCP resta con l'accesso Google e la web app di casa resta com'è.

## Cosa vede l'utente

- Apre la pagina e calcola, senza registrarsi. Ritrova i propri calcoli dallo stesso browser.
- Se cancella i cookie o cambia dispositivo, lo storico non si recupera. La pagina lo dice e offre il download del report.
- Un pulsante «Elimina tutti i miei dati» cancella calcoli, profilo e sessione.
- I link di condivisione funzionano come oggi.

## Identità

- **Modalità esplicita** con `MCPLAN_ACCESS`: `home`, `anonymous` o `iap`. Senza la variabile vale la regola attuale. In
  modalità anonima il servizio non parte se mancano contatto, durata dei dati o limite giornaliero totale. Su Cloud Run
  è ammessa solo `iap`.
- **Cookie** `__Host-mcplan` con 256 bit casuali, `Secure`, `HttpOnly`, `SameSite=Lax`. Non `Strict`: chi apre un link di
  condivisione da una chat arriverebbe senza cookie e sembrerebbe un utente nuovo.
- **Sul server** un file per sessione, con nome uguale all'impronta SHA-256 del cookie, che contiene l'identificativo
  dell'utente. Chi legge i file non può ricostruire il cookie. Tenere separati sessione e utente permette di
  aggiungere altri dispositivi in seguito (P0.7).
- **La sessione nasce solo quando serve**: primo calcolo, scelta del nome o apertura di un link valido. Visite e robot
  non creano file.
- **CSRF**: le richieste che modificano dati devono avere l'intestazione `X-Requested-With`, che la pagina già manda, e
  un'origine uguale al sito.

## Limiti

Il limite per utente si aggira cancellando i cookie, quindi contano soprattutto gli altri due.

| Limite | Valore proposto | Note |
|---|---:|---|
| Per utente | 1 calcolo attivo, 10 al giorno | già presenti, oggi attivi solo con IAP |
| Per indirizzo IP | 5 all'ora, 20 al giorno | alto perché molti utenti possono condividere un IP; IPv6 per blocco /64 |
| Nuove sessioni per indirizzo IP | 30 al giorno | chi apre lo stesso link senza cookie non può riempire il disco |
| In coda, tutti insieme | 10 | oltre, la pagina invita a riprovare |
| Al giorno, tutti insieme | 100 | da rivedere con i tempi misurati sulla VPS |

Gli IP si contano solo in memoria, come impronta con una chiave casuale che cambia ogni giorno: nessun file li contiene.
Un riavvio azzera quel conteggio, non il limite totale. L'IP si legge dall'intestazione del reverse proxy, accettata solo da
lui, e la porta dell'app non è raggiungibile da Internet.

Mappa, report e storico restano disponibili anche a limiti raggiunti.

## Calcoli: riavvio e durata massima

- Dopo un riavvio i calcoli in attesa tornano in coda nell'ordine originale. Quello interrotto riparte una volta sola, poi
  va in errore: un calcolo che blocca il servizio non può ripetersi all'infinito.
- Dopo 30 minuti il calcolo viene fermato con tutti i suoi processi. Si cambia con `MCPLAN_JOB_TIMEOUT_S`.
- La pagina mostra la posizione in coda.

## Dati e privacy

- Una pulizia giornaliera cancella calcoli, profili, sessioni e dati solari scaduti. Su GCP lo fa una regola del bucket.
- I registri degli accessi non devono contenere le chiavi dei link di condivisione, che stanno nell'indirizzo: niente
  parametri nei log del reverse proxy e registro di uvicorn spento.
- Informativa in versione anonima: nessuna email, un cookie tecnico, ospitalità di MeshCore Italia.

## Ordine di lavoro

| Passo | Contenuto | Verifica |
|---|---|---|
| A (fatto il 2026-12-29) | Riaccodamento e durata massima (utili anche in casa) | riavvio con calcoli in attesa e in corso, processo bloccato |
| B (codice fatto il 2026-12-29) | Identità, CSRF, limiti, pulizia, informativa, eliminazione dei dati | due browser isolati su storico, log, parametri e report; link revocato; cookie cancellati; coda piena; scadenza |
| C | Compose per la VPS e collaudo | lista della VPS in `MESHCORE_ITALIA.md` |

Ogni passo è una PR. A e B si provano in casa su una porta separata, senza toccare il servizio attuale.

## Da rispettare nel passo C

- Il reverse proxy passa `Host` e `X-Forwarded-For`, usa HTTPS e non scrive nei log i parametri degli indirizzi
  (`chiave=`). I suoi log durano al massimo 30 giorni, come dice l'informativa.
- La porta dell'app risponde solo al proxy, e `FORWARDED_ALLOW_IPS` contiene solo il suo indirizzo.
- `MCPLAN_MAX_ACTIVE=10`, `MCPLAN_MAX_TOTAL_PER_DAY=100`, `MCPLAN_KEEP_DAYS=365`.

## Decisioni (2026-12-29)

1. **Durata dei dati**: 365 giorni per i calcoli, e 365 giorni dall'ultimo uso per la sessione. Chi progetta in inverno
   spesso va sul posto in estate. Vale per la VPS: GCP tiene la sua durata.
2. **Limiti**: approvati i valori della tabella.
3. **Nome pubblico**: facoltativo, accanto ai calcoli condivisi.

Da definire con MeshCore Italia prima dell'apertura: responsabile dei dati, contatto e conferma dei 365 giorni.

**Spazio su disco.** Un report occupa circa 0,7 MB. Al limite di 100 calcoli al giorno, un anno farebbe circa 25 GB,
oltre ai 29 GB di cache, su un disco da 80 GB. Compressi con gzip i report si dimezzano. Per questo i report si
salvano compressi, e sotto 5 GB liberi (`MCPLAN_MIN_FREE_GB`) il servizio non accetta nuovi calcoli.

**Report vecchi.** Dopo 60 giorni il report avvisa che la rete può essere cambiata e propone di rifare il calcolo.

Fuori da questo progetto: associazione dei dispositivi con QR, account, apertura anonima di GCP.
