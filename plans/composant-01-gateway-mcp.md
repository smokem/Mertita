# C1 — Gateway & MCP

**Plan unitaire · Mertita**

|  |  |
| :---- | :---- |
| Plan principal | [`IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md) §3 (C1) |
| Spec (par titre) | §3 Architecture cible · §6 Spécification des outils MCP · §9 Gestion du contexte et budget · §10 Stack et déploiement |
| Phases | P0 squelette (◐) · **P1 livré (●)** · P2-P3 (◐) · P4 (○) · P6 (◐) |
| Dépend de | C2 (`GraphMemory`), C3 (`DocumentMemory`), C4 (`MemoryRouter`), C5 (politique de provenance), C6 (SQLite) |
| Fournit à | Tous : `config.py`, conteneur de services, journal des requêtes, compteur d'appels LLM |

> Les numéros de section de la spec cités dans le plan principal ne correspondent pas à la spec jointe (v1.0). Ce plan cite les sections **par titre**. Voir [`00-points-a-arbitrer.md`](00-points-a-arbitrer.md) §A11.

---

## 1. Rôle et périmètre

Le Gateway est **le seul processus exposé**. Il porte :

- l'application FastAPI, son cycle de vie et l'initialisation des clients (Graphiti, Qdrant, SQLite, modèles locaux) ;
- le montage MCP en **HTTP streamable** et l'authentification Bearer ;
- les **contrats d'entrée/sortie** des 4 outils MCP et leurs descriptions (ce que Claude lit pour décider d'appeler la mémoire) ;
- le **budget de contexte** (troncature par pertinence, jamais au milieu d'un fait) et le formatage des résultats avec provenance ;
- `memory_status` ;
- `config.py` (toutes les valeurs chiffrées) et l'observabilité (journal des requêtes, compteur d'appels LLM, coût estimé).

Hors périmètre de C1 — appelé, pas implémenté ici :

- choix de stratégie, fusion, re-ranking, signaux de confiance → **C4** ;
- validation de provenance et chemin d'écriture → **C5** (via le pipeline unique) ;
- fiches et SQLite → **C6** ; ingestion documentaire → **C3** ; graphe → **C2** ; `/admin` → **C7**.

Règle : un handler d'outil MCP ne contient **aucune logique métier**. Il valide l'entrée, appelle un service, applique le budget, formate. Tout ce qui écrit passe par `WritePipeline` (C5/C6), le même que `/admin`.

---

## 2. Arborescence du module

```
gateway/
├─ Dockerfile
├─ pyproject.toml            # dépendances épinglées
├─ uv.lock                   # lockfile (uv recommandé ; pip-tools acceptable)
└─ app/
   ├─ main.py                # create_app(), lifespan, montage /mcp, /health, /admin
   ├─ config.py              # Settings (pydantic-settings) — seule source des seuils
   ├─ deps.py                # Services : conteneur des clients, start()/close()
   ├─ security.py            # BearerAuthMiddleware (ASGI pur)
   ├─ observability.py       # logs JSON, request_id, LLMCallCounter, query_log
   ├─ mcp/
   │  ├─ server.py           # FastMCP("mertita"), enregistrement des outils
   │  ├─ schemas.py          # Pydantic I/O des 4 outils
   │  ├─ descriptions.py     # textes des outils (FR), versionnés
   │  ├─ tools_search.py
   │  ├─ tools_store.py
   │  ├─ tools_explore.py
   │  └─ tools_status.py
   └─ router/
      └─ budget.py           # ContextBudget — propriété C1, logé dans router/ (§7 du plan)
```

---

## 3. Contrats des outils (`mcp/schemas.py`)

Reprise fidèle de la spec §6, avec les bornes rendues explicites.

```python
from datetime import date, datetime
from typing import Literal
from pydantic import BaseModel, Field

Strategy = Literal["L1-facts", "L1-docs", "L2-hybrid", "L3-agentic"]

class SearchFilters(BaseModel):
    client: str | None = None
    project: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    doc_type: str | None = None           # extension : utilisé par C3, optionnel

class MemorySearchInput(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    mode: Literal["auto", "facts", "documents", "deep"] = "auto"
    filters: SearchFilters | None = None
    max_tokens: int = Field(default=1500, ge=100, le=4000)   # bornes depuis config

class ProvenanceView(BaseModel):
    origin_doc: str | None                # titre lisible du document source
    doc_id: str | None
    author: Literal["claude", "user", "ingestion"]
    date: datetime

class ResultItem(BaseModel):
    content: str
    source_type: Literal["fact", "chunk"]
    score: float                          # score final normalisé 0-1
    provenance: ProvenanceView
    valid_from: datetime | None = None    # faits uniquement
    valid_until: datetime | None = None
    corroborated_by: list[str] = []       # doc_id d'autres sources (dédup C4)

class MemorySearchOutput(BaseModel):
    results: list[ResultItem]
    confidence: Literal["high", "medium", "low"]
    strategy_used: Strategy
    synthesis: str | None = None          # L3 uniquement — voir points à arbitrer §A9
    tokens_used: int
    truncated: bool
    notice: str | None = None             # ex. « 4 résultats omis (budget) »

class MemoryStoreInput(BaseModel):
    content: str = Field(min_length=1, max_length=8000)
    kind: Literal["fact", "note", "decision", "preference"] = "fact"
    context: str | None = None            # obligatoire si author=claude (C5)
    entities: list[str] = []
    author: Literal["claude", "user"] = "claude"

class MemoryStoreOutput(BaseModel):
    episode_id: str | None
    doc_id: str
    extracted_facts_count: int | None
    status: Literal["stored", "queued", "rejected"]
    message: str | None = None

class MemoryExploreInput(BaseModel):
    entity: str = Field(min_length=1, max_length=200)
    depth: int = Field(default=1, ge=1, le=2)

class MemoryExploreOutput(BaseModel):
    matched_name: str | None
    summary: str | None
    facts: list[ResultItem]
    neighbors: list[dict]                 # {name, relation, summary_excerpt}
    alternatives: list[str] = []          # si le nom est ambigu
    tokens_used: int

class ServiceHealth(BaseModel):
    state: Literal["ok", "degraded", "down"]
    latency_ms: int | None
    error: str | None = None

class MemoryStatusOutput(BaseModel):
    services: dict[str, ServiceHealth]    # falkordb, qdrant, sqlite, models
    volumes: dict[str, int | None]        # entities, facts, documents, chunks
    last_ingestions: list[dict]           # {doc_id, title, status, at}
    version: str
```

Notes de conception :

- `channel`, `decision`, `timestamp` **ne sont pas des paramètres** : le Gateway les fixe côté serveur (C5). Un client ne peut pas les forger.
- `memory_store` est **synchrone avec plafond** : si l'extraction Graphiti dépasse `store.sync_timeout_s`, l'épisode continue en file et la réponse revient en `status: "queued"` avec `extracted_facts_count: null`.
- Les descriptions d'outils (`descriptions.py`) sont rédigées en français, courtes, avec **quand appeler** et **quand ne pas appeler**. Elles sont versionnées : toute modification se teste sur le jeu de requêtes (une description change le comportement d'appel de Claude).

---

## 4. Montage MCP et cycle de vie (`main.py`, `mcp/server.py`)

Esquisse — **à valider contre la version épinglée du SDK MCP Python** (l'API de `FastMCP` évolue) :

```python
# mcp/server.py
from mcp.server.fastmcp import FastMCP
mcp = FastMCP("mertita", stateless_http=True, json_response=True)
mcp.settings.streamable_http_path = "/"      # évite le double préfixe /mcp/mcp

# main.py
@asynccontextmanager
async def lifespan(app: FastAPI):
    services = await Services.start(settings)  # Graphiti, Qdrant, SQLite, modèles
    set_services(services)                     # accès depuis les handlers d'outils
    async with mcp.session_manager.run():
        yield
    await services.close()

def create_app() -> FastAPI:
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_middleware(BearerAuthMiddleware, protected_prefixes=("/mcp",))
    app.mount("/mcp", mcp.streamable_http_app())
    app.include_router(health_router)
    app.include_router(admin_router, prefix="/admin")   # C7
    return app
```

Points d'attention :

- **Double préfixe** : `streamable_http_app()` sert par défaut sur `/mcp` ; monté sous `/mcp`, l'URL devient `/mcp/mcp`. Fixer le chemin interne à `/` (ou monter à la racine) et le couvrir par un test.
- **Mode stateless** recommandé (simple derrière un tunnel/proxy). Conséquence : pas d'identifiant de session MCP fiable → `session_id` de provenance souvent nul (accepté par la spec : « si disponible »).
- **Modèles locaux** (embeddings, re-ranker) : chargés au démarrage dans `Services.start()` (pas au premier appel) pour tenir la latence niveau 1 ; `/health` renvoie `starting` tant qu'ils ne sont pas prêts.

---

## 5. Authentification (`security.py`)

- Middleware **ASGI pur** (pas `BaseHTTPMiddleware`, qui peut casser le streaming de réponses).
- `Authorization: Bearer <token>` comparé avec `secrets.compare_digest` à `GATEWAY_AUTH_TOKEN`.
- Absent/incorrect → `401` + `WWW-Authenticate: Bearer`. Jamais de détail sur la cause.
- Périmètre : `/mcp` (jeton), `/admin` (session C7 ouverte par le même jeton ou un jeton admin distinct — voir points à arbitrer §A5). `/health` public mais minimal (`{"status": "ok|starting"}`), sans volumétrie.
- Démarrage refusé si `GATEWAY_AUTH_TOKEN` est vide ou fait moins de 32 caractères.
- Les journaux ne contiennent jamais l'en-tête `Authorization`.

---

## 6. Budget de contexte (`router/budget.py`)

### Estimation des tokens

Pas de tokenizer Claude local. Estimateur enfichable :

- défaut : `tiktoken` (`cl100k_base`) × `budget.estimator_margin` (1,15) — conservateur ;
- calibrage en P6 contre l'endpoint de comptage de tokens d'Anthropic sur un échantillon FR/AR/EN, ajustement de la marge en configuration.

### Algorithme

Entrée : liste classée de `MemoryHit` (déjà fusionnée et dédupliquée par C4), budget `B`.

1. Réserver l'enveloppe (`confidence`, `strategy_used`, provenance par item…) : `budget.envelope_tokens`.
2. Ordonner selon la politique *faits avant chunks* (spec §9) :
   - `mode=documents` → chunks seulement ;
   - sinon, faits d'abord par score décroissant, puis chunks — sauf si C4 a marqué la requête `needs_citation` (citation, « que dit le document… »), auquel cas l'ordre est le score final seul.
3. Glouton : ajouter un item **entier** s'il tient ; sinon le sauter et continuer (un item plus court peut tenir), jusqu'à `budget.max_items`.
4. Un **fait n'est jamais coupé**. Un chunk peut être réduit à un extrait aligné sur des phrases (autour de la phrase la plus pertinente) si `budget.allow_chunk_excerpt` et s'il reste au moins `budget.min_excerpt_tokens`.
5. `truncated=true` et `notice` renseigné si au moins un item a été omis.

Le même composant sert `memory_explore` (résumé d'entité d'abord, puis faits directs, puis voisins).

---

## 7. `memory_status` (`mcp/tools_status.py`)

- Vérifications **en parallèle** (`asyncio.gather`), chacune sous `status.check_timeout_s` (2 s) :
  - FalkorDB : `PING` + comptage entités/faits (requête en lecture seule) ;
  - Qdrant : `get_collection` → `points_count` ;
  - SQLite : comptage des fiches par statut, 5 dernières ingestions ;
  - modèles : chargés oui/non.
- Un service en échec donne `state: "down"` et `volumes[...] = null` ; **l'outil ne lève jamais d'exception** pour un service tiers indisponible (test de fin de P0).
- P2 : ajout du résultat du dernier contrôle d'intégrité (C6).

---

## 8. Observabilité (`observability.py`)

- Logs JSON structurés, `request_id` par appel (propagé en `contextvar`).
- `LLMCallCounter` (contextvar) : chaque client LLM incrémente `{role, model, input_tokens, output_tokens}`. Sert le test P3 « zéro appel LLM de génération aux niveaux 1-2 » et la mesure de coût P6.
- Table `query_log` (base SQLite de C6) :

```sql
CREATE TABLE query_log (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL, request_id TEXT NOT NULL, tool TEXT NOT NULL,
  mode TEXT, strategy TEXT, escalated INTEGER DEFAULT 0,
  confidence TEXT, latency_ms INTEGER, stage_latencies TEXT,   -- JSON
  tokens_returned INTEGER, llm_calls TEXT,                     -- JSON
  cost_estimate_usd REAL, query_hash TEXT, query_text TEXT     -- texte si config.log_query_text
);
```

`query_text` désactivé par défaut (données clients) ; `query_hash` suffit au suivi.

---

## 9. Infrastructure (P0)

Cible : **VPS OVH** `vps-f564aa93.vps.ovh.ca` (6 vCore, 12 Go RAM, 100 Go). Procédure complète, Caddyfile, sécurisation et sauvegardes : [`IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md) §10.

### `docker-compose.yml`

Deux variantes du même fichier :

- **VPS** (référence) : Caddy est le **seul** service qui publie des ports (80/443) ; FalkorDB, Qdrant et le Gateway ne publient rien et communiquent par le réseau Docker interne. Docker contourne `ufw` pour les ports publiés : ne rien publier est la seule protection fiable. Fichier complet dans [`IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md) §10, étape 4.
- **Développement local** (PC) : variante ci-dessous, ports liés à `127.0.0.1`, sans Caddy.

```yaml
services:
  falkordb:
    image: falkordb/falkordb:<tag-épinglé>      # jamais :latest (cf. points à arbitrer §A6)
    ports: ["127.0.0.1:6379:6379"]              # local uniquement — pas de section ports sur le VPS
    volumes: ["./data/falkordb:/data"]
    healthcheck: { test: ["CMD", "redis-cli", "ping"], interval: 10s, timeout: 3s, retries: 5 }
    mem_limit: 1g

  qdrant:
    image: qdrant/qdrant:<tag-épinglé>
    ports: ["127.0.0.1:6333:6333"]
    volumes: ["./data/qdrant:/qdrant/storage"]
    mem_limit: 1g

  gateway:
    build: ./gateway
    ports: ["127.0.0.1:8000:8000"]
    env_file: .env
    environment: ["OMP_NUM_THREADS=4", "TORCH_NUM_THREADS=4"]   # laisse 2 vCore aux bases sur le VPS
    volumes:
      - ./data/gateway:/data                    # SQLite, fichiers bruts
      - ./data/models:/models                   # cache des modèles (HF_HOME)
    depends_on:
      falkordb: { condition: service_healthy }
      qdrant: { condition: service_started }
    mem_limit: 7g                               # bge-m3 + re-ranker fp32 (~4,6 Go) + PyTorch + marge
```

### `Dockerfile`

- Base `python:3.11-slim`, `uv sync --frozen` (échoue si le lockfile est désynchronisé).
- Utilisateur non-root ; `HF_HOME=/models` ; modèles téléchargés au premier démarrage dans le volume (image légère), ou pré-téléchargés par une cible `make models`.
- `uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000` (dans le conteneur ; l'exposition hôte reste sur 127.0.0.1).

### Fichiers de dépôt

- `.env.example` versionné (toutes les variables du plan §6, valeurs vides) ; `.env` et `data/` dans `.gitignore` — **test automatique** en CI.

---

## 10. Connexion des clients Claude

| Client | Méthode | Statut |
| :---- | :---- | :---- |
| Claude Code | `claude mcp add --transport http memoire https://vps-f564aa93.vps.ovh.ca/mcp --header "Authorization: Bearer $GATEWAY_AUTH_TOKEN"` | Client de développement recommandé |
| Claude Desktop | Serveur distant `https://vps-f564aa93.vps.ovh.ca/mcp` ; syntaxe de la spec §10 **à vérifier** contre la version installée ; repli : proxy `mcp-remote` avec en-tête | Critère de sortie P0 |
| claude.ai | URL HTTPS publique désormais disponible (VPS) ; reste à vérifier si le connecteur personnalisé accepte un jeton statique ou exige **OAuth** | À arbitrer (§A5) |

Exposition : Caddy (HTTPS Let's Encrypt sur le nom d'hôte OVH, aucun domaine à acheter) devant le Gateway ; pare-feu limité à 22/80/443. Le tunnel Cloudflare n'est plus nécessaire. Jamais de port de base de données publié.

---

## 11. Configuration (`config.py`) — clés portées par C1

```python
class BudgetCfg(BaseModel):
    default_tokens: int = 1500
    max_tokens: int = 4000
    envelope_tokens: int = 80
    max_items: int = 15
    allow_chunk_excerpt: bool = True
    min_excerpt_tokens: int = 120
    estimator_margin: float = 1.15

class StoreCfg(BaseModel):
    sync_timeout_s: float = 20.0

class StatusCfg(BaseModel):
    check_timeout_s: float = 2.0

class ObservabilityCfg(BaseModel):
    log_query_text: bool = False

class Settings(BaseSettings):
    gateway_auth_token: SecretStr
    falkordb_uri: str
    qdrant_url: str
    anthropic_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None
    voyage_api_key: SecretStr | None = None
    budget: BudgetCfg = BudgetCfg()
    store: StoreCfg = StoreCfg()
    status: StatusCfg = StatusCfg()
    observability: ObservabilityCfg = ObservabilityCfg()
    # + sections des autres composants : graph (C2), docs (C3), router/fusion/confidence/agentic (C4),
    #   provenance (C5), metadata (C6), admin/queue (C7)
```

Les valeurs non secrètes peuvent être surchargées par `config.yaml` (gelé en P6).

---

## 12. Sous-tâches par phase

### P0 — Socle

| ID | Tâche | Livrable | Vérification |
| :---- | :---- | :---- | :---- |
| C1.1 | Dépôt, `pyproject.toml`, `uv.lock`, outillage (ruff, mypy, pytest) | Arborescence §7 du plan | `uv sync --frozen` passe en CI |
| C1.2 | `config.py` + `.env.example` + `.gitignore` | Settings typés | Test : `.env` ignoré ; démarrage refusé sans jeton |
| C1.3 | `docker-compose.yml`, `Dockerfile` | 3 services, volumes `./data/` | `docker compose up` sans erreur, redémarrage conserve les données |
| C1.4 | FastAPI + lifespan + `Services` + `/health` | Squelette | `/health` = `ok` après chargement |
| C1.5 | Montage MCP streamable + `BearerAuthMiddleware` | `/mcp` | Sans jeton → 401 ; mauvais jeton → 401 ; bon jeton → liste des outils |
| C1.6 | `memory_status` réel | Outil MCP | Qdrant arrêté → `qdrant.state = down`, pas d'exception |
| C1.7 | Déploiement VPS (tâches D.1-D.7 du [plan principal](../IMPLEMENTATION_PLAN.md) §10), puis connexion Claude Code et Claude Desktop | Serveur en HTTPS, procédure dans `README` | **Critère P0** : `memory_status` appelé depuis Claude Desktop sur `https://vps-f564aa93.vps.ovh.ca/mcp` |

### P1 — Mémoire factuelle (C1 livré ●)

| ID | Tâche | Livrable | Vérification |
| :---- | :---- | :---- | :---- |
| C1.8 | `schemas.py` + `descriptions.py` des 4 outils | Contrats figés v1 | Tests de validation (bornes, valeurs par défaut) |
| C1.9 | `memory_store` → `WritePipeline.store_note()` (C5/C6/C2) | Outil | Écriture `author=claude` sans `context` → `rejected` + message explicite |
| C1.10 | `memory_search` mode `facts` → `GraphMemory.search_facts()` (C2) | Outil | Résultat avec provenance affichée |
| C1.11 | `memory_explore` → `GraphMemory.explore()` | Outil | Nom ambigu → `alternatives` |
| C1.12 | `ContextBudget` | Module + tests | `max_tokens=200` → aucun fait coupé |
| C1.13 | Formatage provenance (`ProvenanceView`) | Rendu commun | Même rendu pour faits et chunks |
| C1.14 | `query_log` + `LLMCallCounter` | Observabilité | Une ligne par appel d'outil |

### P2 — Documentaire (◐)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C1.15 | `memory_search` mode `documents` + validation des filtres (client/projet dans les listes fermées C6) | Filtre client inconnu → message clair, pas de résultat silencieusement vide |
| C1.16 | `memory_status` : volumétrie documents/chunks + dernier contrôle d'intégrité | Comptes cohérents avec SQLite et Qdrant |

### P3 — Routeur (◐)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C1.17 | Mode `auto` → `MemoryRouter.search()` (C4) ; champs `confidence`, `strategy_used`, `corroborated_by` | Jeu des 30 requêtes |
| C1.18 | Budget appliqué **après** la déduplication C4 | Pas de doublon dans la sortie |

### P4 — Agentique (○)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C1.19 | Notifications de progression MCP pendant L3 (si le client les supporte) ; champ `synthesis` | Progression visible dans Claude Code |
| C1.20 | Délai d'outil côté Gateway > timeout L3 (60 s + marge) | Pas de coupure transport avant le résultat partiel |

### P6 — Calibrage (◐)

| ID | Tâche |
| :---- | :---- |
| C1.21 | Calibrage de l'estimateur de tokens (FR/AR/EN) ; gel de `budget.*` |
| C1.22 | Rapport coût/requête depuis `query_log` |
| C1.23 | A/B des descriptions d'outils (taux d'appel pertinent de la mémoire par Claude) |

---

## 13. Tests

- **Unitaires** : bornes des schémas, budget (fait jamais coupé, extrait de chunk aligné sur phrase, `truncated`), auth (comparaison constante, 401), estimateur.
- **Intégration** (compose de test, données éphémères) : aller-retour MCP complet avec le client Python du SDK ; `memory_status` avec un service arrêté ; redémarrage complet puis relecture d'un fait (critère P1).
- **Contrat** : snapshot JSON du schéma de chaque outil — toute modification casse le test et doit être assumée.
- **Sécurité** : `/health` ne divulgue rien ; aucun port de données exposé hors `127.0.0.1` (test sur `docker compose config`).

## 14. Risques et points ouverts

| Risque | Mitigation |
| :---- | :---- |
| Évolution de l'API du SDK MCP | Version épinglée ; test de contrat ; montées de version sur environnement séparé |
| claude.ai n'accepte pas un jeton Bearer statique | Valider P0 sur Claude Desktop/Code ; décider OAuth ou non (§A5) |
| Streaming cassé par un middleware | ASGI pur ; test d'intégration en streaming |
| Estimation de tokens fausse en arabe | Marge 15 % puis calibrage P6 |
| `memory_store` lent (extraction LLM) | Plafond synchrone → `queued` |
| Port de base publié par erreur sur le VPS (Docker contourne `ufw`) | Aucune section `ports` hors Caddy ; test D.5 depuis l'extérieur |
| Perte du VPS | Sauvegarde nocturne + copie hors VPS + test de restauration (D.6) |

## 15. Definition of Done

- [ ] Les 4 outils répondent avec les contrats §3, testés par snapshot.
- [ ] Aucune valeur chiffrée hors de `config.py`.
- [ ] Aucun handler d'outil n'écrit directement dans un index (revue : seul `WritePipeline` écrit).
- [ ] Critères de sortie P0 et P1 démontrés et notés dans le §8 du plan principal.
