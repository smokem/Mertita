# C6 — Métadonnées & fiche canonique

**Plan unitaire · Mertita**

|  |  |
| :---- | :---- |
| Plan principal | [`IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md) §2 (invariant 2) et §3 (C6) |
| Spec (par titre) | §3 Architecture cible (stockage brut, index dérivés) · §4 (versionnement) · §10 Stack (SQLite) |
| Hors spec jointe | Fiche canonique, `doc_id` clé de jointure, listes fermées : décrits par le plan principal, conçus ici (§A11) |
| Phases | P1 partiel — fiches de notes (◐) · **P2 livré (●)** · P5 (○) · P6 (◐) |
| Dépend de | — (socle de données) |
| Fournit à | Tous : fiches, `doc_id`, stockage brut, `provenance`, `episodes`, `audit_log`, `jobs`, `query_log` |

---

## 1. Rôle et périmètre

C6 porte l'invariant structurant : **rien n'entre dans un index sans fiche canonique résolue**. Le couple *SQLite + fichiers bruts* est la source de vérité ; Qdrant et le graphe sont des dérivés reconstructibles.

- schéma SQLite et migrations ;
- **fiche canonique** : brouillon → résolue → indexée, versions ;
- `doc_id` : identifiant universel de jointure (fiche ↔ fichier ↔ chunks ↔ épisodes ↔ faits) ;
- **listes fermées** (clients, projets) et normalisation des libellés ;
- stockage des fichiers bruts ;
- **garantie structurelle** (type + exécution + contrôle d'intégrité) ;
- propagation des corrections de fiche vers les index ;
- outil de **reconstruction** des index.

---

## 2. Arborescence

```
gateway/app/metadata/
├─ db.py              # moteur SQLAlchemy 2 (Core), WAL, clés étrangères
├─ migrations/        # Alembic
├─ tables.py          # définitions des tables
├─ models.py          # DraftFiche, ResolvedFiche, FicheField
├─ service.py         # FicheService
├─ referentials.py    # listes fermées + normalisation des libellés
├─ storage.py         # RawStore (fichiers bruts)
├─ integrity.py       # verify_integrity()
└─ rebuild.py         # python -m app.metadata.rebuild --target qdrant|graph|all
```

Choix : **SQLAlchemy Core + Alembic** plutôt que `sqlite3` brut — coût faible, et la migration PostgreSQL (hors périmètre) devient un changement de chaîne de connexion. SQLite en mode WAL, `foreign_keys=ON`, `busy_timeout` ; accès asynchrone via `aiosqlite`.

---

## 3. Identifiants

- `doc_id` = `doc_` + ULID (triable par date, généré sans coordination). Stable pour un **document logique**.
- `version` = entier ; `doc_version_id` = `f"{doc_id}@v{version}"`.
- Toute écriture a un `doc_id`, y compris une note MCP de deux lignes (fiche `kind=note`). C'est ce qui rend l'invariant vrai pour **toutes** les écritures, pas seulement pour les documents.
- Clients et projets : `slug` stable (`acme`, `refonte-site`), libellé affichable séparé.

---

## 4. Schéma SQLite

```sql
CREATE TABLE clients (
  id TEXT PRIMARY KEY,                 -- slug
  label TEXT NOT NULL,
  aliases TEXT NOT NULL DEFAULT '[]',  -- JSON : variantes FR/AR/EN, sigles
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);

CREATE TABLE projects (
  id TEXT PRIMARY KEY,
  client_id TEXT NOT NULL REFERENCES clients(id),
  label TEXT NOT NULL,
  aliases TEXT NOT NULL DEFAULT '[]',
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);

CREATE TABLE documents (                -- une ligne par version
  doc_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('document','note')),
  status TEXT NOT NULL CHECK (status IN
    ('draft','awaiting_validation','resolved','indexing','indexed','failed','retracted','purged')),
  title TEXT,
  client_id TEXT REFERENCES clients(id),        -- 'interne' existe comme client
  project_id TEXT REFERENCES projects(id),
  doc_type TEXT,                                -- email|compte_rendu|rapport|livrable|contrat|note|autre
  language TEXT,                                -- fr|ar|en|mixte
  date_document TEXT,
  note_kind TEXT,                               -- fact|note|decision|preference (kind=note)
  raw_path TEXT, original_filename TEXT, mime TEXT, sha256 TEXT,
  superseded_by TEXT,                           -- doc_version_id de la version suivante
  index_state TEXT NOT NULL DEFAULT '{}',       -- JSON : {"docs": "done", "graph": "pending"}
  error TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  PRIMARY KEY (doc_id, version)
);
CREATE INDEX ix_documents_sha ON documents(sha256);
CREATE INDEX ix_documents_client ON documents(client_id, project_id);

CREATE TABLE fiche_fields (            -- propositions de pré-remplissage (C7) et leur validation
  doc_id TEXT NOT NULL, version INTEGER NOT NULL,
  field TEXT NOT NULL, proposed_value TEXT, confidence REAL, evidence TEXT,
  validated_value TEXT, validated_by TEXT, validated_at TEXT,
  PRIMARY KEY (doc_id, version, field),
  FOREIGN KEY (doc_id, version) REFERENCES documents(doc_id, version)
);

CREATE TABLE provenance (
  id INTEGER PRIMARY KEY,
  doc_id TEXT NOT NULL, version INTEGER NOT NULL,
  author TEXT NOT NULL, channel TEXT NOT NULL, decision TEXT NOT NULL,
  context TEXT, session_id TEXT, request_id TEXT NOT NULL, submitted_by TEXT,
  timestamp TEXT NOT NULL,
  FOREIGN KEY (doc_id, version) REFERENCES documents(doc_id, version)
);

CREATE TABLE episodes (
  episode_uuid TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL, version INTEGER NOT NULL, part INTEGER NOT NULL,
  group_id TEXT NOT NULL, edges_created INTEGER,
  status TEXT NOT NULL DEFAULT 'active',        -- active|removed
  created_at TEXT NOT NULL,
  UNIQUE (doc_id, version, part),
  FOREIGN KEY (doc_id, version) REFERENCES documents(doc_id, version)
);

CREATE TABLE chunks (                  -- miroir léger de Qdrant, pour l'intégrité et la reconstruction
  point_id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL, version INTEGER NOT NULL, chunk_index INTEGER NOT NULL,
  token_count INTEGER, heading_path TEXT, content_hash TEXT,
  UNIQUE (doc_id, version, chunk_index)
);

CREATE TABLE jobs (                    -- file de traitement (C7)
  id INTEGER PRIMARY KEY,
  doc_id TEXT NOT NULL, version INTEGER NOT NULL,
  stage TEXT NOT NULL,                 -- extract|prefill|docs|graph|retract|purge|reindex
  status TEXT NOT NULL,                -- queued|running|done|failed|blocked
  attempts INTEGER NOT NULL DEFAULT 0, error TEXT,
  heartbeat_at TEXT, run_after TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);

CREATE TABLE audit_log (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
  target_type TEXT NOT NULL, target_id TEXT NOT NULL,
  before TEXT, after TEXT, reason TEXT
);

-- query_log : défini par C1, même base.
```

---

## 5. Fiche canonique

### Champs requis pour passer à `resolved`

| Champ | `kind=document` | `kind=note` |
| :---- | :---- | :---- |
| `title` | Requis | Généré (« Note — <date> ») |
| `client_id` | Requis, dans la liste fermée (`interne` admis) | Optionnel → `interne` par défaut |
| `project_id` | Optionnel (document transverse), sinon dans la liste fermée **et** rattaché au client | Optionnel |
| `doc_type` | Requis, valeur de l'énumération | `note` |
| `language` | Requis (proposé par C3) | Détecté |
| `date_document` | Requis | Horodatage d'écriture |
| `note_kind` | — | Requis (`kind` de `memory_store`) |
| provenance | Requise | Requise |

### Garantie structurelle (trois couches)

1. **Type** : les écrivains d'index (`DocumentMemory.upsert_chunks`, `GraphMemory.add_episode`) exigent un `ResolvedFiche`. Seul `FicheService.resolve()` en construit un, après validation de tous les champs requis.
2. **Exécution** : chaque écrivain revérifie en base que la version est `resolved` ou `indexing`, sinon lève `UnresolvedFicheError` (rien n'est écrit).
3. **Contrôle** : `verify_integrity()` (à la demande depuis `/admin`, et quotidien) liste :
   - points Qdrant dont le `doc_version_id` est inconnu, `retracted` ou `purged` ;
   - épisodes Graphiti dont le nom ne correspond à aucune ligne `episodes` ;
   - fiches `indexed` sans chunks ni épisodes ;
   - écarts de comptage entre `chunks` et Qdrant.

   Le résultat est stocké et exposé dans `memory_status` (C1) et `/admin` (C7).

### Machine d'états

```
draft → awaiting_validation → resolved → indexing → indexed
   │            │                 │           │
   └────────────┴──── failed ◄────┴───────────┘
indexed → retracted          indexed → purged (pierre tombale)
indexed → (nouvelle version) : vN reste indexed avec superseded_by
```

Un champ non résolu bloque la fiche en `awaiting_validation` : **ingestion bloquée** (exigence du plan P5).

---

## 6. Listes fermées et normalisation (`referentials.py`)

- Clients et projets créés **uniquement par un humain** dans `/admin` (C7). Jamais par un LLM, jamais implicitement à l'ingestion.
- Normalisation d'un libellé saisi ou proposé : minuscules, suppression des accents, normalisation arabe (formes de l'alif, ta marbuta, tatweel), espaces → recherche exacte sur `id`, `label`, `aliases` → sinon correspondance approchée proposée (jamais appliquée sans validation).
- Les listes sont injectées : dans les prompts de pré-remplissage (C7), dans le bloc de contexte des épisodes (C2), dans les règles du classifieur (C4, détection d'entités multi-clients), et valident les filtres de `memory_search` (C1).

---

## 7. Stockage brut (`storage.py`)

- Chemin : `data/gateway/raw/{doc_id}/v{version}/{sha256}.{ext}` ; nom d'origine en base.
- Notes (MCP, saisie manuelle) : texte stocké en `.md` au même endroit — tout index doit être reconstructible depuis le brut.
- Écriture atomique (fichier temporaire puis renommage) ; empreinte vérifiée après écriture.
- Dédoublonnage : un `sha256` déjà connu déclenche dans `/admin` le choix « nouvelle version d'un document existant » ou « annuler » ; jamais un second document identique en silence.

### Détection des versions

Nouveau dépôt = nouvelle version d'un document existant si l'utilisatrice le désigne (dans le formulaire), ou si le système le propose (même client, même projet, titre proche) **et** qu'elle confirme. Jamais de rattachement automatique non confirmé.

---

## 8. Propagation des corrections de fiche

| Champ corrigé | Qdrant | Graphe |
| :---- | :---- | :---- |
| `title`, `doc_type`, `date_document`, `project_id` (même client) | `set_payload` par filtre `doc_id` | Aucun effet sur les faits (rendu via SQLite) ; `reference_time` des épisodes inchangé — signalé à l'utilisatrice si la date change |
| `client_id` | `set_payload` | Si `group_id` = client (§A10) : **réindexation graphe** du document (job `reindex`, coût LLM affiché avant confirmation) |
| `language` | `set_payload` | — |

Chaque correction écrit dans `audit_log`.

---

## 9. Reconstruction (`rebuild.py`)

```
python -m app.metadata.rebuild --target qdrant   # gratuit : ré-embedding local depuis les bruts
python -m app.metadata.rebuild --target graph    # payant : ré-extraction LLM — estimation affichée, confirmation exigée
python -m app.metadata.rebuild --target all --doc doc_01J…
```

Rejoue le même `WritePipeline` (idempotent) pour chaque fiche `indexed`. Sert aussi au changement de modèle d'embeddings (C3) et aux montées de version de Graphiti.

---

## 10. Configuration — clés portées par C6

```python
class MetadataCfg(BaseModel):
    sqlite_path: str = "/data/mertita.db"
    raw_dir: str = "/data/raw"
    doc_types: list[str] = ["email", "compte_rendu", "rapport", "livrable", "contrat", "note", "autre"]
    languages: list[str] = ["fr", "ar", "en", "mixte"]
    default_client: str = "interne"
    integrity_check_cron: str = "0 3 * * *"
    version_title_similarity: float = 0.85
```

---

## 11. Sous-tâches par phase

### P1 — Partiel : fiches de notes (◐)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C6.1 | `db.py`, Alembic, migration initiale (toutes les tables, même si certaines servent plus tard) | Migration rejouable sur base vide |
| C6.2 | `RawStore` (écriture atomique, empreinte) | Fichier corrompu détecté |
| C6.3 | `FicheService.create_note_fiche` + `ResolvedFiche` | Note MCP → fiche `resolved` avec `doc_id` |
| C6.4 | Couches 1 et 2 de la garantie structurelle | Écrivain appelé avec une fiche non résolue → exception, rien d'écrit |
| C6.5 | Client `interne` créé par la migration | Présent dès le démarrage |

### P2 — Complet (●)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C6.6 | Fiche `document` complète + `resolve()` + machine d'états | Champ requis manquant → `awaiting_validation` |
| C6.7 | Listes fermées + normalisation FR/AR/EN | « ACME », « Acmé », alias arabe → `acme` |
| C6.8 | Versions + `superseded_by` + dédoublonnage par empreinte | Même fichier redéposé → pas de second document |
| C6.9 | Tables `episodes` / `chunks` alimentées par C2/C3 | **Critère P2** : jointure par `doc_id` |
| C6.10 | `verify_integrity()` (couche 3) | Point Qdrant orphelin injecté → signalé |
| C6.11 | Propagation des corrections de fiche | Correction du projet → payload Qdrant à jour |
| C6.12 | `rebuild --target qdrant` | Collection supprimée puis reconstruite à l'identique (mêmes identifiants de points) |

### P5 — Support de l'interface (○)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C6.13 | `fiche_fields` : propositions + validation humaine | Fiche résolue seulement après validation |
| C6.14 | API des listes fermées pour `/admin` | Création / alias / désactivation tracées |

### P6 — Calibrage (◐)

| ID | Tâche |
| :---- | :---- |
| C6.15 | `rebuild --target graph` avec estimation de coût ; audit de normalisation des libellés |

---

## 12. Tests

- **Unitaires** : normalisation (accents, arabe), machine d'états (transitions interdites), `resolve()` (chaque champ requis), ULID.
- **Intégration** : note MCP de bout en bout ; dépôt → versions → recherche ne voit que la courante ; `verify_integrity` sur incohérences injectées ; reconstruction Qdrant.
- **Propriété** : aucun index ne contient de `doc_id` absent de `documents`.

## 13. Risques

| Risque | Mitigation |
| :---- | :---- |
| Métadonnées non normalisées | Listes fermées, création humaine uniquement, alias |
| Écriture concurrente SQLite | WAL, transactions courtes, un seul worker d'écriture par document |
| Dérive entre index et source de vérité | `verify_integrity` quotidien, reconstruction |
| Changement de client coûteux côté graphe | Coût affiché, confirmation, job `reindex` |

## 14. Definition of Done

- [ ] Garantie structurelle active sur ses trois couches.
- [ ] Toute écriture (note ou document) a un `doc_id`, une fiche résolue et une provenance.
- [ ] Reconstruction Qdrant démontrée ; contrôle d'intégrité exposé.
