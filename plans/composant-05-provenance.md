# C5 — Provenance

**Plan unitaire · Mertita**

|  |  |
| :---- | :---- |
| Plan principal | [`IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md) §3 (C5) |
| Spec (par titre) | §6 Outils MCP (`memory_store`) · §7 Modèle de provenance · §8 Interface (audit, purge) |
| Phases | **P1 livré (●)** · P2 (○) · P5 (◐) |
| Dépend de | C6 (tables `provenance`, `episodes`, `audit_log`), C2 (invalidation, retrait) |
| Fournit à | C1 (validation de `memory_store`, rendu de provenance), C7 (audit, correction, purge) |

---

## 1. Rôle et périmètre

C5 garantit que **toute écriture porte une provenance complète et fiable**, et que cette provenance remonte jusqu'aux faits et chunks dérivés.

- modèle de provenance (spec §7) ;
- **politique** : validation, dérivation des champs côté serveur, refus ;
- point d'entrée unique d'écriture des notes (`WritePipeline.store_note`), partagé MCP / `/admin` ;
- rendu de la provenance dans les résultats de recherche ;
- invalidation, correction, retrait et purge définitive, tous tracés.

Invariant (plan §7) : **un seul chemin d'écriture**. MCP et `/admin` appellent les mêmes fonctions ; les handlers n'assemblent jamais de provenance eux-mêmes.

---

## 2. Arborescence

```
gateway/app/provenance/
├─ models.py      # Provenance, ProvenanceView, WriteRequest
├─ policy.py      # validate_and_stamp(request, channel) → Provenance | Rejection
├─ service.py     # invalidate_fact, correct_fact, retract_document, purge_document, history
└─ render.py      # Provenance → ProvenanceView (agrégation multi-sources)
gateway/app/ingestion/pipeline.py   # WritePipeline.store_note / ingest_document (commun)
```

---

## 3. Modèle

```python
class Provenance(BaseModel):
    author: Literal["claude", "user", "ingestion"]
    channel: Literal["mcp", "ui_upload", "ui_manual"]
    timestamp: datetime                       # UTC, posé par le serveur
    decision: Literal["claude_initiative", "user_request", "pipeline"]
    context: str | None
    session_id: str | None                    # si disponible (souvent nul en HTTP stateless)
    doc_id: str                               # toujours renseigné : toute écriture a une fiche (C6)
    request_id: str                           # corrélation avec query_log / logs
    submitted_by: str | None = None           # identité de session admin pour ui_upload / ui_manual
```

---

## 4. Politique (`policy.py`)

### Champs posés par le serveur, jamais par le client

`channel`, `timestamp`, `decision`, `request_id` sont **toujours calculés par le Gateway**. Un client MCP ne peut fournir que `content`, `kind`, `context`, `entities`, `author` (schéma C1).

### Table de dérivation

| Canal | `author` | `decision` dérivée | `context` |
| :---- | :---- | :---- | :---- |
| `mcp` | `claude` (défaut) | `claude_initiative` | **Obligatoire** — refus sinon |
| `mcp` | `user` | `user_request` | **Obligatoire par défaut** (recommandation §A4, désactivable en configuration) |
| `ui_manual` | `user` (forcé) | `user_request` | Optionnel |
| `ui_upload` | `ingestion` (forcé) | `pipeline` | Optionnel ; `submitted_by` renseigné |

### Validation du `context` (author = claude)

- après `strip()`, longueur ≥ `provenance.min_context_chars` (20) ;
- refus des valeurs de remplissage (`provenance.placeholder_patterns` : « n/a », « test », « ... », « rien », etc., FR/EN/AR) ;
- refus si `context` reprend `content` mot pour mot ;
- en cas de refus : `status: "rejected"` et message destiné à Claude, pour qu'il puisse corriger et réessayer :

> Écriture refusée : le champ `context` est obligatoire quand `author=claude`. Indiquez en une phrase pourquoi cette information mérite d'être mémorisée (ex. « L'utilisatrice a validé ce choix ; utile pour les prochaines sessions »).

Forcer la justification décourage aussi les mémorisations triviales (spec §7).

### Idempotence

Un même `content` (hash normalisé) écrit par le même canal dans une fenêtre de `provenance.dedup_window_s` (120 s) renvoie l'épisode existant au lieu d'en créer un second — protège contre les appels d'outil rejoués.

---

## 5. Chemin d'écriture des notes (`WritePipeline.store_note`)

```
MemoryStoreInput | formulaire /admin
  → policy.validate_and_stamp()              (C5) — refus éventuel, rien n'est écrit
  → FicheService.create_note_fiche()         (C6) — fiche kind=note, statut resolved
  → stockage brut du texte (.md)             (C6) — index reconstructibles
  → table provenance                         (C6)
  → formatage de l'épisode                   (C5)
  → GraphMemory.add_episode(ResolvedFiche…)  (C2)
  → table episodes + fiche indexed           (C6)
  → { episode_id, doc_id, extracted_facts_count, status }
```

Formatage de l'épisode selon `kind` pour orienter l'extraction :

```
[Décision] Le client Acme retient l'option B pour la navigation.
Entités concernées : Acme, Refonte site
```

Échec après la création de la fiche (ex. LLM d'extraction indisponible) : la fiche reste `resolved`, un job de reprise est créé (C7), réponse `queued`. Jamais d'épisode sans fiche, jamais de fiche `indexed` sans épisode.

---

## 6. Stockage et propagation

| Où | Quoi | Rôle |
| :---- | :---- | :---- |
| SQLite `provenance` (C6) | Provenance complète | **Source de vérité** |
| Épisode Graphiti, `source_description` | Forme compacte `mertita\|doc=…\|author=…\|channel=…\|decision=…` | Traçabilité lisible dans le graphe, même sans SQLite |
| Payload Qdrant | `author`, `channel`, `doc_id` | Filtrage et rendu des chunks |
| Faits extraits | **Pas de copie** : arête → épisodes sources → `episodes` → `provenance` | Propagation par jointure, toujours à jour |

La spec prévoit la provenance « dans les métadonnées de l'épisode Graphiti » ; si la version épinglée n'offre pas de champ libre (spike C2, S4), la combinaison ci-dessus en tient lieu (§A8).

### Fait issu de plusieurs épisodes

Graphiti peut rattacher un même fait à plusieurs épisodes. Le rendu affiche la source la plus récente, plus le nombre de sources ; l'audit montre la liste complète.

---

## 7. Rendu (`render.py`)

`ProvenanceView` (contrat C1) : `origin_doc` (titre de la fiche), `doc_id`, `author`, `date`. Résolution **par lot** (une requête SQLite pour tous les résultats d'une recherche). Pour une note de Claude, `origin_doc` = « Note mémorisée par Claude — <date> » ; le `context` n'est pas renvoyé dans la recherche (coût en tokens), il est visible dans l'audit.

---

## 8. Invalidation, correction, retrait, purge (`service.py`)

La spec et le plan donnent deux exigences différentes sur la purge (§A3) : invalidation des faits dérivés (spec §8) contre « aucune trace résiduelle » (critère P5 du plan). On distingue donc deux opérations.

| Opération | Effet Qdrant | Effet graphe | Fiche et fichier brut | Historique |
| :---- | :---- | :---- | :---- | :---- |
| `invalidate_fact(edge_uuid, actor, reason)` | — | Arête invalidée (`invalid_at = now`) | — | Conservé |
| `correct_fact(edge_uuid, new_content, actor)` | — | Invalidation + nouvel épisode `author=user`, `channel=ui_manual`, `context="Correction de <edge_uuid> : …"` | Nouvelle fiche note | Conservé, lien de correction dans `audit_log` |
| `retract_document(doc_id, actor)` (**retrait**, spec §8) | Points supprimés | Arêtes dont **toutes** les sources sont ce document → invalidées ; les autres gardent leurs autres sources | Fiche `retracted`, fichier conservé | Conservé |
| `purge_document(doc_id, actor, confirm)` (**purge définitive**, plan P5) | Points supprimés | `remove_episode` pour chaque épisode ; nœuds orphelins vérifiés | Fichier supprimé ; fiche réduite à une pierre tombale (`doc_id`, date, acteur, motif) | Supprimé (sauf la pierre tombale) |

Chaque opération écrit dans `audit_log` (acteur, action, cible, avant/après). Retrait et purge s'exécutent en job (C7) avec statut ; la purge exige une confirmation explicite dans l'interface.

---

## 9. Requêtes d'audit (pour C7)

- mémoires par auteur (par défaut : `author=claude`), canal, client, période, `kind` ;
- pour une mémoire : `context`, épisode(s), faits dérivés (courants et invalidés), corrections ;
- tout ce qu'un acteur admin a invalidé, corrigé, retiré ou purgé.

---

## 10. Configuration — clés portées par C5

```python
class ProvenanceCfg(BaseModel):
    min_context_chars: int = 20
    placeholder_patterns: list[str] = ["n/a", "na", "test", "...", "rien", "none", "aucun"]
    require_context_for_mcp_user: bool = True       # §A4 — recommandation appliquée par défaut
    dedup_window_s: int = 120
```

---

## 11. Sous-tâches par phase

### P1 — Mémoire factuelle (●)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C5.1 | Modèles `Provenance`, `ProvenanceView` | Sérialisation stable |
| C5.2 | `policy.validate_and_stamp` + table de dérivation | Client qui envoie `channel`/`decision` → ignorés |
| C5.3 | Validation du `context` + message de refus | **Critère P1** : `author=claude` sans `context` rejeté |
| C5.4 | `WritePipeline.store_note` (avec C6, C2) | Fiche, provenance, épisode, lien — rien d'orphelin en cas d'échec simulé |
| C5.5 | Rendu par lot dans les résultats | Provenance affichée pour chaque fait |
| C5.6 | `invalidate_fact` + `history` | Fait invalidé encore visible dans l'historique |
| C5.7 | Idempotence des écritures rejouées | Deux appels identiques → un épisode |

### P2 — Documentaire (○)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C5.8 | Provenance `ingestion` / `ui_upload` pour les documents, présente dans le payload Qdrant et jointe aux faits | Fait et chunk d'un même PDF → même provenance |

### P5 — Interface (◐)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C5.9 | Requêtes d'audit §9 | Liste « ce que Claude a retenu » avec `context` |
| C5.10 | `correct_fact` | Correction visible, ancien fait invalidé |
| C5.11 | `retract_document` et `purge_document` en jobs | Purge → aucune trace dans Qdrant ni dans le graphe |
| C5.12 | Test d'équivalence MCP ↔ `/admin` | **Critère P5** : même structure de fiche et de provenance |

---

## 12. Tests

- **Unitaires** : table de dérivation exhaustive (canal × auteur), validation du `context` (FR/EN/AR, remplissage, copie du contenu), idempotence.
- **Intégration** : écriture MCP puis écriture `/admin` du même contenu → comparaison structurelle des fiches et provenances (hors horodatage, `request_id`, `channel`) ; purge → recherche vide dans les deux index.
- **Propriété** : aucune ligne `episodes` sans fiche ; aucune fiche `indexed` sans provenance.

## 13. Risques

| Risque | Mitigation |
| :---- | :---- |
| Contournement du `context` via `author=user` | Règle à arbitrer (§A4) ; audit dédié aux écritures MCP `author=user` |
| `context` de pure forme | Longueur minimale, motifs, revue dans l'audit |
| Provenance hors du graphe (pas de champ libre) | SQLite source de vérité, `source_description` compacte |
| Retrait qui efface des faits partagés | Invalidation seulement quand toutes les sources viennent du document |

## 14. Definition of Done

- [ ] Aucun champ de provenance n'est accepté du client au-delà de `author` et `context`.
- [ ] Un seul chemin d'écriture, testé par l'équivalence MCP ↔ `/admin`.
- [ ] Critères P1 (refus sans `context`) et P5 (équivalence, purge) démontrés.
