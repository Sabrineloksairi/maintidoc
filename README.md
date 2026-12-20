# MaintiDoc

**Assistant documentaire multimodal et agentique pour la maintenance**
Module IA générative multimodale – EMSI 2026 – Pr. Mariam CHERRABI
Équipe **ELFAROUKI-HAFFARI-LOKSAIRI** – version rendue : tag `v0.2-L2` (livrable 2 : RAG multimodal)

| Membre | Rôle principal |
|---|---|
| Abderrahmane ELFAROUKI | Modèles et évaluation (encodeurs, benchmark, jeu de test) |
| Aya HAFFARI | Agent, sécurité et intégration (contrôle d'accès, API, interface, tests) |
| Sabrine LOKSAIRI | Coordination, corpus et données (ingestion, OCR, indexation) |

Le système découpe les 36 documents du corpus (pompes centrifuges et compresseurs d'air), les indexe en
texte et en images dans Qdrant, et retrouve pour une question (avec ou sans photo) les passages et figures
pertinents, **uniquement parmi les documents que l'utilisateur a le droit de consulter**. Depuis la semaine 3,
le modèle vision-langage Qwen2.5-VL rédige une réponse structurée et citée, vérifiée avant affichage (§ 5).

---

## 1. Installation (Windows, sans GPU)

Prérequis : Python **3.10 à 3.12**, Git, Docker Desktop (démarré).

```powershell
git clone https://github.com/Sabrineloksairi/maintidoc.git
cd maintidoc
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1          # si refusé : Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
python -m pip install --upgrade pip
pip install -r requirements.txt       # ~2 Go (PyTorch CPU), 5 à 15 min
copy .env.example .env               # puis remplacer les valeurs « a_definir_localement » par vos mots de passe
docker compose up -d                  # Qdrant :6333, PostgreSQL :5432, MinIO :9000
```

**Tesseract (OCR des pages scannées)** : installer Tesseract 5 pour Windows (UB Mannheim) :
`winget install --id UB-Mannheim.TesseractOCR`, puis vérifier que la langue française est présente :
`& "C:\Program Files\Tesseract-OCR\tesseract.exe" --list-langs` doit afficher `fra`. Sinon, placer
`fra.traineddata` (dépôt `tesseract-ocr/tessdata_fast`) dans un dossier `tessdata\` du projet et
décommenter `TESSDATA_PREFIX` dans `.env`. Sans Tesseract, l'ingestion bascule automatiquement sur RapidOCR.

Linux / macOS : mêmes commandes avec `python3 -m venv .venv && source .venv/bin/activate` et
`sudo apt install tesseract-ocr tesseract-ocr-fra` (ou `brew install tesseract tesseract-lang`).

## 2. Commandes

| Action | Commande |
|---|---|
| Télécharger les modèles (une fois) | `python scripts/telecharger_modeles.py` |
| Ingestion + indexation complètes | `python scripts/ingest.py --corpus corpus/` |
| Essai sur quelques documents | `python scripts/ingest.py --documents manuel_pompe_a photo_panneau_pompe_a` |
| Page de test (recherche) | `streamlit run app/recherche_app.py` |
| API de recherche | `uvicorn src.api:app --reload` puis http://localhost:8000/docs |
| Tests du contrôle d'accès | `pytest tests/ -v` (aucun modèle requis : Qdrant en mémoire, embeddings factices) |
| Évaluation (20 questions, Recall@5, MRR@10) | `python scripts/evaluer_recherche.py` |
| Benchmark OCR | `python scripts/benchmark_ocr.py` |
| Benchmark encodeurs texte-image | `python scripts/benchmark_encodeurs.py` |
| Contrôle de l'inventaire | `python outils/verifier_inventaire.py` |

Exemple d'appel de l'API (identification simplifiée par l'en-tête `X-Utilisateur`) :

```powershell
curl.exe -X POST http://localhost:8000/search -H "X-Utilisateur: tech_pompes" `
  -F "question=Que signifie le voyant orange ?" -F "mode=texte_images" -F "photo=@eval/photos/q01.jpg"
```

Utilisateurs fictifs (`config/utilisateurs.yaml`) : `tech_pompes`, `tech_compresseurs`, `responsable`.

## 3. Modèles et outils

| Composant | Outil retenu | Version / modèle | Licence |
|---|---|---|---|
| Extraction PDF | PyMuPDF | 1.24.14 | AGPL-3.0 |
| OCR pages scannées | Tesseract (benchmark : 93 % de mots corrects contre 32 % pour RapidOCR) | Tesseract 5, langue `fra` | Apache 2.0 |
| OCR texte sur photos | RapidOCR (benchmark : 9/9 textes clés contre 7/9) | rapidocr-onnxruntime 1.2.3 | Apache 2.0 |
| Embeddings texte | BGE-M3 (imposé) | `BAAI/bge-m3`, 1024 dim., `max_seq_length` 512 | MIT |
| Encodeur texte-image | OpenCLIP XLM-RoBERTa (benchmark : 15/20 requêtes visuelles contre 12/20) | `xlm-roberta-base-ViT-B-32` / `laion5b_s13b_b90k`, 512 dim. | MIT |
| Base vectorielle | Qdrant (imposé) | serveur v1.12.5 (Docker), client 1.12.1 | Apache 2.0 |
| Métadonnées | PostgreSQL (imposé) | 16 (Docker `postgres:16-alpine`), psycopg 3.2.3 | PostgreSQL License |
| Fichiers originaux | MinIO (imposé) | image `cgr.dev/chainguard/minio` (les images officielles ont été retirées fin 2025), client minio 7.2.10 | AGPL-3.0 |
| API / interface | FastAPI / Streamlit (imposés) | 0.115.5 / 1.40.2 | MIT / Apache 2.0 |

Matériel de référence : ordinateur portable Windows 11, processeur 12 cœurs, **sans GPU** (tout sur CPU).
Temps mesurés : extraction + OCR des 36 documents en ~25 s (209 éléments) ; chargement des modèles
30 à 70 s ; index texte BGE-M3 (199 éléments) 2 min 30 à 4 min ; index images OpenCLIP (40 éléments) 4 s ;
total ≈ 4 min 30 à 5 min. Premier lancement : ~3,5 Go de modèles à télécharger
(`python scripts/telecharger_modeles.py`, reprise automatique en cas de coupure).

`scripts/ingest.py` enregistre le registre des documents et des éléments dans **PostgreSQL** (tables
`documents`, `elements`), envoie les figures, tableaux, pages et photos dans **MinIO** (bucket `maintidoc`),
puis indexe dans **Qdrant**, qui garde une copie des métadonnées en charge utile pour filtrer avant la
recherche. Sans `POSTGRES_DSN` / `MINIO_ENDPOINT` (tests automatiques), ces deux étapes sont ignorées et les
images sont lues dans `data/`.

## 4. Fonctionnement

- **Ingestion** (`src/ingestion`) : texte, tableaux (Markdown) et figures (PNG) extraits par PyMuPDF ;
  OCR des 3 PDF scannés ; découpage par page puis par paragraphes (~900 caractères, chevauchement 150) ;
  métadonnées reprises de `corpus/inventaire.csv` ; chaque figure garde un lien vers l'image de sa page.
- **Indexation** (`src/indexation`) : collection `maintidoc_texte` (BGE-M3) et `maintidoc_images` (CLIP),
  métadonnées en charge utile, index sur `groupes_acces`, `document_id`, `type_element`, `famille`.
- **Recherche** (`src/recherche`) : texte → index texte ; texte → images ; photo → images ; texte lu sur la
  photo ajouté à la question ; fusion RRF (k = 60) ; 5 meilleurs résultats avec document, page, type, extrait.
- **Accès** (`src/acces`) : filtre Qdrant sur les groupes de l'utilisateur à chaque requête (avant la
  recherche) ; ouverture des images et pages vérifiée élément par élément (HTTP 403 sinon).

## 5. Semaine 3 : réponse sourcée par le modèle vision-langage

**Chaîne** (`src/generation`) : contrôle de l'utilisateur → refus immédiat d'une demande dangereuse →
recherche filtrée (L2) → aucune source = `insufficient_sources` sans appel au modèle → analyse de la photo
(`prompts/visual_analysis_v1.yaml`) → réponse JSON (`prompts/answer_v1.yaml`) validée par Pydantic
(`ReponseMaintiDoc`, une nouvelle tentative si invalide) → vérification → journal de métadonnées.

**Vérification** (`src/generation/verification.py`) : citations limitées aux sources réellement retrouvées pour
l'utilisateur ; chaque valeur technique (P-12, 35 N·m, 4 000 h…) doit figurer dans une source citée, sinon
elle est signalée ; liens, adresses et actions proposées supprimés (défense contre l'injection) ; une
réponse sans citation valide devient `insufficient_sources`. Vérification facultative par le modèle
(`prompts/evidence_check_v1.yaml`, `MAINTIDOC_VLM_VERIFICATION_LLM=1`).

**Garde-fous déterministes** (`src/generation/gardes.py`, ajoutés après l'évaluation) : photo floue
(variance du laplacien < `MAINTIDOC_SEUIL_NETTETE`) → pas d'identification, clarification demandée ;
question qui nomme un équipement (`POMPE-C-03`, `AT-37`…, `config/equipements.yaml`) → seules les sources de
cet équipement (d'après l'inventaire) sont transmises au modèle, aucune source = `insufficient_sources` sans
appel ; les codes de la réponse doivent figurer dans ces sources, sinon une relance ciblée puis abstention. Prompt de réponse
versionné : `answer_v1` (initial) et `answer_v2` (règles précisées), choisi par `MAINTIDOC_PROMPT_REPONSE`.

**Budgets appliqués par le code** : 6 appels au modèle, 60 s (240 s sur CPU), taille et nombre d'images,
nombre et longueur des extraits.

**Modèle** : Qwen2.5-VL servi par une API compatible OpenAI ; changer de modèle = changer `.env`.

| Profil | Où | Modèle | Usage |
|---|---|---|---|
| A | PC, CPU, Ollama | `qwen2.5vl:3b` → `maintidoc-vlm-3b` (`ollama/Modelfile_3b`) | développement, démo |
| B | Colab, GPU T4 | `qwen2.5vl:7b` → `maintidoc-vlm-7b` (`notebooks/colab_vlm_qwen7b.ipynb`) | évaluation finale |

```powershell
# Profil A (une seule fois) : installer Ollama depuis https://ollama.com/download puis
ollama pull qwen2.5vl:3b
ollama create maintidoc-vlm-3b -f ollama/Modelfile_3b
# Interface et API
streamlit run app/assistant_app.py
uvicorn src.api:app            # POST /ask  (en-tête X-Utilisateur)
# Évaluation des réponses sur les 20 questions
python scripts/evaluer_generation.py --etiquette qwen2.5vl-3b-local
```

## 6. Semaine 4 : agent LangGraph, serveur MCP et validation humaine

**Serveur MCP** (`src/mcp_maintenance/`, transport stdio, service de démonstration SQLite initialisé depuis
`config/maintenance_demo.yaml`, données fictives) : `get_equipment_history(equipment_id)`,
`get_open_tickets(equipment_id)`, `create_ticket(equipment_id, title, description, approval_token)`.
Le client lance une session par utilisateur avec un jeton signé (HMAC) ; le serveur revérifie l'identité et
les droits sur la famille d'équipement **à chaque appel** et ne renvoie le nom des intervenants qu'aux
responsables. `create_ticket` exige un **jeton d'approbation lié à l'utilisateur et au contenu exact**
(toute modification impose une nouvelle validation) et applique une **clé d'idempotence** (pas de doublon).

**Workflow LangGraph** (`src/agent/graphe.py`) : accès → analyse (équipement, intention) → historique MCP si
utile → réponse sourcée (semaine 3, l'historique devient une source citable) → brouillon de ticket
(`prompts/ticket_draft_v1.yaml`, chaîne LangChain) → **interruption pour validation humaine** → création via
MCP. Budgets : 3 appels MCP, 6 appels au modèle, 3 tours d'édition.

```powershell
streamlit run app/agent_app.py          # interface agent (approbation du ticket)
uvicorn src.api:app                     # POST /agent/demande, POST /agent/approbation
python -m src.mcp_maintenance.serveur   # serveur MCP seul (inspection)
```

## 7. Semaine 5 : adaptation du reranker et tests d'injection

**Reranker** (`src/recherche/reranker.py`) : cross-encoder multilingue `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1`
(118 M de paramètres, entraînable sur CPU). Il reclasse les 20 premiers candidats fusionnés (texte, légendes,
OCR) ; il ne fait que réordonner des résultats déjà filtrés par groupes d'accès. Réglage
`MAINTIDOC_RERANKER` : `aucun` | `origine` | `adapte`.

**Jeu de données** (`scripts/construire_donnees_reranker.py` → `eval/reranker/`) : environ 950 triplets
(question, passage pertinent, négatif difficile) issus des codes d'alarme, des valeurs techniques et des
figures ; négatifs difficiles = même numéro de code ou même symptôme sur un autre équipement, autre version
de procédure. Vérification automatique (le pertinent contient la réponse, le négatif non) et échantillon de
60 exemples à relire (`echantillon_verification.csv`). Séparation par document : test = documents du
compresseur AT-37 (`manuel_comp_b`, `codes_alarme_comp_b`), jamais vus à l'entraînement.

```powershell
python scripts/construire_donnees_reranker.py     # jeu de données (quelques secondes)
python scripts/entrainer_reranker.py --essai      # vérification rapide
python scripts/entrainer_reranker.py              # fine-tuning CPU (~10-20 min) -> models/reranker_adapte/
python scripts/evaluer_reranker.py                # sans / origine / adapté : nDCG@5, MRR@10, Recall@5
```

**Injection** : en plus des documents (note piégée) et des résultats MCP (historique COMP-B-01), le texte lu
par OCR sur une photo est contrôlé : instructions signalées au modèle, sortie nettoyée (liens, actions).

## 8. Semaine 6 : déploiement, sécurité, suivi et documentation

- **Quotas et journal d'accès** (`src/surveillance.py`) : 30 demandes par heure et par utilisateur
  (`MAINTIDOC_QUOTA_HEURE`, HTTP 429 au-delà) ; refus d'accès, utilisateurs inconnus, quotas et
  approbations refusées journalisés dans `data/journal_acces.jsonl` (API et MCP, métadonnées seules).
- **Scénarios de sécurité** (`tests/test_scenarios_securite.py`) : 20 injections (documents, OCR, MCP)
  et 20 scénarios d'accès (recherche, fichiers, API, MCP, jetons falsifiés/expirés/d'un autre utilisateur,
  rejeu, quotas). Résultat : 0 injection réussie, 0 fuite, 0 ticket sans approbation.
- **MLflow** : `python scripts/journaliser_mlflow.py` puis `mlflow ui --backend-store-uri ./mlruns`.
- **Surveillance** : `python scripts/surveiller.py` (latences médiane/p95, statuts, alertes, refus).
- **CI GitHub Actions** (`.github/workflows/ci.yml`) : tests, fichiers interdits, gitleaks, pip-audit.
- **Démo conteneurisée** : `docker compose --profile demo up -d --build` (API :8000, agent :8501 ;
  le VLM reste Ollama sur l'hôte ou Colab).
- **Documentation** : `docs/fiche_limites.md`, `docs/demo/scenario_soutenance.md`, `docs/exploitation.md`
  (versions figées, surveillance, retour arrière).

## 9. Structure du dépôt

```
maintidoc/
├── README.md · requirements.txt · docker-compose.yml · .env.example · .gitignore
├── config/utilisateurs.yaml        utilisateurs fictifs et groupes
├── src/ingestion/ indexation/ recherche/ acces/ · src/api.py · src/config.py
├── src/agent/ · src/mcp_maintenance/   workflow LangGraph ; serveur et client MCP maintenance
├── src/generation/                 schéma Pydantic, prompts, client VLM, contexte, vérification, assistant
├── prompts/                        answer_v1/v2 · visual_analysis_v1 · evidence_check_v1 · ticket_draft_v1
├── app/recherche_app.py · assistant_app.py · agent_app.py   pages Streamlit (L2, S3, agent S4)
├── ollama/ · notebooks/            Modelfile du VLM local, notebook Colab du 7B
├── scripts/ingest.py · evaluer_recherche.py · evaluer_generation.py · *_reranker.py · benchmark_ocr.py · benchmark_encodeurs.py
├── tests/test_acces.py · test_generation.py · test_agent.py · test_scenarios_securite.py · ...
├── src/surveillance.py · scripts/journaliser_mlflow.py · surveiller.py   quotas, journal d'accès, MLflow, suivi
├── Dockerfile · .github/workflows/ci.yml · requirements-ci.txt          démo conteneurisée, intégration continue
├── eval/questions_test.csv · reponses_attendues.csv · photos/ · requetes_visuelles.csv · benchmark_outils.csv · ocr_reference/
├── docs/fiche_limites.md · exploitation.md · demo/scenario_soutenance.md
├── docs/diagrammes/ · docs/veille/ · docs/referentiel_corpus.md · docs/rapport/
├── corpus/                         36 documents, inventaire.csv, prompts_corpus.md
└── outils/verifier_inventaire.py
```

Utilisateurs, équipements, tickets et historiques sont **fictifs**. Aucun secret n'est versionné
(`.env` est ignoré par Git).
