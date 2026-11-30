# C3 — Qdrant & pipeline documentaire

**Plan unitaire · Mertita**

|  |  |
| :---- | :---- |
| Plan principal | [`IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md) §3 (C3) |
| Spec (par titre) | §2.2 Qdrant · §4 Les deux mémoires · §10 Stack (embeddings) · §12 Risques (multilinguisme) |
| Hors spec jointe | *Contextual retrieval* et traitements par type de source : décrits par le plan principal, conçus ici (§A11) |
| Phases | P0 infra (◐) · P1 embeddings partagés (prérequis C2) · **P2 livré (●)** · P3-P5 (○) · P6 (◐) |
| Dépend de | C6 (fiche résolue, versions, stockage brut), C2 (épisodes pour la double indexation) |
| Fournit à | C1 (`mode=documents`), C4 (recherche filtrée, vecteurs pour la dédup), C7 (pipeline de dépôt) |

---

## 1. Rôle et périmètre

- **Embeddings** : module unique (bge-m3 local), partagé avec Graphiti (C2).
- **Extraction de texte** PDF / DOCX / TXT / MD vers une structure de blocs.
- **Chunking structurel** 300-800 tokens.
- **En-têtes contextuels** avant embedding.
- **Qdrant** : collection, index de payload, upsert idempotent, recherche filtrée, versionnement, suppression.
- **Traitements par type de source** (email, compte rendu, rapport, contrat).
- Orchestration de la **double indexation** dans `WritePipeline.ingest_document()` (le pipeline est commun — C5/C6 y apportent provenance et fiche).

---

## 2. Arborescence

```
gateway/app/
├─ memory/
│  ├─ embeddings.py          # Embeddings (bge-m3) : embed_documents, embed_query, tokenizer
│  └─ qdrant_client.py       # DocumentMemory
└─ ingestion/
   ├─ extract/
   │  ├─ base.py             # ExtractedDoc, Block(kind, level, text, page)
   │  ├─ pdf.py              # pypdf ou pdfplumber (licences permissives)
   │  ├─ docx.py             # python-docx (styles « Heading n » ET « Titre n »)
   │  ├─ markdown.py         # markdown-it-py
   │  └─ text.py
   ├─ normalize.py           # NFC, espaces, détection de langue, contrôle PDF scanné
   ├─ source_types.py        # traitements email / CR / rapport / contrat
   ├─ chunker.py             # chunking structurel
   ├─ context_header.py      # en-têtes déterministes + LLM optionnel
   └─ pipeline.py            # WritePipeline (commun MCP / admin)
```

Licences : éviter PyMuPDF (AGPL) sauf décision explicite.

---

## 3. Embeddings (`memory/embeddings.py`) — livré en P1

- Modèle : **bge-m3** (multilingue FR/AR/EN, 1 024 dimensions, contexte long), via sentence-transformers.
- Interface stable, fournisseur interchangeable (Voyage en repli si le rappel FR/AR déçoit — `VOYAGE_API_KEY` optionnelle) :

```python
class Embeddings(Protocol):
    dim: int
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...
    def count_tokens(self, text: str) -> int: ...     # tokenizer du modèle
```

- Normalisation L2 (cosinus). Lot de `docs.embed_batch_size` (16).
- **Changer de modèle = reconstruire les deux index** (Qdrant et embeddings Graphiti). Le nom du modèle est stocké dans les métadonnées de collection ; démarrage refusé en cas d'incohérence.
- Mémoire : bge-m3 + bge-reranker-v2-m3 en fp32 ≈ 2 × 2,3 Go. Le VPS OVH (12 Go) les accueille sans quantification ; le Gateway est limité à 7 Go (§A7, [plan principal](../IMPLEMENTATION_PLAN.md) §10). Mesure réelle en C3.2.
- CPU : `OMP_NUM_THREADS=4` / `TORCH_NUM_THREADS=4` sur les 6 vCore, pour laisser de la marge aux bases pendant les ingestions.

---

## 4. Extraction et normalisation

Sortie commune :

```python
@dataclass
class Block:
    kind: Literal["heading", "paragraph", "list", "table", "quote"]
    text: str
    level: int | None = None     # titres
    page: int | None = None

@dataclass
class ExtractedDoc:
    blocks: list[Block]
    language: str | None         # détecté
    pages: int | None
    warnings: list[str]
```

- **PDF** : titres déduits par heuristique (taille de police, gras, numérotation) quand le PDF n'a pas de structure. Tableau → bloc `table` linéarisé ligne par ligne.
- **PDF scanné** (moins de `docs.min_chars_per_page` caractères par page) → statut `failed: ocr_required`. OCR hors périmètre pilote.
- **Arabe** : contrôle explicite de l'ordre des caractères (certains extracteurs inversent le texte RTL ou cassent les ligatures). Fixture PDF arabe obligatoire dès P2 ; si l'extracteur retenu échoue, en tester un second avant d'aller plus loin.
- **DOCX** : les styles de titres d'un Word français s'appellent « Titre 1 », « Titre 2 » — reconnaître les deux familles.
- Normalisation : Unicode NFC, espaces, suppression des en-têtes/pieds de page répétés (PDF).
- Langue : détectée par document (proposée à la fiche C6) et par chunk (`lang` dans le payload).

---

## 5. Traitements par type de source (`source_types.py`)

| Type | Pré-traitement | Chunking | Graphiti (C2) |
| :---- | :---- | :---- | :---- |
| `email` | Retrait des citations de réponses (`>`, « Le … a écrit : ») et des signatures ; De/À/Date en métadonnées | Un message = une unité ; découpé seulement s'il dépasse le max | Épisode de type message, `reference_time` = date d'envoi |
| `compte_rendu` | Repérage des sections décisions / actions / participants | Par section | Décisions et actions en premier ; date = date de réunion |
| `rapport` / `livrable` | — | Par hiérarchie de titres | Par sections (≤ 2 000 tokens) |
| `contrat` | Repérage des articles/clauses (numérotation) | **Un article = une frontière dure**, pas de chevauchement entre articles ; numéro d'article dans `heading_path` | Parties, objet, durée, obligations clés |
| `note` / `autre` | — | Par paragraphes | Épisode unique si court |

Format des emails : le plan accepte PDF/DOCX/TXT/MD. Un email arrive donc exporté en TXT/MD/PDF ; le support `.eml` est un point ouvert (§A12).

---

## 6. Chunking (`chunker.py`)

Paramètres : `docs.chunk_min_tokens = 300`, `docs.chunk_target_tokens = 550`, `docs.chunk_max_tokens = 800`, `docs.overlap_sentences = 1`. Tokens comptés avec le tokenizer du modèle d'embeddings.

Algorithme :

1. Construire les sections à partir des titres ; chaque section porte `heading_path` (ex. `["3. Recommandations", "3.2 Option B"]`).
2. Dans une section, accumuler les blocs jusqu'à la cible sans dépasser le max ; ne jamais couper une ligne de tableau ni un item de liste.
3. Bloc trop long → découpe par phrases (séparateurs FR/EN `. ! ?` et arabes `؟ ؛ ۔`).
4. Fin de section sous le minimum → fusion avec le chunk précédent de la même section si la somme ≤ max ; sinon conservé (seuls les documents très courts produisent des chunks < min).
5. Chevauchement d'une phrase **uniquement à l'intérieur d'une section**, jamais au-delà d'une frontière dure (article de contrat, message d'email).

Chaque chunk : `chunk_index`, `heading_path`, `text`, `token_count`, `page_start`, `content_hash`.

---

## 7. En-têtes contextuels (`context_header.py`)

But : rendre retrouvable un chunk isolé du type « il a validé la deuxième option » (test P2).

Deux couches :

1. **Déterministe, toujours actif, gratuit** :
   `[Client : Acme | Projet : Refonte site | Type : compte rendu | Date : 2026-07-12 | Document : CR comité n°4 | Section : Décisions > Option B]`
2. **LLM, derrière un drapeau** (`docs.context_llm_enabled`) : pour chaque chunk, une ou deux phrases qui le situent dans le document et **résolvent les références** (« il » = qui, « deuxième option » = laquelle). Document complet envoyé une fois puis **mis en cache** (prompt caching selon le fournisseur), ~100 tokens de sortie par chunk. Modèle économique en configuration.

Le texte embarqué est `en-tête + "\n\n" + chunk`. Le payload stocke `text` (chunk brut) et `header` séparément : Claude reçoit le chunk brut, la provenance porte titre et section.

Décision P2 : mesurer le rappel du test « il a validé la deuxième option » avec la couche 1 seule, puis avec 1 + 2, et le coût par page de la couche 2. Activer la couche 2 si le gain est net (le coût est arbitré en P6). Ces appels étant indépendants, ils sont **compatibles avec la Batch API** (contrairement à l'extraction Graphiti — §A2).

---

## 8. Qdrant (`memory/qdrant_client.py`)

### Collection

```python
client.create_collection(
    collection_name="mertita_chunks",
    vectors_config={"dense": VectorParams(size=1024, distance=Distance.COSINE)},
    # sparse_vectors_config réservé pour l'hybride dense+sparse (P6, si besoin)
)
for field, schema in {
    "doc_id": KEYWORD, "client": KEYWORD, "project": KEYWORD, "doc_type": KEYWORD,
    "lang": KEYWORD, "author": KEYWORD, "is_current": BOOL, "date_document": DATETIME,
}.items():
    client.create_payload_index("mertita_chunks", field_name=field, field_schema=schema)
```

Nommage : identifiants en anglais (convention du plan) → `project` et `doc_type` plutôt que `projet` et `type` (§A13).

### Payload d'un point

```json
{
  "doc_id": "doc_01J9…", "version": 2, "doc_version_id": "doc_01J9…@v2",
  "is_current": true, "superseded_by": null,
  "client": "acme", "project": "refonte-site", "doc_type": "compte_rendu",
  "date_document": "2026-07-12T00:00:00Z", "lang": "fr",
  "title": "CR comité n°4", "heading_path": ["Décisions", "Option B"],
  "chunk_index": 7, "page_start": 3, "token_count": 512,
  "author": "ingestion", "channel": "ui_upload",
  "text": "…", "header": "…", "content_hash": "sha256:…",
  "embedding_model": "bge-m3"
}
```

### Opérations

| Méthode | Comportement |
| :---- | :---- |
| `upsert_chunks(fiche: ResolvedFiche, chunks, vectors)` | Identifiant de point déterministe `uuid5(NS, f"{doc_id}@v{version}#{chunk_index}")` → rejouable sans doublon |
| `search(query_vec, filters, k, with_vectors)` | `must: is_current=true` + filtres client/projet/type/dates ; `with_vectors=True` quand C4 en a besoin pour la dédup |
| `mark_superseded(doc_id, old_version, new_version_id)` | `set_payload` sur filtre `(doc_id, version)` : `is_current=false`, `superseded_by` |
| `delete_document(doc_id, version=None)` | Suppression par filtre |
| `set_payload_for_doc(doc_id, fields)` | Propagation d'une correction de fiche (C6) |
| `count(filters)` | `memory_status` |

### Versionnement

Nouvelle version d'un document (même document logique, contenu modifié — détection C6) :

1. upsert des chunks de la v(n+1) avec `is_current=true` ;
2. puis seulement `mark_superseded` sur v(n) (aucune fenêtre sans version courante) ;
3. côté graphe : nouveaux épisodes v(n+1) ; les faits contredits sont invalidés par Graphiti ; les faits de v(n) non contredits restent valides (comportement à documenter pour l'utilisatrice).

La recherche ne voit que les versions courantes, sauf filtre explicite.

---

## 9. Pipeline de dépôt (`ingestion/pipeline.py` — partie documentaire)

```
fiche résolue (C6) + fichier brut stocké
  → extraction → normalisation → traitement par type
  → chunking → en-têtes → embeddings → upsert Qdrant          [étape « docs »]
  → découpage en sections → épisodes Graphiti (C2)            [étape « graph »]
  → fiche indexed
```

- Les deux étapes sont des **étapes de file distinctes** (C7) : le document est retrouvable par passage dès la fin de l'étape « docs », même si l'extraction graphe (lente, payante) n'est pas terminée. Le statut de la fiche le reflète.
- Chaque étape est idempotente (identifiants déterministes, table `episodes`).
- Les deux index référencent le **même `doc_id`** : c'est ce qui permet le critère de sortie P2.

---

## 10. Configuration — clés portées par C3

```python
class DocsCfg(BaseModel):
    collection: str = "mertita_chunks"
    embedding_model: str = "BAAI/bge-m3"
    embed_batch_size: int = 16
    chunk_min_tokens: int = 300
    chunk_target_tokens: int = 550
    chunk_max_tokens: int = 800
    overlap_sentences: int = 1
    min_chars_per_page: int = 200
    search_k: int = 20
    context_llm_enabled: bool = False
    context_llm_model: str = "<modèle économique>"
    max_upload_mb: int = 50
```

---

## 11. Sous-tâches par phase

### P0 — Socle (◐)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C3.1 | Conteneur Qdrant, client, santé dans `memory_status` | Qdrant arrêté → `down` |

### P1 — Prérequis de C2

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C3.2 | Module `embeddings.py` (bge-m3), chargé au démarrage | Embedding hors ligne ; mesure RAM et latence d'une requête |

### P2 — Documentaire (●)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C3.3 | Extracteurs PDF/DOCX/TXT/MD + fixtures (dont **PDF arabe**) | Texte arabe dans le bon ordre |
| C3.4 | Normalisation, langue, détection de PDF scanné | PDF image → `ocr_required` |
| C3.5 | Chunker structurel | Tailles dans [300, 800] sauf documents courts ; aucune coupure au milieu d'une ligne de tableau |
| C3.6 | En-têtes contextuels (couche 1, puis A/B avec couche 2) | Test « il a validé la deuxième option » |
| C3.7 | Collection + index de payload | Création idempotente |
| C3.8 | Upsert idempotent + recherche filtrée | Filtre client exclut bien les autres clients |
| C3.9 | Versionnement | Après v2, la recherche ne renvoie que v2 |
| C3.10 | Double indexation dans `WritePipeline` (avec C2, C6) | **Critère P2** : même `doc_id` par passage et par fait |
| C3.11 | Traitements par type de source | Email : citation retirée ; contrat : un article par frontière |
| C3.12 | Évaluation multilingue §12 | Rappel@5 ≥ seuil sur FR, AR, EN et en croisé |
| C3.13 | Suppression par document (pour la purge C5/C7) | Plus aucun point du `doc_id` |

### P6 — Calibrage (◐)

| ID | Tâche |
| :---- | :---- |
| C3.14 | Réglage des tailles de chunk et du chevauchement sur le jeu d'évaluation |
| C3.15 | Hybride dense + sparse (vecteurs lexicaux de bge-m3 + fusion native Qdrant) si les noms propres et références sont mal retrouvés |
| C3.16 | Décision finale sur les en-têtes LLM (rappel vs coût par page) |

---

## 12. Évaluation multilingue (P2)

- Corpus de fixture : au moins un document par langue (FR, AR, EN), dont un mélange FR/AR.
- 20 questions annotées (passage attendu) : questions dans la langue du document **et** croisées (question en arabe sur un document français, etc.).
- Métrique : rappel@5 ; seuil initial `0,8` en configuration (`eval.multilingual_recall_min`).
- Échec → essai du fournisseur Voyage derrière la même interface, puis décision (§A7 pour l'impact RAM/coût).
- Fichiers : `eval/multilingual/` (documents, questions, script).

## 13. Risques

| Risque | Mitigation |
| :---- | :---- |
| Extraction arabe corrompue (ordre RTL, ligatures) | Fixture dès le premier jour de P2, second extracteur en réserve |
| Rappel faible en arabe / en croisé | bge-m3, évaluation dédiée, repli Voyage |
| RAM insuffisante (deux modèles locaux) | Mesure en P1-P2, quantification ONNX int8, ou re-ranker plus petit (C4) |
| Coût des en-têtes LLM | Drapeau, A/B, Batch API |
| Métadonnées non normalisées | Aucune écriture sans `ResolvedFiche` (C6) |

## 14. Definition of Done

- [ ] Aucun point Qdrant sans `doc_id` présent et résolu dans SQLite (contrôle d'intégrité C6).
- [ ] Rejouer une ingestion ne crée aucun doublon.
- [ ] Critère de sortie P2 démontré ; tests FR/AR/EN au vert.
