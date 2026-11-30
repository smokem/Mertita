# C4 — Routeur à trois niveaux

**Plan unitaire · Mertita**

|  |  |
| :---- | :---- |
| Plan principal | [`IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md) §3 (C4) |
| Spec (par titre) | §5 Le routeur à trois niveaux · §6 Outils MCP (`confidence`, `strategy_used`) · §9 Budget (déduplication) · §12 Risques (latence L3) |
| Phases | P3 niveaux 1-2 (◐) · **P4 niveau 3 livré (●)** · P6 (◐) |
| Dépend de | C2 (`search_facts`, gabarits Cypher), C3 (`search`, embeddings), C1 (budget, compteur LLM, `query_log`) |
| Fournit à | C1 (`MemoryRouter.search`) |

---

## 1. Rôle et périmètre

Pour chaque `memory_search`, C4 :

1. choisit la stratégie (`L1-facts`, `L1-docs`, `L2-hybrid`, `L3-agentic`) ;
2. l'exécute ;
3. calcule les **signaux de confiance** et **escalade** vers L3 si nécessaire ;
4. fusionne, re-classe, déduplique ;
5. remet une liste classée à C1, qui applique le budget de contexte.

Contraintes de la spec :

- niveaux 1 et 2 : **zéro appel LLM de génération** (la classification est le seul appel autorisé) ;
- latence cible : < 500 ms (L1), 1-2 s (L2) ;
- L3 : boucle bornée à 4 itérations, timeout global 60 s ;
- répartition cible : L1 60-70 %, L2 20-25 %, L3 10-15 %.

---

## 2. Arborescence

```
gateway/app/router/
├─ router.py            # MemoryRouter.search(request) → RoutedResult
├─ types.py             # Classification, RoutedResult, ConfidenceReport
├─ classifier.py        # RuleClassifier, LLMClassifier, CompositeClassifier
├─ rules/
│  ├─ patterns.fr.yaml
│  ├─ patterns.en.yaml
│  └─ patterns.ar.yaml
├─ level1.py
├─ level2.py
├─ fusion.py            # rrf(), dedup()
├─ reranker.py          # bge-reranker-v2-m3 local
├─ confidence.py        # signaux + niveau
├─ agentic/
│  ├─ loop.py           # AgenticLoop (L3)
│  ├─ tools.py          # outils internes de la boucle
│  └─ prompts/          # decompose.md, critique.md, synthesize.md (FR)
└─ budget.py            # propriété C1
gateway/tests/router/
eval/router_queries.yaml    # jeu des 30 requêtes
eval/multihop_queries.yaml  # questions multi-sauts (P4)
```

---

## 3. Flux de décision

```
memory_search(query, mode, filters)
  │
  ├─ mode = facts      → L1-facts   (pas d'escalade : choix explicite)
  ├─ mode = documents  → L1-docs    (pas d'escalade)
  ├─ mode = deep       → L3-agentic
  └─ mode = auto
        │
        ├─ RuleClassifier → (stratégie, confiance_règle)
        │     confiance_règle ≥ router.rules_min_confidence ? ── oui ──┐
        │     non → LLMClassifier (timeout router.classifier_timeout_s) │
        │             échec / indisponible → L2-hybrid (défaut sûr)     │
        ▼                                                               ▼
        exécution L1 / L2 / L3
        │
        ├─ signaux de confiance
        │     niveau = low ET stratégie ≠ L3 ? → escalade L3 (escalated=true)
        ▼
        dédup → C1 (budget) → réponse { results, confidence, strategy_used }
```

`strategy_used` reflète la stratégie **finale** ; `query_log.escalated` garde la trace de l'escalade.

---

## 4. Classification (`classifier.py`)

### Sortie

```python
class Classification(BaseModel):
    strategy: Strategy
    confidence: float                 # 0-1
    entities: list[str] = []          # entités repérées (pour les signaux)
    needs_citation: bool = False      # « que dit le document… », « cite… »
    source: Literal["rules", "llm", "fallback"]
    reason: str
```

### Règles (rapides, déterministes, FR/EN/AR)

| Signal | Exemples (FR) | Tend vers |
| :---- | :---- | :---- |
| Demande de passage / citation | « retrouve le passage », « que dit le rapport », « cite », guillemets | `L1-docs`, `needs_citation` |
| Filtre `doc_type` explicite | — | `L1-docs` |
| Question factuelle courte | « qui », « quand », « quel est le statut », « contact chez » ; ≤ 15 mots | `L1-facts` |
| Mélange faits + contenu | « ce qu'on sait de X et ce que disent nos livrables », « résume » | `L2-hybrid` |
| Multi-sauts / comparaison / temporalité | « contredit », « compare », « entre X et Y », « depuis », « évolution », « qu'est-ce qui a changé » ; ≥ 2 entités de clients/projets distincts (listes fermées C6) | `L3-agentic` |

Les motifs vivent dans `rules/patterns.<lang>.yaml` (pas dans le code), avec un poids par motif. La confiance des règles = marge entre la meilleure et la deuxième stratégie.

### LLM économique (second recours)

- Modèle et fournisseur **en configuration** : le plan prévoit DeepSeek V4 Flash via OpenRouter, la spec Claude Haiku → divergence à arbitrer (§A1). Le code supporte les deux.
- Prompt court en français, sortie JSON stricte (`strategy`, `entities`, `needs_citation`), température 0, `max_tokens` ≈ 80.
- Timeout `router.classifier_timeout_s` (1,5 s). Échec, JSON invalide ou clé absente → `L2-hybrid` avec `source="fallback"` (test de fin de P3 : classifieur indisponible → pas d'échec).
- Latence : un appel réseau peut à lui seul consommer le budget de 500 ms du niveau 1. La latence L1 est donc mesurée **séparément** pour les requêtes tranchées par les règles et pour celles qui passent par le LLM (§A14). Objectif : les règles tranchent la majorité des requêtes L1.

---

## 5. Niveau 1 (`level1.py`)

- `L1-facts` → `GraphMemory.search_facts(query, filters, k=router.l1_k)`.
- `L1-docs` → `DocumentMemory.search(embed_query(query), filters, k=router.l1_k)`.
- Pas de re-ranker (latence). Scores natifs normalisés.
- Aucun appel LLM : vérifié par `LLMCallCounter` (rôle `generation` = 0).

---

## 6. Niveau 2 (`level2.py`, `fusion.py`, `reranker.py`)

1. **Parallèle** : `asyncio.gather` des deux recherches (`k = router.l2_k_per_source`, 20), chacune sous `router.l2_source_timeout_s`. Une source en échec → résultats de l'autre seule + signal `degraded_source`.
2. **RRF** : `score(d) = Σ_s 1 / (fusion.rrf_k + rang_s(d))`, `rrf_k = 60`.
3. **Re-ranking** : les `fusion.rerank_top_m` (20) premiers passent au cross-encoder `bge-reranker-v2-m3` sur `(query, content)`, troncature `fusion.rerank_max_length` (512). Score final = sigmoïde du score du re-ranker.
4. **Déduplication** (`fusion.dedup_threshold = 0,92`, cosinus) :
   - vecteurs déjà disponibles (embedding de l'arête Graphiti, vecteur du chunk avec `with_vectors=True`) — même modèle bge-m3 des deux côtés (C2/C3) ;
   - on garde l'item le mieux classé ;
   - doublon **fait ↔ chunk** : on garde le fait (≈ 10× plus économe, spec §9) et on ajoute le `doc_id` du chunk à `corroborated_by`. La redondance sert la validation croisée, pas la répétition.
5. Liste classée → C1.

Latence du re-ranker sur CPU : 20 paires × 512 tokens avec un modèle de 568 M de paramètres peut dépasser 1 s. Mesure dès C4.6 ; leviers par ordre : réduire `rerank_top_m`, `rerank_max_length` à 384, ONNX int8, modèle plus petit (`bge-reranker-base`).

---

## 7. Signaux de confiance (`confidence.py`)

| Signal | Calcul | Effet |
| :---- | :---- | :---- |
| `coverage` | Nombre d'items au-dessus du seuil propre à la source (`confidence.min_score_graph`, `confidence.min_cosine_docs`, `confidence.min_rerank` en L2) | `< confidence.low_coverage` → low ; `≥ confidence.high_coverage` → candidat high |
| `entity_missing` | Entités de la classification (et correspondances des listes fermées) absentes du graphe (index des noms en cache, rafraîchi à chaque ingestion) | low |
| `conflict` | v1 heuristique : parmi les premiers résultats, faits sur la même paire d'entités avec des validités qui se chevauchent et des contenus divergents, ou fait courant + version invalidée pertinente | medium au mieux ; signale à L3 |
| `degraded_source` | Une source en échec en L2 | medium au mieux |

Niveau : `high` si couverture haute et aucun signal négatif ; `low` si couverture basse ou entité absente ; sinon `medium`.

La détection fine de contradictions **entre graphe et documents** est laissée à l'étape de critique du niveau 3. Les seuils sont des valeurs initiales calibrées en P6.

---

## 8. Niveau 3 agentique (`agentic/`)

### Outils internes de la boucle

| Outil | Implémentation |
| :---- | :---- |
| `search_facts(query, filters, include_history)` | C2 |
| `search_documents(query, filters)` | C3 |
| `graph_template(name, params)` | Gabarits Cypher en lecture seule de C2 (pas de Cypher libre) |
| `explore_entity(name, depth)` | C2 |

### Boucle

```
état = { question, filtres, preuves: {id → hit}, itération: 0 }

1. Décomposition (Sonnet) → ≤ agentic.max_subqueries sous-requêtes {outil, paramètres, but}
2. Boucle (itération ≤ agentic.max_iterations = 4) :
     a. exécution ciblée, en parallèle (≤ agentic.concurrency), ajout aux preuves (dédupliquées)
     b. critique (Sonnet) → { couvert: bool, manques: [...], contradictions: [...], prochaines_requêtes: [...] }
     c. couvert, plus rien à demander, ou temps restant < agentic.synthesis_reserve_s → sortie
3. Synthèse (Sonnet) : réponse compacte, chaque affirmation rattachée à des identifiants de preuves
```

Règles :

- **Aucune connaissance extérieure** : la synthèse s'appuie uniquement sur les preuves. Pas de preuve → réponse explicite « aucune information en mémoire sur … », `confidence: low` (test P4 : entité absente → pas d'invention).
- Boucle qui n'aboutit pas → arrêt à 4 itérations, synthèse partielle, `confidence: low`, manques listés dans `notice`.
- **Timeout global** 60 s (`asyncio.timeout`) avec réserve de synthèse ; si même la synthèse n'a pas le temps, renvoi des meilleures preuves brutes, `confidence: low`.
- Sortie : `synthesis` (texte) + preuves citées en `results` (soumis au budget C1). Le champ `synthesis` n'existe pas dans le schéma de la spec (§A9).
- **Prompt caching** sur les prompts système et les définitions d'outils (stables d'un appel à l'autre).
- **Progression** : notification MCP à chaque étape (« itération 2/4 : recherche des décisions du client Y ») si le client la supporte.

### Escalade

- *A priori* : classification `L3-agentic`.
- *A posteriori* : confiance `low` après L1/L2 en mode `auto`. Les preuves déjà obtenues amorcent l'état de la boucle (pas de recherche refaite).
- *Client* : Claude relance en `mode: "deep"` (spec §6).
- Taux d'escalade = (requêtes finies en L3) ÷ (requêtes `auto`), depuis `query_log`.

---

## 9. Jeu des 30 requêtes (`eval/router_queries.yaml`)

```yaml
- id: q01
  query: "Qui est le contact chez Acme ?"
  lang: fr
  filters: null
  expected_strategy: L1-facts
  note: "question factuelle courte"
- id: q17
  query: "ما الذي تقوله الوثيقة عن شروط الدفع؟"
  lang: ar
  expected_strategy: L1-docs
```

Composition visée (proche de la répartition cible) : **11 `L1-facts`, 8 `L1-docs`, 7 `L2-hybrid`, 4 `L3-agentic`**, dans les trois langues (au moins 6 en arabe et 6 en anglais).

Deux modes d'exécution :

- **CI (chaque commit)** : classification seule ; réponses du LLM classifieur rejouées depuis des enregistrements (`eval/fixtures/classifier_cassettes/`) → déterministe, sans clé API.
- **Intégration (manuel / nocturne)** : bout en bout sur le corpus pilote, avec escalade ; mesure de latence par niveau.

`eval/multihop_queries.yaml` (P4) : 8-10 questions multi-sauts avec réponse attendue et preuves attendues.

---

## 10. Configuration — clés portées par C4

```python
class RouterCfg(BaseModel):
    rules_min_confidence: float = 0.6
    classifier_model: str = "<deepseek-v4-flash | claude-haiku>"   # §A1
    classifier_provider: Literal["openrouter", "anthropic"] = "openrouter"
    classifier_timeout_s: float = 1.5
    l1_k: int = 10
    l2_k_per_source: int = 20
    l2_source_timeout_s: float = 1.5

class FusionCfg(BaseModel):
    rrf_k: int = 60
    rerank_top_m: int = 20
    rerank_max_length: int = 512
    dedup_threshold: float = 0.92

class ConfidenceCfg(BaseModel):
    min_score_graph: float = 0.3
    min_cosine_docs: float = 0.5
    min_rerank: float = 0.5
    low_coverage: int = 2
    high_coverage: int = 4

class AgenticCfg(BaseModel):
    model: str = "<id Sonnet>"
    max_iterations: int = 4
    max_subqueries: int = 4
    concurrency: int = 4
    timeout_s: float = 60.0
    synthesis_reserve_s: float = 12.0
```

---

## 11. Sous-tâches par phase

### P3 — Routeur et fusion (◐)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C4.1 | Types + squelette `MemoryRouter` (modes explicites) | `mode=facts/documents` routés sans classifieur |
| C4.2 | `RuleClassifier` + motifs FR/EN/AR | Précision sur les 30 requêtes (règles seules) mesurée |
| C4.3 | `LLMClassifier` + repli | Clé absente / timeout → `L2-hybrid`, pas d'échec |
| C4.4 | Niveau 1 | Latence < 500 ms (règles) |
| C4.5 | Niveau 2 parallèle + RRF | Une source arrêtée → résultats partiels, `degraded_source` |
| C4.6 | Re-ranker local + mesure de latence | L2 en 1-2 s sur la machine cible |
| C4.7 | Déduplication + `corroborated_by` | Fait et chunk identiques → un seul item |
| C4.8 | Signaux de confiance | Cas de fixture high/medium/low |
| C4.9 | Instrumentation `LLMCallCounter` | Zéro appel de génération en L1/L2 |
| C4.10 | Jeu des 30 requêtes + test CI | **Critère P3** : `strategy_used` correct sur les 30 |

### P4 — Niveau 3 (●)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| C4.11 | Outils internes (dont gabarits Cypher de C2) | Tests unitaires par outil |
| C4.12 | Boucle décomposition → exécution → critique → synthèse | Questions multi-sauts du jeu résolues |
| C4.13 | Escalade a posteriori (amorçage par les preuves L1/L2) | Entité absente → escalade puis « aucune information » |
| C4.14 | Timeout, réserve de synthèse, résultat partiel | Boucle sans issue → arrêt à 4, `confidence: low` |
| C4.15 | Prompt caching + progression MCP | Tokens en cache visibles dans l'usage |
| C4.16 | Mesure du taux d'escalade | **Critère P4** : ≈ 10-15 % |

### P6 — Calibrage (◐)

| ID | Tâche |
| :---- | :---- |
| C4.17 | Calibrage des seuils de confiance et de `rules_min_confidence` sur 50-100 questions |
| C4.18 | Coût moyen par niveau ; ajustement de `max_subqueries` / `max_iterations` |

---

## 12. Tests

- **Unitaires** : RRF (cas connus), dédup (seuil, préférence fait), niveau de confiance, analyse des motifs FR/EN/AR, timeout de la boucle (horloge simulée).
- **Contrat** : la sortie du LLM classifieur invalide est rejetée proprement.
- **CI** : jeu des 30 requêtes en mode déterministe.
- **Intégration** : latences par niveau, multi-sauts, taux d'escalade.

## 13. Risques

| Risque | Mitigation |
| :---- | :---- |
| Latence L1 avec appel au classifieur | Règles d'abord ; mesure séparée (§A14) |
| Latence du re-ranker sur CPU | Paramètres réduits, ONNX int8, modèle plus petit |
| Escalade trop fréquente (coût) ou trop rare (qualité) | Seuils en configuration, calibrage P6 |
| Invention en L3 | Synthèse limitée aux preuves, test « entité absente » |
| Cypher dangereux | Gabarits en lecture seule uniquement |

## 14. Definition of Done

- [ ] Critères P3 et P4 démontrés et notés dans le plan principal.
- [ ] Zéro appel LLM de génération en L1/L2, prouvé par compteur.
- [ ] Toutes les valeurs (seuils, k, timeouts, modèles) dans `config.py`.
