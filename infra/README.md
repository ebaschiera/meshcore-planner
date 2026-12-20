# Infrastruttura GCP con Terraform

Percorso di studio: portare il planner su Google Cloud a tappe, capendo ogni riga del codice Terraform.
Il server di casa resta in servizio: nulla di quanto segue lo tocca.

| Tappa | Contenuto | Stato |
|---|---|---|
| 1 | Progetto, budget, stato remoto, registro delle immagini | fatta 2026-12-13 |
| 2 | `mcplan.report` come Cloud Run Job con il bucket montato | fatta 2026-12-13 |
| 3 | Web app su Cloud Run, su invito, che avvia i job | fatta 2026-12-14 |
| 4 | Copia mensile dei dati, scheduler, segreti, copia del DB del bot | in corso |
| 5 | Moduli, ambienti `dev`/`prod`, GitHub Actions senza chiavi | fatta 2026-12-15 |
| 6 | Aperta a ogni account Google, condivisione con un link | fatta 2026-12-16 |

Dal passo 5.1 (2026-12-15) i comandi `terraform` si lanciano in `infra/envs/prod`, e i file citati nelle tappe 1-4 sono
in `infra/modules/` o in `infra/envs/prod/` (struttura nella tappa 5).

## Come arriva in prod un'immagine nuova (dal 2026-12-20)

Fino al 2026-12-19 ogni immagine passava prima da dev (tappa 5.2). Nei primi cinque giorni dev ha trovato un solo
difetto, nella condivisione con più utenti; per il resto è stata una PR e un `apply` in più a ogni rilascio. Inoltre i
calcoli di prova in dev valgono poco, perché il suo bucket non ha i riquadri preparati. Ora le strade sono due:

- **Solo codice del planner** (ricerca, candidati, report, testi, pagina): si prova sul container dell'host
  (`docker compose up -d --build`, poi un calcolo vero), e il digest che `image.yml` carica va direttamente in
  `envs/prod/variables.tf`, con `plan` e `apply`.
- **Prima in dev**, come prima, quando la modifica tocca qualcosa che in casa non gira:
  - il codice Terraform (`infra/modules/`, `infra/envs/`);
  - identità, condivisione con chiave, limiti per persona e informativa (`auth.py`, la parte multiutente di
    `webapp.py`): in casa c'è un solo utente e niente IAP;
  - l'avvio come Cloud Run Job (`launch.py`), la lettura dai bucket montati con gcsfuse, `watch.py`;
  - variabili d'ambiente che esistono solo nel cloud.

  Prima di usarlo, dev riceve il digest di prod, se è rimasto indietro, così la differenza fra i due è solo quella da
  provare.

Il progetto dev resta com'è: fermo non costa nulla, e `ci.yml` continua a farne il `plan` a ogni PR. Cosa fare di tutta
l'infrastruttura GCP si deciderà se il planner si sposta sulla VPS offerta da MeshCore Italia, che lo vorrebbe aperto
senza account Google: cambierebbero anche proprietà e condivisione dei calcoli.

# Tappa 1 — le basi

Alla fine: un progetto GCP con un avviso di spesa, lo stato di Terraform in un bucket e un registro che
contiene l'immagine del planner. Niente gira ancora, quindi il costo atteso è di pochi centesimi al mese.

Il codice è in questa cartella; la traccia dice **cosa** contiene e **perché**. Per gli argomenti esatti
usare la [documentazione del provider](https://registry.terraform.io/providers/hashicorp/google/latest/docs).

## 1. Preparazione (a mano, una volta sola)

Terraform ha bisogno di un progetto e di credenziali che esistano già: questa parte resta fuori dal codice.

1. Installare [Terraform](https://developer.hashicorp.com/terraform/install) e
   [gcloud](https://cloud.google.com/sdk/docs/install) dai repository apt ufficiali.
2. Creare l'account di fatturazione nella console, poi il progetto. L'ID è unico in tutta Google Cloud e
   non si può cambiare: evitare nomi personali.

   ```bash
   gcloud auth login
   gcloud projects create ID_PROGETTO
   gcloud billing accounts list
   gcloud billing projects link ID_PROGETTO --billing-account=ID_FATTURAZIONE
   gcloud config set project ID_PROGETTO
   ```

3. Attivare le due API che servono a Terraform per attivare le altre:

   ```bash
   gcloud services enable serviceusage.googleapis.com cloudresourcemanager.googleapis.com
   ```

4. Dare le credenziali a Terraform. Sono distinte da quelle di `gcloud auth login`:

   ```bash
   gcloud auth application-default login
   gcloud auth application-default set-quota-project ID_PROGETTO
   ```

Non creare chiavi JSON di service account: non servono, e sono la causa più comune di credenziali perse.

## 2. Struttura della cartella

Com'era alla tappa 1. Dalla tappa 5 è diversa: vedi il passo 5.1.

```
infra/
├── versions.tf               versione di Terraform e del provider, più avanti il backend
├── providers.tf              configurazione del provider google
├── variables.tf              dichiarazione delle variabili
├── services.tf               API da attivare
├── state.tf                  bucket dello stato
├── registry.tf               registro delle immagini
├── budget.tf                 avviso di spesa
├── outputs.tf                valori utili alle tappe dopo
├── terraform.tfvars          valori veri: NON versionato
├── terraform.tfvars.example  stessi nomi, valori finti (da versionare)
└── .terraform.lock.hcl       creato da `init`: da versionare
```

Terraform legge insieme tutti i `.tf` della cartella: la divisione serve solo a chi legge, e l'ordine
di creazione dipende dai riferimenti fra le risorse, non dai nomi dei file.

## 3. Cosa contengono i file

### Versioni, provider, variabili

- `required_version` e `required_providers`, con un vincolo `~>` sulla versione maggiore del provider.
  Domanda: cosa permettono `~> 1.2` e `~> 1.2.3`?
- Variabili: `project_id`, `region` (default `europe-west1`), `billing_account` (con `sensitive = true`),
  `budget_amount`. Dare a ognuna tipo e descrizione; provare un blocco `validation` sull'importo.
- Nel provider, oltre a progetto e regione: `user_project_override = true` e `billing_project`. Senza, con
  credenziali utente l'API dei budget risponde 403.
- `default_labels` con un'etichetta come `app = "mcplan"`: rende leggibili i costi.

### API — `google_project_service`

- Una sola risorsa con `for_each` su un insieme: `storage`, `artifactregistry`, `billingbudgets`,
  `cloudbilling` (tutte `.googleapis.com`).
- `disable_on_destroy = false`, per non spegnere API usate da altro.
- Domanda: perché `for_each` e non `count`? Togliere un elemento a metà lista e confrontare i due `plan`.

### Bucket dello stato — `google_storage_bucket`

- Nome unico in tutta Google Cloud, per esempio derivato da `project_id`.
- `uniform_bucket_level_access`, `public_access_prevention = "enforced"`, versioning attivo.
- Una `lifecycle_rule` che tiene solo le ultime 10 versioni non correnti.
- `lifecycle { prevent_destroy = true }`. I due `lifecycle` sono cose diverse: la regola è del bucket,
  il blocco è un'istruzione per Terraform.

### Registro — `google_artifact_registry_repository`

- Formato `DOCKER`, nella stessa regione in cui girerà Cloud Run.
- Politiche di pulizia: una `DELETE` per le immagini vecchie e una `KEEP` per le 3 più recenti. La sola
  `KEEP` non cancella niente: protegge soltanto dalle `DELETE`.

### Budget — `google_billing_budget`

- 5 al mese, nella valuta dell'account di fatturazione. Soglie al 50% e al 100% della spesa reale e al
  100% di quella prevista.
- Limitarlo a questo progetto. Il filtro vuole il **numero** del progetto, non l'ID: leggerlo con il data
  source `google_project`.
- Guardare `credit_types_treatment`: con i crediti di prova, la spesa al netto dei crediti può restare a
  zero e l'avviso non partire mai.
- Il budget **avvisa, non blocca**, e i dati di spesa arrivano in ritardo.

### Dipendenze

Bucket, registro e budget hanno bisogno delle API, ma nessun riferimento lo dice a Terraform: serve
`depends_on`. Dopo l'attivazione un'API può impiegare qualche minuto: se il primo `apply` fallisce per
questo, rilanciarlo.

### Output

L'indirizzo del registro (`REGIONE-docker.pkg.dev/PROGETTO/REPOSITORY`) e il nome del bucket.

## 4. Primo `apply`, con lo stato in locale

```bash
terraform init
terraform fmt
terraform validate
terraform plan -out=tappa1.tfplan
terraform apply tappa1.tfplan
```

Controlli sul `plan`, prima di applicarlo:

- [ ] `7 to add, 0 to change, 0 to destroy`: 4 API, bucket, registro, budget. Se il numero è diverso,
      capire perché. Il data source non conta.
- [ ] Progetto e regione giusti ovunque.
- [ ] Bucket con accesso pubblico bloccato e versioning attivo.
- [ ] Budget con importo, soglie e numero di progetto corretti.
- [ ] L'ID di fatturazione appare come `(sensitive value)`. Nello stato è comunque in chiaro.

Dopo: un secondo `terraform plan` deve dire `No changes`. Se non lo dice, c'è un valore che Google
riscrive in altra forma, e va corretto nel codice.

## 5. Spostare lo stato nel bucket

Il bucket dello stato è creato da Terraform, che però ha bisogno di uno stato per crearlo. Si risolve in
due tempi:

1. Aggiungere in `versions.tf` un blocco `backend "gcs"` con `bucket` e `prefix`. Qui **non si possono usare
   variabili**: il nome va scritto per esteso o passato con `-backend-config`.
2. `terraform init -migrate-state`, e confermare la copia.
3. Verificare: `terraform state list` mostra le risorse, `terraform plan` dice `No changes`, e il file è nel
   bucket (`gcloud storage ls -r gs://NOME_BUCKET`).
4. Solo allora cancellare i `terraform.tfstate*` locali.

## 6. Provare il registro

Dalla radice del repository, con `REGISTRO` uguale all'output:

```bash
gcloud auth configure-docker europe-west1-docker.pkg.dev
docker build -t REGISTRO/mcplan:tappa1 .
docker push REGISTRO/mcplan:tappa1
gcloud artifacts docker images list REGISTRO
```

Build e push restano fuori da Terraform: nella tappa 5 li farà GitHub Actions.

## 7. Esercizi

1. **Deriva:** dalla console, *aggiungere* un'etichetta al bucket, poi *cambiare* il valore di `app`. Dopo ogni
   modifica confrontare `terraform plan` e `terraform plan -refresh-only`. Perché il primo reagisce solo alla
   seconda? (Il provider Google gestisce soltanto le etichette scritte nel codice.)
2. **Sostituzione:** cambiare la regione del bucket nel codice e fare solo `plan`. Cercare
   `forces replacement` e vedere come interviene `prevent_destroy`. Poi annullare la modifica.
3. **Rinomina:** cambiare il nome Terraform del registro. Il `plan` vuole distruggere e ricreare: evitarlo
   con un blocco `moved`.
4. **Stato:** `terraform state show` sul budget: quali valori non andrebbero mai pubblicati?

## 8. Finito quando

- [x] `terraform plan` dice `No changes` con lo stato nel bucket.
- [x] L'immagine è nel registro.
- [x] Il budget esiste con importo, periodo e soglie giusti (`gcloud billing budgets list`).
- [x] `git status` non mostra stato, `.tfvars` o `.tfplan`, ma mostra `.terraform.lock.hcl`.

# Tappa 2 — il primo job nel cloud

## 1. Misure preliminari (2026-12-13)

File aperti da `mcplan.report`, rilevati con `strace`:

| Calcolo | File | Peso |
|---|---|---|
| Santa Fosca | 45 | 885 MB |
| Santa Fosca discreto | 43 | 877 MB |
| Job web più lungo in archivio | 70 | 940 MB |
| **Unione dei tre** | **79** | **982 MB** |

Su 29 GB di `cache/`. Pesano i DEM: 415 MB di `.npy` e 322 MB di `.tif`, questi ultimi aperti solo per
leggere la georeferenziazione. `osm/`, `osm_local/`, `osm_pbf/` e `dem_fine/` non vengono toccati, perché i
siti dei riquadri sono già pronti in `sites/`. In una zona non ancora preparata servirebbero altri file.

Prova in locale di Santa Fosca con l'immagine del registro, solo quei file e nessuna rete:

| CPU | Dati | Tempo | Picco di memoria |
|---|---|---|---|
| 4 | letti dal disco | 36 s | 0,7 GB (senza la cache del disco) |
| 4 | copiati in RAM | 36 s | 1,7 GB |
| 2 | copiati in RAM | 67 s | 1,9 GB |

Il report è identico, byte per byte, a quello prodotto fuori dal container. Il tempo non comprende la copia dei
dati, e le vCPU di Cloud Run possono essere più lente: i valori veri si misurano nel cloud.

Scelta di partenza: **4 vCPU e 4 GiB**.

## 2. DB del bot: mai caricarlo intero

Contiene testi dei messaggi (`message_stats`) e chiavi dei canali (`channels`). Al report bastano due tabelle:

- `mesh_connections`: `from_prefix`, `to_prefix`, `observation_count`, `first_seen`, `last_seen`;
- `observed_paths`, solo righe con `packet_type = 'advert'` e `bytes_per_hop >= 2`: `public_key`, `path_hex`,
  `bytes_per_hop`, `observation_count`, `first_seen`, `last_seen`, più `packet_type` per il filtro.

L'estratto pesa 0,5 MB invece di 37. Con questo i tre calcoli della tabella sopra danno report identici a quelli
fatti con il DB intero.

**Attenzione:** se una tabella manca il calcolo non si ferma, ma dà un risultato diverso. Senza
`observed_paths` Santa Fosca perde un repeater della rete (36 invece di 37) e trova 65 catene invece di 51.
Dal 2026-12-13 il planner lo segnala con `ATTENZIONE` nel log e in testa al report, se la tabella manca o è
vuota, e fa lo stesso per i dati dell'analyzer. Dal passo 4.2 segnala anche i dati del bot vecchi di più di 2 giorni. Non
si accorge invece di dati parziali.
Ogni modifica all'estratto va quindi verificata confrontando i report, non guardando se il job finisce.

## 3. Cosa contengono i file

- `services.tf`: si aggiungono le API di Cloud Run e IAM.
- `data.tf`: due bucket. `cache` contiene solo dati pubblici e ricostruibili; `jobs` contiene scenari, estratto
  del bot, storico dell'analyzer e report, quindi coordinate private. `deletion_policy = "PREVENT"` li protegge
  anche se si cancella il blocco dal codice.
- `identity.tf`: il service account del job, che può leggere e scrivere oggetti nei due bucket e nient'altro.
- `job.tf`: il Cloud Run Job, 4 vCPU e 4 GiB, al massimo 30 minuti e nessun nuovo tentativo.
- `variables.tf`: il digest dell'immagine. Cambiarlo e fare `apply` è il modo di aggiornare il planner.

Anche `cache` è scrivibile: il planner riscarica l'elenco dei repeater (`nodes.json`) quando ha più di 24 ore.

## 4. Applicare

```bash
terraform plan -out=tappa2.tfplan
terraform apply tappa2.tfplan
```

- [x] `9 to add, 0 to change, 0 to destroy`: 2 API, 2 bucket, cartella `out/`, service account, 2 permessi, job.

## 5. Caricare i dati e lanciare

`CACHE` è una cartella con i soli file necessari, `JOBS` contiene `config/`, `bot/` e `analyzer/`.

```bash
gcloud storage rsync -r CACHE gs://meshcore-planner-cache
gcloud storage rsync -r JOBS gs://meshcore-planner-jobs
gcloud run jobs execute mcplan-report --region europe-west1 --wait   # dal passo 3.3 vuole anche --args ID
gcloud storage cp gs://meshcore-planner-jobs/out/scenario_santa_fosca.html .
```

Per confrontare il risultato con quello di casa, lanciare i due calcoli lo stesso giorno e con gli stessi dati:
l'elenco dei repeater e l'ora influiscono sulla rete di partenza.

## 6. Prima esecuzione (2026-12-13)

Santa Fosca, immagine `tappa2`, dati letti direttamente dai bucket montati:

| | Cloud Run (4 vCPU, 4 GiB) | Casa (container, 4 CPU) |
|---|---|---|
| Preparazione e avvio del container | 33 s | - |
| Calcolo | 73 s | 36 s |
| Totale dalla richiesta alla fine | 110 s | 36 s |

- Il report è identico, byte per byte, a quello calcolato in casa con gli stessi dati.
- Nel calcolo la verifica solare prende 21 s e il rilievo ombreggiato 9 s.
- Contando 97 s a pagamento (da `startTime` a `completionTime`, stima prudente) sono 388 vCPU-secondi: circa 600
  esecuzioni al mese nella quota gratuita, poi meno di 0,01 $ l'una. Il costo vero va letto in Fatturazione.
- Non serve copiare i dati in RAM: leggere i DEM dal bucket è più lento, ma non blocca il calcolo.

# Tappa 3 — la web app, su invito

Deciso il 2026-12-13: si entra solo su invito, con un account Google. Gli inviti li gestisce IAP
(Identity-Aware Proxy), che ferma gli altri prima che raggiungano l'app.

| Passo | Contenuto | Stato |
|---|---|---|
| 3.1 | Prova di IAP con una pagina di esempio | fatta 2026-12-13 |
| 3.2 | App: proprietario, visibilità e limiti dei calcoli (provabile in casa) | fatta 2026-12-13, in servizio col 3.4 |
| 3.3 | App: il calcolo diventa un comando separato, avviato in locale o come Cloud Run Job | fatta 2026-12-13 |
| 3.4 | La web app prende il posto della pagina di esempio | fatta 2026-12-13 |
| 3.5 | Dati delle altre zone, e messaggio chiaro dove mancano | fatta 2026-12-14 |
| 3.6 | Informativa, cancellazione automatica, primi inviti | fatta 2026-12-14 |

## 1. Prova di IAP

1. A mano, una volta: attivare l'API e creare l'account con cui IAP chiama il servizio.

   ```bash
   gcloud services enable iap.googleapis.com
   gcloud beta services identity create --service=iap.googleapis.com --project=ID_PROGETTO
   ```

2. Mettere il proprio indirizzo in `invited_users`, dentro `terraform.tfvars`.
3. `terraform plan` e `apply`: API, service account, servizio, permesso di IAP e un invito per persona.
4. Il client OAuth, una volta: il progetto non appartiene a un'organizzazione, quindi Terraform non può crearlo.
   - Schermata di consenso: <https://console.cloud.google.com/auth/branding>, con pubblico **Esterno**.
   - Client: <https://console.cloud.google.com/auth/clients>, tipo **Applicazione web**. Dopo averlo creato,
     aggiungere l'URI `https://iap.googleapis.com/v1/oauth/clientIds/ID_CLIENT:handleRedirect`.
   - `./set_oauth_client.sh` in un terminale: collega il client a IAP. Il secret non finisce né in git né nello
     stato di Terraform.

Verifica:

- [x] Un account invitato vede la pagina di esempio (un normale account Gmail).
- [x] Un account non invitato viene respinto, dopo il login.
- [x] Tolto dalla lista e fatto `apply`, anche il primo viene respinto (può servire qualche minuto).
- [x] Dopo il collegamento del client, `terraform plan` dice `No changes`.

## 2. Calcoli privati e condivisi

- Ogni calcolo ha un proprietario e nasce **privato**: lo vede, lo apre e lo cancella solo lui.
- Il proprietario può renderlo **condiviso**: riceve un link con una chiave segreta, e lo apre solo chi ha il link
  (dal 2026-12-16, tappa 6; prima lo vedevano tutti gli invitati). Può tornare privato in ogni momento.
- Condividere mostra anche le coordinate esatte di partenza e arrivo, spesso una casa: l'app lo dice e chiede
  conferma prima di farlo.
- Degli altri si vede un nome scelto da loro, mai l'email.
- A un calcolo privato di un altro l'app risponde come se non esistesse (404, non 403).
- In casa non c'è IAP: l'utente è uno solo e tutto resta come adesso.

Come l'app sa chi è l'utente (`mcplan/auth.py`): IAP mette in ogni richiesta un'intestazione firmata, e l'app ne
verifica la firma con le chiavi pubbliche di Google. Le altre intestazioni con l'email non sono firmate, quindi
non le legge. La verifica si accende con la variabile `MCPLAN_IAP_AUDIENCE`, da mettere nel servizio al passo 3.4:

```
/projects/NUMERO_PROGETTO/locations/REGIONE/services/mcplan-web
```

Se manca, su Cloud Run l'app non parte: altrimenti tutti sarebbero lo stesso utente e vedrebbero ogni calcolo.
L'email sta solo in `out/users/`, accanto al nome scelto e al conteggio del giorno; nei calcoli il
proprietario è un codice.

## 3. Il calcolo come comando separato

Su Cloud Run la web app ha CPU solo mentre risponde a una richiesta, e può spegnersi: il calcolo non può stare lì
dentro. Ora è un comando, `python -m mcplan.jobs ID`, uguale in casa e nel cloud:

1. la web app crea `out/jobs/ID/` con stato `queued`;
2. avvia il comando: in casa un processo alla volta, nel cloud un'esecuzione di `mcplan-report` con l'ID come
   argomento (`mcplan/launch.py`);
3. il comando legge lo scenario e scrive nella stessa cartella log, report e stato finale. La web app legge.

- Se il calcolo muore senza scrivere lo stato finale (memoria finita, per esempio), la web app lo chiede a Cloud
  Run e dopo due minuti lo segna come errore: altrimenti bloccherebbe il suo proprietario per sempre.
- Il log si scrive ogni 3 secondi: un bucket non sa aggiungere righe, ogni volta si riscrive il file intero.
- Nei log di Cloud Run finisce solo l'ID, mai nomi o coordinate.

Variabili: `MCPLAN_OUT` (cartella con `jobs/` e `users/`), `MCPLAN_LOG_EVERY_S`, e per la web app
`MCPLAN_CLOUD_JOB` (`projects/PROGETTO/locations/REGIONE/jobs/mcplan-report`). Senza quest'ultima, su Cloud Run la
web app non parte.

### Prova nel cloud

L'immagine e il comando cambiano insieme, in un solo `apply`: con l'immagine vecchia il comando nuovo non esiste.

```bash
docker push europe-west1-docker.pkg.dev/meshcore-planner/mcplan/mcplan:tappa3   # poi il digest in variables.tf
terraform plan -out=tappa33.tfplan && terraform apply tappa33.tfplan
gcloud storage cp -r CARTELLA_DEL_CALCOLO gs://meshcore-planner-jobs/out/jobs/
gcloud run jobs execute mcplan-report --region europe-west1 --args ID --wait
```

- [x] `0 to add, 1 to change, 0 to destroy`: cambia solo il job.
- [x] Il calcolo finisce e `state.json` dice `done`: 67 s di calcolo, 117 s dalla richiesta alla fine.
- [x] Il report è identico, byte per byte, a quello di casa.
- [x] Nei log di Cloud Run c'è solo l'ID.
- [x] Rilanciato con lo stesso ID, il comando si rifiuta (provato in casa con la stessa immagine).

### Se lo stato resta bloccato

Terraform blocca lo stato mentre lavora. Se un `apply` viene interrotto di colpo (finestra chiusa, connessione
caduta) il blocco resta, e ogni comando si ferma con `Error acquiring the state lock`. Il messaggio dice chi l'ha
creato, quando e con quale ID.

1. Controllare che quell'`apply` non sia ancora in corso, anche in un altro terminale o su un altro computer.
2. `terraform force-unlock ID`.
3. `terraform plan`: deve mostrare solo le modifiche attese. Se l'`apply` interrotto non ha finito di scrivere lo
   stato, qui si vede.

Usare `-lock=false` per aggirarlo va bene solo per leggere, mai per un `apply`.

## 4. La web app al posto della pagina di esempio

Tutto in `web.tf`:

- **Stessa immagine del job.** Il servizio la prende dal job: un solo digest da aggiornare, mai due versioni diverse.
- **Due permessi.** Leggere e scrivere oggetti nei due bucket; avviare il job scegliendo il calcolo
  (`run.jobsExecutorWithOverrides`) e leggerne l'esito (`run.viewer`). Gli ultimi due valgono solo su quel job.
- **Variabili.** `MCPLAN_IAP_AUDIENCE` dice a quale servizio deve essere destinata la firma di IAP.
- **Bucket montati** come nel job, con `metadata-cache-ttl-secs=0` su `jobs`: altrimenti l'app può vedere lo stato
  di un calcolo con un minuto di ritardo.
- **1 GiB di memoria.** L'elenco dei repeater pesa 60 MB e leggerlo tutto a ogni spostamento della mappa ne
  occupava 600: ora l'app lo legge una volta e tiene solo quello che serve. Picco misurato: 0,4 GB.

```bash
docker push europe-west1-docker.pkg.dev/meshcore-planner/mcplan/mcplan:tappa34   # poi il digest in variables.tf
terraform plan -out=tappa34.tfplan
terraform apply tappa34.tfplan
```

Se il servizio non parte perché i permessi sui bucket non sono ancora attivi, aspettare un minuto e rifare `plan` e
`apply`.

- [x] `4 to add, 2 to change, 0 to destroy`: quattro permessi, il servizio e l'immagine del job.
- [x] Un account invitato vede la web app e la mappa con i repeater.
- [x] Senza accesso si finisce ancora alla pagina di login di Google.
- [x] Un calcolo avviato dalla pagina arriva al report, e il conteggio del giorno sale.
- [x] Un secondo calcolo mentre il primo è in corso viene rifiutato, e non conta.
- [x] Con un secondo account invitato: il calcolo privato non si vede, quello condiviso sì (2026-12-14, passo 3.6).
- [x] `terraform plan` dice `No changes`.

Per ora la cache nel cloud copre solo la zona di Santa Fosca: altrove il calcolo scarica i dati da solo, ci mette
molto di più e può superare i 30 minuti. Se ne occupa il passo 3.5.

### Correzioni dopo la prima prova

La prima prova vera (2026-12-13) ha mostrato due problemi. Corretti nel codice lo stesso giorno, immagine `tappa34b`:

- **L'elenco dei calcoli rallentava con il loro numero:** 0,9 s con due calcoli, 3,8 s per avviarne uno, perché
  leggeva dal bucket un file alla volta. Ora gli stati dei calcoli finiti restano in memoria e gli altri si leggono
  in parallelo. Chi può aprire un calcolo si decide sempre leggendo il file, mai dalla memoria.
- **La zona guardata sulla mappa finiva nei log:** Cloud Run registra gli indirizzi delle richieste, e quello dei
  repeater conteneva i bordi della mappa. Ora contiene solo riquadri interi di 0,25 gradi (20-28 km).

- [x] Nuova immagine in servizio: `0 to add, 2 to change, 0 to destroy` (2026-12-13).
- [x] Tempi misurati di nuovo: elenco 0,23 s di mediana su 6 richieste (0,63 s la prima), contro 0,91 s. Avvio di un
  calcolo 3,3 s contro 3,8 s, una sola misura: migliora poco, l'elenco non era la causa principale.
- [x] Nei log solo riquadri di 0,25 gradi, anche con la mappa molto ingrandita (32 richieste controllate). Le righe
  vecchie restano fino alla scadenza dei log.

Subito dopo l'avvio di un nuovo server la prima mappa impiega 3-5 s, poi 0,04 s: deve prima leggere l'archivio dei
repeater (60 MB).

Per l'informativa del passo 3.6: lo sfondo della mappa arriva da OpenTopoMap, che quindi vede indirizzo IP e zona
guardata da ogni utente. Lo stesso vale per le librerie e i caratteri presi da siti esterni.

## Passo 3.5: i dati delle altre zone

La cache di casa ha 566 riquadri pronti di 0,25 gradi, circa 313.000 km², terreno compreso (misura del 2026-12-13):

- **Pronti:** quasi tutto il Nord, il Centro e il Sud continentale, più Ticino, Slovenia occidentale, Stiria e Carinzia.
- **Non pronti:** Sicilia, Sardegna, Valle d'Aosta, e tratti di costa e di confine (Trieste, Ancona, Reggio Calabria).
  Lì il calcolo scarica i dati da Overpass, circa 30 secondi a riquadro quando risponde.

Si carica solo ciò che un calcolo legge: 19,6 GiB in 23.700 file. Costo dal catalogo prezzi di Google (Belgio, IVA
esclusa): 0,36 € al mese, più 0,09 € per il primo caricamento. Tutta la cache (28 GiB) costerebbe 0,51 € al mese.

```bash
scripts/upload_cloud_cache.sh gs://meshcore-planner-cache --dry-run   # elenca e basta
scripts/upload_cloud_cache.sh gs://meshcore-planner-cache             # interrotto, riprende da dove era
```

- `osm_local/meta.json` va per ultimo: dice quale zona copre l'archivio, e un riquadro assente vale come vuoto.
- I siti pronti scadono dopo 35 giorni: lo script va rilanciato dopo ogni aggiornamento mensile (giorno 1). Dal passo
  4.1 lo fa cron.
- `solar/` era nel primo caricamento; dal 2026-12-14 non si copia più (passo 4.1).

- [x] Dati caricati (2026-12-13): 23.762 file, nomi e dimensioni uguali a quelli di casa.
- [x] Santa Fosca di nuovo, con 23.700 file nel bucket (2026-12-14): stesso risultato, 167 s di calcolo contro 140 della
  sera prima, container avviato dopo 24 s contro 19. Sono più lenti anche i passi di solo calcolo, quindi la
  differenza non sembra dovuta ai file, ma sono due misure sole.
- [x] Un calcolo all'Abetone: 27 s, stesso risultato di casa. L'arrivo era già raggiunto dalla rete, quindi i siti
  pronti non sono serviti.
- [x] Un calcolo fuori dalla zona di Santa Fosca che cerca siti nuovi (Madonna di Campiglio, 2026-12-14): 111 s, stessa
  catena e stesso margine di casa (72 s), 15 riquadri su 15 già pronti.
- [x] Messaggio prima di lanciare il calcolo, dove i dati non sono pronti (immagine `tappa35`).
- [x] Con un server appena avviato l'avviso arrivava dopo 16 s, perché l'elenco caricava anche le librerie geografiche.
  Corretto in `mcplan/tilestore.py` (immagine `tappa36`): 0,6 e 0,8 s nei due avvii misurati il 2026-12-14.

La pagina scarica l'elenco di tutti i riquadri pronti (`/api/ready`, 9 KB) e confronta da sola quelli attorno
all'arrivo: se chiedesse di un punto, quel punto finirebbe nei log.

## Passo 3.6: cancellazione automatica

Deciso il 2026-12-14: un calcolo dura 120 giorni, condiviso o no. Il numero sta in un posto solo, `keep_days` in
`variables.tf`, e lo usano in due:

- **I bucket** (`lifecycle_rule` in `data.tf`) cancellano gli oggetti sotto `out/jobs/` e `out/users/`, e sotto `solar/`
  nella cache: quei file hanno nel nome le coordinate esatte, anche di un arrivo fisso. Google li controlla
  circa una volta al giorno e conta da quando ogni oggetto è stato scritto l'ultima volta. Per altri 7 giorni un
  oggetto cancellato si può recuperare (soft delete).
- **L'app** (`MCPLAN_KEEP_DAYS` in `web.tf`) smette di mostrare il calcolo il giorno giusto, così nessuno ne trova uno
  cancellato a metà, e indica la data di scadenza. In casa la variabile manca e non scade niente.

La condivisione sta in un file a parte, `sharing.json`: scritta in `state.json` ne avrebbe spostato la scadenza, e
proprietario e coordinate sarebbero rimasti più a lungo degli altri file.

Il profilo (email, nome, calcoli del giorno) si riscrive a ogni calcolo: sparisce 120 giorni dopo l'ultimo.

- [x] Regole e variabile in servizio (2026-12-14, immagine `tappa36`), poi `terraform plan` dice `No changes`.
- [x] Nella pagina ogni calcolo indica quando si cancella.
- [x] Condividere e rendere di nuovo privato un calcolo non riscrive `state.json`: cambia solo `sharing.json`.
- [ ] La prima cancellazione vera, dal 2027-04-12: controllare che i calcoli del 2026-12-13 spariscano dal bucket.

### Informativa

Pagina `/privacy` (`mcplan/web/privacy.html`), con il collegamento in fondo alla web app. La durata viene da `keep_days`.
Gestore e contatto vanno in `privacy_contact`, dentro `terraform.tfvars` perché sono dati personali. Finché è vuoto la
pagina dice "Da completare prima del primo invito". Anche l'informativa sta dietro il login: chi non è ancora invitato
non la può aprire, quindi il testo va mandato insieme all'invito.

Verificato il 2026-12-14, da ricontrollare se cambia qualcosa: i log delle richieste contengono indirizzo IP e browser
e durano 30 giorni; quelli amministrativi contengono le email degli invitati e durano 400 giorni; PVGIS e Open-Meteo
ricevono le coordinate esatte dei siti e di un arrivo "nodo fisso"; Overpass riceve solo riquadri.

- [x] Testo riletto e approvato (2026-12-14).
- [x] `privacy_contact` compilato (2026-12-14).
- [x] Contatto in servizio, si legge nella pagina `/privacy` (2026-12-14).
- [x] Primo invitato (2026-12-14): è entrato, ha fatto un calcolo (55 s), aperto il report e cancellato il calcolo, senza
  errori nei log.
- [x] Condivisione tra due account (2026-12-14): un calcolo appena condiviso compare all'altro, che ne apre il report;
  reso di nuovo privato sparisce dall'elenco, e il link del report risponde 404.

## 5. Limiti iniziali

Un calcolo alla volta e 10 al giorno per persona, 3 in contemporanea in tutto. Cancellare un calcolo non lo
restituisce. Si cambiano con `MCPLAN_MAX_ACTIVE_PER_USER`, `MCPLAN_MAX_PER_DAY` e `MCPLAN_MAX_ACTIVE`; in casa non
valgono. Dalla tappa 6 c'è anche un tetto per tutto il servizio, `max_total_per_day`.

# Tappa 4 — quello che gira da solo

| Passo | Contenuto | Stato |
|---|---|---|
| 4.1 | Copia mensile dei dati, da casa al bucket | pronta 2026-12-14, primo giro automatico il 2027-01-01 |
| 4.2 | Estratto del database del bot, ogni giorno da casa | in servizio 2026-12-14 |
| 4.3 | Lettura giornaliera dell'analyzer, con Cloud Scheduler | in servizio 2026-12-14 |
| 4.4 | Avviso per email quando un aggiornamento si ferma | in servizio 2026-12-14 |

## Passo 4.1: copia mensile dei dati

Deciso il 2026-12-14: i dati si preparano ancora in casa, con cron il giorno 1, e alla fine lo stesso script li copia
nel bucket. Un job nel cloud dovrebbe scaricare ed elaborare da solo tutti gli estratti di OpenStreetMap.

**L'identità** (`uploader.tf`). In casa `gcloud` è entrato con l'account del proprietario, che può fare tutto. Lo script
non ne ha bisogno, quindi prende in prestito un service account che scrive solo nel bucket della cache:

- `google_service_account.uploader`: l'identità, senza chiavi. Una chiave è un file che vale finché qualcuno non la
  revoca; il prestito ("impersonation") dà un permesso che scade dopo un'ora.
- `google_storage_bucket_iam_member.uploader`: cosa può fare, cioè leggere e scrivere oggetti in un bucket.
- `google_service_account_iam_member.uploader`: chi può prenderla in prestito, cioè gli account in `data_uploaders`. È un
  permesso *sul* service account, non *del* service account. Serve anche al proprietario: il suo ruolo non lo comprende.

Protegge da un errore dello script, non da chi entra nel server di casa: lì c'è comunque l'accesso del proprietario.

**`solar/` non si copia.** I nomi di quei file contengono coordinate esatte e il bucket li cancella dopo 120 giorni: una
copia mensile li rimetterebbe ogni volta. Il cloud scarica quelli che gli servono.

**Cron** (`crontab -e`). Senza le due variabili lo script si ferma ai dati di casa, come prima:

```
30 0 1 * * MCPLAN_CLOUD_CACHE=gs://BUCKET CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT=EMAIL /percorso/meshcore-planner/scripts/update_local_data.sh
```

`EMAIL` è l'output `upload_service_account`. L'esito è in `cache/update_local_data.log`. Un riquadro rifatto identico non
si ricarica, ma la sua data viene aggiornata: conta quella per la scadenza.

- [x] `apply`: 4 risorse create (2026-12-14). Il prestito è diventato attivo dopo qualche minuto: prima Google rispondeva
  `iam.serviceAccounts.getAccessToken` negato.
- [x] La copia funziona con l'identità in prestito, che invece non legge i bucket `jobs` e `tfstate` (2026-12-14).
- [x] Riga di cron aggiornata (2026-12-14). Scrivere il nuovo crontab in un file, confrontarlo e poi installarlo: con
  `sed … | crontab -` un errore di `sed` installa un crontab vuoto.
- [ ] Primo aggiornamento automatico, il 2027-01-01: esito 0 nel log, e i riquadri pronti nella web app non calano.

## Passo 4.2: estratto del bot, ogni giorno

Un repeater conta come verificato solo se il bot l'ha sentito negli ultimi 7 giorni. L'estratto caricato a mano il
2026-12-13 varrebbe quindi fino al 2026-12-20: dopo, nel cloud, nessun repeater sarebbe più verificato dal bot.

`python -m mcplan.botextract` fa l'estratto descritto nella tappa 2. In più toglie la chiave pubblica di chi ha mandato un
advert se non è un repeater della mappa: può essere un dispositivo personale, e il calcolo non la usa. Se il bot non
registra nulla da un giorno, o una tabella è vuota, non produce il file e nel bucket resta quello precedente.

**Il permesso** (`uploader_bot` in `uploader.tf`). `mcplan-upload` deve scrivere nel bucket `jobs`, che contiene anche i
calcoli degli utenti. Il ruolo è lo stesso del bucket della cache, ma con una **condizione**: vale solo per gli oggetti il
cui nome comincia con `bot/`.

**I segreti** erano previsti in questa tappa, ma per ora nessuna parte ne usa.

**Cron**, una volta al giorno. L'esito è in `cache/upload_bot_data.log`:

```
15 4 * * * CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT=EMAIL /percorso/meshcore-planner/scripts/upload_bot_data.sh gs://BUCKET
```

- [x] Report identici, byte per byte, con il database intero e con l'estratto (2026-12-14, i due scenari di Santa Fosca).
- [x] `apply`: un permesso creato (2026-12-14).
- [x] `mcplan-upload` scrive `bot/observed.db`; su `out/`, `analyzer/` e `config/` riceve 403 (2026-12-14).
- [x] Riga di cron aggiunta, e primo invio a mano riuscito (2026-12-14).
- [x] Primo invio automatico: esito 0 nel log, alle 04:15 UTC del 2026-12-15.
- [x] Avviso sui dati vecchi in servizio, con l'immagine `tappa43` (2026-12-14).

## Passo 4.3: lettura giornaliera dell'analyzer

Lontano dal bot un repeater conta come verificato se l'analyzer MeshCore Italia l'ha sentito in 3 giorni su 7. L'elenco
dice solo quando è stato sentito l'ultima volta, quindi i giorni si conoscono solo leggendolo ogni giorno. In casa lo fa
la web app; nel cloud avveniva solo con un calcolo: del 2026-12-13 risultavano 713 repeater sentiti, in casa 797.

In `analyzer.tf`:

- `google_cloud_run_v2_job.analyzer`: un job piccolo (1 vCPU, 512 MiB) con la stessa immagine. Esce con errore se non ha
  salvato dati nuovi, così Cloud Run lo ripete, al massimo due volte.
- `google_cloud_scheduler_job.analyzer`: il cron di Google. Chiama l'API di Cloud Run ogni giorno alle 23:30 UTC: a fine
  giornata chi è stato sentito oggi ha ancora oggi come ultima data. Leggendo al mattino si perderebbe il giorno prima
  per chi è già stato risentito.
- `google_service_account.scheduler`: l'identità con cui chiama. Può solo avviare quel job, senza cambiarne gli argomenti.

Se la lettura cade insieme a un calcolo nessuno dei due file si rovina, e i due hanno letto lo stesso elenco.

**Costo:** i primi 3 job di Cloud Scheduler sono gratuiti per account di fatturazione, poi 0,10 $ al mese l'uno. Anche
contando un minuto a esecuzione, il job usa 1.800 vCPU-secondi al mese, sotto l'1% della quota gratuita.

- [x] `apply`: 5 risorse create (API, job, identità, permesso, pianificazione) e 2 modificate (immagine `tappa43`), poi
  `No changes` (2026-12-14).
- [x] Avvio a mano dallo scheduler: esecuzione riuscita in 18 s, storico aggiornato; 919 repeater sentiti in almeno 3
  giorni su 7, in casa 921 (2026-12-14).
- [x] Primo avvio automatico, il 2026-12-14 alle 23:30 UTC: riuscito al primo tentativo, "dati di casa aggiornati".

## Passo 4.4: avviso per email

Se un aggiornamento si ferma non si rompe nulla: i calcoli vanno avanti con dati vecchi. Per accorgersene il job
dell'analyzer, dopo la lettura, controlla anche i dati mandati da casa (`mcplan/watch.py`):

- estratto del bot: errore se l'ultimo ascolto ha più di 30 ore, cioè se un invio è saltato;
- siti pronti: errore se più del 10% ha oltre 32 giorni, cioè se è saltato l'aggiornamento mensile. Restano due giorni
  prima che scadano.

Il job scrive l'errore nel log e un avviso di Cloud Monitoring (`alerts.tf`) manda l'email a `alert_email`, che sta in
`terraform.tfvars`. Lo stesso avviso scatta se la lettura dell'analyzer fallisce o se lo scheduler non riesce ad avviare
il job: al massimo un'email al giorno. Resta scoperto un caso: la pianificazione cancellata o in pausa.

È un avviso solo, perché dal 2027-09-01 Google ne farà pagare circa 0,35 $ al mese l'uno (pagina dei prezzi letta il
2026-12-14; la data è già stata rimandata più volte).

- [x] `apply`: 3 risorse create (API, indirizzo, avviso) e 3 modificate (immagine `tappa44`, e il job che ora legge anche la
  cache), poi `No changes` (2026-12-14).
- [x] Esecuzione normale: "dati di casa aggiornati" nel log, nessuna segnalazione.
- [x] Esecuzione con un estratto che non esiste: segnalazione aperta 53 s dopo l'errore. Un primo errore, 3 minuti dopo la
  creazione dell'avviso, non l'aveva aperta: un avviso nuovo va provato dopo qualche minuto.
- [x] Email arrivata (2026-12-14).

Per ripetere la prova (l'impostazione vale solo per quella esecuzione):

```bash
gcloud run jobs execute mcplan-analyzer --region europe-west1 --update-env-vars MCPLAN_BOT_DB=/app/jobs/bot/prova.db --wait
```

# Tappa 5 — moduli, dev e prod, GitHub Actions

Decisioni del 2026-12-15:

- **dev in un progetto separato**, con lo stesso account di fatturazione. Permessi e dati non si toccano: un errore in dev
  non può arrivare a prod.
- **GitHub Actions arriva fino al `plan`**: test, controlli di Terraform e `plan` di dev e prod su ogni PR, poi
  l'immagine su `main`. Gli `apply` restano a mano. Nei repository privati del piano gratuito gli environment non hanno
  l'approvazione manuale, quindi un `apply` automatico su prod non avrebbe un freno.

| Passo | Contenuto | Stato |
|---|---|---|
| 5.1 | Il codice diventa due moduli; prod li usa, senza ricreare nulla | fatta 2026-12-15 |
| 5.2 | Il progetto dev, con gli stessi moduli e le immagini di prod | in servizio 2026-12-15 |
| 5.3 | GitHub Actions senza chiavi (Workload Identity Federation) | fatta 2026-12-15 |

## Passo 5.1: i moduli

Un modulo è una cartella di file `.tf` che un'altra configurazione usa con un blocco `module`, passandogli dei valori
come a una funzione. Lo stesso codice serve così a prod e a dev; cambiano solo i valori.

```
infra/
├── modules/
│   ├── project/        API e budget: quello che serve a ogni progetto
│   └── planner/        bucket, identità, job, web app, analyzer, scheduler, avviso
├── envs/
│   └── prod/           i valori di prod, più quello che esiste una volta sola:
│       ├── main.tf         i due blocchi module
│       ├── moved.tf        dove stavano le risorse prima dei moduli
│       ├── state.tf        bucket dello stato, anche per dev
│       ├── registry.tf     registro delle immagini, anche per dev
│       ├── versions.tf     backend: stesso bucket e stesso prefisso "base" di prima
│       ├── providers.tf, variables.tf, outputs.tf
│       └── terraform.tfvars, .terraform.lock.hcl
├── README.md
└── set_oauth_client.sh
```

Le regole seguite:

- **Il provider si configura solo in `envs/`.** Un modulo dice di quale provider ha bisogno (`versions.tf`), mai con
  quale progetto o credenziali: così lo stesso modulo va bene per due progetti.
- **Ogni risorsa del modulo dice il suo `project`.** Prima lo prendeva dal provider; scritto, si vede sempre dove va una
  risorsa. Per Terraform non è una modifica: il valore è lo stesso.
- **Le API prima di tutto, senza `depends_on` sul modulo.** `module.project` restituisce `project_id` con un
  `depends_on` sulle API, e il modulo `planner` lo riceve da lì. Ogni risorsa che lo usa aspetta quindi le API da sola.
  L'alternativa, `depends_on = [module.project]` nel blocco del modulo, rimanda a dopo l'`apply` la lettura dei data
  source del modulo ogni volta che una API cambia, e il `plan` si riempie di valori "known after apply".
- **Le verifiche dei valori stanno nei moduli**, vicino a chi li usa; `envs/prod/variables.tf` tiene solo quella del
  digest, che il modulo non vede (riceve il nome intero dell'immagine).

**`moved`.** Per Terraform una risorsa è il suo indirizzo: `google_storage_bucket.data` e
`module.planner.google_storage_bucket.data` sono due cose diverse. Senza `moved.tf` il `plan` direbbe di distruggere la
prima e creare la seconda, bucket compresi (lì si fermerebbe con un errore, grazie a `deletion_policy`). Un blocco
`moved` dice che è la stessa risorsa con un altro nome: l'`apply` cambia solo l'indirizzo nello stato, nel cloud non
succede nulla. I blocchi restano nel codice anche dopo: non costano nulla.

I data source (`data.google_project.this`) non si spostano: non hanno nulla da conservare e si rileggono a ogni `plan`.

### Applicare

`terraform.tfvars` è già stato spostato in `envs/prod/`. La vecchia cartella `infra/.terraform/` e i vecchi `.tfplan`
in `infra/` non servono più: si possono cancellare (non sono versionati). Un `.tfplan` vecchio non si potrebbe comunque
applicare: Terraform lo rifiuta se lo stato è cambiato dopo.

```bash
cd infra/envs/prod
terraform init                          # stesso backend: trova lo stato di prima
terraform plan -out=tappa51.tfplan      # deve dire solo "has moved to"
terraform apply tappa51.tfplan
terraform plan                          # No changes
```

- [x] `plan` (2026-12-15): `0 to add, 0 to change, 0 to destroy`, 38 risorse spostate (27 nel modulo `planner`, 11 in
  `project`). Cambia solo il testo dell'output `run_job`, che ora dice anche `--project`.
- [x] `apply`, poi `terraform plan` dice `No changes` (2026-12-15).
- [x] La web app risponde come prima: IAP rimanda al login di Google.
- [x] Immagine `veloce1` (calcoli più veloci, PR #4) in prod: `0 to add, 3 to change, 0 to destroy`, solo l'immagine dei
  due job e della web app; lo stesso `apply` ha spostato l'avviso `daily` della tappa 5.2 (2026-12-15). Santa Fosca da
  Mirano: 108 s di calcolo invece di 140-167, 19 s di attesa prima dell'avvio. Dettagli in `PLAN.md`.
- [x] Cache dei file di gcsfuse sul bucket `cache` del job di calcolo (PR #8), immagine `d8f63c4`: in dev `apply` e
  montaggio provato con un calcolo inesistente, poi in prod `0 to add, 3 to change, 0 to destroy` e `No changes`
  (2026-12-16). Santa Fosca: 71 s in due calcoli, invece di 108. Dettagli in `PLAN.md`.

## Passo 5.2: il progetto dev

`envs/dev/` usa gli stessi due moduli. Cosa cambia rispetto a prod:

- **Lo stato** va nello stesso bucket di prod, con il prefisso `dev`. Un bucket per lo stato di dev andrebbe creato prima
  che dev esista: la cosa si complica, e non serve.
- **Le immagini** vengono dal registro di prod (`registry_access.tf`). Cloud Run le legge con un account che Google crea in
  ogni progetto quando si attiva l'API (il "service agent"), non con le identità del job e del servizio: è quello di dev che
  può leggere il registro di prod, e nient'altro di prod. Il digest è una variabile a sé: un'immagine nuova va prima in dev
  e poi, se funziona, in prod. In prod arriva così esattamente l'immagine provata. Dal 2026-12-20 questo vale solo per
  le modifiche che in casa non si possono provare (vedi l'inizio della pagina).
- **`depends_on` sul modulo intero**, questa volta: il job e il servizio non partono finché Cloud Run non può leggere
  l'immagine. Qui non fa danni, perché il modulo `planner` non ha data source da rimandare.
- **La lettura serale dell'analyzer è in pausa** (`schedule_paused`): nessuno manda a dev i dati del bot, quindi il
  controllo fallirebbe ogni sera. Il job si avvia a mano.
- **Niente avviso e niente copie da casa**: `alert_email` e `data_uploaders` restano vuoti. L'avviso ora esiste solo se c'è
  un indirizzo (per questo in prod è diventato `daily[0]`, con un altro blocco `moved`).
- **I calcoli durano 30 giorni**, il minimo ammesso, e il budget è di 2 €.
- **Niente soft delete** nei bucket di dev (`soft_delete_days = 0`): un oggetto cancellato sparisce subito. Con i 7 giorni
  predefiniti di Google i dati cancellati dopo una prova si pagherebbero per un'altra settimana. In prod resta com'è.

**Costo quasi zero**, deciso il 2026-12-15. Fermo, dev non costa nulla: Cloud Run va a zero istanze, i bucket sono vuoti,
budget e permessi sono gratuiti. Lo scheduler, anche in pausa, conta come job, ma i primi 3 per account di fatturazione
sono gratuiti e prod ne usa uno solo. I calcoli di prova stanno nella quota gratuita di Cloud Run, che vale anch'essa per
account di fatturazione, insieme a prod.

I dati costerebbero circa 0,36 € al mese, quindi non restano in dev: si copiano prima di provare un calcolo e si cancellano
dopo. Ogni copia costa circa 0,12 € (23.700 operazioni di scrittura), più un centesimo al giorno finché i dati restano lì.
Per provare un'immagine o il codice Terraform non servono: la web app parte anche senza.

Prima pensavo di copiare in dev solo la zona di Santa Fosca. Non va: per `osm_local` un riquadro assente vale come vuoto, e
un calcolo fuori zona non vedrebbe nessuna strada, senza un errore. Si copia quindi tutto, da bucket a bucket: la copia
avviene dentro Google e non passa da casa.

### A mano, una volta

1. Il progetto, come nella tappa 1. L'ID è unico in tutta Google Cloud: per esempio `meshcore-planner-dev`.

   ```bash
   gcloud projects create ID_DEV
   gcloud billing projects link ID_DEV --billing-account=ID_FATTURAZIONE   # vedi sotto se fallisce
   gcloud services enable serviceusage.googleapis.com cloudresourcemanager.googleapis.com iap.googleapis.com --project=ID_DEV
   gcloud beta services identity create --service=iap.googleapis.com --project=ID_DEV
   ```

   Il collegamento può fallire con `Cloud billing quota exceeded`: un account di fatturazione personale accetta pochi
   progetti collegati, 5 nel nostro caso (2026-12-15). Si libera un posto scollegando un progetto non più usato
   (`gcloud billing projects unlink ID`: i suoi servizi a pagamento si fermano), oppure si chiede di più a Google con il
   modulo indicato nell'errore, che risponde in qualche giorno.

   Senza il client OAuth (sotto) la web app risponde 502, "Empty Google Account OAuth client ID(s)/secret(s)".

2. `cp terraform.tfvars.example terraform.tfvars` in `envs/dev/`, con l'ID, l'account di fatturazione, se stessi in
   `invited_users` e `privacy_contact`.

### Applicare

Prima prod, che sposta l'avviso (`daily` diventa `daily[0]`) e non cambia con `soft_delete_days`, poi dev:

```bash
cd infra/envs/prod
terraform plan -out=tappa52.tfplan      # 0 to add, 0 to change, 0 to destroy, 1 spostata
terraform apply tappa52.tfplan

cd ../dev
terraform init                          # stato nuovo, vuoto, nel prefisso dev
terraform plan -out=dev.tfplan          # 34 to add con un invitato
terraform apply dev.tfplan
```

Se il permesso sul registro fallisce perché il service agent di Cloud Run non esiste ancora, aspettare un minuto e rifare
`plan` e `apply`: l'account compare poco dopo l'attivazione dell'API.

Poi, una volta: il client OAuth nella console del progetto dev, come al passo 3.1, e `./set_oauth_client.sh ID_DEV`.

### Per provare un calcolo

I dati, copiati da prod. Si salta `solar/`, i cui nomi contengono le coordinate degli arrivi degli utenti, e di `jobs` si
prendono solo i dati del bot, dell'analyzer e gli scenari: mai `out/`, che contiene i calcoli delle persone invitate.

```bash
gcloud storage rsync -r --exclude='^solar/' gs://meshcore-planner-cache gs://ID_DEV-cache
for d in bot analyzer config; do
    gcloud storage rsync -r gs://meshcore-planner-jobs/$d gs://ID_DEV-jobs/$d
done
```

Finita la prova, si cancella tutto tranne la cartella `out/`, che il job vuole trovare (Terraform la ricrea comunque al
prossimo `apply`). Cancellare non si paga.

```bash
gcloud storage rm -r 'gs://ID_DEV-cache/**'
gcloud storage rm -r gs://ID_DEV-jobs/bot gs://ID_DEV-jobs/analyzer gs://ID_DEV-jobs/config gs://ID_DEV-jobs/out/jobs gs://ID_DEV-jobs/out/users
```

Per sapere se è rimasto qualcosa: `gcloud storage du -s gs://ID_DEV-cache gs://ID_DEV-jobs`.

- [x] `validate` di dev, e `plan` di prod con il modulo cambiato: solo lo spostamento dell'avviso (2026-12-15).
- [x] `apply` di prod: l'avviso è a `daily[0]`, poi `No changes` (2026-12-15).
- [x] Progetto dev creato, `apply` di dev (34 risorse), poi `No changes` anche dopo il client OAuth (2026-12-15).
- [x] La web app di dev si apre con il proprio account (2026-12-15).
- [x] Bucket di dev vuoti e con `retentionDurationSeconds=0` (2026-12-15).
- [x] Con i dati copiati, un calcolo arriva al report; cancellati i dati, `du` dice 0 e non resta nulla in soft delete
  (2026-12-15). Copia: 20,0 GB in pochi minuti. Il calcolo di prova (uno di casa del 2026-12-13, rimesso in coda) ha
  impiegato 146 s: stessi siti nuovi e stesso margine (16,6 dB) di casa, ma il repeater di partenza è diverso perché i dati
  della rete sono di due giorni dopo.
- [x] Lo scheduler di dev risulta in pausa; quello di prod no (2026-12-15).
- [ ] Dopo un mese, la fattura del progetto dev è di pochi centesimi.

## Passo 5.3: GitHub Actions senza chiavi

Due workflow in `.github/workflows/`:

- **`ci.yml`**, su ogni pull request e dopo ogni merge su `main`: `pytest`, poi per prod e per dev `terraform fmt -check`,
  `validate` e `plan`. Il riepilogo (`Plan: …` o `No changes.`) compare nella pagina dell'esecuzione. Il `plan` esce con
  errore solo se Terraform fallisce; se ci sono modifiche da applicare, le mostra e basta.
- **`image.yml`**, dopo un merge su `main` che tocca quello che finisce nell'immagine: costruisce l'immagine e la carica
  nel registro, con il commit come tag. Il digest compare nella pagina dell'esecuzione: va in `envs/prod/variables.tf`,
  passando prima da `envs/dev/variables.tf` solo se la modifica in casa non si prova (inizio della pagina), ognuno con
  il suo `plan` e `apply` a mano. Si può avviare anche a mano,
  dalla scheda Actions.

### Senza chiavi: Workload Identity Federation

A ogni esecuzione GitHub dà al workflow un token firmato, che dice da quale repository, ramo ed evento viene. Google ne
controlla la firma e in cambio dà un token di uno dei suoi service account, valido un'ora. Non c'è nessuna chiave da
conservare, quindi nessuna da rubare tra i segreti del repository. Tutto in `envs/prod/github.tf`:

- **Pool e provider**: il pool raccoglie le identità esterne, il provider dice di chi fidarsi (`token.actions.githubusercontent.com`)
  e quali dati del token diventano attributi. La condizione accetta solo questo repository, **per numero**: un nome può
  passare a qualcun altro dopo un cambio di nome o una cancellazione. Numeri e nome stanno in `terraform.tfvars`.
- **`mcplan-ci-plan`**: la può prendere ogni esecuzione del repository, da qualunque ramo o pull request, perché legge
  e basta.
- **`mcplan-ci-image`**: solo le esecuzioni su `main` (`attribute.ref/refs/heads/main`). Una pull request, anche di
  questo repository, non può caricare un'immagine. Può scrivere solo nel registro.

### Cosa può leggere il `plan`

Non il ruolo Viewer del progetto: Google dà a chi ha quel ruolo la lettura di **tutti gli oggetti** dei bucket
(`legacyObjectReader` per `projectViewer`), e nel bucket `jobs` ci sono i calcoli degli utenti. Verificato il 2026-12-15
sulla policy del bucket. Al suo posto, nel modulo `plan_reader`:

- un ruolo personalizzato con i soli permessi di lettura delle risorse e dei loro permessi, uno per riga. Se un `plan` su
  GitHub fallisce con `Permission denied`, il messaggio nomina il permesso che manca: si aggiunge lì;
- la lettura di un solo oggetto per nome (`out/`), con una condizione: Terraform l'ha creato e lo rilegge a ogni `plan`.

E in `github.tf`: la lettura del bucket dello stato (il `plan` gira con `-lock=false`, quindi non scrive nemmeno il
blocco) e **Billing Account Viewer** sull'account di fatturazione. I budget stanno lì, non in un progetto, e nessun ruolo
legge solo quelli: questo mostra anche i costi degli altri progetti dell'account.

Il ruolo vale per prod; `envs/dev/ci_access.tf` dà lo stesso ruolo nel progetto dev. Per questo va applicato prima prod.

### I valori di `terraform.tfvars`

Il `plan` ne ha bisogno, e contengono gli indirizzi delle persone invitate. Stanno in **Secret Manager**, nel progetto
prod, e non tra i segreti di GitHub: restano da Google, come già nello stato. Terraform crea i due segreti vuoti; i
valori li carica a mano `./push_tfvars.sh prod` (o `dev`), che distrugge le versioni vecchie. Va rilanciato **dopo ogni
modifica di un `terraform.tfvars`**, altrimenti il `plan` su GitHub lavora con i valori vecchi.

Il log del `plan` però finisce su GitHub, e lì gli indirizzi compaiono nei nomi delle risorse (gli inviti). Il workflow
sostituisce ogni indirizzo che non è di un service account con `[email]` prima di stamparlo. Il wrapper di
`setup-terraform` è spento, perché ristamperebbe tutto senza maschera.

**Costo:** Secret Manager regala 6 versioni attive e 10.000 letture al mese per account di fatturazione: qui 2 versioni e
qualche lettura per pull request. Federazione e service account sono gratuiti. Su GitHub i repository privati hanno 2.000
minuti di Actions al mese; un giro di `ci.yml` ne usa pochi. Per l'immagine la cache di buildx riusa gli strati che non
cambiano: nel registro si aggiunge solo quello del codice.

Le Actions sono fissate per SHA, con la versione accanto: un tag si può spostare, uno SHA no.

### Applicare

```bash
cd infra/envs/prod
terraform plan -out=tappa53.tfplan     # 18 to add: 2 API, federazione, 2 identità, ruolo, permessi, 2 segreti
terraform apply tappa53.tfplan
cd ../dev
terraform plan -out=dev53.tfplan       # 5 to add: 2 API, ruolo e due permessi
terraform apply dev53.tfplan
cd ../..
./push_tfvars.sh prod
./push_tfvars.sh dev
```

Poi aprire la pull request del ramo: `ci.yml` parte da solo.

Se la pull request è in conflitto con `main`, GitHub non riesce a preparare il merge di prova e `ci.yml` non parte
nemmeno, senza dire perché: prima si risolve il conflitto.

- [x] `plan` di prod (18 da aggiungere) e di dev (5), `validate` di tutti e due (2026-12-15).
- [x] Test su una copia pulita del repository, senza `cache/`: passano dopo aver messo nel repository il CSS di Leaflet
  (`mcplan/web/`), che il report leggeva da `cache/web/` (2026-12-15).
- [x] `apply` di prod e dev, segreti caricati e uguali ai file locali (2026-12-15).
- [x] Sulla pull request (#5) `ci.yml` passa: test, e `plan` di prod e dev con `No changes` (2026-12-15). Il primo giro
  era fallito sul `plan` di prod: mancava `iam.workloadIdentityPools.getAttestationRules`, che il provider legge insieme
  al pool. Aggiunto al ruolo, applicato, poi tutto verde.
- [x] Nel log del `plan` nessun indirizzo di persona: restano solo quelli dei service account (2026-12-15).
- [x] Dopo il merge `image.yml` carica un'immagine (`ad03989`, 2026-12-15); il digest è andato in dev, poi in prod.
  In dev la copia del CSS di Leaflet in `cache/web/` era stata tolta prima del calcolo: il report l'ha preso
  dall'immagine.
- [x] Da un ramo diverso da `main` non si prende `mcplan-ci-image` (2026-12-15): `image.yml` avviato a mano da
  `infra-image-ci` si ferma al login con `iam.serviceAccounts.getAccessToken` negato, e nel registro non arriva nulla.

# Tappa 6 — aperta a ogni account Google

Deciso il 2026-12-16: chiunque abbia un account Google può entrare, senza invito. IAP resta davanti all'app, perché
l'app deve sapere chi è chi: proprietario dei calcoli e limiti per persona. Le alternative scartate (accesso anonimo
con un cookie, login dentro l'app) chiedevano di riscrivere `auth.py` e di difendersi dagli abusi senza un'identità.

| Passo | Contenuto | Stato |
|---|---|---|
| 6.1 | App: condivisione con un link segreto, tetto giornaliero di tutto il servizio, informativa | fatta 2026-12-16 (PR #10, #11) |
| 6.2 | Prova in dev con un account non invitato | fatta 2026-12-16 |
| 6.3 | Apertura in prod | fatta 2026-12-16, immagine `107bd01` |

## Passo 6.1: cosa cambia nell'app

- **Condividere crea un link**, `/?calcolo=ID&chiave=CHIAVE`, con 128 bit casuali in `sharing.json`. Prima un
  calcolo condiviso compariva nell'elenco di tutti gli invitati: con chiunque dentro sarebbe diventato una vetrina
  pubblica di coordinate, spesso di case.
- Un link valido porta dritto al report (redirezione 303 da `/`); uno non valido apre la pagina, che lo dice in cima.
  La prima versione mostrava il calcolo in un riquadro della pagina, ma un calcolo in corso dello stesso utente lo
  sovrascriveva subito (prova in dev del 2026-12-16). Chi apre il link ritrova poi il calcolo in "Aperti da un link". L'elenco sta in `out/users/<uid>.opened.json`, accanto
  al profilo ma in un file a parte: aprire un link non deve allungare la vita dell'indirizzo email (passo 3.6).
- **Rendere privato uccide il link.** Una nuova condivisione crea un'altra chiave, e anche chi aveva aperto il
  vecchio link non vede più il calcolo. Condividere un calcolo già condiviso tiene la stessa chiave.
- Una chiave sbagliata riceve la stessa risposta di un calcolo inesistente (404).
- I calcoli condivisi prima della tappa 6, senza chiave, tornano privati: il proprietario li condivide di nuovo per
  avere un link.
- **Tetto giornaliero di tutto il servizio**, `max_total_per_day` (30 di default), contato in `out/users/_service.json`.
  Cancellare un calcolo non lo restituisce, come per il limite personale. Con account che chiunque può creare è l'unico
  freno alla spesa di un giorno, insieme al budget, che però avvisa e non blocca.
- L'informativa dice se il servizio è su invito o aperto (`MCPLAN_OPEN_TO_ALL`). Il testo è cambiato: va riletto.

Il link porta la chiave nella query, non dopo `#`: IAP fa passare il visitatore dal login di Google, e lì un
frammento può perdersi. IAP la conserva in un cookie durante il login e la restituisce dopo. Quindi la chiave finisce
nei log delle richieste (30 giorni), che legge solo il gestore. La redirezione al report la toglie dalla barra degli
indirizzi.

## Passo 6.2: prova in dev

1. La schermata di consenso OAuth del progetto dev (<https://console.cloud.google.com/auth/audience>): con pubblico
   **Esterno** e stato **Test** entrano solo gli utenti di test. Pubblicarla (**In produzione**). Con i soli dati di
   base dell'account (email e profilo) Google non chiede la verifica dell'app.
2. In `envs/dev/terraform.tfvars`: `open_to_all_google_accounts = true`, poi `../../push_tfvars.sh dev`.
3. `terraform plan -out=tappa62.tfplan`: un permesso nuovo (`everyone`, `allAuthenticatedUsers`) e due variabili nel
   servizio (`MCPLAN_MAX_TOTAL_PER_DAY`, `MCPLAN_OPEN_TO_ALL`). Poi `apply`, con l'immagine di questo ramo.

- [ ] Un account non invitato entra e fa un calcolo.
- [x] Condiviso da un account, il link aperto dall'altro mostra il report (2026-12-16, immagine `68ca3c4`). La prima
  versione (`1e1ac92`) apriva il link ma lo nascondeva subito dietro il calcolo in corso: corretta con la redirezione.
- [ ] Reso privato, il link e il report rispondono 404 anche a chi l'aveva già aperto.
- [x] L'informativa dice "aperto a chiunque abbia un account Google"; testo approvato (2026-12-16).
- [ ] Con `max_total_per_day = 1` il secondo calcolo della giornata viene rifiutato, anche da un altro account.

## Passo 6.3: apertura in prod

- [x] `apply` del 2026-12-16 con l'immagine `107bd01` (anche il ringraziamento a MeshCore Italia, PR #12): 1 risorsa
  aggiunta (`everyone`), 3 cambiate (immagine, variabili). Poi `plan` dice `No changes`, la policy di IAP contiene
  `allAuthenticatedUsers` e nessun errore nei log della revisione nuova.
- [x] Nessun calcolo di prod era condiviso con il vecchio sistema: nessuno perde una condivisione.
- [x] Schermata di consenso del progetto prod **In produzione** (2026-12-16).
- [x] Informativa nuova riletta e approvata (2026-12-16).
- [x] Un account non invitato entra in prod (2026-12-16).

Gli stessi passi in `envs/prod`. Prima:

- Informativa riletta e approvata.
- Budget: con l'accesso aperto conviene controllare che l'avviso arrivi davvero (`budget_amount`).
- Chi ha condiviso un calcolo prima della tappa 6 deve condividerlo di nuovo per avere un link.
