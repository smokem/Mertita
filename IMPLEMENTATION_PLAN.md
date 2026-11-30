# Mertita — Plan principal d'implémentation

**Mémoire hybride pour Claude — Memory Gateway MCP unifié**

|  |  |
| :---- | :---- |
| Version | 1.0 |
| Date | 10 août 2026 |
| Spécification de référence | [`mertita-memoire-hybride-claude.html`](file:///C:/Users/k_bou/OneDrive/Documents/mertita-memoire-hybride-claude.html) |
| Statut | Prêt pour exécution — phase 0 à démarrer |

---

## 1\. Contexte et objectif

La spécification décrit un système dotant Claude d'une mémoire persistante externe, interrogée via MCP. Elle est **figée** : ce plan ne la rediscute pas, il la traduit en travail exécutable.

**Ce document est le point d'entrée unique.** Il répond à *quoi faire, dans quel ordre, avec quel critère de sortie*. Chaque étape renvoie à un **plan unitaire de composant** (dossier [`plans/`](http://plans/)) qui répond à *comment le construire*.

Règle de préséance en cas de divergence : la spec HTML fait foi sur les **décisions d'architecture** ; ce plan et les plans unitaires font foi sur la **méthode d'exécution**. Tout écart de conception constaté pendant la réalisation doit être remonté et arbitré, pas absorbé silencieusement.

### Portée

Dans le périmètre :

- Le service Gateway (FastAPI) exposant 4 outils MCP, incluant l'interface `/admin`.  
- Les deux mémoires (Graphiti/FalkorDB, Qdrant) et leurs pipelines d'ingestion.  
- Le routeur à trois niveaux, la fusion, le budget de contexte, la provenance.  
- Le corpus **pilote** (un client, un projet) — pas l'ingestion massive de l'historique.

Hors périmètre (à traiter après phase 6\) :

- Ingestion du corpus historique complet.  
- Migration PostgreSQL, hébergement cloud managé, haute disponibilité.  
- Anonymisation systématique des données clients (mécanisme prévu, activation ultérieure).

---

## 2\. Vue d'ensemble de l'architecture

Claude ne voit **qu'un seul serveur MCP**. Toute la complexité est interne au Gateway.

```
Clients Claude ──MCP/HTTP──> MEMORY GATEWAY (FastAPI)
                              ├── Routeur 3 niveaux
                              ├── Fusion RRF + re-ranking
                              ├── Budget de contexte
                              ├── Provenance (écritures)
                              └── Pipeline d'ingestion
                                   │
      ┌────────────────────────────┼────────────────────────┐
      ▼                            ▼                        ▼
 Graphiti / FalkorDB          Qdrant                  SQLite + fichiers
 (mémoire factuelle)     (mémoire documentaire)     (fiches canoniques,
                                                      stockage brut)
                                   ▲
                          Interface /admin (dépôt, saisie, audit)
```

Deux invariants structurants, à ne jamais contourner :

1. **Un seul point d'entrée MCP.** Graphiti est une *bibliothèque Python* dans le Gateway, pas un serveur MCP séparé. Exposer deux serveurs reviendrait à déléguer le routage à Claude — exactement ce que l'abstraction doit éviter.  
2. **Rien n'entre dans un index sans fiche canonique.** Les index (Qdrant, graphe) sont des *dérivés* reconstructibles ; le couple `SQLite + fichiers bruts` est la source de vérité. Voir [C6](http://plans/composant-06-metadonnees-fiche-canonique.md).

Détail : §3 et §4 de la spec.

---

## 3\. Index des plans unitaires

| \# | Composant | Rôle | Sections spec | Statut |
| :---- | :---- | :---- | :---- | :---- |
| **C1** | [Gateway & MCP](http://plans/composant-01-gateway-mcp.md) | Service FastAPI, 4 outils MCP, transport HTTP, auth Bearer, budget de contexte | §3, §6, §10, §11 | À faire |
| **C2** | [Graphiti & FalkorDB](http://plans/composant-02-graphiti-falkordb.md) | Mémoire factuelle, ontologie Pydantic, bi-temporalité, extraction | §2.1, §4, §5 | À faire |
| **C3** | [Qdrant & pipeline documentaire](http://plans/composant-03-qdrant-pipeline-doc.md) | Chunking contextuel, embeddings, filtrage payload, versionnement | §2.2, §4, §9.4 | À faire |
| **C4** | [Routeur 3 niveaux](http://plans/composant-04-routeur-3-niveaux.md) | Classification, RRF \+ re-ranker, signaux de confiance, boucle agentique | §5, §10 | À faire |
| **C5** | [Provenance](http://plans/composant-05-provenance.md) | Écriture tracée, `author=claude` \+ `context` obligatoire, invalidation | §6, §7 | À faire |
| **C6** | [Métadonnées & fiche canonique](http://plans/composant-06-metadonnees-fiche-canonique.md) | SQLite, `doc_id` comme clé de jointure, propagation, garantie structurelle | §9 | À faire |
| **C7** | [Interface d'ingestion](http://plans/composant-07-interface-ingestion.md) | Routes `/admin` : dépôt, saisie manuelle, audit, purge, saisie assistée | §8, §9.6 | À faire |

---

## 4\. Séquencement par phase

Chaque phase se termine par un **critère de sortie vérifiable**. Une phase n'est pas close tant que son critère n'est pas démontré — pas « le code est écrit », mais « le comportement est observé ».

### Phase 0 — Socle · 2-3 jours

**Objectif** — Une infrastructure qui démarre et un aller-retour MCP réel avec Claude.

Composants mobilisés : [C1](http://plans/composant-01-gateway-mcp.md) (squelette), infra de [C2](http://plans/composant-02-graphiti-falkordb.md) et [C3](http://plans/composant-03-qdrant-pipeline-doc.md).

Travaux :

- [ ] Structure du dépôt (§7 ci-dessous), `pyproject.toml` avec versions **épinglées**.  
- [ ] `docker-compose.yml` : FalkorDB, Qdrant, Gateway (squelette spec §11).  
- [ ] Gateway FastAPI minimal : `/health`, montage MCP en HTTP streamable, auth Bearer.  
- [ ] Outil MCP `memory_status` renvoyant la santé des trois services (première implémentation réelle, pas un « hello world » jetable).  
- [ ] Déploiement sur le VPS OVH : sécurisation, Docker, Caddy en HTTPS, sauvegardes (tâches D.1 à D.7, §10).  
- [ ] Déclaration du serveur dans Claude Desktop (`https://vps-f564aa93.vps.ovh.ca/mcp`) ; vérification de l'accès HTTPS.

**Critère de sortie** — Depuis Claude Desktop, un appel à `memory_status` renvoie l'état réel de FalkorDB et Qdrant.

Tests de fin de phase :

- `docker compose up` démarre les trois services sans erreur, données persistées dans `./data/`.  
- Appel MCP sans jeton Bearer → rejeté (401).  
- Arrêt de Qdrant → `memory_status` le signale au lieu de planter.

---

### Phase 1 — Mémoire factuelle · 1 semaine

**Objectif** — Claude mémorise et retrouve des faits d'une session à l'autre, avec provenance.

Composants : [C2](http://plans/composant-02-graphiti-falkordb.md), [C1](http://plans/composant-01-gateway-mcp.md), [C5](http://plans/composant-05-provenance.md), [C6](http://plans/composant-06-metadonnees-fiche-canonique.md) (partiel — fiches de saisie manuelle uniquement).

Travaux :

- [ ] Intégration de Graphiti en bibliothèque, connexion FalkorDB, ontologie Pydantic initiale (C2).  
- [ ] Schéma SQLite et création de fiche pour les saisies directes (C6, sous-ensemble).  
- [ ] `memory_store` : validation de provenance, écriture d'épisode, retour `episode_id` (C5).  
- [ ] `memory_search` **mode `facts`** : recherche hybride native Graphiti, formatage des résultats avec provenance (C1 \+ C2).  
- [ ] `memory_explore` sur résumés d'entités (C2).  
- [ ] Budget de contexte : troncature par pertinence, jamais au milieu d'un fait (C1).

**Critère de sortie** — Un fait écrit dans une session Claude est retrouvé dans une session ultérieure, avec sa provenance affichée ; une écriture `author=claude` sans `context` est **rejetée**.

Tests de fin de phase :

- Écriture puis relecture après redémarrage complet des conteneurs.  
- Fait contradictoire ingéré → l'ancien est invalidé, pas supprimé ; l'historique reste interrogeable.  
- Réponse tronquée à `max_tokens=200` → aucun fait coupé en deux.

---

### Phase 2 — Mémoire documentaire · 1 semaine

**Objectif** — Un document déposé est retrouvable par passage **et** par faits.

Composants : [C3](http://plans/composant-03-qdrant-pipeline-doc.md), [C6](http://plans/composant-06-metadonnees-fiche-canonique.md) (complet).

Travaux :

- [ ] Fiche canonique complète, `doc_id` comme clé de jointure universelle, refus des données sans fiche résolue (C6).  
- [ ] Extraction de texte PDF/DOCX/TXT/MD, chunking 300-800 tokens aligné sur la structure (C3).  
- [ ] En-têtes contextuels avant embedding (*contextual retrieval*, §9.4) (C3).  
- [ ] Collection Qdrant, index de payload sur `client`, `projet`, `date_document`, `type` (C3).  
- [ ] `memory_search` **mode `documents`** avec filtres (C1 \+ C3).  
- [ ] **Double indexation** : le même document alimente Qdrant *et* Graphiti, lien épisode ↔ `doc_id` conservé (C3 \+ C2 \+ C6).  
- [ ] Traitements par type de source (email/CR/rapport/contrat, §9.5) (C3).

**Critère de sortie** — Un PDF pilote déposé est retrouvé (a) par recherche de passage avec filtre client, (b) par question factuelle sur son contenu ; les deux résultats pointent vers le même `doc_id`.

Tests de fin de phase :

- Rappel testé en **FR, AR et EN** (risque multilinguisme, §13).  
- Chunk isolé du type « il a validé la deuxième option » retrouvé grâce à son en-tête contextuel.  
- Purge d'un document → chunks retirés *et* faits dérivés invalidés.

---

### Phase 3 — Routeur et fusion · 1 semaine

**Objectif** — La bonne stratégie est choisie automatiquement, et elle est observable.

Composants : [C4](http://plans/composant-04-routeur-3-niveaux.md) (niveaux 1 et 2).

Travaux :

- [ ] Classifieur : règles rapides d'abord, LLM économique (DeepSeek V4 Flash) en second recours (C4).  
- [ ] Niveau 1 : routage vers une seule mémoire (C4).  
- [ ] Niveau 2 : interrogation parallèle, fusion RRF, re-ranking cross-encoder local `bge-reranker-v2-m3` (C4).  
- [ ] Déduplication post-fusion (similarité \> 0,92) (C4 \+ C1).  
- [ ] Signaux de confiance et champs `confidence` / `strategy_used` en sortie (C4).  
- [ ] **Jeu de 30 requêtes de test** avec stratégie attendue, rejouable en CI.

**Critère de sortie** — `strategy_used` correct sur le jeu de 30 requêtes ; latence \< 500 ms au niveau 1, 1-2 s au niveau 2\.

Tests de fin de phase :

- Zéro appel LLM de génération sur les niveaux 1 et 2 (vérifié par compteur d'appels).  
- Repli fonctionnel : classifieur indisponible → routage par règles seules, pas d'échec.

---

### Phase 4 — Niveau 3 agentique · 1-2 semaines

**Objectif** — Les questions multi-sauts sont résolues, et le niveau 3 ne se déclenche que quand il le faut.

Composants : [C4](http://plans/composant-04-routeur-3-niveaux.md) (niveau 3).

Travaux :

- [ ] Boucle bornée à **4 itérations** : décomposition → exécution ciblée → critique → synthèse (C4).  
- [ ] Escalade automatique *a posteriori* sur signaux de confiance dégradés (C4).  
- [ ] Requêtes Cypher structurées pour les traversées ciblées (C4 \+ C2).  
- [ ] Timeout global 60 s, statut de progression, prompt caching sur les prompts système (C4 \+ C1).  
- [ ] Mesure du **taux d'escalade** réel.

**Critère de sortie** — Les questions multi-sauts du jeu de test sont résolues ; taux d'escalade mesuré ≈ 10-15 %.

Tests de fin de phase :

- Question dont l'entité est absente du graphe → escalade déclenchée, puis réponse honnête sur l'absence d'information (pas d'invention).  
- Boucle qui n'aboutit pas → arrêt propre à 4 itérations avec résultat partiel et `confidence: low`.

---

### Phase 5 — Interface d'ingestion · 1-2 semaines

**Objectif** — L'entrepôt est administrable sans passer par le code.

Composants : [C7](http://plans/composant-07-interface-ingestion.md).

Travaux :

- [ ] Routes `/admin` authentifiées : dépôt, saisie manuelle, consultation, audit (C7).  
- [ ] File de traitement asynchrone avec statut par document (C7).  
- [ ] Saisie assistée : pré-remplissage de la fiche par LLM économique, **validation humaine obligatoire**, champ non résolu → ingestion bloquée (C7 \+ C6).  
- [ ] Listes fermées (clients, projets existants) pour la normalisation des libellés (C7 \+ C6).  
- [ ] Audit par auteur : voir/corriger/invalider ce que Claude a décidé de retenir (C7 \+ C5).  
- [ ] Batch API (−50 %) pour l'extraction en lots (C7 \+ C2).

**Critère de sortie** — Le corpus pilote est ingéré de bout en bout **par l'interface uniquement**, et auditable.

Tests de fin de phase :

- Écriture MCP et écriture par l'interface produisent une provenance et une fiche de structure identiques (même pipeline).  
- Purge complète d'un document depuis l'interface → aucune trace résiduelle dans Qdrant ni dans le graphe.

---

### Phase 6 — Calibrage · continu

**Objectif** — Précision et coût mesurés, seuils gelés en configuration.

Composants : transversal (tous).

Travaux :

- [ ] Jeu d'évaluation de 50-100 questions avec réponses attendues.  
- [ ] Réglage des seuils, budgets et prompts ; **gel en fichier de configuration** (plus de valeurs en dur).  
- [ ] Mesure du coût par requête et du **coût d'extraction par page** avant toute ingestion massive.  
- [ ] **A/B extraction** : Claude Sonnet vs DeepSeek V4 Flash vs V4 Pro sur le corpus pilote (C2).  
- [ ] Audit qualité du graphe : doublons d'entités, faits erronés.

**Critère de sortie** — Précision et coût documentés ; seuils gelés ; décision d'extraction arbitrée sur données réelles.

---

## 5\. Matrice phase × composant

Légende : **●** livré dans cette phase · **◐** partiellement · **○** sollicité sans évolution majeure

|  | C1 Gateway | C2 Graphiti | C3 Qdrant | C4 Routeur | C5 Provenance | C6 Métadonnées | C7 Admin |
| :---- | :---- | :---- | :---- | :---- | :---- | :---- | :---- |
| **P0** Socle | ◐ | ◐ | ◐ |  |  |  |  |
| **P1** Factuelle | ● | ● |  |  | ● | ◐ |  |
| **P2** Documentaire | ◐ | ○ | ● |  | ○ | ● |  |
| **P3** Routeur | ◐ | ○ | ○ | ◐ |  |  |  |
| **P4** Agentique | ○ | ○ | ○ | ● |  |  |  |
| **P5** Interface | ○ | ○ | ○ |  | ◐ | ○ | ● |
| **P6** Calibrage | ◐ | ◐ | ◐ | ◐ |  | ◐ | ◐ |

Chaque composant est livré (●) exactement une fois ; les phases suivantes ne font que l'exploiter ou l'affiner.

---

## 6\. Pré-requis et environnement

### Outils

- Docker et Docker Compose.  
- Python 3.11+ (le Gateway tourne en conteneur, mais l'outillage local sert au développement).  
- Serveur cible : **VPS OVH** `vps-f564aa93.vps.ovh.ca` — 6 vCore, 12 Go RAM, 100 Go, Ubuntu. Mise en place, budget de ressources et exploitation : **§10**.  
- Poste de développement : `C:/Dev/Mertita/` (dépôt Git privé, déploiement par `git pull` sur le VPS).

### Clés et secrets — fichier `.env` **non versionné**

| Variable | Usage | Requis dès |
| :---- | :---- | :---- |
| `ANTHROPIC_API_KEY` | Extraction (Sonnet), niveau 3, Batch API | Phase 1 |
| `OPENROUTER_API_KEY` | DeepSeek V4 Flash (classification, pré-remplissage de fiches) | Phase 3 |
| `GATEWAY_AUTH_TOKEN` | Jeton Bearer du serveur MCP et de `/admin` | Phase 0 |
| `VOYAGE_API_KEY` | Embeddings Voyage — **optionnel**, seulement si les embeddings locaux déçoivent en FR/AR | Phase 2 |
| `FALKORDB_URI` | `redis://falkordb:6379` | Phase 0 |
| `QDRANT_URL` | `http://qdrant:6333` | Phase 0 |

Vérifier dès la phase 0 que `.env` est bien listé dans `.gitignore`.

### Exposition réseau

Le Gateway ne doit jamais être exposé publiquement sans reverse proxy et HTTPS. Sur le VPS, **Caddy** est le seul service qui publie des ports (80/443) et obtient le certificat Let's Encrypt pour `vps-f564aa93.vps.ovh.ca` ; FalkorDB, Qdrant et le Gateway ne publient aucun port (Docker contourne le pare-feu `ufw` pour les ports publiés). Pare-feu limité à 22/80/443, connexion SSH par clé uniquement. **Jamais** un port de base de données ouvert. Détail : §10.

---

## 7\. Conventions

### Structure du dépôt

```
C:/Dev/Mertita/
├─ IMPLEMENTATION_PLAN.md
├─ plans/                    # plans unitaires par composant
├─ docker-compose.yml
├─ deploy/                   # Caddyfile, backup.sh (VPS)
├─ .env.example              # modèle sans secrets (versionné)
├─ gateway/
│  ├─ Dockerfile
│  ├─ pyproject.toml         # versions épinglées
│  ├─ app/
│  │  ├─ main.py             # FastAPI + montage MCP
│  │  ├─ mcp/                # les 4 outils MCP
│  │  ├─ router/             # routeur 3 niveaux, fusion, budget
│  │  ├─ memory/             # graphiti_client.py, qdrant_client.py
│  │  ├─ ingestion/          # chunking, extraction, file de traitement
│  │  ├─ metadata/           # fiches canoniques, SQLite
│  │  ├─ provenance/
│  │  ├─ admin/              # routes /admin + templates
│  │  └─ config.py           # tous les seuils, aucune valeur en dur ailleurs
│  └─ tests/
├─ data/                     # volumes Docker — non versionné
└─ eval/                     # jeux de test (30 requêtes, puis 50-100 Q/R)
```

### Règles de travail

- **Langue** : français pour la documentation, les libellés d'interface et les prompts métier ; anglais pour le code et les identifiants.  
- **Seuils** : toute valeur chiffrée de la spec vit dans `config.py`, jamais en dur dans la logique. Ce sont des valeurs *initiales*, destinées à être ajustées en phase 6\.  
- **Versions épinglées** : lockfile obligatoire ; les montées de version de Graphiti et du SDK MCP se testent sur un environnement séparé (risque de rupture, §13).  
- **Un seul pipeline d'écriture** : MCP et `/admin` passent par le même code de provenance, de chunking et d'extraction. Toute duplication de ce chemin est un défaut à corriger.  
- **Pas d'ingestion massive avant la phase 6** : le coût par page doit être mesuré d'abord.

### Valeurs initiales de référence

| Paramètre | Valeur | Source |
| :---- | :---- | :---- |
| Budget de contexte par réponse | 1 500 tokens (max 4 000\) | §10 |
| Taille de chunk | 300-800 tokens | §4 |
| Seuil de déduplication | similarité \> 0,92 | §10 |
| Itérations max niveau 3 | 4 | §5 |
| Timeout global niveau 3 | 60 s | §13 |
| Profondeur `memory_explore` | 1 (max 2\) | §6 |
| Répartition cible des niveaux | L1 60-70 % · L2 20-25 % · L3 10-15 % | §5 |

---

## 8\. Suivi d'avancement

| Phase | Critère de sortie | Statut | Date |
| :---- | :---- | :---- | :---- |
| 0 — Socle | `memory_status` répond depuis Claude Desktop avec l'état réel des services | ☐ |  |
| 1 — Factuelle | Fait mémorisé puis retrouvé entre deux sessions, provenance visible | ☐ |  |
| 2 — Documentaire | PDF retrouvable par passage **et** par faits, même `doc_id` | ☐ |  |
| 3 — Routeur | `strategy_used` correct sur 30 requêtes tests | ☐ |  |
| 4 — Agentique | Multi-sauts résolus, taux d'escalade ≈ 10-15 % | ☐ |  |
| 5 — Interface | Corpus pilote ingéré de bout en bout via `/admin` | ☐ |  |
| 6 — Calibrage | Précision et coût documentés, seuils gelés | ☐ |  |

---

## 9\. Risques — rappel et rattachement

Les risques de la §13 sont traités dans les plans unitaires concernés. Récapitulatif de qui porte quoi :

| Risque | Porté par | Phase de traitement |
| :---- | :---- | :---- |
| Graphe pollué (entités dupliquées, faits erronés) | [C2](http://plans/composant-02-graphiti-falkordb.md) | 1, audité en 5 et 6 |
| Coût d'ingestion du corpus historique | [C2](http://plans/composant-02-graphiti-falkordb.md), [C7](http://plans/composant-07-interface-ingestion.md) | 6 avant tout passage à l'échelle |
| Latence du niveau 3 | [C4](http://plans/composant-04-routeur-3-niveaux.md) | 4 |
| Sécurité du serveur MCP exposé | [C1](http://plans/composant-01-gateway-mcp.md) | 0, revu à chaque phase |
| Rupture de dépendances open source | [C1](http://plans/composant-01-gateway-mcp.md) | 0 (épinglage), continu |
| Multilinguisme FR/AR/EN | [C3](http://plans/composant-03-qdrant-pipeline-doc.md) | 2 |
| Métadonnées non normalisées | [C6](http://plans/composant-06-metadonnees-fiche-canonique.md), [C7](http://plans/composant-07-interface-ingestion.md) | 2 et 5 |
| Port de base de données publié par erreur sur le VPS | §10 (D.5), [C1](http://plans/composant-01-gateway-mcp.md) | 0, revu à chaque déploiement |
| Perte du VPS (panne, fin de mise à disposition) | §10 (D.6) | 0, puis sauvegarde nocturne |

---

## 10\. Déploiement — VPS OVH

### Serveur

|  |  |
| :---- | :---- |
| Nom | `vps-f564aa93.vps.ovh.ca` |
| IPv4 / IPv6 | `148.113.247.3` / `2607:5300:205:200::ed39` |
| Utilisateur | `ubuntu` |
| Ressources | 6 vCore · 12 Go RAM · 100 Go SSD |
| Localisation | OVH Canada (voir [`plans/00-points-a-arbitrer.md`](http://plans/00-points-a-arbitrer.md) §A16) |
| URL MCP | `https://vps-f564aa93.vps.ovh.ca/mcp` |

Le nom `vps-f564aa93.vps.ovh.ca` résout déjà vers `148.113.247.3` : **aucun nom de domaine à acheter**, Caddy obtient le certificat HTTPS Let's Encrypt directement pour ce nom.

Ne jamais versionner ni écrire dans ce plan le mot de passe du serveur, le jeton `GATEWAY_AUTH_TOKEN` ou les clés API.

### Architecture sur le serveur

```
Internet ──443/HTTPS──> Caddy (conteneur, seul service qui publie des ports : 80 et 443)
                          │  réseau Docker interne
                          ▼
                        gateway:8000 ──> falkordb:6379
                                     └─> qdrant:6333
Disque : /opt/mertita/data/{gateway,falkordb,qdrant,models,caddy,caddy-config}
```

- **Seul Caddy publie des ports.** FalkorDB, Qdrant et le Gateway ne sont joignables que sur le réseau Docker interne.
- **Docker contourne `ufw`** pour les ports publiés : un `ports: ["6333:6333"]` serait exposé sur Internet même avec le pare-feu actif. Ne rien publier est la seule protection fiable.
- Pour déboguer une base depuis le PC : publier temporairement le port sur `127.0.0.1` uniquement, puis tunnel SSH (`ssh -L 6333:localhost:6333 ubuntu@vps-f564aa93.vps.ovh.ca`).

### Budget de ressources

| Service | Limite mémoire | Contenu |
| :---- | :---- | :---- |
| Système + Docker | ~1 Go | Ubuntu, démon Docker |
| Caddy | 128 Mo | Reverse proxy, certificats |
| FalkorDB | 1 Go | Graphe du corpus pilote |
| Qdrant | 1 Go | Collection du corpus pilote |
| Gateway | 7 Go | bge-m3 + bge-reranker-v2-m3 en fp32 (~4,6 Go) + Python/PyTorch (~1,5 Go) + marge |
| **Réserve** | **~2 Go** | + 4 Go de swap en filet de sécurité |

- Pas de quantification ONNX int8 nécessaire au départ ; elle reste un levier si la latence du re-ranker dépasse l'objectif de P3.
- CPU : `OMP_NUM_THREADS=4` et `TORCH_NUM_THREADS=4` pour le Gateway, ce qui laisse 2 vCore aux bases, à Caddy et au système. À ajuster après mesure (C4.6).
- Disque : 100 Go suffisent pour le pilote (modèles ~5 Go, images ~5 Go, données et sauvegardes locales). Surveiller avec `df -h`.

### Étape 1 — Premier accès et sécurisation

Connexion depuis le PC :

```bash
ssh ubuntu@vps-f564aa93.vps.ovh.ca
passwd        # si un mot de passe a été transmis par messagerie : le changer immédiatement
```

Mises à jour et outils :

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y unattended-upgrades fail2ban ufw git sqlite3
sudo dpkg-reconfigure -plow unattended-upgrades     # répondre « Oui »
sudo timedatectl set-timezone UTC                   # horodatages en UTC (C5)
```

Clé SSH, sur le PC Windows (PowerShell) :

```powershell
ssh-keygen -t ed25519 -C "slim-mertita"
type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh ubuntu@vps-f564aa93.vps.ovh.ca "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
```

Vérifier qu'une **nouvelle** session s'ouvre sans mot de passe, puis seulement désactiver les mots de passe sur le VPS (garder la session actuelle ouverte pendant le test) :

```bash
sudo grep -rn "PasswordAuthentication" /etc/ssh/sshd_config /etc/ssh/sshd_config.d/
# Mettre « PasswordAuthentication no » dans CHAQUE fichier trouvé
# (les images OVH contiennent souvent /etc/ssh/sshd_config.d/50-cloud-init.conf qui force « yes »)
sudo sshd -t && sudo systemctl restart ssh
```

Pare-feu (`fail2ban` protège SSH dès son installation, avec sa configuration par défaut) :

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow 443/udp          # HTTP/3 (Caddy)
sudo ufw enable
sudo ufw status verbose
```

Swap de 4 Go :

```bash
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/99-swappiness.conf && sudo sysctl --system
```

### Étape 2 — Docker

Dépôt officiel Docker (le paquet `docker.io` d'Ubuntu est souvent en retard) :

```bash
sudo apt install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
| sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker ubuntu        # puis se déconnecter et se reconnecter
docker run --rm hello-world
```

Le groupe `docker` équivaut à un accès root : ne l'accorder qu'à l'utilisateur `ubuntu`.

### Étape 3 — Code et secrets

Flux de travail : développement sur le PC (`C:/Dev/Mertita/`), dépôt Git **privé**, déploiement par `git pull` sur le VPS.

```bash
sudo mkdir -p /opt/mertita && sudo chown ubuntu:ubuntu /opt/mertita
git clone <url-du-dépôt-privé> /opt/mertita      # clé de déploiement en lecture seule
cd /opt/mertita
cp .env.example .env && chmod 600 .env
openssl rand -hex 32        # → GATEWAY_AUTH_TOKEN
openssl rand -hex 32        # → ADMIN_AUTH_TOKEN (§A5 des points à arbitrer)
nano .env                   # coller les jetons et les clés API
mkdir -p data/{gateway,falkordb,qdrant,models,caddy,caddy-config}
```

### Étape 4 — `docker-compose.yml` du VPS

Le fichier de développement local (ports liés à `127.0.0.1`, sans Caddy) est décrit dans [C1](http://plans/composant-01-gateway-mcp.md) §9. Sur le VPS :

```yaml
services:
  caddy:
    image: caddy:<tag-épinglé>
    restart: unless-stopped
    ports: ["80:80", "443:443", "443:443/udp"]     # seuls ports publiés
    volumes:
      - ./deploy/Caddyfile:/etc/caddy/Caddyfile:ro
      - ./data/caddy:/data                          # certificats — à conserver
      - ./data/caddy-config:/config
    depends_on: [gateway]
    mem_limit: 128m

  falkordb:
    image: falkordb/falkordb:<tag-épinglé>
    restart: unless-stopped
    volumes: ["./data/falkordb:/data"]
    healthcheck: { test: ["CMD", "redis-cli", "ping"], interval: 10s, timeout: 3s, retries: 5 }
    mem_limit: 1g

  qdrant:
    image: qdrant/qdrant:<tag-épinglé>
    restart: unless-stopped
    volumes: ["./data/qdrant:/qdrant/storage"]
    mem_limit: 1g

  gateway:
    build: ./gateway
    restart: unless-stopped
    env_file: .env
    environment:
      - OMP_NUM_THREADS=4
      - TORCH_NUM_THREADS=4
      - HF_HOME=/models
    volumes:
      - ./data/gateway:/data
      - ./data/models:/models
    depends_on:
      falkordb: { condition: service_healthy }
      qdrant: { condition: service_started }
    mem_limit: 7g
```

Aucun service autre que Caddy n'a de section `ports`.

### Étape 5 — `deploy/Caddyfile`

```
vps-f564aa93.vps.ovh.ca {
    encode zstd gzip

    request_body {
        max_size 50MB                 # = docs.max_upload_mb (C3)
    }

    header {
        Strict-Transport-Security "max-age=31536000"
        X-Content-Type-Options nosniff
        Referrer-Policy no-referrer
        -Server
    }

    reverse_proxy gateway:8000 {
        flush_interval -1             # ne pas bufferiser : streaming MCP
        transport http {
            read_timeout 120s         # > timeout du niveau 3 (60 s) + marge (C1.20)
        }
    }

    log {
        output file /data/access.log {
            roll_size 10MiB
            roll_keep 5
        }
    }
}
```

Le journal d'accès Caddy n'enregistre pas l'en-tête `Authorization` par défaut ; ne pas l'ajouter.

### Étape 6 — Démarrage et vérification (critère de sortie P0)

```bash
cd /opt/mertita
docker compose up -d --build
docker compose ps                       # tous « running » / « healthy »
docker compose logs -f gateway          # 1er démarrage : téléchargement des modèles (~5 Go)
```

Depuis le PC :

```bash
curl https://vps-f564aa93.vps.ovh.ca/health
# → {"status":"ok"}

curl -i -X POST https://vps-f564aa93.vps.ovh.ca/mcp
# → 401 (pas de jeton)

nc -zv 148.113.247.3 6333 ; nc -zv 148.113.247.3 6379
# → refusé ou délai dépassé : les bases ne sont pas exposées
```

Puis `docker compose stop qdrant` et appel de `memory_status` depuis Claude : `qdrant.state = down`, sans plantage.

### Étape 7 — Connexion des clients Claude

| Client | Configuration |
| :---- | :---- |
| Claude Code | `claude mcp add --transport http memoire https://vps-f564aa93.vps.ovh.ca/mcp --header "Authorization: Bearer <GATEWAY_AUTH_TOKEN>"` |
| Claude Desktop | Serveur MCP distant `https://vps-f564aa93.vps.ovh.ca/mcp` avec l'en-tête Bearer ; syntaxe exacte à vérifier contre la version installée (repli : `mcp-remote`) |
| claude.ai | URL HTTPS publique disponible ; reste à vérifier si le connecteur personnalisé accepte un jeton statique ou exige OAuth (§A5) |

Le jeton ne doit jamais apparaître dans un fichier versionné ni dans une capture d'écran.

### Étape 8 — Sauvegardes

SQLite et les fichiers bruts sont la **source de vérité** (C6) : les perdre oblige à tout ré-ingérer et à repayer l'extraction LLM.

`deploy/backup.sh`, lancé chaque nuit par `cron` à 03:30 UTC (après le contrôle d'intégrité de C6) :

```bash
#!/usr/bin/env bash
set -euo pipefail
cd /opt/mertita
STAMP=$(date -u +%Y%m%dT%H%MZ)
DEST=/opt/mertita-backups/$STAMP
mkdir -p "$DEST"

# 1. SQLite : copie cohérente à chaud
sqlite3 data/gateway/mertita.db ".backup '$DEST/mertita.db'"
# 2. Fichiers bruts
tar -czf "$DEST/raw.tar.gz" -C data/gateway raw
# 3. Graphe : forcer l'écriture du dump puis le copier
docker compose exec -T falkordb redis-cli BGSAVE
sleep 10 && cp data/falkordb/dump.rdb "$DEST/falkordb.rdb" || true
# 4. Qdrant : reconstructible (rebuild --target qdrant), sauvegarde optionnelle
# 5. Rétention locale : 7 jours
find /opt/mertita-backups -maxdepth 1 -type d -mtime +7 -exec rm -rf {} +
```

```bash
sudo mkdir -p /opt/mertita-backups && sudo chown ubuntu:ubuntu /opt/mertita-backups
chmod +x deploy/backup.sh
( crontab -l 2>/dev/null; echo "30 3 * * * /opt/mertita/deploy/backup.sh >> /opt/mertita-backups/backup.log 2>&1" ) | crontab -
```

**Copie hors du VPS obligatoire** : une sauvegarde sur la même machine ne protège pas d'une perte du VPS. Récupérer régulièrement `/opt/mertita-backups/` sur le PC (`scp -r` ou `rsync`) ou vers un stockage objet. Tester une restauration au moins une fois en P0 ou P1.

Le graphe peut aussi être reconstruit depuis SQLite et les bruts (`rebuild --target graph`), mais au prix d'une nouvelle extraction LLM : sa sauvegarde évite ce coût.

### Exploitation

| Action | Commande |
| :---- | :---- |
| Déployer une nouvelle version | `git pull && docker compose up -d --build gateway` |
| Journaux | `docker compose logs -f --tail=200 gateway` |
| Ressources | `docker stats` · `free -h` · `df -h` |
| Monter une image (FalkorDB, Qdrant, Caddy) | Modifier le tag épinglé, **sauvegarder d'abord**, puis `docker compose pull <service> && docker compose up -d <service>` |
| Nettoyage | `docker image prune -f` |

### Tâches de déploiement (phase 0)

| ID | Tâche | Vérification |
| :---- | :---- | :---- |
| D.1 | Sécurisation : mots de passe SSH désactivés, `ufw`, `fail2ban`, mises à jour automatiques | Connexion par mot de passe refusée ; `ufw status` = 22/80/443 |
| D.2 | Swap et Docker | `docker run hello-world` |
| D.3 | Dépôt, `.env` (droits 600), dossiers `data/` | `.env` absent de `git status` |
| D.4 | Compose VPS et Caddyfile | Certificat valide sur `https://vps-f564aa93.vps.ovh.ca/health` |
| D.5 | Contrôle d'exposition | 6333 et 6379 injoignables depuis l'extérieur ; `/mcp` sans jeton → 401 |
| D.6 | Sauvegarde nocturne, copie hors VPS, test de restauration | Base restaurée sur une copie, fiches relues |
| D.7 | Mesure mémoire et CPU après chargement des modèles | `docker stats` sous les limites ; latence d'un embedding notée (C3.2) |

&nbsp;