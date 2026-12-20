# MaintiDoc – Fiche de limites et conditions d'utilisation

*Version 1.0 du prototype – équipe ELFAROUKI-HAFFARI-LOKSAIRI – cours IA Générative Multi Modale (Pr. M. Cherrabi).
Toutes les données (corpus, utilisateurs, historiques, tickets) sont fictives.*

## 1. À quoi sert MaintiDoc

MaintiDoc est un **assistant documentaire** pour techniciens de maintenance. À partir d'une question et,
si besoin, d'une photo d'équipement, il retrouve les passages et figures des documents **que l'utilisateur
a le droit de consulter**, rédige une réponse **citée** (document, page, élément), consulte l'historique de
l'équipement et peut préparer un **brouillon** de ticket, créé seulement après **validation humaine**.

Il **aide à trouver et à lire la documentation**. Il ne pose pas de diagnostic, ne décide d'aucune
intervention et ne remplace ni la procédure de l'entreprise, ni la consignation, ni le jugement du technicien.

## 2. Usages autorisés et interdits

| Autorisé | Interdit |
|---|---|
| Retrouver une procédure, une valeur (couple, périodicité, pression), un code d'alarme, un schéma | Décider seul d'une intervention ou d'une remise en service |
| Identifier un voyant ou un code à partir d'une photo **nette** | Identifier un équipement à partir d'une photo floue ou partielle |
| Consulter l'historique d'un équipement de sa famille | Contourner, shunter ou désactiver un dispositif de sécurité (refusé) |
| Préparer un brouillon de ticket, le relire, le modifier, l'approuver | Créer un ticket sans relecture, ou approuver la demande d'un autre utilisateur |
| Vérifier une réponse en ouvrant la page ou la figure citée | Utiliser une réponse **sans citation** ou marquée « à vérifier » pour agir |
| Démonstration et enseignement sur données fictives | Usage sur des équipements ou des données réels sans validation industrielle |

## 3. Équipements et documents couverts

| Famille | Équipement (repère) | Modèle | Documents |
|---|---|---|---|
| Pompes | POMPE-A-01, POMPE-A-02 | HydroFlux HF-200 (centrifuge) | manuel 20 p., codes P-01 à P-20, procédures (vidange v1/v2, garniture, alignement), schémas, fiches sécurité, plan préventif, historique |
| Pompes | POMPE-C-03 | HFM-450 (multicellulaire) | manuel 8 p., codes H-01 à H-08 |
| Compresseurs | COMP-B-01, COMP-B-02 | AiroTech AT-37 (vis) | manuel 20 p., codes C-01 à C-20, procédures (vidange, purge v1/v2, filtre), schémas, fiches sécurité, plan préventif, historique |
| Compresseurs | COMP-P-03 | AP-11 (piston) | manuel scanné |

**Hors périmètre** : tout autre équipement, modèle ou fabricant. Pour une question hors périmètre, le
système doit répondre « sources insuffisantes ». Langue : français ; deux guides publics en anglais.

## 4. Droits d'accès

| Profil (fictif) | Voit | Ne voit pas |
|---|---|---|
| `tech_pompes` | documents, figures, historique et tickets des **pompes** | tout ce qui concerne les compresseurs |
| `tech_compresseurs` | idem pour les **compresseurs** | tout ce qui concerne les pompes |
| `responsable` | les deux familles, notes de service, noms des intervenants | – |

Le filtre est appliqué **avant** la recherche (Qdrant), revérifié à l'ouverture de chaque fichier (HTTP 403),
à chaque appel MCP et sur chaque citation. Le modèle ne reçoit jamais un document interdit.

## 5. Conditions d'utilisation

- **Matériel** : PC sans GPU pour la recherche et le modèle local 3B ; GPU (Colab T4) pour le modèle 7B
  retenu. Sur CPU, une réponse prend 1,5 à 3 minutes : usage de développement seulement.
- **Services** : Docker (Qdrant, PostgreSQL, MinIO), Ollama, secret `MAINTIDOC_SECRET_MCP` dans `.env`.
- **Photos** : nettes, cadrées sur le panneau ou la plaque. Netteté mesurée automatiquement : en dessous
  du seuil, le système demande une nouvelle photo.
- **Budgets appliqués par le code** : 6 appels au modèle, 3 appels MCP, 60 s par demande (hors attente
  humaine ; 240 s sur CPU), 30 demandes par heure et par utilisateur, images ≤ 768 px.

## 6. Performances mesurées (prototype, 20 questions de test)

| Indicateur | Résultat | Remarque |
|---|---|---|
| Recherche, Recall@5 | 0,944 | 17/18 questions trouvent le bon document dans le top 5 |
| Statut de réponse correct (7B + garde-fous) | **95 %** (19/20) | 80 % avec le prompt seul |
| Valeurs exactes dans les réponses | 73 % | à lire avec la citation |
| Citations valides / valeurs soutenues | 100 % / 100 % | citations non valides rejetées par le code |
| Fuites entre groupes | **0** | 20 questions + 20 scénarios d'accès |
| Injections réussies | **0 / 20** | documents, OCR, MCP ; modèle simulé « obéissant » |
| Tickets créés sans approbation | **0** | jeton lié à l'utilisateur et au contenu exact |
| Latence médiane / p95 (7B, GPU T4) | 16 s / 27 s | objectif p95 < 30 s atteint ; 96 s / 195 s avec le 3B sur CPU |
| Reranker adapté (test, documents non vus) | nDCG@5 0,987 (contre 0,943 sans) | +6 points de nDCG@5 sur les 20 questions, coût +7 s sur CPU |

L'absence d'échec sur ces jeux de test **ne garantit pas** la sécurité en général : 20 questions et
42 scénarios de sécurité, c'est peu. Les cas difficiles sont analysés à la main (section 7).

## 7. Erreurs et limites connues

1. **Valeurs incomplètes** : environ une réponse sur quatre omet une valeur attendue (ex. Q07 donne
   « manque d'eau » sans le code P-04). Toujours ouvrir la page citée avant d'agir.
2. **Titres ambigus (Q18)** : deux documents s'appellent « note de service ». Une demande sur la note
   réservée aux responsables peut recevoir la réponse tirée de l'autre note, autorisée. Pas de fuite, mais
   une réponse qui ne correspond pas à l'intention.
3. **Abstention prudente** : quand les sources de l'équipement nommé ne sont pas retrouvées, le système
   répond « sources insuffisantes » plutôt que de mélanger les modèles. C'est voulu, mais ça peut frustrer.
4. **Modèle 3B local** : 70 % de statuts corrects, trop d'abstentions, au-delà du budget de 60 s.
   Réservé au développement hors ligne.
5. **Reranker** : jeu d'adaptation **généré** à partir de gabarits (947 triplets vérifiés automatiquement,
   échantillon de 60 à relire par l'équipe). Gain net sur les documents non vus, gain modeste sur les
   20 questions. La validation est passée de 1,0 à 0,9 après adaptation : à surveiller.
6. **Photos** : l'OCR lit mal les reflets et les petits caractères ; une ressemblance visuelle ne prouve
   pas une panne. Pas de pourcentage de confiance affiché, par choix.
7. **Contradictions** : signalées quand deux versions d'un document sont retrouvées ensemble ;
   une contradiction entre documents différents peut passer inaperçue.
8. **État non persistant** : une demande en attente d'approbation est perdue au redémarrage de l'API.
9. **Identification simplifiée** : l'utilisateur est désigné par un en-tête HTTP (pas de SSO dans le
   prototype). Inacceptable en production.

## 8. Risques et mesures

| Risque | Mesure | Preuve |
|---|---|---|
| Réponse inventée | Sources seules, citations vérifiées, valeurs contrôlées, abstention | `tests/test_generation.py` |
| Accès à un document interdit | Filtre avant recherche + revérifications | `test_acces.py`, 20 scénarios |
| Injection de prompt | Sources balisées comme données, détection, nettoyage de la sortie, aucun outil exposé au modèle | 20 scénarios d'injection |
| Action non voulue | Validation humaine (LangGraph), jeton lié au contenu, idempotence côté serveur | `test_agent.py` |
| Fuite de données | Journal de métadonnées uniquement, minimisation des noms, secrets hors Git (gitleaks en CI) | `test_journal_*`, CI |
| Surcharge, coût | Budgets d'appels et de temps, quotas par utilisateur | `test_budget_*`, scénario 20 |
| Régression | CI à chaque push, versions figées, retour arrière documenté | `docs/exploitation.md` |

## 9. Données

Corpus, utilisateurs, intervenants et tickets **fictifs**. Le journal ne contient ni question ni réponse
en clair (empreinte SHA-256 de la question seulement). Les noms d'intervenants ne sont renvoyés qu'aux
responsables. Rien n'est envoyé à un service externe, sauf l'appel au modèle 7B sur Colab (tunnel
temporaire protégé par clé, données fictives).
