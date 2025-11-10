# Data Lake & Warehouse — Guide Étudiant

Ce dépôt rassemble les scripts minimaux pour répondre à l’énoncé : design du data lake, design du data warehouse, consumers Kafka, gouvernance/sécurité, orchestration. Chaque script est volontairement simple pour être utilisable en Master 1.

## Prérequis
- Python 3.10+
- Kafka en local (topics déjà créés)
- MySQL local (base `data_warehouse`)
- `pip install -r requirements.txt`

## Mise en place
```bash
pip install -r requirements.txt
python data_lake_config.py   # crée data_lake/streams et data_lake/tables
```

## Parcours principal
1. **Produire des messages**
   ```bash
   python kafka_producer.py --topic transaction_stream --messages 20000 --rate 1000
   ```
2. **Consommer vers le data lake**
   ```bash
   python kafka_consumer_datalake.py --topics transaction_stream
   ```
3. **Vérifier les partitions**
   ```bash
   ls -R data_lake/streams/transaction_stream
   ```
4. **Exporter toutes les tables ksqlDB vers MySQL**
   ```bash
   python sync_to_mysql.py --mysql-password mon_mot_de_passe
   ```
5. **Consommer directement vers MySQL** (facultatif)
   ```bash
   python kafka_consumer_warehouse.py --topic user_transaction_summary --mysql-password mon_mot_de_passe
   ```

### Schéma MySQL (résumé)
- `dim_users (PK user_id)` → `fact_user_transaction_summary`, `fact_user_transaction_summary_eur`
- `dim_payment_methods (PK payment_method_id)` → `fact_payment_method_totals`
- `fact_product_purchase_counts` conserve son propre `product_id`

## Gouvernance & sécurité
- **Suppression des historiques**
  ```bash
  python data_retention.py --stream transaction_stream --retention-days 30 --dry-run
  python data_retention.py --table user_transaction_summary --keep-versions 5
  ```
- **Permissions par dossier**
  ```bash
  python permissions_manager.py create-table --mysql-password mon_mot_de_passe
  python permissions_manager.py grant --email alice@example.com \
      --folder streams/transaction_stream --permission read \
      --granted-by admin@example.com --mysql-password mon_mot_de_passe
  python permissions_manager.py list --mysql-password mon_mot_de_passe
  ```
  → La table `data_lake_permissions` dans MySQL stocke `user_email`, `folder_path`, le type de droit (`read`, `write`, `admin`) et la date de fin éventuelle.
- **API Django (auth, droits, audit)**
  ```bash
  cd djlake
  pip install django djangorestframework djangorestframework-authtoken
  python manage.py migrate
  python manage.py createsuperuser --email admin@example.com
  python manage.py runserver 0.0.0.0:8000
  ```
  - Authentification : `POST /api/auth/token/` (username/password) retourne un token DRF à passer dans `Authorization: Token <token>`.
  - Gestion des droits : `POST /api/rights/grant/` et `/api/rights/revoke/` (réservés staff) branchent directement sur le modèle `AccessRight` pour accorder ou retirer un dossier/table du data lake.
  - Vérifications : `GET /api/rights/?include_inactive=true` pour auditer, `POST /api/access/check/` pour tester un chemin, `GET /api/resources/<path>/` pour lister un dossier si l'utilisateur possède le droit `read`.
  - Traçabilité : le middleware `rights.middleware.APIAccessLogger` journalise chaque requête dans la table `AccessLog` **et** dans `djlake/security/api_access.log` (utilisateur, horodatage, endpoint, body tronqué). Les dossiers `djlake/data_lake` et `djlake/security` sont donc créés automatiquement et peuvent être personnalisés via les variables d’environnement `DATA_LAKE_ROOT` et `DATA_LAKE_SECURITY_DIR`.
- **API data / metrics / search**
  - `GET /api/data/<ressource>/records/` : pagination (10 max), projection (`?fields=amount,status`) et filtres (`payment_method`, `country`, `status`, `amount_gt/lt/eq`, `customer_rating_gt/lt/eq`).
  - `GET /api/data/<ressource>/metrics/last5min`, `/metrics/total-per-user`, `/metrics/top-products?limit=5` : répondent aux métriques demandées (montant des 5 dernières minutes, total par utilisateur/type, top X produits).
  - `GET /api/data/<ressource>/version/?version=v3` : retourne une version précise (tables partitionnées en `version=vN`), sinon 400/404.
  - `GET /api/audit/access/?resource=streams/...` : liste des accès (lecture `AccessLog`). `GET /api/resources/all/` (staff) parcourt tout `data_lake/` pour exposer l’inventaire.
  - `GET /api/search/full-text/?text=...&from_date=2025-01-01` : recherche plein texte sur les ressources autorisées. Résultat = enregistrements trouvés, ressources scannées, techno recommandée (OpenSearch/Elasticsearch).
  - `POST /api/rpc/train-model/` : lance un mini entraînement statistique et enregistre l’artefact JSON dans `security/models/`.
  - `POST /api/replay/transaction/` & `/api/replay/all/` : re-push d’une transaction (ou de tout l’historique) avec changement du timestamp, tentative Kafka puis fallback fichier `security/replay_queue.jsonl`.
- **Nouveau feed**
  1. `python manage_feeds.py add --name new_feed --type stream --source new_feed --description "..."`
  2. `python export_to_data_lake.py --stream new_feed` (ou `--table`).
  3. Lancer les consumers Kafka avec le nouveau topic (`--topics` / `--topic`).
  4. Si besoin MySQL : ajouter la table dans `TABLES_CONFIG` et relancer `sync_to_mysql.py`.

## Orchestration & optimisation
- **Apache Beam + schedule**
  ```bash
  python beam_orchestrator.py --task export_datalake --every-minutes 10
  python beam_orchestrator.py --task kafka_produce --topic transaction_stream --messages 50000 --rate 2000
  # En mode Dataflow : ajouter --runner DataflowRunner et les options (project, region, temp_location...)
  ```
- **Producteur Kafka** : augmenter `--messages` / `--rate` pour tester la montée en charge.

## Résumé des scripts
- `data_lake_config.py` : structure du data lake + configuration streams/tables.
- `export_to_data_lake.py` : export ksqlDB → Parquet (partition date ou version).
- `sync_to_mysql.py` : synchronisation ksqlDB → MySQL avec PK/FK.
- `kafka_consumer_datalake.py` / `kafka_consumer_warehouse.py` : consumers minimalistes.
- `manage_feeds.py` : ajout/archivage/restauration de feeds.
- `data_retention.py` : suppression des partitions/versions anciennes.
- `permissions_manager.py` : gestion des droits dans MySQL.
- `beam_orchestrator.py` : planification toutes les X minutes (Beam + schedule).
- `kafka_producer.py` : génération de messages Kafka configurable.
- `ARCHITECTURE.md` : justification détaillée du design.

## Documentation
- `ARCHITECTURE.md` pour la justification courte.

## Documentation API (extraits)
Tous les endpoints exigent `Authorization: Token <token>` et sont tracés dans `AccessLog` + `security/api_access.log`.

| Endpoint | Description | Paramètres d’entrée | Champs de sortie | Exemple |
| --- | --- | --- | --- | --- |
| `POST /api/auth/token/` | Récupérer un token DRF | Body `username`, `password` (form-data) | `{"token":"..."}` | `curl -X POST http://localhost:8000/api/auth/token/ -d "username=admin&password=***"` |
| `GET /api/rights/` | Lister les droits (staff = global, sinon scope utilisateur) | `?include_inactive=true` optionnel | Liste sérialisée `AccessRight` | `curl -H "Authorization: Token $TOKEN" http://localhost:8000/api/rights/` |
| `GET /api/data/<ressource>/records/` | Lecture paginée (≤10) avec projection & filtres | `page`, `page_size≤10`, `fields`, filtres (`payment_method`, `country`, `status`, `amount_gt/lt/eq`, `customer_rating_gt/lt/eq`) | `{total,page,page_size,records[]}` | `curl -H "Authorization: Token $TOKEN" "http://localhost:8000/api/data/streams/transaction_stream/records/?fields=transaction_id,amount&amount_gt=50"` |
| `GET /api/data/<ressource>/metrics/last5min/` | Montant dépensé et volume sur les 5 dernières minutes | Path `resource_path` | `{"resource":"...", "amount":123.4, "count":7}` | `curl -H "Authorization: Token $TOKEN" http://localhost:8000/api/data/streams/transaction_stream/metrics/last5min/` |
| `GET /api/data/<ressource>/metrics/total-per-user/` | Total dépensé par utilisateur / type | idem | `{"results":[{"user":1,"transaction_type":"approved","total_amount":...},...]}` | idem |
| `GET /api/data/<ressource>/metrics/top-products/?limit=5` | Top X produits achetés | Query `limit` (1-100) | `{"results":[{"product":"SKU123","count":42},...]}` | idem |
| `GET /api/data/<ressource>/version/?version=v2` | Lecture d’une version précise (tables) | Query `version` | `{"resource":"tables/.../version=v2","records":[...]}` | `curl -H "Authorization: Token $TOKEN" http://localhost:8000/api/data/tables/user_transaction_summary/version/?version=v3` |
| `GET /api/audit/access/?resource=streams/...` | Qui a accédé/filtré la ressource (audit) | Query `resource` | `{hits:[{user,method,path,status,created_at},...]}` | idem |
| `GET /api/search/full-text/?text=tx_42&from_date=2025-01-01` | Recherche plein texte + techno recommandée | Query `text`, `from_date` | `{matches:[{resource,record},...],resources_scannées:[...],suggested_engine:"OpenSearch / Elasticsearch"}` | idem |
| `POST /api/rpc/train-model/` | RPC entraînement (stats) | JSON `{"resource_path":"streams/transaction_stream","target_column":"amount","features":["status"]}` | `{"job_id":..., "status":"completed", "metrics":{...}, "artifact_path":"security/models/...json"}` | `curl -X POST -H "Content-Type: application/json" -H "Authorization: Token $TOKEN" -d '{"resource_path":"streams/transaction_stream"}' http://localhost:8000/api/rpc/train-model/` |
| `POST /api/replay/transaction/` | Re-push ciblé via Kafka ou fallback fichier | JSON `{"resource_path":"streams/...","transaction_id":"tx_1","topic":"transaction_stream"}` | `{"job_id":..., "status":"sent|queued", "transport":"kafka|file:...", "check_endpoint":"/api/data/.../records/"}` | idem |
| `POST /api/replay/all/` | Re-push de tout l’historique d’une ressource | JSON `{"resource_path":"tables/product_purchase_counts","topic":"transaction_stream"}` | `{"job_id":..., "status":"sent|partial","sent":X,"total":Y}` | idem |
