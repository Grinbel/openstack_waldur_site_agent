# MISSION
Génère le contenu complet d'une présentation de stage de 10 minutes sur mon plugin OpenStack pour waldur-site-agent. Le livrable : un fichier Markdown structuré avec le texte à dire pour chaque slide + le contenu visuel de chaque slide.

# CONTEXTE
- Stagiaire Cloud Engineer à l'ISDM/CRD (Université de Montpellier)
- Projet : Cloud fédéré pour 6 universités françaises
- Mission : Créer un pluginopenstack  waldur-site-agent pour synchroniser Waldur ↔ et OpenStack  en temps réel via STOMP/RabbitMQ

# RESSOURCES À ANALYSER
1. **Mon plugin** : ~/openstack_waldur_site_agent/
   - Lis backends.py, keystone_client.py, config.py, utils.py
   - Lis README.md et docs/*.md pour le contexte

2. **Waldur déployé** : ~/apps_deployments/waldur-helm/
   - Regarde la structure Helm et les values pour comprendre l'architecture

3. **Quelques fichiers de Documentation de mes travaux** : ~/openstack_waldur_site_agent/docs/
   - Contient mes notes sur les problèmes résolus et l'architecture

# STRUCTURE DEMANDÉE (10 min total)

## Slide 1 - Accroche (30s)
Une phrase impactante qui refl�te le travail effectué
## Slides 2-3 - Contexte (1min30)
- Qu'est-ce que Waldur ? (marketplace cloud multi-tenant)
- Le projet CRD : creer un cloud federal
- Pourquoi developper un plugin custom pour synchroniser avec OpenStack ? reponse:avoir le plein controle sur le comportement du plugin et comment on synchronise entre openstack et waldur. Le plugin de base creer un compte machine sur openstack mais tous les utilisateurs des projets restent dans la base de donn�e waldur. Nous on veut que tous les utilisateurs waldur soient repercut�s coté openstack. ne pas enfermer les gens sur waldur.

## Slides 4-5 - Le défi technique (2min)
- Architecture waldur-site-agent
- Le problème : docs focalisées sur SLUR doc tr�s faible, pas focalis�e sur OpenStack
- Event-driven architecture : STOMP, RabbitMQ, multi-composants, waldur still in developement, mise a jour frequentes.

## Slides 6-9 - Ma solution (4min)
- Architecture du plugin
- mettre en valeur le travail effectu�. 
- Flux de données : événement STOMP → backend → Keystone API
- Gestion des erreurs : retry avec exponential backoff (citer utils.py)

## Slide 10 - Démo (2min)
- Décrire le scénario : ajout utilisateur Waldur → création auto dans Keystone
- Points à montrer dans les logs

## Slide 11 - Debugging story (1min30)
- Cherche dans docs/ des problèms  concrets que j'ai résol et les tickets qu'on a �mis (network policy, ingress, WebSocket..., erreurs code trouv�es)
- Structure : Symptôme → Investigation → Cause → Solution

## Slide 12 - Script test-plugin.sh (1min)

### Contenu visuel
```
┌─────────────────────────────────────────────────────────────┐
│                      test-plugin.sh                         │
│               Pipeline de validation en 7 étapes            │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│  [1/7] test.env ────────► Validation credentials            │
│           │                                                 │
│  [2/7] Python venv ─────► Environnement isolé (.venv)       │
│           │                                                 │
│  [3/7] Dépendances ─────► uv pip install -e . + waldur-sa   │
│           │                                                 │
│  [4/7] Entry points ────► Plugin "openstack" découvert ? ✓  │
│           │                                                 │
│  [5/7] Waldur API ──────► curl test HTTP 200 ?              │
│           │                                                 │
│  [6/7] Keystone ────────► Auth OpenStack réussie ?          │
│           │                                                 │
│  [7/7] Load components ─► waldur_site_load_components       │
│                                                             │
│         ══════════════════════════════════════              │
│                    ✓ TOUS LES TESTS PASSÉS                  │
└─────────────────────────────────────────────────────────────┘
```

### Bullets points
"Ce script valide l'intégration complète du plugin en 7 étapes automatisées.

D'abord il vérifie que test.env contient les bons credentials (Waldur token, OpenStack credentials).

Ensuite il prépare l'environnement Python avec uv (un gestionnaire de packages ultra-rapide) et installe le plugin en mode éditable pour le développement.

L'étape 4 est critique : elle vérifie que Python découvre bien notre plugin via les entry points. C'est le mécanisme qui permet à waldur-site-agent de charger dynamiquement notre backend OpenStack.

Les étapes 5 et 6 testent la connectivité réelle : d'abord l'API Waldur, puis l'authentification Keystone sur OpenStack.

Enfin, l'étape 7 lance waldur_site_load_components qui charge réellement les composants dans Waldur. C'est le test end-to-end.

Ce script permet de valider rapidement après chaque modification qu'on n'a rien cassé."

## Slide 13 - Script upgrade-waldur.sh (1min30)

### Contenu visuel
```
┌─────────────────────────────────────────────────────────────┐
│                    upgrade-waldur.sh                        │
├─────────────────────────────────────────────────────────────┤
│  ÉTAPES DU SCRIPT                                           │
│  ─────────────────                                          │
│  1. Validation arguments (version, values file)             │
│  2. Fetch chart (local ou remote selon flag)                │
│  3. Application automatique des patches (./patches/)        │
│  4. Backup du fichier values                                │
│  5. Suppression des jobs existants                          │
│  6. helm upgrade --timeout 10m                              │
│  7. Rollout restart des 4 deployments Waldur                │
│  8. Monitoring rollout status                               │
│  9. Vérification images + pods + ingress                    │
├─────────────────────────────────────────────────────────────┤
│  LES 3 FLAGS                                                │
│  ───────────                                                │
│  --local   │ Utilise ./waldur (chart local modifié)         │
│  --remote  │ Fetch depuis repo Helm + applique patches      │
│  --enforce │ Force upgrade même si version identique        │
└─────────────────────────────────────────────────────────────┘
```

### Bullets points
"J'ai créé ce script pour automatiser et sécuriser les mises à jour de Waldur.

**Pourquoi ces 3 flags ?**

**--local** (défaut) : On utilise le chart Helm qu'on a déjà sur le serveur, avec nos modifications. Utile pour les petits ajustements sans télécharger à nouveau.

**--remote** : Quand Waldur sort une nouvelle version, ce flag récupère le chart depuis le dépôt officiel PUIS applique automatiquement nos patches stockés dans ./patches/. Ça nous permet de rester à jour tout en gardant nos personnalisations (corrections de bugs qu'on a trouvés, ajustements de config).

**--enforce** : Parfois on modifie un patch sans changer la version. Sans ce flag, le script détecte que la version est identique et saute l'upgrade. --enforce force la réapplication des templates Kubernetes.

Le script gère aussi automatiquement le rollout restart des 4 composants Waldur (API, Worker, Beat, Homeport) et vérifie que tout est bien déployé avec les bonnes images."

## Slide 14 - Conclusion (1min)
- Compétences : 3s, Python plugin architecture, API design, debugging distribué
- Ouverture : intégration Nova/Cinder pour quotas réels

# FORMAT DE SORTIE
Pour chaque slide, génère :
```
## Slide N - [Titre] (durée)

### Contenu visuel
- Bullet points et schéms à afficher

### bullets points
"Texte explicatif."
```

# CONTRAINTES
- Style : technique mais accessible à un DevOps qui ne connaît pas Waldur
- evite le jargon sans l'expliquer
- Chaque concept technique = une analogie simple
- Mets en valeur les décisions d'architecture et le debugging

# COMMENCE PAR
1. Lire backends.py et keystone_client.py pour comprendre l'architecture
2. Lire docs/ pour trouver les challenges/solutions
3. Générer la présentation complète
