# C7 — Interface d'ingestion (`/admin`)

**Plan unitaire · Mertita**

|  |  |
| :---- | :---- |
| Plan principal | [`IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md) §3 (C7) |
| Spec (par titre) | §8 Interface d'ingestion de l'entrepôt · §7 Provenance (audit par auteur) · §9 (Batch API) |
| Hors spec jointe | Saisie assistée et listes fermées : décrites par le plan principal, conçues ici (§A11) |
| Phases | **P5 livré (●)** · P6 (◐) |
| Dépend de | C6 (fiches, listes fermées, `jobs`), C5 (chemin d'écriture, audit, purge), C3 (pipeline documentaire), C2 (graphe, entités) |
| Fournit à | Utilisatrice : administration de l'entrepôt sans passer par le code |

---

## 1. Rôle et périmètre

Application web légère **servie par le Gateway** (même service, route `/admin`) :

- dépôt de documents et suivi de leur traitement ;
- **saisie assistée** de la fiche (pré-remplissage par LLM, validation humaine obligatoire) ;
- saisie manuelle de faits, notes, décisions, préférences ;
- consultation et **audit** (par auteur, notamment ce que Claude a décidé de retenir) ;
- correction, invalidation, retrait, purge ;
- gestion des listes fermées (clients, projets) ;
- **file de traitement asynchrone**.

Invariant : l'interface n'a **aucun chemin d'écriture propre**. Elle appelle `WritePipeline` (C5/C3) et `FicheService` (C6), exactement comme le MCP.

---

## 2. Arborescence

```
gateway/app/admin/
├─ auth.py              # session signée, CSRF
├─ routes_dashboard.py
├─ routes_documents.py  # dépôt, liste, détail, validation de fiche, versions
├─ routes_entries.py    # saisie manuelle
├─ routes_audit.py      # mémoires par auteur, faits, corrections
├─ routes_entities.py   # vue entité (faits courants / historique)
├─ routes_referentials.py
├─ prefill.py           # pré-remplissage LLM de la fiche
├─ templates/           # Jinja2 (FR)
└─ static/              # htmx (copie locale, pas de CDN), CSS
gateway/app/ingestion/
└─ queue.py             # JobQueue + worker asyncio (propriété C7)
```

Pile : **FastAPI + Jinja2 + HTMX**, rendu côté serveur, sans framework JavaScript. Libellés en français.

---

## 3. Authentification

- Page `/admin/login` : saisie du jeton → **session signée** (cookie `HttpOnly`, `Secure`, `SameSite=Strict`, expiration `admin.session_hours` = 8 h).
- Jeton : `GATEWAY_AUTH_TOKEN` par défaut ; un `ADMIN_AUTH_TOKEN` distinct est recommandé pour séparer l'accès de Claude de l'accès d'administration (§A5).
- **CSRF** : jeton par formulaire, vérifié sur toute requête qui modifie quelque chose.
- Limitation des tentatives de connexion (`admin.login_max_attempts` par 15 min).
- Identité de session (`admin` ou nom saisi) → `submitted_by` (C5) et `actor` (`audit_log`).

---

## 4. Écrans

| Route | Fonction |
| :---- | :---- |
| `/admin` | Tableau de bord : volumétrie, file en cours, échecs, dernier contrôle d'intégrité, dernières mémoires de Claude |
| `/admin/documents` | Liste filtrable (client, projet, type, statut, date) ; bouton « Déposer » |
| `/admin/documents/new` | Dépôt : fichier(s), client/projet si connus, « nouvelle version de… » optionnel |
| `/admin/documents/{doc_id}` | Fiche (champs, propositions, validation), statut par étape, versions, chunks, faits dérivés, actions (retrait, purge, réindexation) |
| `/admin/entries/new` | Saisie manuelle : type, contenu, entités (autocomplétion), client/projet, contexte |
| `/admin/audit` | Mémoires par auteur (onglet par défaut : **Claude**), canal, client, période ; `context` visible ; accès aux faits dérivés |
| `/admin/entities/{name}` | Résumé, faits courants, bascule historique, invalider, corriger |
| `/admin/referentials` | Clients et projets : créer, alias FR/AR/EN, désactiver |
| `/admin/integrity` | Résultat de `verify_integrity` + bouton de relance |

Statuts actualisés par HTMX (`hx-trigger="every 3s"` tant qu'un job est actif).

---

## 5. Parcours de dépôt

```
1. Dépôt
   - contrôle extension + type réel (signature du fichier), taille ≤ docs.max_upload_mb
   - sha256 : déjà connu → choix « nouvelle version de <doc> » ou « annuler »
   - fichier brut stocké (C6), fiche draft, job extract
2. extract (C3)          → texte, langue, pages ; PDF scanné → failed « OCR requis »
3. prefill (§6)          → propositions dans fiche_fields ; fiche awaiting_validation
4. VALIDATION HUMAINE    → l'utilisatrice confirme / corrige chaque champ
                           champ requis non résolu → bouton « Valider » désactivé, ingestion bloquée
5. resolve (C6)          → fiche resolved
6. docs (C3)             → chunks + embeddings + Qdrant      (retrouvable par passage)
7. graph (C2)            → épisodes Graphiti                  (retrouvable par faits)
8. fiche indexed
```

Dépôt multiple : une fiche par fichier, validation fichier par fichier (les champs communs peuvent être appliqués à toute la sélection, puis vérifiés).

---

## 6. Saisie assistée (`prefill.py`)

- Modèle économique en configuration (le plan : DeepSeek V4 Flash via OpenRouter).
- Entrée : nom de fichier, ~`admin.prefill_input_tokens` (2 000) premiers tokens du texte, **listes fermées** (clients et projets actifs, avec alias), énumérations `doc_type` et `language`.
- Sortie JSON stricte, champ par champ :

```json
{
  "title":         {"value": "CR comité n°4", "confidence": 0.9, "evidence": "Compte rendu du comité de pilotage n°4"},
  "client_id":     {"value": "acme", "confidence": 0.8, "evidence": "Acme SA"},
  "project_id":    {"value": null, "confidence": 0.0, "evidence": null},
  "doc_type":      {"value": "compte_rendu", "confidence": 0.95, "evidence": "…"},
  "language":      {"value": "fr", "confidence": 0.99, "evidence": null},
  "date_document": {"value": "2026-07-12", "confidence": 0.7, "evidence": "Réunion du 12 juillet"}
}
```

Règles :

- `client_id` / `project_id` : **uniquement** une valeur des listes fermées, ou `null`. Une proposition hors liste est rejetée côté serveur (jamais de création implicite).
- La validation humaine est **obligatoire même si toutes les confiances sont hautes**.
- Échec du LLM (indisponible, JSON invalide) → fiche vide en `awaiting_validation` : saisie manuelle possible, rien n'est bloqué.
- Les appels de pré-remplissage sont indépendants → éligibles à la **Batch API** pour les dépôts en lot.

---

## 7. File de traitement (`ingestion/queue.py`)

- Table `jobs` (C6) ; worker `asyncio` démarré dans le `lifespan` du Gateway (un seul processus — suffisant pour le pilote).
- Étapes : `extract`, `prefill`, `docs`, `graph`, `retract`, `purge`, `reindex`.
- Concurrence : `queue.concurrency` (2) au global ; étape `graph` **séquentielle par `group_id`** (contrainte Graphiti, C2).
- Chaque étape est idempotente ; reprise : `queue.max_attempts` (3) avec attente exponentielle ; au-delà → `failed` avec message lisible et bouton « Relancer ».
- Battement de cœur : au redémarrage, un job `running` sans battement depuis `queue.stale_after_s` repasse en `queued`.
- `blocked` : en attente de validation humaine (étape 4).

---

## 8. Saisie manuelle

Formulaire court → `WritePipeline.store_note(..., channel="ui_manual")` : `author=user`, `decision=user_request` (C5). Entités en autocomplétion depuis les listes fermées et les noms du graphe. Même chemin que `memory_store`.

---

## 9. Audit, correction, retrait, purge

- **Audit par auteur** : liste des mémoires avec `context`, date, canal, client ; pour chacune : faits dérivés (courants et invalidés), épisodes, document source.
- **Invalider un fait** → `C5.invalidate_fact` (historique conservé).
- **Corriger un fait** → `C5.correct_fact` (invalidation + nouvelle note `author=user`). Les arêtes Graphiti ne sont pas modifiées en place.
- **Retirer un document** → job `retract` (C5) : chunks supprimés, faits dont toutes les sources viennent du document invalidés.
- **Purger définitivement** → job `purge` (C5) : confirmation en tapant le titre du document ; aucune trace dans Qdrant, le graphe ou le stockage brut ; seule reste la pierre tombale dans `documents` et `audit_log`.
- **Fusionner deux entités** (doublon détecté en P6, C2.16) : action tracée, exécutée par C2.

---

## 10. Batch API

La spec prévoit la Batch API (−50 %) pour **toute** l'ingestion, y compris l'extraction Graphiti. Or l'extraction Graphiti enchaîne plusieurs appels LLM dépendants les uns des autres (extraction des entités, résolution, extraction des relations, invalidation), alors que la Batch API renvoie ses résultats de façon asynchrone (jusqu'à 24 h). Les brancher l'un sur l'autre n'est pas faisable sans réécrire le pipeline d'extraction (§A2).

Plan proposé :

| Appel | Batch API | Mode |
| :---- | :---- | :---- |
| Pré-remplissage des fiches (C7) | Oui | Lots au-delà de `admin.batch_min_docs` documents |
| En-têtes contextuels LLM (C3, si activés) | Oui | Lots par document |
| Extraction Graphiti (C2) | Non (à confirmer par spike) | API standard ; mode « différé » qui planifie l'étape `graph` en heures creuses ; modèle d'extraction arbitré par l'A/B P6 |

Livrable P5 : spike d'une demi-journée confirmant ou infirmant l'intégration Batch API ↔ Graphiti, conclusion notée dans `plans/notes/spike-batch.md`.

---

## 11. Configuration — clés portées par C7

```python
class AdminCfg(BaseModel):
    session_hours: int = 8
    login_max_attempts: int = 5
    prefill_model: str = "<deepseek-v4-flash>"
    prefill_provider: Literal["openrouter", "anthropic"] = "openrouter"
    prefill_input_tokens: int = 2000
    batch_min_docs: int = 5

class QueueCfg(BaseModel):
    concurrency: int = 2
    max_attempts: int = 3
    backoff_base_s: int = 30
    stale_after_s: int = 300
    deferred_graph_window: str = "22:00-06:00"
```

---

## 12. Sous-tâches (P5)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C7.1 | Authentification : session, CSRF, limitation des tentatives | Sans session → redirection ; formulaire sans CSRF → 403 |
| C7.2 | `JobQueue` + worker + reprise | Gateway tué en plein job → reprise au redémarrage |
| C7.3 | Dépôt : contrôles, empreinte, versions | Fichier déguisé (extension trompeuse) refusé ; doublon détecté |
| C7.4 | Pré-remplissage + écran de validation | Champ requis vide → « Valider » désactivé |
| C7.5 | Suivi par document (HTMX) | Statut par étape visible |
| C7.6 | Saisie manuelle | Fiche et provenance identiques à une écriture MCP équivalente |
| C7.7 | Listes fermées | Proposition LLM hors liste rejetée |
| C7.8 | Audit par auteur + vue entité | Liste « ce que Claude a retenu » avec `context` |
| C7.9 | Invalider / corriger / retirer / purger | **Critère P5** : purge → aucune trace résiduelle |
| C7.10 | Écran d'intégrité | Orphelin injecté → visible |
| C7.11 | Spike Batch API + lots de pré-remplissage | Note de spike ; coût d'un lot mesuré |
| C7.12 | Ingestion du corpus pilote **par l'interface uniquement** | **Critère P5** : bout en bout, auditable |

### P6 (◐)

| ID | Tâche |
| :---- | :---- |
| C7.13 | Écran de candidats doublons d'entités et fusion (avec C2.16) |
| C7.14 | Tableau des coûts (par document, par page, par étape) depuis `LLMCallCounter` |

---

## 13. Tests

- **Unitaires** : contrôle de type de fichier, validation du JSON de pré-remplissage (valeurs hors liste), transitions de jobs.
- **Intégration** (client HTTP de test) : parcours de dépôt complet ; reprise après arrêt ; équivalence MCP ↔ `/admin` ; purge.
- **Sécurité** : CSRF, cookies, accès sans session, téléversement trop gros, nom de fichier malveillant (chemin relatif).
- **Recette manuelle** : ingestion du corpus pilote, notée dans le suivi du plan principal.

## 14. Risques

| Risque | Mitigation |
| :---- | :---- |
| Métadonnées mal normalisées | Listes fermées, validation obligatoire, aucune création implicite |
| Pré-remplissage erroné accepté par réflexe | Indication visuelle des confiances basses, extrait de preuve affiché |
| Batch API incompatible avec Graphiti | Batch limité aux appels indépendants ; mode différé (§A2) |
| Interface exposée | Jeton admin distinct, CSRF, jamais d'exposition sans proxy HTTPS |
| Worker unique | Suffisant pour le pilote ; découplage en processus séparé hors périmètre |

## 15. Definition of Done

- [ ] Aucun chemin d'écriture propre à l'interface (revue de code + test d'équivalence).
- [ ] Corpus pilote ingéré par l'interface seule, auditable.
- [ ] Purge définitive démontrée sans trace résiduelle.
