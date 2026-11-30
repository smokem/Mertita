# Mertita — Points à arbitrer avant / pendant l'exécution

**Annexe aux plans unitaires · 30 novembre 2026**

Le plan principal impose que tout écart de conception soit **remonté et arbitré, pas absorbé silencieusement**. Cette annexe liste les écarts constatés en rédigeant les plans C1-C7 : divergences entre la spec jointe et le plan principal, et hypothèses techniques non vérifiées. Chaque point a une recommandation ; les plans unitaires appliquent la recommandation par défaut, de façon réversible (configuration), en attendant la décision.

Légende : **Bloquant** = à trancher avant la phase indiquée · **Spike** = à vérifier par un essai court · **Mineur** = convention.

---

## Synthèse

| # | Sujet | Nature | À trancher avant | Composants |
| :---- | :---- | :---- | :---- | :---- |
| A1 | Modèle de classification : Haiku (spec) ou DeepSeek V4 Flash (plan) | Divergence spec/plan | P3 | C4 |
| A2 | Batch API incompatible avec l'extraction Graphiti | Hypothèse non vérifiée | P5 | C2, C3, C7 |
| A3 | Purge : invalidation (spec) ou aucune trace (plan) | Divergence spec/plan | P5 | C5, C7 |
| A4 | `author=user` via MCP sans `context` | Faille de la règle de provenance | P1 | C5 |
| A5 | Authentification claude.ai (OAuth ?) ; jeton admin distinct — URL HTTPS réglée par le VPS | Hypothèse non vérifiée | P0 | C1, C7 |
| A6 | Images Docker `:latest` dans la spec | Contradiction avec l'épinglage | P0 | C1 |
| A7 | ~~RAM : ~4 Go annoncés~~ — **réglé** : VPS 12 Go, modèles en fp32 | Dimensionnement | — | C1, C3, C4 |
| A8 | Provenance dans les métadonnées d'épisode Graphiti | Spike | P1 | C2, C5 |
| A9 | Champ `synthesis` absent du schéma de `memory_search` | Extension de la spec | P4 | C1, C4 |
| A10 | Stratégie de `group_id` Graphiti | Décision de conception | P1 | C2, C6 |
| A11 | Numérotation des sections et contenu absent de la spec jointe | Version de spec | Immédiat | Tous |
| A12 | Format des emails (`.eml`) | Périmètre | P2 | C3 |
| A13 | Nommage `projet` / `project` | Mineur | P2 | C3 |
| A14 | Latence L1 < 500 ms avec appel au classifieur ; latence du re-ranker | Objectif de performance | P3 | C4 |
| A15 | VPS fourni par le formateur : dédié ou partagé ? | Environnement | P0 | C1 |
| A16 | Données hébergées au Canada (OVH CA) | Conformité | Avant toute donnée client réelle | C1, C6 |

---

## A1 — Modèle de classification

- **Spec §5** : Claude Haiku. **Plan principal (P3, §6)** : DeepSeek V4 Flash via OpenRouter, avec `OPENROUTER_API_KEY`.
- Le choix d'un modèle par rôle est une **décision d'architecture** (spec §5, « attribution des modèles par rôle ») ; selon la règle de préséance du plan, la spec fait foi tant que l'écart n'est pas arbitré.
- **Recommandation** : arbitrer formellement en faveur du plan si le motif est le coût, et mettre la spec à jour. Le code supporte les deux (`router.classifier_provider`), l'A/B de P6 peut trancher sur données réelles (précision des 30 requêtes, latence, coût).
- Même question pour le pré-remplissage des fiches (C7) — absent de la spec.

## A2 — Batch API et extraction Graphiti

- **Spec §8 et §9** : Batch API (−50 %) pour toute l'ingestion, y compris les épisodes Graphiti.
- Problème : l'extraction Graphiti enchaîne plusieurs appels LLM dépendants pour chaque épisode ; la Batch API rend ses résultats de façon asynchrone (jusqu'à 24 h). Les combiner suppose de réécrire le pipeline d'extraction hors de Graphiti.
- **Recommandation** : Batch API pour les appels indépendants (pré-remplissage C7, en-têtes contextuels C3) ; API standard pour Graphiti, avec mode « différé » en heures creuses ; spike d'une demi-journée en P5 pour confirmer (C7.11). Conséquence : l'hypothèse « −50 % sur l'extraction » de la spec est à retirer des estimations de coût jusqu'à preuve du contraire.

## A3 — Purge

- **Spec §8** : purge = retrait des chunks **et invalidation** des faits dérivés ; **§7** : invalidation par défaut, « purge définitive via l'interface ».
- **Plan P5** : purge complète → « aucune trace résiduelle dans Qdrant ni dans le graphe ».
- **Recommandation** : deux opérations distinctes (C5 §8) — **retrait** (conforme spec §8, historique conservé) et **purge définitive** (conforme plan P5, ne laisse qu'une pierre tombale d'audit). Le critère P5 s'applique à la purge définitive.

## A4 — `author=user` via MCP

- **Spec §6-§7** : `context` obligatoire seulement si `author=claude`. Or `author` est un paramètre de `memory_store` : Claude peut envoyer `author=user` et contourner l'obligation.
- **Options** : (a) accepter, auditer à part les écritures MCP `author=user` ; (b) exiger aussi `context` pour `author=user` via MCP (« l'utilisatrice m'a demandé de retenir… ») ; (c) interdire `author=user` via MCP (réservé à `/admin`).
- **Recommandation** : (b). C'est une ligne de description d'outil et une règle de validation (`provenance.require_context_for_mcp_user = true`) ; l'auditabilité reste complète.

## A5 — Authentification des clients

- **URL HTTPS publique : réglée.** Le VPS OVH expose `https://vps-f564aa93.vps.ovh.ca/mcp` derrière Caddy (certificat Let's Encrypt sur le nom d'hôte OVH). Plus besoin de tunnel.
- **claude.ai** : reste à vérifier si le connecteur personnalisé accepte un en-tête Bearer statique ou exige OAuth. À vérifier sur la documentation à jour avant de promettre claude.ai.
- **Claude Desktop** : la syntaxe de configuration de la spec §10 (`"transport": "http"`, `headers`) est à vérifier contre la version installée ; repli : proxy `mcp-remote` avec en-tête.
- **Claude Code** : `claude mcp add --transport http … --header "Authorization: Bearer …"` — client de développement recommandé.
- **Recommandation** : critère P0 démontré sur Claude Desktop (ou Code en repli) ; décision OAuth reportée à l'ouverture de claude.ai. Jeton admin (`ADMIN_AUTH_TOKEN`) distinct du jeton MCP.

## A6 — Images `:latest`

- Le squelette `docker-compose` de la spec utilise `falkordb/falkordb:latest` et `qdrant/qdrant:latest`, ce qui contredit la règle « versions épinglées » du plan.
- **Recommandation** : tags explicites (idéalement digests) dans `docker-compose.yml` ; montée de version testée comme pour Graphiti et le SDK MCP. Ports liés à `127.0.0.1` (la spec expose 6379/6333/8000 sur toutes les interfaces).

## A7 — Mémoire vive

- Plan §6 : « environ 4 Go de RAM libre ». bge-m3 et bge-reranker-v2-m3 font chacun ~568 M de paramètres (~2,3 Go en fp32), plus FalkorDB et Qdrant.
- **Réglé (30/11/2026)** : VPS OVH de 6 vCore, 12 Go RAM, 100 Go. Budget : Gateway 7 Go, FalkorDB 1 Go, Qdrant 1 Go, Caddy 128 Mo, système ~1 Go, réserve ~2 Go + 4 Go de swap. Les modèles tournent en fp32, sans quantification. Détail : [`IMPLEMENTATION_PLAN.md`](../IMPLEMENTATION_PLAN.md) §10, « Budget de ressources ».
- Reste à faire : mesurer la mémoire réelle après chargement (D.7) et la latence du re-ranker (C4.6). La quantification ONNX int8 reste un levier de latence, plus de mémoire.

## A15 — VPS fourni par le formateur

- Le serveur a été fourni par le formateur. S'il est **partagé** avec d'autres participants : conflit sur les ports 80/443 (un seul Caddy possible), le groupe `docker` donne un accès root à tous, et les données de la mémoire seraient lisibles par les autres comptes.
- **Recommandation** : confirmer auprès du formateur que le VPS est dédié. S'il est partagé, se coordonner sur un seul reverse proxy (un sous-chemin ou un port par projet) et ne mettre aucune donnée client réelle dessus.
- Vérifier aussi la durée de mise à disposition : si le VPS est repris en fin de formation, prévoir la restauration ailleurs à partir des sauvegardes.

## A16 — Données hébergées au Canada

- `vps.ovh.ca` et le préfixe IPv6 `2607:5300::` indiquent un datacenter OVH au Canada, et non en France.
- Sans importance pour le pilote avec des données de test. Pour de vraies données clients (européennes ou tunisiennes), le lieu d'hébergement peut avoir des conséquences contractuelles ou réglementaires.
- **Recommandation** : pilote sur ce VPS ; avant d'ingérer des documents clients réels, vérifier les exigences des clients et, si besoin, migrer vers un datacenter européen (la migration se fait par sauvegarde/restauration, [plan principal](../IMPLEMENTATION_PLAN.md) §10, étape 8).

## A8 — Provenance dans Graphiti

- **Spec §7** : provenance « stockée dans les métadonnées de l'épisode Graphiti ». Les épisodes Graphiti n'offrent pas forcément de champ de métadonnées libre (à confirmer, spike C2 S4).
- **Recommandation** : SQLite = source de vérité ; copie compacte dans `source_description` ; propagation aux faits par jointure arête → épisode → `doc_id`. Fonctionnellement équivalent ; à acter comme précision de la spec.

## A9 — Sortie du niveau 3

- Le schéma de retour de `memory_search` (spec §6) ne prévoit que des résultats `fact | chunk`. Le niveau 3 produit une **synthèse**.
- **Options** : (a) champ `synthesis` au premier niveau, preuves dans `results` ; (b) `source_type: "synthesis"` dans `results`.
- **Recommandation** : (a) — le contrat existant n'est pas modifié, seulement étendu.

## A10 — `group_id` Graphiti

- Non traité par la spec. Options : (a) un groupe unique, filtrage client par attributs ; (b) un groupe par client + `interne`.
- (b) donne le filtrage par client nativement et isole les données clients, mais une même personne présente chez deux clients devient deux nœuds, et changer le client d'un document impose une réindexation graphe.
- **Recommandation** : (b) pour le pilote (un seul client, coût nul), réévaluation avant l'ingestion massive.

## A11 — Version de la spec

- Le plan principal cite des sections qui n'existent pas dans la spec jointe (v1.0, 12 sections) : §9.4, §9.5, §9.6, §11 (docker-compose — en réalité §10), §13 (risques — en réalité §12) ; il renvoie la fiche canonique à §9, qui traite du budget de contexte.
- Plusieurs éléments du plan sont **absents** de la spec jointe : fiche canonique et `doc_id`, *contextual retrieval*, traitements par type de source, saisie assistée, listes fermées, DeepSeek.
- Hypothèse : le plan a été écrit contre une version plus récente de la spec.
- **Action** : retrouver cette version et la placer comme référence, ou mettre à jour les renvois du plan. En attendant, les plans unitaires citent la spec **par titre** et conçoivent les éléments manquants à partir de la description du plan principal.

## A12 — Emails

- Formats acceptés : PDF, DOCX, TXT, MD. Le traitement « email » suppose donc un export.
- **Recommandation** : ajouter `.eml` (bibliothèque standard Python, coût faible) si les emails sont une part importante du corpus pilote ; sinon export TXT/PDF.

## A13 — Nommage des champs

- Plan P2 : index Qdrant sur `client`, `projet`, `date_document`, `type`. Convention du plan : identifiants en anglais ; paramètre `filters.project` dans la spec.
- **Recommandation** : `client`, `project`, `date_document`, `doc_type` partout (C3).

## A14 — Latences

- L1 < 500 ms : un appel réseau au classifieur LLM peut consommer à lui seul ce budget. Mesurer séparément les requêtes tranchées par les règles et celles qui passent par le LLM ; l'objectif s'applique sans condition au premier cas.
- L2 1-2 s : le re-ranker local sur CPU peut dépasser 1 s pour 20 paires. Leviers listés en C4 §6.
- **Recommandation** : préciser le critère de sortie P3 en ce sens.
