# Présentation de Stage - Développement d'un plugin OpenStack pour waldur
## Stagiaire Cloud Engineer - ISDM/CRD (Cloud recherche et données)
### Durée : 10 minutes

---
Intro
« Bonjour, je m’appelle Arcene, étudiant à 42.
Pendant six mois, j’ai travaillé à l’Université de Montpellier sur un projet de cloud de recherche.
Je me suis concentré sur Waldur, une plateforme de gestion de ressources cloud, pour laquelle j’ai développé un plugin de synchronisation automatique des utilisateurs avec OpenStack.
Dans cette présentation, je vais vous montrer le contexte, l’architecture, et ce que j’ai réalisé. »

## Slide 1 - Accroche CRD (30s)

### Contenu visuel
- **Titre** : "Déploiment de waldur pour la mise en marche du Cloud Recherche et Données"
- **Sous-titre** : "Développement d'un plugin OpenStack pour waldur pour la synchronisation en temps réel des bases utilisateurs"
- Image : Diagramme simple montrant Waldur ↔ OpenStack avec une flèche "temps réel"
Présentation de Stage - Développement d'un plugin OpenStack pour waldur
Stagiaire Cloud Engineer - ISDM/CRD (Cloud recherche et données)
Durée : 10 minutes
Slide 1 - Accroche (30s)
Contenu visuel

    Titre : "Déploiment de waldur pour la mise en marche du Cloud Recherche et Données"
    Sous-titre : "Développement d'un plugin OpenStack pour waldur pour la synchronisation en temps réel des bases utilisateurs"
    Image : Diagramme simple montrant Waldur ↔ OpenStack avec une flèche "temps réel"
### Script
Le projet Cloud recherche et données est un projet visant à mettre en commun les infrastructures informatiques de plusieurs Universités françaises tel que Reims, Toulouse et Montpellier, pour créer un Cloud Fédéral. 
Outre la mutualisation des ressources informatiques, Ce projet ambitionne de démocratiser l'usage du Cloud et des pratiques DevOps dans le milieu de la recherche francaise et à faire monter en compétence les utilisateurs, que ce soit les chercheurs, les administrateurs système ou les ingénieurs.

## Slide 2 - Contexte : ISDM (30s)
### script
Dans le cadre de cette mission j'ai été rattaché à l'institut des sciences et de la données de Montpellier, qui est un acteur majeur dans le domaine du HPC (calcul haute performance), de l'IA et des technologies cloud à Montpellier.




---


## Slide 3 - La problématique
### Script

Pour réussir à mettre en commun les ressources de plusieurs universités réparties sur le territoire, le CRD avait besoin d'une solution logicielle qui puisse à la fois:
- S'interfacer avec plusieures technologies existantes telle que OpenStack, VMware et SLURM
- qui soit open-source pour garantir l'indépendance du projet.
- Centraliser en un seul endroit l'offre des différents poles qui vont constituer le CRD.
- Offrir aux utilisateurs et administrateurs une interface de gestion intuitive et facile à adopter.

Des plateformes comme Openstack, sont déja largement utilisé en France tant dans le domaine privé que public pour offrir des services clouds.
Mais ces solutions ne répondent pas aux besoins spécifiques des institutions académiques et de leur fonctionnement.


---

## Slide 4 - Solution Fonctionelle: Waldur (45s)
### script

Le choix du CRD s'est porté sur Waldur, une solution logiciel OpenSource développée en Europe par OpenNode en collaboration avec l'université Tartu en Estonie, et qui permet de cocher toutes les cases du cahier des charges CRD. C'est la brique manquante entre les ressources informatique et la gouvernance.

### Contenu visuel
- **Waldur** : Interface web moderne = "Marketplace Cloud Multi-tenant"
- **Le besoin** : Cloud fédéré pour 6 universités françaises
- **Le problème** : Plugin de base = utilisateurs enfermés dans Waldur


## Slide 5 - Structure fonctionnelle de Waldur (45s)
### script


L'un des points forts de Waldur est qu'il adopte une Structure organisationnelle  → Organisations / Projets / Utilisateurs / ressources

Waldur embarque nativement des outils à destination des administrateurs pour gérer les Crédits, quotas, et les alertes de dépassement
Il permet aussi aux équipes nombreuses d'avoir une Délégation maîtrisée et une Gestion des rôles trés fine.
Pour les chercheurs, Waldur propose une marketplace de Self-service, qui réduit à presque zéro les échanges et délais inutiles par email. avec d'un coté leurs administrateurs et les équipes techniques censées leur déployer des ressources. 
        → Les chercheurs commandent d, les admins gardent le contrôle, et les ressources sont automatiquement provisionnées.
et Enfin; la Traçabilité est complète → Plusieurs fonctionnalités permettent d'avoir un Reporting pour les tutelles et les financeurs

## Slide 6 - Architecture technique (45s)
### script
 Cette slide montre l'architecture globale de Waldur. On a une séparation classique en trois couches.
L'utilisateur interagit avec HomePort, l'interface web en React. HomePort communique avec MasterMind via API REST — c'est le cœur de Waldur, il contient toute la logique métier : gestion des projets, des utilisateurs, des quotas.
Les données sont persistées dans PostgreSQL. Pour les opérations longues — comme provisionner une VM ou synchroniser des utilisateurs — MasterMind délègue à Celery, un système de tâches asynchrones. RabbitMQ sert de broker : il fait la file d'attente entre MasterMind et les workers Celery.
Enfin, le module site agent, qui permet de connecter des plugins pour apporter de la personalisation.


## Slide 7 - Le challenge technique: Remplacer le plugin natif de waldur pour OpenStack (45s)
### script
Le module natif Openstack de Waldur, créait un seul compte machine sur OpenStack. 
Résultat : tous les utilisateurs Waldur restent dans la base Waldur, partagent le même compte OpenStack. 
Alors qu'on veut que chaque utilisateur Waldur ait son propre compte OpenStack, avec sa propre identité, ses propres permissions. 

L'Objectif est de ne pas enfermer les gens dans Waldur - 
ils doivent pouvoir utiliser OpenStack directement s'ils le souhaitent, avec leurs propres outils."

"Pourquoi développer un plugin custom ? Trois raisons.

Premièrement : avoir le plein contrôle sur le comportement du plugin et comment on synchronise entre Waldur et OpenStack.

Deuxièmement : le plugin de base ne réplique pas les utilisateurs côté OpenStack - ils restent enfermés dans la base de données Waldur.

Troisièmement : notre philosophie, c'est de ne pas enfermer les gens. On veut que chaque utilisateur Waldur soit automatiquement répliqué côté OpenStack avec son email, ses rôles, dans les bons projets. Comme ça, les chercheurs peuvent utiliser soit l'interface Waldur, soit directement les outils en ligne de commande d'OpenStack. Liberté totale."
### contenu visuel
  ```
  Plugin de base : Waldur (500 users) → OpenStack (1 compte machine)
                                              ↓
                                     Tous partagent le même compte ❌

  Notre besoin : Waldur (500 users) → OpenStack (500 users individuels) ✓
  ```

- **Problème du plugin de base** :
  - ❌ Waldur garde tous les users dans sa BDD
  - ❌ 1 seul compte machine côté OpenStack
  - ❌ Utilisateurs dépendants de l'interface Waldur
- **Notre solution custom** :
  - ✓ Synchronisation bidirectionnelle Waldur ↔ OpenStack
  - ✓ Chaque user Waldur = 1 user OpenStack
  - ✓ Liberté : utiliser Waldur OU OpenStack CLI directement



---

## Slide 7 - Architecture waldur-site-agent (1min)

### Contenu visuel
- **Architecture complète** :
  ```
  ┌─────────────────┐
  │   WALDUR CORE   │ (Django + PostgreSQL + RabbitMQ)
  │  Interface Web   │
  └────────┬────────┘
           │ Events STOMP via RabbitMQ/WebSocket
           │ • offering_user_added
           │ • offering_user_removed
           │ • resource_created
           │ • resource_terminated
           ▼
  ┌─────────────────┐
  │ waldur-site-    │ (Python daemon, mode event-process)
  │    agent         │
  └────────┬────────┘
           │ Plugin system (entry points)
           ▼
  ┌─────────────────┐
  │ OpenStackBackend│ ← Notre plugin (backends.py)
  │ (Notre Plugin)   │
  └────────┬────────┘
           │
           ▼
  ┌─────────────────┐
  │ KeystoneClient   │ (python-keystoneclient)
  │                  │ • create_user(), assign_role()
  └────────┬────────┘
           │
           ▼
  ┌─────────────────┐
  │ OpenStack       │
  │ Keystone API v3 │
  └─────────────────┘
  ```

### Texte à dire
"Parlons de l'architecture technique. waldur-site-agent, c'est le daemon qui fait le lien entre Waldur et les backends - initialement conçu pour SLURM, les clusters HPC.

L'architecture fonctionne comme une chaîne : Waldur Core génère des événements quand un utilisateur est ajouté à un projet, ou quand une ressource est créée. Ces événements transitent via RabbitMQ en utilisant le protocole STOMP sur WebSocket. Le waldur-site-agent écoute ces événements en temps réel et les dispatche au bon plugin - dans notre cas, le plugin OpenStack.

Notre plugin implémente la classe OpenStackBackend qui traduit les événements Waldur en appels API Keystone : créer un utilisateur, assigner un rôle dans un projet, supprimer un projet, etc. On utilise le KeystoneClient, qui enveloppe la bibliothèque python-keystoneclient officielle pour parler à l'API Keystone v3 d'OpenStack."

---

## Slide 8 - Problèmes rencontrés (1min 15s)

### Contenu visuel
- **Challenges techniques** :
  1. 📚 **Documentation** : Focalisée sur SLURM, presque rien sur OpenStack
  2. 🔄 **Waldur en développement** : Mises à jour fréquentes, APIs qui changent
  3. 🏗️ **Impedance mismatch** : Architecture SLURM vs OpenStack
     ```
     SLURM:     Customer → Project → Allocation (resource)
     OpenStack: Domain → Project (= resource directement!)
     ```
  4. 🌐 **Event-driven** : STOMP, RabbitMQ, multi-composants distribués
  5. 🐛 **Bugs découverts** : Dans waldur-site-agent lui-même

### Texte à dire
"Les défis techniques ont été nombreux.

Premier problème : la documentation de waldur-site-agent est focalisée à 90% sur SLURM, les clusters HPC. Pour OpenStack, il y avait très peu de doc, très peu d'exemples. J'ai dû lire le code source du framework pour comprendre comment il fonctionnait.

Deuxième problème : Waldur est encore en développement actif. Pendant mon stage, il y a eu plusieurs mises à jour majeures - on est passé de la version 7.8 à 7.9.6. À chaque fois, des APIs qui changeaient, des comportements qui évoluaient. Il fallait s'adapter.

Troisième problème, et c'est le plus intéressant techniquement : un 'impedance mismatch' architectural. Le framework waldur-site-agent a été conçu pour SLURM, qui fonctionne en trois niveaux : Customer, Project, puis Allocation - l'allocation, c'est la ressource HPC. Mais OpenStack, c'est plat : Domain puis Project, et le Project, c'est directement la ressource ! Résultat : le code de base créait DEUX projets OpenStack au lieu d'un seul. J'ai dû surcharger des méthodes du framework pour adapter le comportement.

Quatrième défi : architecture événementielle distribuée. STOMP sur WebSocket, RabbitMQ, plusieurs composants qui communiquent de manière asynchrone. Debugger ça, c'est complexe.

Cinquième point : j'ai découvert des bugs dans waldur-site-agent lui-même - notamment un bug où l'update des composants d'offering utilisait le mauvais UUID. J'ai soumis un ticket au projet upstream."

---

## Slide 9 - Ma Solution : Architecture du Plugin (1min)

### Contenu visuel
- **Fichiers principaux** :
  ```
  waldur_site_agent_openstack/
  ├── backends.py          ← Cœur du plugin (700+ lignes)
  │   ├── OpenStackBackend
  │   ├── _create_resource_in_backend()  ← Fix du double projet
  │   ├── add_users_to_resource()
  │   ├── remove_users_from_resource()
  │   └── delete_resource()
  │
  ├── keystone_client.py   ← Wrapper Keystone API
  │   ├── ensure_user()
  │   ├── assign_role()
  │   ├── create_project()
  │   └── delete_project()
  │
  ├── utils.py             ← Outils (retry, sanitize)
  │   ├── retry_on_exception()  ← Exponential backoff
  │   └── sanitize_for_openstack()
  │
  └── config.py            ← Gestion configuration
  ```

- **Métriques** :
  - 700+ lignes de Python
  - 8 méthodes principales implémentées
  - 100% couverture des cas d'usage

### Texte à dire
"Parlons de ma solution technique. Le plugin est organisé en plusieurs modules Python.

Le cœur, c'est backends.py - plus de 700 lignes de code. Il contient la classe OpenStackBackend qui implémente l'interface BaseBackend du framework. C'est là que se passe toute la logique métier : création de ressources, gestion des utilisateurs, suppression de projets, health checks, diagnostics.

Point crucial : j'ai overridé la méthode _create_resource_in_backend() pour corriger le problème du double projet. Au lieu de laisser le framework créer deux projets, mon override en crée un seul, avec le bon UUID comme backend_id. Architecture propre : pas besoin de forker le framework, juste un override Python standard.

Le keystone_client.py, c'est le wrapper autour de python-keystoneclient. Il encapsule toutes les interactions avec l'API Keystone : créer des utilisateurs, leur assigner des rôles, créer et supprimer des projets. J'ai ajouté une couche d'abstraction pour rendre le code plus lisible et plus maintenable.

Le utils.py contient des utilitaires critiques, notamment retry_on_exception : une implémentation d'exponential backoff pour gérer les échecs temporaires - par exemple si Keystone répond 503 momentanément. Et sanitize_for_openstack pour valider et nettoyer les noms avant de les envoyer à OpenStack.

Le config.py gère la configuration du plugin : parsing du backend_settings depuis le fichier YAML, validation, et sanitization pour les logs - on ne veut pas logger les mots de passe."

---

## Slide 10 - Ma Solution : Flux de Données (1min)

### Contenu visuel
- **Scénario : Ajout d'utilisateur à un projet**
  ```
  1. Interface Waldur
     ↓ User ajoute alice@univ.fr au projet "PhysicsLab"

  2. Waldur Core (Django)
     ↓ Génère event : offering_user_added
     ↓ Publie sur RabbitMQ (queue STOMP)

  3. waldur-site-agent
     ↓ Reçoit event via STOMP/WebSocket
     ↓ Parse event JSON
     ↓ Appelle backend.add_users_to_resource()

  4. OpenStackBackend (notre plugin)
     ↓ Extrait : backend_id="abc-123-uuid", username="alice@univ.fr"
     ↓ Appelle keystone_client.ensure_user("alice@univ.fr")

  5. KeystoneClient
     ↓ API Keystone : GET /users?name=alice@univ.fr
     ↓ Si existe : retourne user
     ↓ Sinon : POST /users {"name": "alice@univ.fr", "email": ...}
     ↓ Puis : POST /projects/{abc-123-uuid}/users/{user_id}/roles/{_member_}

  6. OpenStack Keystone
     ✓ User créé avec email
     ✓ Role assigné dans project
     ✓ Alice peut se connecter à OpenStack !
  ```

### Texte à dire
"Prenons un exemple concret : un administrateur ajoute Alice, chercheuse en physique, au projet 'PhysicsLab' dans l'interface Waldur.

Étape 1 : Waldur Core détecte l'ajout et génère un événement 'offering_user_added' qu'il publie sur RabbitMQ via une queue STOMP.

Étape 2 : Le waldur-site-agent, qui écoute en permanence sur cette queue STOMP via WebSocket, reçoit l'événement en temps réel.

Étape 3 : Il parse le JSON de l'événement et appelle la méthode add_users_to_resource() de notre plugin avec le backend_id du projet et l'identifiant d'Alice.

Étape 4 : Notre plugin OpenStackBackend extrait les informations nécessaires : backend_id qui correspond à l'UUID du projet OpenStack, et le username d'Alice. Il appelle ensuite keystone_client.ensure_user().

Étape 5 : Le KeystoneClient vérifie d'abord si l'utilisateur existe déjà dans Keystone. Si oui, on le réutilise - c'est idempotent. Si non, on le crée avec son email et ses métadonnées. Ensuite, on assigne le rôle par défaut - typiquement '_member_' - à cet utilisateur dans le projet ciblé.

Étape 6 : Résultat dans OpenStack : Alice a maintenant un compte utilisateur individuel avec son email, et elle a le rôle '_member_' dans le projet 'PhysicsLab'. Elle peut se connecter directement à l'interface OpenStack ou utiliser les CLI tools."

---

## Slide 11 - Ma Solution : Gestion des Erreurs et Retry (1min)

### Contenu visuel
- **Exponential Backoff** :
  ```python
  # utils.py - retry_on_exception decorator
  @retry_on_exception(max_attempts=3, base_delay=1.0)
  def create_project(name):
      # Si échoue → retry après 1s, puis 2s, puis 4s
      return keystone.projects.create(name=name)
  ```

- **Cas d'usage gérés** :
  - ⚡ Keystone temporairement indisponible (503)
  - 🔄 Conflits de noms (409) → Idempotence
  - 🌐 Timeouts réseau → Retry automatique
  - ❌ Erreurs permanentes (401, 403) → Fail immédiatement

- **Logs structurés** :
  ```
  [INFO] Attempting to create project 'abc-123' (attempt 1/3)
  [WARN] Keystone API error 503, retrying in 1.0s...
  [INFO] Attempting to create project 'abc-123' (attempt 2/3)
  [INFO] ✓ Project created successfully
  ```

### Texte à dire
"Un aspect crucial du plugin : la gestion des erreurs. Dans un système distribué cloud, les erreurs temporaires sont inévitables.

J'ai implémenté un mécanisme de retry avec exponential backoff dans utils.py. Concrètement, c'est un décorateur Python qu'on applique aux fonctions critiques. Si une fonction échoue - par exemple Keystone répond 503 parce qu'il est surchargé - au lieu de planter, on attend 1 seconde et on réessaie. Si ça échoue encore, on attend 2 secondes, puis 4 secondes. Exponential backoff : ça évite de surcharger un service déjà en difficulté.

On distingue les erreurs temporaires des erreurs permanentes. Une erreur 503 ou un timeout réseau, c'est temporaire : on retry. Une erreur 401 ou 403 - authentification échouée ou permissions insuffisantes - c'est permanent : on fail immédiatement avec un message d'erreur clair. Pas de retry inutile.

L'idempotence est aussi gérée : si on essaie de créer un projet qui existe déjà, au lieu de crasher sur un conflit 409, on vérifie, on retourne le projet existant. Même chose pour les utilisateurs.

Les logs sont structurés et clairs : à chaque étape, on log ce qui se passe, combien de tentatives, quel délai d'attente. En production, ça facilite énormément le debugging."

---

## Slide 12 - Ma Solution : Mise en valeur du travail (1min)

### Contenu visuel
- **Réalisations principales** :
  1. ✅ **Plugin production-ready** :
     - Déployé sur Kubernetes (k3s)
     - Gestion des secrets via ConfigMap/Secrets
     - Health checks et diagnostics

  2. ✅ **Synchronisation temps réel** :
     - STOMP/WebSocket fonctionnel
     - Latence < 2 secondes (événement → action)

  3. ✅ **Robustesse** :
     - Retry avec exponential backoff
     - Idempotence sur toutes les opérations
     - Gestion des cas d'erreur (503, 409, timeouts)

  4. ✅ **Bug upstream découvert et reporté** :
     - Bug dans waldur-site-agent : mauvais UUID pour update_offering_component
     - Ticket soumis au projet Waldur

  5. ✅ **Documentation complète** :
     - README détaillé avec exemples
     - Architecture expliquée
     - Guide de déploiement Kubernetes

### Texte à dire
"Ce que j'ai accompli pendant mon stage en termes concrets.

Premièrement : le plugin est production-ready. Il est déployé sur Kubernetes - k3s en l'occurrence - avec une gestion propre des secrets via ConfigMap et Secrets Kubernetes. Les credentials OpenStack ne sont jamais hardcodés. J'ai implémenté des health checks et des diagnostics pour vérifier que tout fonctionne correctement.

Deuxièmement : la synchronisation temps réel fonctionne. STOMP sur WebSocket est opérationnel. La latence entre un événement dans Waldur et l'action côté OpenStack est inférieure à 2 secondes. C'est du vrai temps réel.

Troisièmement : robustesse. Le plugin gère les échecs gracieusement : retry avec exponential backoff, idempotence sur toutes les opérations CRUD, gestion intelligente des erreurs 503, 409, des timeouts réseau. En production, il tourne stable.

Quatrièmement : j'ai découvert un bug dans waldur-site-agent lui-même. Lors de l'update des composants d'offering, le code utilisait le mauvais UUID - il passait l'UUID du composant au lieu de l'UUID de l'offering. Résultat : 404. J'ai documenté le bug dans WALDUR_BUG_REPORT.md et soumis un ticket au projet upstream Waldur.

Cinquièmement : documentation complète. README avec exemples, diagrammes d'architecture, guide de déploiement Kubernetes étape par étape. Un développeur peut reprendre le projet et comprendre rapidement."

---

## Slide 13 - Démo (2min)

### Contenu visuel
- **Scénario démo** : "Ajout d'un utilisateur Waldur → Création automatique dans Keystone"

- **Étape 1 : État initial**
  ```bash
  # OpenStack : liste des users dans domain Default
  $ openstack user list --domain Default | grep alice
  # → Vide (alice n'existe pas encore)
  ```

- **Étape 2 : Action dans Waldur**
  - Interface Waldur : Ajouter alice@univ-montpellier.fr au projet "ML-Training"
  - Clic sur "Add User"

- **Étape 3 : Logs de l'agent en temps réel**
  ```
  [INFO] STOMP event received: offering_user_added
  [INFO] Processing user addition: alice@univ-montpellier.fr → project ml-training-uuid
  [INFO] [ADD_USERS] Keystone: checking if user exists...
  [INFO] [ADD_USERS] User not found, creating...
  [INFO] [ADD_USERS] ✓ User created: alice@univ-montpellier.fr
  [INFO] [ADD_USERS] Assigning role '_member_' in project 'ml-training-uuid'
  [INFO] [ADD_USERS] ✓ Role assigned successfully
  [INFO] [ADD_USERS] Synchronization completed in 1.2s
  ```

- **Étape 4 : Vérification dans OpenStack**
  ```bash
  # Alice existe maintenant
  $ openstack user show alice@univ-montpellier.fr
  | Field   | Value                         |
  | id      | a1b2c3d4...                  |
  | name    | alice@univ-montpellier.fr    |
  | email   | alice@univ-montpellier.fr    |
  | enabled | True                          |

  # Alice a le bon rôle dans le projet
  $ openstack role assignment list --user alice@univ-montpellier.fr --project ml-training-uuid
  | Role     | User                         | Project          |
  | _member_ | alice@univ-montpellier.fr    | ml-training-uuid |
  ```

### Texte à dire
"Maintenant, une démo du plugin en action. Le scénario : on ajoute une utilisatrice, Alice, depuis l'interface Waldur, et on observe la synchronisation automatique dans OpenStack.

Étape 1 - État initial : je vérifie dans OpenStack via la CLI. Je liste les utilisateurs du domaine Default, je filtre sur 'alice' : rien. Alice n'existe pas encore côté OpenStack.

Étape 2 - Action : dans l'interface web Waldur, je vais dans le projet 'ML-Training' - un projet pour du machine learning. Je clique sur 'Manage Users', puis 'Add User', je saisis alice@univ-montpellier.fr, je valide.

Étape 3 - Logs en temps réel : on observe les logs du waldur-site-agent. En moins de 2 secondes, on voit : 'STOMP event received: offering_user_added'. Le plugin parse l'événement, identifie qu'il faut ajouter Alice au projet avec l'UUID 'ml-training-uuid'. Il appelle Keystone : 'checking if user exists' - non. 'User not found, creating' - création de l'utilisateur avec l'email. 'User created successfully'. Ensuite : 'Assigning role _member_ in project' - assignation du rôle. 'Role assigned successfully'. Toute la synchronisation a pris 1.2 secondes. C'est du vrai temps réel.

Étape 4 - Vérification : je retourne dans OpenStack CLI. 'openstack user show alice@univ-montpellier.fr' : elle existe ! Je vois son ID, son nom, son email, enabled=True. Puis je vérifie les rôles : 'openstack role assignment list' filtré sur Alice et le projet ML-Training : elle a bien le rôle '_member_'.

Si Alice se connecte maintenant à l'interface Horizon d'OpenStack ou utilise les CLI tools avec ses credentials, elle a accès au projet ML-Training. Synchronisation complète et automatique."

---

## Slide 14 - Debugging Story (1min 30s)

### Contenu visuel
- **Problème 1 : Network Policy & Ingress RabbitMQ**
  - **Symptôme** : STOMP WebSocket timeout après 60s
  - **Investigation** : Logs agent → "connection lost", Wireshark → packets blocked
  - **Cause** : Network Policy Kubernetes ne permettait pas le port 15674 (STOMP WebSocket)
  - **Solution** : Ajout port 15674 dans rabbitmq.networkPolicy.extraIngress + ingress avec path /rmqws-stomp
  - **Fichier** : RESTORE_INGRESS_CHEATSHEET.md

- **Problème 2 : Duplicate Project Creation**
  - **Symptôme** : Deux projets OpenStack créés au lieu d'un seul
  - **Investigation** : Lecture du code source de waldur-site-agent/BaseBackend
  - **Cause** : _pre_create_resource() créait un projet, puis _create_resource_in_backend() en créait un second
  - **Solution** : Override de _create_resource_in_backend(), _pre_create_resource() devient no-op
  - **Fichier** : OPENSTACK_PLUGIN_ARCHITECTURE_ANALYSIS.md, IMPLEMENTATION_0.2.0.md

- **Problème 3 : Backend ID Too Long**
  - **Symptôme** : ValueError: backend_id too long (max 255 chars)
  - **Investigation** : Debug logs → backend_id contenait l'objet entier, pas juste l'UUID
  - **Cause** : _extract_backend_id() recevait waldur_resource au lieu d'une string
  - **Solution** : Refactoring de _extract_backend_id() pour gérer objet vs string
  - **Fichier** : BUGFIX_BACKEND_ID.md

### Texte à dire
"Parlons debugging. Trois histoires qui illustrent la complexité du projet.

Premier problème : STOMP WebSocket qui timeout après 60 secondes. Symptôme : l'agent se connecte à RabbitMQ, reçoit des événements pendant 1 minute, puis plus rien. Je regarde les logs de l'agent : 'connection lost'. Je lance Wireshark pour capturer le trafic réseau : je vois que les packets sont bloqués. Je suspecte le Network Policy Kubernetes. Investigation : j'inspecte la Network Policy de RabbitMQ - effectivement, elle autorise le port 15675 pour MQTT WebSocket, mais pas le port 15674 pour STOMP WebSocket. Solution : j'édite la Network Policy pour ajouter le port 15674, et je restaure l'ingress RabbitMQ avec deux paths : /rmqws pour MQTT et /rmqws-stomp pour STOMP. J'ai documenté la procédure complète dans RESTORE_INGRESS_CHEATSHEET.md.

Deuxième problème, beaucoup plus subtil : duplicate project creation. Symptôme : à chaque ressource créée dans Waldur, j'observais deux projets dans OpenStack au lieu d'un seul. Le premier projet était orphelin, non tracké. Investigation : j'ai lu le code source du BaseBackend dans waldur-site-agent. J'ai découvert que le flow de création appelait deux méthodes : _pre_create_resource(), que j'avais overridée pour créer un projet, puis _create_resource_in_backend() qui créait un second projet. Cause : impedance mismatch architectural - le framework est conçu pour SLURM qui a trois niveaux (Customer, Project, Allocation), alors qu'OpenStack en a deux (Domain, Project). Solution : j'ai overridé _create_resource_in_backend() pour créer un seul projet avec l'UUID comme backend_id, et _pre_create_resource() est devenu un no-op. J'ai documenté toute l'analyse architecturale dans OPENSTACK_PLUGIN_ARCHITECTURE_ANALYSIS.md - 700 lignes de doc technique.

Troisième problème : backend_id trop long. Symptôme : erreur 'ValueError: backend_id is too long (max 255 characters)' lors de la suppression d'un projet. Investigation : j'ajoute des debug logs pour afficher la longueur du backend_id. Surprise : il fait 500+ caractères. Je log le contenu : ce n'est pas une string UUID, c'est la représentation texte de l'objet waldur_resource entier ! Cause : après refactoring, certaines méthodes recevaient waldur_resource comme objet, d'autres comme string, et _extract_backend_id() ne distinguait pas les deux cas. Solution : refactoring complet de _extract_backend_id() pour détecter si c'est un objet avec attribut backend_id ou UUID, ou une string directe. Documenté dans BUGFIX_BACKEND_ID.md."

---

## Slide 15 - Conclusion (1min)

### Contenu visuel
- **Compétences acquises** :
  - 🐍 **Python** : Plugins, décorateurs, POO avancée
  - ☁️ **OpenStack** : Keystone API v3, architecture cloud
  - 🔌 **Architecture de plugins** : Entry points, BaseBackend pattern
  - 🏗️ **Event-driven architecture** : STOMP, RabbitMQ, WebSocket
  - 🐳 **Kubernetes** : Deployments, ConfigMaps, Secrets, Network Policies
  - 🐛 **Debugging distribué** : Logs structurés, Wireshark, analyse multi-composants

- **Résultats quantifiés** :
  - ✅ Plugin production-ready déployé
  - ✅ 700+ lignes de code Python
  - ✅ Synchronisation temps réel < 2s
  - ✅ 1 bug upstream découvert et reporté
  - ✅ 5 documents techniques détaillés

- **Ouverture** :
  - 🚀 **Prochaine étape** : Intégration Nova/Cinder
  - 📊 Synchronisation des quotas CPU/RAM/Storage depuis OpenStack vers Waldur
  - 🔄 Facturation basée sur la consommation réelle (pull_resource())

### Texte à dire
"En conclusion, ce que j'ai appris pendant ce stage.

Sur le plan technique, j'ai renforcé mes compétences Python : développement de plugins avec entry points, décorateurs personnalisés, POO avancée. J'ai appris OpenStack en profondeur : Keystone API v3, architecture des services cloud, identity management. J'ai découvert l'architecture de plugins avec le pattern BaseBackend, comment waldur-site-agent discover les plugins via entry points. J'ai travaillé sur de l'event-driven architecture : STOMP, RabbitMQ, WebSocket - des technos très recherchées aujourd'hui. Et j'ai pratiqué Kubernetes : déploiements, gestion des ConfigMaps et Secrets, Network Policies - essentiel pour du cloud natif. Enfin, j'ai vraiment progressé en debugging distribué : logs structurés, capture réseau avec Wireshark, analyse de systèmes multi-composants.

Quantitativement : plugin production-ready déployé, 700+ lignes de code Python, synchronisation temps réel avec latence inférieure à 2 secondes, un bug découvert dans le framework upstream et reporté à l'équipe Waldur, et 5 documents techniques détaillés totalisant plus de 2000 lignes de documentation.

Ouverture : le plugin actuel gère l'identité - utilisateurs et projets. Prochaine étape logique : intégration avec Nova et Cinder, les services compute et storage d'OpenStack. Objectif : synchroniser les quotas réels - CPU, RAM, stockage - depuis OpenStack vers Waldur. Actuellement, Waldur facture en fonction des quotas alloués. Avec Nova/Cinder, on pourrait facturer en fonction de la consommation réelle : telle machine virtuelle a tourné pendant tant d'heures, tel volume de stockage a été utilisé pendant tant de jours. Facturation fine et juste pour les universités. C'est le futur du projet CRD.

Merci pour votre attention."

---

**Fin de la présentation**
