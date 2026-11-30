# C2 — Graphiti & FalkorDB (mémoire factuelle)

**Plan unitaire · Mertita**

|  |  |
| :---- | :---- |
| Plan principal | [`IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md) §3 (C2) |
| Spec (par titre) | §2.1 Graphiti · §4 Les deux mémoires · §5 Routeur (attribution des modèles) · §12 Risques |
| Phases | P0 infra (◐) · **P1 livré (●)** · P2-P5 (○) · P6 (◐) |
| Dépend de | C6 (fiche résolue, table `episodes`), module d'embeddings partagé (C3, livré en P1) |
| Fournit à | C1 (`search_facts`, `explore`, stats), C4 (recherche, gabarits Cypher), C5 (invalidation), C7 (purge, audit) |

---

## 1. Rôle et périmètre

C2 encapsule **toute** interaction avec Graphiti et FalkorDB derrière une façade unique, `GraphMemory`. Aucun autre module n'importe `graphiti_core` ni n'envoie de requête à FalkorDB.

Responsabilités :

- initialisation de Graphiti (pilote FalkorDB, client LLM d'extraction, embedder local, re-ranker local) ;
- **ontologie** Pydantic (types d'entités et de relations) ;
- écriture d'épisodes et rattachement épisode ↔ `doc_id` ;
- recherche de faits (hybride native Graphiti), exploration d'entité, historique ;
- invalidation manuelle d'un fait, retrait/purge d'épisodes ;
- **gabarits Cypher en lecture seule** pour le niveau 3 ;
- mesure des tokens d'extraction (coût par page, P6).

Invariant (plan §2) : Graphiti est une **bibliothèque** dans le Gateway, jamais un serveur MCP séparé. Le serveur MCP officiel de Graphiti n'est pas utilisé.

---

## 2. Arborescence

```
gateway/app/memory/
├─ graphiti_client.py    # GraphMemory — façade unique
├─ ontology.py           # ENTITY_TYPES, EDGE_TYPES, EDGE_TYPE_MAP
├─ llm_factory.py        # clients LLM par rôle (Anthropic, OpenAI-compatible/OpenRouter) + comptage
├─ reranker_local.py     # client cross-encoder pour Graphiti (bge-reranker-v2-m3)
├─ cypher_templates.py   # gabarits paramétrés, exécutés en lecture seule
├─ embeddings.py         # (propriété C3) bge-m3 partagé — Graphiti l'utilise via un adaptateur
└─ types.py              # MemoryHit, FactView, EntityView, EpisodeResult (partagés)
```

---

## 3. Spike de verrouillage (première tâche de P1, ½ à 1 jour)

Graphiti évolue vite. Avant d'écrire la façade, épingler une version et vérifier **sur cette version** :

| # | Point à vérifier | Pourquoi |
| :---- | :---- | :---- |
| S1 | Pilote FalkorDB (`FalkorDriver`) et création des index/contraintes | Base retenue |
| S2 | Types d'entités/relations personnalisés supportés avec FalkorDB | Ontologie |
| S3 | Injection d'un **embedder personnalisé** (local) et d'un **cross-encoder** local | Sans cela, Graphiti retombe sur des clients OpenAI par défaut et échoue sans clé |
| S4 | Champs disponibles sur un épisode (`name`, `source_description`, `reference_time`, `group_id`…) — **existe-t-il un champ de métadonnées libre ?** | Stockage de la provenance (§A8 des points à arbitrer) |
| S5 | Invalidation automatique des faits contradictoires : champs `valid_at`, `invalid_at`, `expired_at` | Critère P1 |
| S6 | `remove_episode` : que deviennent les arêtes/nœuds partagés avec d'autres épisodes ? | Purge (C5/C7) |
| S7 | Filtres de recherche (dates, `group_ids`) et scores renvoyés par la recherche | C4 (fusion, confiance) |
| S8 | `add_episode_bulk` : saute-t-il l'invalidation ? | Ne pas l'utiliser si oui |
| S9 | Possibilité d'instructions d'extraction personnalisées | Multilinguisme, listes fermées |

Livrable : `plans/notes/spike-graphiti.md` (versions, réponses S1-S9, extraits de code qui fonctionnent). Toute réponse négative remonte en point à arbitrer.

---

## 4. Initialisation

Esquisse (noms à confirmer au spike) :

```python
driver = FalkorDriver(host=cfg.falkordb_host, port=cfg.falkordb_port, database=cfg.graph.database)
graphiti = Graphiti(
    graph_driver=driver,
    llm_client=llm_factory.extraction_client(),     # Claude Sonnet par défaut (spec §5)
    embedder=GraphitiEmbedderAdapter(embeddings),   # bge-m3 local, partagé avec Qdrant
    cross_encoder=LocalCrossEncoder(reranker),      # bge-reranker-v2-m3 local
)
await graphiti.build_indices_and_constraints()
```

**Même modèle d'embeddings que Qdrant** (bge-m3) : condition pour que la déduplication fait ↔ chunk de C4 compare des vecteurs comparables.

---

## 5. Ontologie (`ontology.py`)

Principes :

- peu de types, bien décrits : la `docstring` et les `description` de champs sont lues par le LLM d'extraction ;
- attributs **tous optionnels** (un fait partiel vaut mieux qu'un rejet) ;
- noms d'attributs évitant les champs réservés de Graphiti (`uuid`, `name`, `group_id`, `labels`, `created_at`, `summary`, `attributes`, `name_embedding`…) ;
- consigne explicite : **conserver le nom d'origine** de l'entité, sans traduire ni translittérer.

Version 1 (pilote agence) :

| Type d'entité | Description | Attributs |
| :---- | :---- | :---- |
| `Personne` | Personne physique (interne ou côté client) | `role`, `organisation` |
| `Client` | Organisation cliente | `secteur` |
| `Projet` | Mission menée pour un client | `statut` (en cours/livré/suspendu/abandonné) |
| `Livrable` | Production remise au client | `type_livrable`, `version` |
| `Decision` | Choix acté | `portee` |
| `Preference` | Préférence exprimée par une personne ou un client | — |
| `Sujet` | Concept, thème, technologie | — |

| Type de relation | Paires autorisées (extrait de `EDGE_TYPE_MAP`) |
| :---- | :---- |
| `TravaillePour` | (Personne, Client) |
| `ContactDe` | (Personne, Projet), (Personne, Client) |
| `ProjetDe` | (Projet, Client) |
| `ADecide` / `AValide` | (Personne, Decision), (Client, Decision) |
| `Concerne` | (Decision, Projet), (Livrable, Projet) |
| `Livre` | (Projet, Livrable) |
| `Prefere` | (Personne, Preference), (Client, Preference) |
| `Traite` | (Projet, Sujet), (Livrable, Sujet) |

L'ontologie est versionnée (`ONTOLOGY_VERSION`). Une évolution ne réécrit pas le graphe existant ; elle s'applique aux ingestions suivantes et se note dans le journal du plan.

---

## 6. Partitionnement : `group_id`

Décision à prendre au début de P1 (détail en §A10 des points à arbitrer). Recommandation pilote :

- `group_id` = slug du client (`client:acme`), plus `interne` pour ce qui ne relève d'aucun client ;
- la recherche passe `group_ids` dérivés des filtres ; sans filtre client → tous les groupes autorisés ;
- conséquence assumée : une personne active chez deux clients existe en deux nœuds ; le niveau 3 traverse les groupes explicitement.

---

## 7. Écriture d'épisodes

```python
async def add_episode(
    self, *, fiche: ResolvedFiche, part: int, body: str,
    source: EpisodeSource, reference_time: datetime, provenance: Provenance,
) -> EpisodeResult: ...
```

- Accepte **uniquement** une `ResolvedFiche` (garantie structurelle C6).
- `name = f"{doc_id}@v{version}#{part:03d}"` — rattachement lisible même sans SQLite.
- `source_description` = provenance compacte : `mertita|doc=<doc_id>|author=<a>|channel=<c>|decision=<d>`.
- `reference_time` = `date_document` (documents) ou horodatage d'écriture (notes) → base de la bi-temporalité.
- `source` : texte par défaut ; « message » pour les emails et transcriptions (format `Interlocuteur : texte`) ; JSON pour les saisies structurées.
- **Bloc de contexte en tête d'épisode** (indépendant de la version de Graphiti) : client, projet, type, date et entités connues (listes fermées C6, `entities` de `memory_store`). Il oriente l'extraction et limite les doublons d'entités FR/AR/EN.
- Après succès : ligne dans la table `episodes` (C6) avec `episode_uuid`, `doc_id`, `version`, `part`, nombre d'arêtes créées.
- **Idempotence** : si `(doc_id, version, part)` existe déjà dans `episodes`, ne pas réécrire.
- **Séquentialité** : les épisodes d'un même `group_id` s'ingèrent l'un après l'autre (Graphiti s'appuie sur les épisodes précédents pour résoudre les entités ; le parallélisme dans un groupe dégrade la déduplication). Parallélisme possible entre groupes.

### Découpage des documents en épisodes (P2)

Un document long n'est pas un seul épisode. Il est découpé par **sections** (unités plus grandes que les chunks Qdrant), plafonnées à `graph.episode_max_tokens` (2 000). Pour un compte rendu, les sections *décisions* et *actions* passent en premier.

---

## 8. Recherche de faits

```python
async def search_facts(self, query: str, *, filters: SearchFilters | None,
                       k: int, include_history: bool = False) -> list[MemoryHit]: ...
```

- Recherche hybride native (vecteur + BM25 + graphe), **sans appel LLM** à la requête.
- Filtre temporel : par défaut, faits valides aujourd'hui (`invalid_at` nul ou futur). `include_history=True` pour l'historique (test P1 : l'ancien fait reste interrogeable).
- Filtres `date_from/date_to` appliqués sur `valid_at` si la version le permet (S7), sinon en post-filtre.
- Mapping vers `MemoryHit` : `content = edge.fact`, `valid_from/valid_until`, `embedding` (pour la dédup C4), `episodes` → provenance résolue **par lot** dans SQLite (une requête pour tous les résultats).
- Score : score du re-ranker si exposé (S7), sinon score dérivé du rang (`1/(1+rang)`), signalé comme tel à C4.

---

## 9. Exploration d'entité

```python
async def explore(self, name: str, depth: int = 1) -> EntityView: ...
```

1. Recherche de nœud par nom (hybride) ; si les deux premiers candidats sont proches (`graph.explore_ambiguity_margin`), renvoyer `alternatives` sans choisir.
2. Résumé évolutif du nœud (Graphiti) en tête — il remplace la liste exhaustive des faits (spec §9).
3. Faits directs (gabarit `facts_of_entity`) puis voisins à profondeur 1 ou 2 (gabarit `neighbors`), triés par fraîcheur et degré.
4. Le budget de C1 tronque.

---

## 10. Invalidation, retrait, purge

| Opération | Mécanisme | Appelée par |
| :---- | :---- | :---- |
| Invalidation automatique | Graphiti, à l'ingestion d'un fait contradictoire | — |
| Invalidation manuelle d'un fait | Écriture `invalid_at = expired_at = now` sur l'arête (requête à confirmer au spike S5) | C5 (`invalidate_fact`) |
| Retrait d'un document | Invalidation des arêtes dont **toutes** les sources sont des épisodes de ce document ; arêtes multi-sources : rien à invalider, seule la source disparaît du rendu | C5/C7 |
| Purge définitive | `remove_episode` pour chaque épisode du document ; vérification des nœuds orphelins (S6) | C7 |

Toute opération écrit une ligne d'`audit_log` (C6).

---

## 11. Gabarits Cypher en lecture seule (P4)

Pas de Cypher libre généré par le LLM du niveau 3 : uniquement des gabarits paramétrés, exécutés via `GRAPH.RO_QUERY` (lecture seule côté FalkorDB).

| Gabarit | Paramètres | Usage |
| :---- | :---- | :---- |
| `facts_of_entity` | `entity_uuid`, `limit`, `include_history` | Exploration, L3 |
| `neighbors` | `entity_uuid`, `depth ≤ 2`, `limit` | Exploration, L3 |
| `facts_between` | `entity_a`, `entity_b`, `include_history` | Multi-sauts (« lien entre X et Y ») |
| `facts_in_window` | `entity_uuid`, `from`, `to` | Comparaison temporelle |
| `entity_timeline` | `entity_uuid` | « Qu'est-ce qui a changé pour X ? » |
| `decisions_of` | `client_or_project_uuid`, `from?`, `to?` | Synthèses transversales |

Chaque gabarit a un test sur un graphe de fixture et un plafond de résultats.

---

## 12. Clients LLM (`llm_factory.py`)

- Rôle `extraction` : Claude Sonnet (spec §5) via le client Anthropic de Graphiti.
- Variantes pour l'A/B P6 : DeepSeek V4 Flash / V4 Pro via un client compatible OpenAI pointé sur OpenRouter.
- Chaque client est enveloppé pour alimenter `LLMCallCounter` (tokens entrée/sortie par rôle) → **coût d'extraction par page** = tokens d'extraction ÷ pages du corpus pilote.
- Identifiants de modèles en configuration uniquement.

---

## 13. Configuration — clés portées par C2

```python
class GraphCfg(BaseModel):
    database: str = "mertita"
    extraction_model: str = "<id Sonnet>"
    extraction_provider: Literal["anthropic", "openrouter"] = "anthropic"
    episode_max_tokens: int = 2000
    search_k: int = 20
    explore_default_depth: int = 1
    explore_max_depth: int = 2
    explore_ambiguity_margin: float = 0.05
    default_group: str = "interne"
    cypher_result_limit: int = 50
```

---

## 14. Sous-tâches par phase

### P0 — Socle (◐)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C2.1 | Conteneur FalkorDB, connexion depuis le Gateway, `PING` dans `memory_status` | FalkorDB arrêté → `down` |

### P1 — Mémoire factuelle (●)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C2.2 | Spike de verrouillage §3 | Note S1-S9 rédigée, version épinglée |
| C2.3 | Adaptateur embedder + cross-encoder locaux | Aucun appel réseau à l'embedding (test hors ligne) |
| C2.4 | `GraphMemory.start()` + index | Démarrage idempotent |
| C2.5 | Ontologie v1 | Extraction sur 10 phrases de fixture → types attendus |
| C2.6 | `add_episode` + lien `episodes` (C6) + idempotence | Rejouer la même écriture → un seul épisode |
| C2.7 | `search_facts` + provenance par lot | Fait retrouvé après redémarrage complet |
| C2.8 | `explore` | Nom ambigu → alternatives |
| C2.9 | Invalidation auto vérifiée + historique | Fait contradictoire → ancien invalidé, toujours interrogeable |
| C2.10 | Comptage des tokens d'extraction | Ligne de coût par épisode |

### P2 — Documentaire (○)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C2.11 | Épisodes de documents par sections + bloc de contexte + `reference_time` | Question factuelle sur un PDF → fait avec `doc_id` du PDF |
| C2.12 | Sources par type (email = message, CR = décisions d'abord) — coordination C3 | Décision d'un CR retrouvée comme fait daté |

### P4 — Agentique (○)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C2.13 | Gabarits Cypher §11 en `RO_QUERY` | Tentative d'écriture via gabarit → refusée |

### P5 — Interface (○)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C2.14 | Retrait / purge définitive ; correction (invalider + nouvel épisode) | Purge → aucune arête ni épisode du document |

### P6 — Calibrage (◐)

| ID | Tâche |
| :---- | :---- |
| C2.15 | **A/B extraction** Sonnet vs V4 Flash vs V4 Pro sur le corpus pilote : précision des faits (échantillon annoté), doublons d'entités, taux d'erreurs de sortie structurée, coût/page |
| C2.16 | Audit qualité : candidats doublons (similarité des noms + même type), fusion manuelle depuis `/admin` |

---

## 15. Tests

- **Fixtures** : petit corpus FR/AR/EN (10 épisodes) avec faits attendus annotés.
- **Unitaires** : mapping arête → `MemoryHit`, gabarits Cypher (paramètres, plafonds), format de `name` et `source_description`.
- **Intégration** (FalkorDB de test, LLM réel derrière un marqueur `@pytest.mark.llm` pour ne pas tourner à chaque commit) : écriture → relecture ; contradiction → invalidation ; purge → plus de trace.
- **Hors ligne** : sans clé Anthropic, la recherche fonctionne (aucun LLM à la requête).

## 16. Risques

| Risque | Mitigation |
| :---- | :---- |
| Graphe pollué (doublons, faits erronés) | Ontologie stricte, bloc de contexte, Sonnet à l'extraction, audit `/admin`, A/B P6 |
| Doublons FR/AR/EN (« Société X » / « شركة X ») | Consigne « nom d'origine », listes fermées injectées, fusion manuelle |
| Rupture d'API Graphiti | Façade unique, version épinglée, spike documenté |
| Provenance sans champ de métadonnées libre | SQLite = source de vérité + `source_description` compacte (§A8) |
| Coût d'extraction | Comptage dès P1, mesure par page avant toute ingestion massive |

## 17. Definition of Done

- [ ] Aucun import de `graphiti_core` hors de `app/memory/`.
- [ ] Toute écriture exige une `ResolvedFiche` ; tout épisode est lié à un `doc_id` dans SQLite.
- [ ] Recherche sans appel LLM, vérifiée par `LLMCallCounter`.
- [ ] Critère de sortie P1 démontré (avec C1, C5, C6).
