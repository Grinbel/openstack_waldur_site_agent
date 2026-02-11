# Analyse complète du flux de configuration : Du fichier YAML aux services Waldur

## VUE D'ENSEMBLE

Le fichier `waldur-complete-custom-values.yaml` est le **point d'entrée unique** de toute la configuration du déploiement Waldur. Chaque variable qu'il contient traverse une chaîne de transformation en 4 étapes avant d'affecter le comportement de Waldur :

```
waldur-complete-custom-values.yaml (fichier YAML sur disque)
    ↓ helm upgrade -f
Moteur de templates Helm (Go templates)
    ↓ rendu des manifestes
Ressources Kubernetes (ConfigMaps, Secrets, Deployments, Ingresses)
    ↓ montage volumes / variables d'environnement
Processus Waldur (Django settings, configuration Celery, frontend React)
```

---

## 1. ÉTAPE 0 — LE DÉCLENCHEUR : `upgrade-waldur.sh`

Fichier : `/home/debian/apps_deployments/waldur-helm/upgrade-waldur.sh`

Le point d'entrée de toute mise à jour de configuration est le script d'upgrade :

```bash
./upgrade-waldur.sh 7.9.8 waldur-complete-custom-values.yaml
```

### 1.1 Ce que fait le script

Le script exécute à la ligne 392 :

```bash
helm upgrade "$RELEASE_NAME" "$CHART_PATH" -n "$NAMESPACE" -f "$VALUES_FILE" --timeout 10m
```

Avec les constantes (lignes 30-31) :
- `NAMESPACE="waldur-namespace"`
- `RELEASE_NAME="waldur-release"`
- `CHART_PATH="./waldur"` (le répertoire du chart Helm)

### 1.2 Ce que fait `helm upgrade -f`

Helm procède en 3 phases :

1. **Fusion des valeurs** : Helm lit d'abord `waldur/values.yaml` (valeurs par défaut du chart), puis **fusionne par-dessus** les valeurs de `waldur-complete-custom-values.yaml`. Les clés du fichier custom **écrasent** les défauts. Les clés absentes du fichier custom **conservent** les défauts.

2. **Rendu des templates** : Helm parcourt chaque fichier `.yaml` dans `waldur/templates/` et exécute le moteur Go template. Chaque `{{ .Values.xxx }}` est remplacé par la valeur fusionnée correspondante.

3. **Application à Kubernetes** : Les manifestes rendus sont envoyés à l'API Kubernetes (`kubectl apply` interne). Kubernetes crée/met à jour les ressources.

### 1.3 Les 3 modes du script

| Mode | Commande | Comportement |
|------|----------|-------------|
| Local (défaut) | `./upgrade-waldur.sh 7.9.8 values.yaml` | Utilise le chart dans `./waldur/` |
| Remote | `./upgrade-waldur.sh --remote 7.9.8 values.yaml` | Télécharge le chart depuis le dépôt Helm, applique les patches de `./patches/`, puis upgrade |
| Enforce | `./upgrade-waldur.sh --enforce 7.9.8 values.yaml` | Force la réapplication même si la version est identique |

### 1.4 Application des patches (mode remote)

Fichier : `upgrade-waldur.sh`, fonction `apply_patches()` (ligne 88)

```bash
apply_patches() {
    local chart_dir=$1
    for patch_file in "$PATCHES_DIR/templates"/*.yaml; do
        cp "$patch_file" "$chart_dir/templates/$filename"
    done
}
```

Les patches remplacent **intégralement** les templates du chart upstream par des versions modifiées localement. Par exemple, le template `letsencrypt-issuer.yaml` a été patché pour ajouter la configuration `ingressTemplate` qui désactive la redirection SSL pour les challenges HTTP-01.

---

## 2. FUSION DES VALEURS : DÉFAUTS vs CUSTOM

### 2.1 Le mécanisme de fusion Helm

Le chart contient des valeurs par défaut dans `waldur/values.yaml` (616 lignes). Votre fichier custom `waldur-complete-custom-values.yaml` (131 lignes) ne surcharge qu'une fraction de ces valeurs.

**Règle fondamentale** : Helm effectue un **deep merge** — les dictionnaires sont fusionnés récursivement, les scalaires sont remplacés, les listes sont **remplacées intégralement** (pas fusionnées).

### 2.2 Tableau complet des valeurs custom et leurs défauts

Voici chaque variable définie dans votre `waldur-complete-custom-values.yaml`, sa valeur par défaut dans `values.yaml`, et l'effet de la surcharge :

| Clé YAML | Défaut (`values.yaml`) | Votre valeur custom | Effet |
|-----------|----------------------|---------------------|-------|
| `apiScheme` | `"http"` (l.14) | `"https"` | Active HTTPS pour l'URL de l'API |
| `homeportScheme` | `"http"` (l.15) | `"https"` | Active HTTPS pour l'URL du frontend |
| `apiHostname` | `"waldur.local"` (l.17) | `"waldur.cloud-esr.fr"` | Hostname de l'API |
| `homeportHostname` | `"waldur.local"` (l.21) | `"waldur.cloud-esr.fr"` | Hostname du frontend |
| `homeportExtraHosts` | `[]` (l.22) | `["waldur.cloud-esr.fr"]` | Hosts supplémentaires pour l'ingress homeport |
| `ingress.enabled` | `true` (l.107) | `true` | Ingress activé |
| `ingress.className` | `"nginx"` (l.109) | `"nginx"` | Contrôleur ingress NGINX |
| `ingress.tls.enabled` | `false` (l.111) | `true` | **Active TLS** sur tous les ingress |
| `ingress.tls.source` | `"secret"` (l.112) | `"letsEncrypt"` | Utilise cert-manager au lieu de secrets manuels |
| `ingress.tls.clusterIssuerName` | `"letsencrypt-prod-issuer"` (l.113) | `"letsencrypt-prod-issuer"` | Nom du ClusterIssuer |
| `ingress.tls.createClusterIssuer` | `false` (l.114) | `true` | **Crée le ClusterIssuer** via Helm |
| `ingress.tls.acmeServer` | *(absent)* | `"https://acme-staging-v02..."` | Serveur ACME staging (certificats non fiables) |
| `waldur.serviceAccountApiIntegration.enabled` | `false` (l.396) | `true` | Active l'intégration API pour les comptes de service |
| `waldur.site.email` | `""` (l.179) | `"ahcene.belhadi@umontpellier.fr"` | Email pour ACME et la configuration du site |
| `waldur.mail.host` | `""` (l.161) | `"smtp.gmail.com"` | Serveur SMTP |
| `waldur.mail.port` | `""` (l.162) | `"587"` | Port SMTP |
| `waldur.mail.username` | `""` (l.163) | `"abelhadi.work@gmail.com"` | Utilisateur SMTP |
| `waldur.mail.password` | `""` (l.164) | `"bagm cmbl phyi iwsx"` | Mot de passe SMTP (app password) |
| `waldur.mail.useTLS` | `"false"` (l.165) | `"true"` | Active STARTTLS |
| `waldur.mail.useSSL` | `"false"` (l.166) | `"false"` | SSL implicite désactivé |
| `waldur.mail.from` | `""` (l.167) | `"abelhadi.work@gmail.com"` | Adresse d'expédition des emails |
| `waldur.mail.replyTo` | `""` (l.169) | `"ahcene.belhadi@umontpellier.fr"` | Adresse de réponse |
| `waldur.disabledRoles` | `["customer_manager", "customer_support", "call_manager", "proposal_manager"]` (l.197-201) | `[]` | **Active tous les rôles** (aucun désactivé) |
| `waldur.rabbitmqEvents.stompEnabled` | `false` (l.457) | `true` | **Active STOMP** — critique pour le site-agent |
| `waldur.rabbitmqEvents.mqttEnabled` | `false` (l.456) | `false` | MQTT reste désactivé |
| `postgresql.enabled` | `false` (l.479) | `true` | Déploie PostgreSQL dans le cluster |
| `postgresql.auth.*` | `"waldur"/"waldur"/"waldur"` | Identique | Identifiants DB |
| `postgresql.primary.resources` | (défauts identiques) | `cpu: 500m-1000m, memory: 1-2Gi` | Ressources du pod PostgreSQL |
| `rabbitmq.enabled` | `false` (l.538) | `true` | **Déploie RabbitMQ** dans le cluster |
| `rabbitmq.extraPlugins` | (l.548) | Identique + stomp/mqtt plugins | Plugins RabbitMQ |
| `rabbitmq.extraContainerPorts` | (l.556-568) | MQTT(1883), STOMP(61613), MQTT-WS(15675), STOMP-WS(15674) | Ports exposés |
| `rabbitmq.networkPolicy` | (l.587-596) | Ports MQTT + MQTT-WS ouvert | Politique réseau — **manque STOMP 61613 et 15674** dans le custom (les défauts du chart les ont) |

### 2.3 Valeurs héritées par défaut (non surchargées mais actives)

Ces valeurs du `values.yaml` ne sont PAS dans votre fichier custom mais **sont actives** et affectent le comportement :

| Clé | Valeur par défaut | Effet |
|-----|-------------------|-------|
| `waldur.imageName` | `"opennode/waldur-mastermind"` | Image Docker du backend |
| `waldur.imageTag` | `"7.9.8"` | Version de l'image |
| `waldur.secretKey` | `"SecretKeyChangeMe"` | Clé secrète Django (**devrait être changée !**) |
| `waldur.debug` | `false` | Mode debug Django désactivé |
| `waldur.timeZone` | `"UTC"` | Fuseau horaire |
| `waldur.currencyName` | `"EUR"` | Devise pour la facturation |
| `waldur.authMethods` | `["LOCAL_SIGNIN"]` | Seule authentification locale |
| `waldur.homeport.imageName` | `"opennode/waldur-homeport"` | Image du frontend |
| `waldur.homeport.imageTag` | `"7.9.8"` | Version du frontend |
| `replicaCount.api` | `1` | 1 réplica API |
| `replicaCount.worker` | `1` | 1 réplica worker Celery |
| `replicaCount.homeport` | `1` | 1 réplica frontend |
| `celery.resultDatabase` | `"celery_results"` | Base de données pour les résultats Celery |
| `global.imageRegistry` | `"docker.io"` | Registre Docker |

---

## 3. LE MOTEUR DE TEMPLATES HELM — Transformation en ressources Kubernetes

### 3.1 Architecture du chart

```
waldur/
├── Chart.yaml                 # Métadonnées : nom=waldur, version=7.9.8, dépendances
├── values.yaml                # 616 lignes de valeurs par défaut
├── charts/                    # Sous-charts (postgresql, rabbitmq, postgresqlha)
└── templates/                 # 56 fichiers de templates Go
    ├── _helpers.tpl           # Fonctions helper réutilisables
    ├── config-override.yaml   # ★ ConfigMap principal : settings Django (override.conf.py)
    ├── secrets.yaml           # ★ Secret principal : credentials encodés en base64
    ├── deployment-api.yaml    # ★ Deployment API (gunicorn)
    ├── deployment-worker.yaml # ★ Deployment Worker (celery)
    ├── deployment-beat.yaml   # ★ Deployment Beat (celery scheduler + migrations)
    ├── deployment-homeport.yaml # ★ Deployment Frontend (React)
    ├── ingress-api.yaml       # ★ Ingress API (/api, /api-auth, /health-check)
    ├── ingress-homeport.yaml  # ★ Ingress Frontend (/)
    ├── ingress-rmq-ws.yaml    # ★ Ingress RabbitMQ WebSocket (/ws)
    ├── letsencrypt-issuer.yaml # ★ ClusterIssuer cert-manager
    ├── config-features-json.yml # ConfigMap features.json (feature flags)
    ├── config-permissions-override.yaml # ConfigMap rôles/permissions
    ├── config-whitelabeling.yaml # ConfigMap marque blanche
    ├── config-support.yaml     # ConfigMap support (Zammad/Jira/SMAX)
    ├── config-auth-yaml.yml    # ConfigMap auth providers (OIDC, etc.)
    ├── config-celery.yaml      # ConfigMap configuration Celery
    ├── certificate-api.yaml    # Secret TLS API (mode secret)
    ├── certificate-homeport.yaml # Secret TLS Homeport (mode secret)
    ├── service-api.yaml        # Service ClusterIP API (80 → 8080)
    ├── service-homeport.yml    # Service ClusterIP Homeport
    └── ... (30+ autres templates)
```

### 3.2 Les fonctions helper (`_helpers.tpl`)

Le fichier `_helpers.tpl` définit des fonctions réutilisables appelées par `{{ include "nom" . }}` dans tous les templates :

| Fonction | Ce qu'elle calcule | Valeurs utilisées |
|----------|-------------------|-------------------|
| `waldur.fullname` | Nom complet pour les labels (ex: `waldur-release-waldur`) | `.Release.Name`, `.Chart.Name`, `.Values.nameOverride` |
| `waldur.labels` | Labels K8s communs | `.Chart.Name`, `.Chart.Version`, `.Release.Name` |
| `waldur.postgresql.host` | Hostname PostgreSQL | `.Values.postgresql.enabled` → `"{release}-postgresql"` |
| `waldur.postgresql.port` | Port PostgreSQL | Toujours `"5432"` |
| `waldur.postgresql.secret` | Nom du secret contenant le mot de passe PG | `.Values.postgresql.enabled` → `"{release}-postgresql"` |
| `waldur.postgresql.dbname` | Nom de la base de données | `.Values.postgresql.auth.database` → `"waldur"` |
| `waldur.postgresql.user` | Utilisateur PostgreSQL | `.Values.postgresql.auth.username` → `"waldur"` |
| `waldur.rabbitmq.rmqHost` | Hostname RabbitMQ | `.Values.rabbitmq.enabled` → `"{release}-rabbitmq"` |
| `waldur.credentials` | ★ Bloc complet d'env vars pour les pods | Agrège DB, RMQ, secrets, proxy, Sentry |
| `waldur.env.initdb` | Variables d'env pour les initContainers | PGHOST, PGPORT, PGUSER, PGDATABASE, PGPASSWORD |

#### La fonction `waldur.credentials` — le cœur du passage de secrets

Définie dans `_helpers.tpl` à partir de la ligne 168, cette fonction génère **tous les `env:`** injectés dans les pods API, Worker et Beat :

```
waldur.credentials produit ces variables d'environnement :
├── GLOBAL_SECRET_KEY     ← waldur.secretKey (via Secret waldur-secret)
├── POSTGRESQL_HOST       ← calculé par waldur.postgresql.host
├── POSTGRESQL_PORT       ← "5432"
├── POSTGRESQL_USER       ← calculé par waldur.postgresql.user
├── POSTGRESQL_PASSWORD   ← depuis Secret "{release}-postgresql"
├── POSTGRESQL_NAME       ← calculé par waldur.postgresql.dbname
├── RABBITMQ_HOSTNAME     ← calculé par waldur.rabbitmq.rmqHost
├── RABBITMQ_USERNAME     ← depuis Secret "waldur-secret" (clé RABBITMQ_USER)
├── RABBITMQ_PASSWORD     ← depuis Secret "waldur-secret" (clé RABBITMQ_PASSWORD)
├── SENTRY_DSN            ← waldur.sentryDSN (si défini)
├── SENTRY_ENVIRONMENT    ← metadata.namespace du pod
├── https_proxy           ← proxy.httpsProxy (si défini)
├── http_proxy            ← proxy.httpProxy (si défini)
└── no_proxy              ← proxy.noProxy (si défini)
```

---

## 4. CARTOGRAPHIE COMPLÈTE : Chaque variable → ses destinations

### 4.1 Groupe `apiScheme` / `apiHostname` / `homeportScheme` / `homeportHostname`

Ces 4 variables de premier niveau contrôlent les URL de Waldur. Elles sont utilisées dans **7 templates différents** :

```
apiScheme: "https"
apiHostname: "waldur.cloud-esr.fr"
homeportScheme: "https"
homeportHostname: "waldur.cloud-esr.fr"
```

| Template | Utilisation | Ressource K8s produite |
|----------|------------|----------------------|
| `ingress-api.yaml:40` | `host: {{ .Values.apiHostname }}` | Ingress `api-ingress` — règle de routage host |
| `ingress-api.yaml:95` | `hosts: [{{ .Values.apiHostname }}]` | Ingress — section TLS, hosts du certificat |
| `ingress-homeport.yaml:51` | `host: {{ .Values.homeportHostname }}` | Ingress `homeport-ingress` — routage host |
| `ingress-homeport.yaml:78` | `hosts: [{{ .Values.homeportHostname }}]` | Ingress — section TLS |
| `ingress-rmq-ws.yaml:25` | `host: {{ .Values.apiHostname }}` | Ingress `rabbitmq-ws` — routage WebSocket |
| `deployment-homeport.yaml:52` | `API_URL: "https://waldur.cloud-esr.fr/"` | Env var du pod homeport — URL de l'API pour le frontend React |
| `config-override.yaml:468` | `CORS_ALLOWED_ORIGINS = ['https://waldur.cloud-esr.fr']` | ConfigMap → Django settings — origines CORS autorisées |
| `config-whitelabeling.yaml:25` | `homeport_url: https://waldur.cloud-esr.fr/` | ConfigMap → whitelabeling — URL du portail |

**Flux de données complet pour `apiHostname` :**

```
waldur-complete-custom-values.yaml
  apiHostname: "waldur.cloud-esr.fr"
    │
    ├──→ ingress-api.yaml ──→ Ingress "api-ingress"
    │    └── spec.rules[0].host = "waldur.cloud-esr.fr"
    │    └── spec.tls[0].hosts = ["waldur.cloud-esr.fr"]
    │        │
    │        ▼
    │    NGINX ingress controller lit l'Ingress
    │    → Configure un server_name "waldur.cloud-esr.fr"
    │    → Route /api → Service waldur-mastermind-api:80
    │    → Route /api-auth → Service waldur-mastermind-api:80
    │
    ├──→ ingress-rmq-ws.yaml ──→ Ingress "rabbitmq-ws"
    │    └── spec.rules[0].host = "waldur.cloud-esr.fr"
    │    └── path: /ws → Service {release}-rabbitmq:15674
    │        │
    │        ▼
    │    NGINX route /ws vers RabbitMQ STOMP-WS
    │    → Le site-agent se connecte à wss://waldur.cloud-esr.fr/ws
    │
    ├──→ deployment-homeport.yaml ──→ Deployment "waldur-homeport"
    │    └── env: API_URL = "https://waldur.cloud-esr.fr/"
    │        │
    │        ▼
    │    Le conteneur React lit API_URL au démarrage
    │    → Toutes les requêtes API sont envoyées à cette URL
    │
    └──→ config-override.yaml ──→ ConfigMap "api-override-config"
         └── override.conf.py → CORS_ALLOWED_ORIGINS = ['https://waldur.cloud-esr.fr']
             │
             ▼
         Le processus Django charge /etc/waldur/override.conf.py
         → CORS autorise les requêtes depuis le frontend
```

### 4.2 Groupe `ingress.*` — TLS et certificats

```yaml
ingress:
  enabled: true
  className: "nginx"
  tls:
    enabled: true
    source: "letsEncrypt"
    clusterIssuerName: "letsencrypt-prod-issuer"
    createClusterIssuer: true
    acmeServer: "https://acme-staging-v02.api.letsencrypt.org/directory"
```

**Flux de propagation :**

```
ingress.tls.enabled = true
    │
    ├──→ ingress-api.yaml:17
    │    → annotation: nginx.ingress.kubernetes.io/force-ssl-redirect: "true"
    │    → Toutes les requêtes HTTP sont redirigées vers HTTPS
    │
    ├──→ ingress-api.yaml:92-106
    │    → spec.tls ajouté avec secretName: "api-certificate"
    │    → NGINX utilise le certificat TLS du Secret
    │
    ├──→ ingress-homeport.yaml:21-22
    │    → Même comportement de redirect SSL
    │
    └──→ ingress-rmq-ws.yaml:8-9
         → Redirect SSL aussi pour le WebSocket

ingress.tls.source = "letsEncrypt"
    │
    ├──→ ingress-api.yaml:32-34
    │    → annotation: cert-manager.io/cluster-issuer: letsencrypt-prod-issuer
    │    → cert-manager surveille cet Ingress et crée automatiquement
    │      un Certificate + Secret "api-certificate"
    │
    ├──→ ingress-homeport.yaml:43-45
    │    → Même annotation → Secret "homeport-certificate"
    │
    ├──→ certificate-api.yaml — N'EST PAS rendu
    │    (condition: source == "secret" → false)
    │
    └──→ certificate-homeport.yaml — N'EST PAS rendu
         (condition: source == "secret" → false)

ingress.tls.createClusterIssuer = true
    │
    └──→ letsencrypt-issuer.yaml:12 (condition satisfaite)
         → Crée un ClusterIssuer Kubernetes :
         │
         apiVersion: cert-manager.io/v1
         kind: ClusterIssuer
         metadata:
           name: letsencrypt-prod-issuer        ← ingress.tls.clusterIssuerName
         spec:
           acme:
             server: https://acme-staging-v02... ← ingress.tls.acmeServer
             email: ahcene.belhadi@...           ← waldur.site.email
             privateKeySecretRef:
               name: letsencrypt-prod-issuer-key
             solvers:
             - http01:
                 ingress:
                   ingressClassName: nginx       ← ingress.className
                   ingressTemplate:
                     metadata:
                       annotations:
                         nginx.../ssl-redirect: "false"  ← patch local
```

**Chaîne complète du certificat TLS :**

```
1. Helm crée ClusterIssuer "letsencrypt-prod-issuer"
   ↓
2. Helm crée Ingress "api-ingress" avec annotation cert-manager.io/cluster-issuer
   ↓
3. cert-manager détecte la nouvelle Ingress annotée
   ↓
4. cert-manager crée un objet Certificate → lance un challenge HTTP-01
   ↓
5. cert-manager crée un Ingress temporaire pour le challenge
   (avec annotation ssl-redirect: false grâce au patch local)
   ↓
6. Let's Encrypt valide le challenge → délivre le certificat
   ↓
7. cert-manager stocke le certificat dans le Secret "api-certificate"
   ↓
8. NGINX ingress controller recharge et sert le certificat TLS
```

### 4.3 Groupe `waldur.mail.*` — Configuration email

```yaml
waldur:
  mail:
    host: "smtp.gmail.com"
    port: "587"
    username: "abelhadi.work@gmail.com"
    password: "bagm cmbl phyi iwsx"
    useTLS: "true"
    useSSL: "false"
    from: "abelhadi.work@gmail.com"
    replyTo: "ahcene.belhadi@umontpellier.fr"
```

**Flux de propagation :**

```
waldur.mail.*
    │
    ├──→ secrets.yaml:28-33
    │    → Secret "waldur-secret" :
    │      MAIL_USER: "YWJlbGhhZGkud29ya0BnbWFpbC5jb20="    (base64)
    │      MAIL_PASSWORD: "YmFnbSBjbWJsIHBoeWkgaXdzeg=="    (base64)
    │
    ├──→ config-override.yaml:105-110  (★ ConfigMap "api-override-config")
    │    → override.conf.py :
    │      EMAIL_HOST = 'smtp.gmail.com'
    │      EMAIL_PORT = 587
    │      EMAIL_HOST_USER = os.environ.get('EMAIL_USER')    ← lit depuis Secret
    │      EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_PASSWORD')  ← lit depuis Secret
    │      EMAIL_USE_TLS = True       ← waldur.mail.useTLS | camelcase
    │      EMAIL_USE_SSL = False      ← waldur.mail.useSSL | camelcase
    │
    ├──→ config-override.yaml:390-399
    │    → DEFAULT_FROM_EMAIL = 'abelhadi.work@gmail.com'    ← waldur.mail.from
    │    → DEFAULT_REPLY_TO_EMAIL = 'ahcene.belhadi@...'     ← waldur.mail.replyTo
    │
    │    ▼ Au runtime dans le pod
    │
    │    Le processus Django (API + Worker + Beat) charge override.conf.py
    │    → Django utilise ces settings pour envoyer des emails via SMTP Gmail
    │    → Utilisé pour : notifications, invitations, réinitialisation de mot de passe
    │
    │    ⚠ NOTE : La section EMAIL_USER/EMAIL_PASSWORD via env vars est
    │    actuellement commentée dans _helpers.tpl (lignes 226-240) :
    │    "Temporarily disabled as it crashes deployments with ansible installer"
    │    → EMAIL_HOST_USER et EMAIL_HOST_PASSWORD seront `None` au runtime !
    │    → Les emails NE FONCTIONNERONT PAS tant que ce code est désactivé
    │    → Solution : définir les variables directement dans override.conf.py
    │       ou activer waldur.mail.existingSecret
```

**C'est un bug potentiel** : les credentials email sont dans le Secret mais jamais injectés comme variables d'environnement dans les pods car le code est commenté. Le `os.environ.get('EMAIL_USER')` retournera `None`.

### 4.4 Groupe `waldur.rabbitmqEvents.*` — STOMP/MQTT

```yaml
waldur:
  rabbitmqEvents:
    stompEnabled: true
    mqttEnabled: false
```

**Flux de propagation :**

```
waldur.rabbitmqEvents.stompEnabled = true
    │
    └──→ config-override.yaml:95-99
         → override.conf.py :
           RABBITMQ = {
               "HOST": "waldur-release-rabbitmq",    ← waldur.rabbitmq.rmqHost helper
               "STOMP_PORT": 61613,                   ← car stompEnabled = true
               "MQTT_PORT": None,                     ← car mqttEnabled = false
               "USER": rabbitmq_username,              ← depuis env var RABBITMQ_USERNAME
               "PASSWORD": rabbitmq_password,          ← depuis env var RABBITMQ_PASSWORD
               "MANAGEMENT_PORT": 15672,
           }
         │
         ▼ Au runtime dans le pod
         │
         Django charge cette configuration RABBITMQ
         → Le module marketplace_site_agent utilise STOMP_PORT
         → Le Celery worker exécute publish_stomp_messages()
         → Les messages sont publiés vers RabbitMQ sur le port STOMP 61613
         → Le site-agent reçoit ces messages via STOMP-WS (port 15674)
```

**Chaîne complète STOMP → site-agent :**

```
1. waldur.rabbitmqEvents.stompEnabled: true
   → RABBITMQ["STOMP_PORT"] = 61613 dans Django

2. rabbitmq.extraPlugins: "... rabbitmq_web_stomp rabbitmq_stomp"
   → RabbitMQ charge les plugins STOMP

3. rabbitmq.extraContainerPorts: [{containerPort: 61613}, {containerPort: 15674}]
   → Ports exposés dans le pod RabbitMQ

4. rabbitmq.service.extraPorts: [{port: 61613}, {port: 15674}]
   → Ports exposés via le Service Kubernetes

5. ingress-rmq-ws.yaml: path /ws → {release}-rabbitmq:15674
   → WebSocket STOMP exposé sur waldur.cloud-esr.fr/ws

6. rabbitmq.networkPolicy.extraIngress: ports 1883, 15675
   → ⚠ ATTENTION : les ports STOMP (61613, 15674) ne sont PAS dans
     votre custom networkPolicy ! Ils sont dans les défauts du chart.

Le site-agent se connecte à :
   wss://waldur.cloud-esr.fr/ws
   → NGINX → {release}-rabbitmq:15674 (STOMP-WS)
```

### 4.5 Groupe `waldur.disabledRoles` — Rôles utilisateur

```yaml
waldur:
  disabledRoles: []     # Custom : tous activés
  # Défaut : ["customer_manager", "customer_support", "call_manager", "proposal_manager"]
```

**Flux de propagation :**

```
waldur.disabledRoles = []
    │
    └──→ config-permissions-override.yaml
         → ConfigMap "mastermind-config-permissions-override-yaml"
         → permissions-override.yaml :
         │
         │  Pour chaque rôle, le template vérifie :
         │  {{ if has "customer_manager" .Values.waldur.disabledRoles }}
         │  is_active: false
         │  {{ else }}
         │  is_active: true
         │  {{ end }}
         │
         │  Comme disabledRoles est vide [], aucun rôle n'est dans la liste
         │  → Tous les rôles sont is_active: true
         │
         ▼ Au runtime
         │
         Le pod Beat exécute initdb au démarrage (initContainer)
         → waldur-mastermind charge permissions-override.yaml
         → Met à jour la table des rôles dans PostgreSQL
         → Résultat : CUSTOMER.OWNER, CUSTOMER.MANAGER, CUSTOMER.SUPPORT,
           PROJECT.ADMIN, PROJECT.MANAGER, PROJECT.MEMBER, OFFERING.MANAGER,
           CALL.REVIEWER, CALL.MANAGER, PROPOSAL.MANAGER sont tous actifs
```

### 4.6 Groupe `waldur.serviceAccountApiIntegration.*`

```yaml
waldur:
  serviceAccountApiIntegration:
    enabled: true
    tokenUrl: ""
    managementUrl: ""
    tokenClientId: ""
    tokenSecret: ""
```

**Flux de propagation :**

```
waldur.serviceAccountApiIntegration.enabled = true
    │
    └──→ config-override.yaml:243-249
         → override.conf.py :
           WALDUR_CORE["SERVICE_ACCOUNT_USE_API"] = True
           WALDUR_CORE["SERVICE_ACCOUNT_TOKEN_URL"] = ""
           WALDUR_CORE["SERVICE_ACCOUNT_URL"] = ""
           WALDUR_CORE["SERVICE_ACCOUNT_TOKEN_CLIENT_ID"] = ""
           WALDUR_CORE["SERVICE_ACCOUNT_TOKEN_SECRET"] = ""
         │
         ▼ Au runtime
         │
         Django active le système de comptes de service
         → Permet la création de comptes de service via l'API Waldur
         → Mais les URLs sont vides → pas de fournisseur externe configuré
         → Fonctionne uniquement en mode mock si useMockBackend était true
```

### 4.7 Groupe `postgresql.*` — Base de données

```yaml
postgresql:
  enabled: true
  auth:
    username: "waldur"
    password: "waldur"
    database: "waldur"
```

**Flux de propagation complet :**

```
postgresql.enabled = true
    │
    ├──→ Chart.yaml (dépendance conditionnelle)
    │    → Le sous-chart bitnami/postgresql 16.7.26 est activé
    │    → Helm rend tous les templates du sous-chart
    │    → Crée : StatefulSet, Service, Secret, PVC pour PostgreSQL
    │    │
    │    │  Le sous-chart crée automatiquement :
    │    │  - StatefulSet "waldur-release-postgresql"
    │    │  - Service "waldur-release-postgresql" (port 5432)
    │    │  - Secret "waldur-release-postgresql" (contient le password)
    │    │  - PersistentVolumeClaim de 10Gi
    │
    ├──→ _helpers.tpl:62-63 (waldur.postgresql.host)
    │    → Retourne "waldur-release-postgresql"
    │    → Utilisé dans waldur.credentials et waldur.env.initdb
    │
    ├──→ _helpers.tpl:84-85 (waldur.postgresql.secret)
    │    → Retourne "waldur-release-postgresql"
    │    → Les pods lisent POSTGRESQL_PASSWORD depuis ce Secret
    │
    ├──→ _helpers.tpl:104-105 (waldur.postgresql.dbname)
    │    → Retourne "waldur" (postgresql.auth.database)
    │
    ├──→ _helpers.tpl:119-120 (waldur.postgresql.user)
    │    → Retourne "waldur" (postgresql.auth.username)
    │
    ├──→ config-override.yaml:19-28 (via env vars)
    │    → override.conf.py :
    │      DATABASES = {
    │          'default': {
    │              'ENGINE': 'django.db.backends.postgresql',
    │              'NAME': os.environ.get('POSTGRESQL_NAME'),    → "waldur"
    │              'HOST': os.environ.get('POSTGRESQL_HOST'),    → "waldur-release-postgresql"
    │              'PORT': os.environ.get('POSTGRESQL_PORT'),    → "5432"
    │              'USER': os.environ.get('POSTGRESQL_USER'),    → "waldur"
    │              'PASSWORD': os.environ.get('POSTGRESQL_PASSWORD'),  → depuis Secret
    │          }
    │      }
    │
    └──→ deployment-beat.yaml:30-56 (initContainers)
         → check-db-ready : attend que PostgreSQL soit prêt (pg_isready)
         → create-celery-results-db : crée la base "celery_results"
         → waldur-mastermind-migrate : exécute les migrations Django
```

### 4.8 Groupe `rabbitmq.*` — Broker de messages

```yaml
rabbitmq:
  enabled: true
  extraPlugins: "rabbitmq_auth_backend_ldap rabbitmq_mqtt rabbitmq_web_mqtt
                 rabbitmq_management rabbitmq_web_stomp rabbitmq_stomp"
  extraContainerPorts: [...]
  networkPolicy:
    enabled: true
    extraIngress: [...]
```

**Flux de propagation complet :**

```
rabbitmq.enabled = true
    │
    ├──→ Chart.yaml (dépendance conditionnelle)
    │    → Le sous-chart bitnami/rabbitmq 16.0.13 est activé
    │    → Crée : StatefulSet, Service, Secret, PVC pour RabbitMQ
    │    │
    │    │  Le sous-chart crée automatiquement :
    │    │  - StatefulSet "waldur-release-rabbitmq"
    │    │  - Service "waldur-release-rabbitmq"
    │    │    → ports: 5672 (AMQP), 15672 (Management), 4369 (EPMD), 25672
    │    │    → + extraPorts: 1883, 61613, 15675, 15674
    │    │  - Secret "waldur-release-rabbitmq" (erlang cookie, password)
    │    │  - NetworkPolicy avec extraIngress (ports 1883, 15675)
    │
    ├──→ _helpers.tpl:131-139 (waldur.rabbitmq.rmqHost)
    │    → Retourne "waldur-release-rabbitmq"
    │
    ├──→ _helpers.tpl:242-277 (dans waldur.credentials)
    │    → env RABBITMQ_HOSTNAME = "waldur-release-rabbitmq"
    │    → env RABBITMQ_USERNAME = depuis Secret "waldur-secret" clé RABBITMQ_USER
    │    → env RABBITMQ_PASSWORD = depuis Secret "waldur-secret" clé RABBITMQ_PASSWORD
    │
    ├──→ secrets.yaml:34-39
    │    → Secret "waldur-secret" :
    │      RABBITMQ_USER: base64("waldur")       ← rabbitmq.auth.username
    │      RABBITMQ_PASSWORD: base64("waldur")    ← rabbitmq.auth.password
    │
    ├──→ config-override.yaml:67-103
    │    → override.conf.py :
    │      CELERY_BROKER_URL = "amqp://waldur:waldur@waldur-release-rabbitmq:5672"
    │      RABBITMQ = {
    │          "HOST": "waldur-release-rabbitmq",
    │          "STOMP_PORT": 61613,
    │          "USER": rabbitmq_username,
    │          "PASSWORD": rabbitmq_password,
    │      }
    │
    └──→ ingress-rmq-ws.yaml
         → Ingress "rabbitmq-ws" : /ws → waldur-release-rabbitmq:15674

rabbitmq.extraPlugins
    │
    └──→ Passé au sous-chart bitnami/rabbitmq
         → Le conteneur RabbitMQ charge ces plugins au démarrage
         → rabbitmq_stomp → Active le protocole STOMP sur port 61613
         → rabbitmq_web_stomp → Active STOMP-over-WebSocket sur port 15674
         → rabbitmq_management → Active l'interface web sur port 15672
```

---

## 5. LES CONFIGMAPS CRITIQUES — Comment les valeurs deviennent des settings Django

### 5.1 ConfigMap `api-override-config` — Le fichier de settings Django

Template : `config-override.yaml`
Fichier monté : `/etc/waldur/override.conf.py`
Monté dans : API, Worker, Beat (tous les pods Mastermind)

C'est **le ConfigMap le plus important**. Il génère un fichier Python qui est importé par Django au démarrage. Ce fichier surcharge les settings par défaut de Waldur Mastermind.

**Cartographie complète des valeurs → settings Django :**

```python
# Valeur YAML                          → Setting Django dans override.conf.py
# ─────────────────────────────────────────────────────────────────────────
# (via env vars depuis _helpers.tpl)
# waldur.secretKey                     → SECRET_KEY = os.environ.get('GLOBAL_SECRET_KEY')
# postgresql.auth.*                    → DATABASES['default'] = {ENGINE, NAME, HOST, PORT, USER, PASSWORD}
# rabbitmq.auth.*                      → CELERY_BROKER_URL = "amqp://user:pass@host:5672"
# celery.resultDatabase                → CELERY_RESULT_BACKEND = "db+postgresql://.../{resultDatabase}"

# (inline dans le template)
# waldur.rabbitmqEvents.stompEnabled   → RABBITMQ["STOMP_PORT"] = 61613 ou None
# waldur.rabbitmqEvents.mqttEnabled    → RABBITMQ["MQTT_PORT"] = 1883 ou None
# waldur.mail.host                     → EMAIL_HOST = 'smtp.gmail.com'
# waldur.mail.port                     → EMAIL_PORT = 587
# waldur.mail.useTLS                   → EMAIL_USE_TLS = True
# waldur.mail.useSSL                   → EMAIL_USE_SSL = False
# waldur.mail.from                     → DEFAULT_FROM_EMAIL = '...'
# waldur.mail.hookFrom                 → EMAIL_HOOK_FROM_EMAIL = '...'
# waldur.mail.replyTo                  → DEFAULT_REPLY_TO_EMAIL = '...'
# waldur.notificationSubject           → WALDUR_CORE['NOTIFICATION_SUBJECT'] = '...'
# waldur.timeZone                      → TIME_ZONE = 'UTC'
# waldur.authMethods                   → WALDUR_CORE['AUTHENTICATION_METHODS'] = ["LOCAL_SIGNIN"]
# waldur.defaultLanguage               → LANGUAGE_CODE = "en"
# waldur.languageChoices               → LANGUAGE_CHOICES = ("en", "et", "lt", ...)
# waldur.features (liste)              → Active/désactive diverses fonctionnalités
# waldur.localIdp.*                    → WALDUR_CORE['LOCAL_IDP_*'] = ...
# waldur.invitationDuration.*          → WALDUR_CORE['INVITATION_LIFETIME'] = timedelta(weeks=N)
# waldur.serviceAccountApiIntegration  → WALDUR_CORE['SERVICE_ACCOUNT_*'] = ...
# waldur.ldap.*                        → AUTH_LDAP_* (si LDAP dans authMethods)
# waldur.valimo.*                      → WALDUR_AUTH_VALIMO (si VALIMO dans authMethods)
# waldur.invoice.*                     → WALDUR_INVOICES['ISSUER_DETAILS'] (si billing dans features)
# waldur.slurm.*                       → WALDUR_SLURM (si slurm dans features)
# waldur.paypal.*                      → WALDUR_PAYPAL (si paypal dans features)
# waldur.sentryDSN                     → WALDUR_CORE["HOMEPORT_SENTRY_DSN"] = '...'
# waldur.overrideSubnetBlacklist       → WALDUR_CORE['SUBNET_BLACKLIST'] = [...]
# waldur.mastermindUrl                 → WALDUR_CORE["MASTERMIND_URL"] = '...'
# homeportHostname + homeportScheme    → CORS_ALLOWED_ORIGINS = ['https://waldur.cloud-esr.fr']
```

### 5.2 ConfigMap `mastermind-config-features-json` — Feature flags

Template : `config-features-json.yml`
Fichier monté : `/etc/waldur/features.json`

Ce fichier contrôle quelles fonctionnalités sont affichées dans le frontend. Il est conditionné par `waldur.features` (une liste de strings).

**Dans votre déploiement** : `waldur.features` n'est pas défini dans le custom → défaut = `[]` → **aucune feature optionnelle n'est activée**. Seuls les defaults hardcodés sont actifs :

```json
{
    "marketplace.import_resources": true,
    "user.notifications": true,
    "project.estimated_cost": true
}
```

### 5.3 ConfigMap `mastermind-config-permissions-override-yaml` — Rôles

Template : `config-permissions-override.yaml`
Fichier monté : `/etc/waldur/permissions-override.yaml`

Contrôle l'activation/désactivation et les permissions de chaque rôle. Voir §4.5.

### 5.4 ConfigMap `mastermind-whitelabeling-yaml` — Marque blanche

Template : `config-whitelabeling.yaml`
Utilisé par : le Job `init-whitelabeling` au démarrage

```python
# Votre déploiement produit :
site_email: "ahcene.belhadi@umontpellier.fr"    # ← waldur.site.email
homeport_url: "https://waldur.cloud-esr.fr/"     # ← homeportScheme://homeportHostname/
currency_name: "EUR"                              # ← waldur.currencyName (défaut)
sidebar_style: "dark"                             # ← waldur.whitelabeling.sidebarStyle (défaut)
disable_dark_theme: false                         # ← défaut
auto_approve_user_tos: false                      # ← défaut
```

### 5.5 Secret `waldur-secret` — Credentials centralisé

Template : `secrets.yaml`

```
Secret "waldur-secret" contient :
├── GLOBAL_SECRET_KEY    ← base64(waldur.secretKey) = base64("SecretKeyChangeMe")
├── MAIL_USER            ← base64(waldur.mail.username) = base64("abelhadi.work@gmail.com")
├── MAIL_PASSWORD        ← base64(waldur.mail.password) = base64("bagm cmbl phyi iwsx")
├── RABBITMQ_USER        ← base64(rabbitmq.auth.username) = base64("waldur")
└── RABBITMQ_PASSWORD    ← base64(rabbitmq.auth.password) = base64("waldur")
```

---

## 6. LES DEPLOYMENTS — Comment les ConfigMaps/Secrets arrivent dans les pods

### 6.1 Architecture commune des 4 Deployments

Tous les pods Mastermind (API, Worker, Beat) partagent la même structure de montage :

```
Pod (waldur-mastermind-api / worker / beat)
│
├── env: (via include "waldur.credentials")
│   ├── GLOBAL_SECRET_KEY      ← secretKeyRef: waldur-secret
│   ├── POSTGRESQL_HOST        ← value: "waldur-release-postgresql"
│   ├── POSTGRESQL_PORT        ← value: "5432"
│   ├── POSTGRESQL_USER        ← value: "waldur"
│   ├── POSTGRESQL_PASSWORD    ← secretKeyRef: waldur-release-postgresql
│   ├── POSTGRESQL_NAME        ← value: "waldur"
│   ├── RABBITMQ_HOSTNAME      ← value: "waldur-release-rabbitmq"
│   ├── RABBITMQ_USERNAME      ← secretKeyRef: waldur-secret [RABBITMQ_USER]
│   └── RABBITMQ_PASSWORD      ← secretKeyRef: waldur-secret [RABBITMQ_PASSWORD]
│
├── volumeMounts:
│   ├── /etc/waldur/override.conf.py    ← ConfigMap: api-override-config
│   ├── /etc/waldur/celery.conf         ← ConfigMap: api-celery-config
│   ├── /etc/waldur/features.json       ← ConfigMap: mastermind-config-features-json
│   ├── /etc/waldur/auth.yaml           ← ConfigMap: mastermind-config-auth-yaml
│   └── /etc/waldur/permissions-override.yaml ← ConfigMap: mastermind-config-permissions-override-yaml
│
└── image: docker.io/opennode/waldur-mastermind:7.9.8
    └── args: ["mastermind"] / ["worker"] / ["beat"]
```

### 6.2 Séquence de démarrage du pod Beat (initContainers)

Le Deployment `waldur-mastermind-beat` est le seul à avoir des **initContainers**. C'est le premier pod qui doit démarrer car il exécute les migrations :

```
Pod Beat démarre
│
├── initContainer 1 : check-db-ready
│   image: library/postgres:17
│   commande: pg_isready en boucle
│   env: PGHOST, PGPORT, PGUSER, PGDATABASE, PGPASSWORD
│   → Attend que PostgreSQL soit accessible
│
├── initContainer 2 : create-celery-results-db
│   image: library/postgres:17
│   commande: createdb celery_results || true
│   → Crée la base pour les résultats Celery (idempotent)
│
├── initContainer 3 : waldur-mastermind-migrate
│   image: opennode/waldur-mastermind:7.9.8
│   args: ["initdb"]
│   volumes: override.conf.py, celery.conf, features.json, auth.yaml, permissions-override.yaml
│   → Exécute les migrations Django
│   → Charge les rôles depuis permissions-override.yaml
│   → Charge les features depuis features.json
│   → Charge les templates de notifications
│
└── container : waldur-mastermind-beat
    args: ["beat"]
    → Celery Beat scheduler (planifie les tâches périodiques)
```

### 6.3 Le pod Homeport (frontend React)

Le deployment homeport est **différent** des pods Mastermind — il ne monte aucun ConfigMap :

```
Pod Homeport
│
├── env:
│   ├── TITLE = ""              ← waldur.whitelabeling.shortPageTitle (vide)
│   ├── API_URL = "https://waldur.cloud-esr.fr/"  ← apiScheme://apiHostname/
│   └── (optionnel) ACCOUNTING_MODE = 'billing'    ← si "billing" dans waldur.features
│
├── image: docker.io/opennode/waldur-homeport:7.9.8
│
└── ports: 8080 (HTTP)
```

Le frontend React lit `API_URL` au démarrage et l'utilise pour toutes les requêtes vers l'API backend.

---

## 7. RÉSUMÉ — CHAÎNE D'APPELS COMPLÈTE

```
waldur-complete-custom-values.yaml (fichier sur /home/debian/apps_deployments/waldur-helm/)
    │
    ▼ upgrade-waldur.sh (ligne 392)
    │ helm upgrade waldur-release ./waldur -n waldur-namespace -f waldur-complete-custom-values.yaml
    │
    ▼ Helm : fusion values.yaml (défauts) + custom-values.yaml (surcharges)
    │
    ▼ Helm : rendu de 56 templates Go dans waldur/templates/
    │
    ├──→ SECRETS
    │    ├── waldur-secret (GLOBAL_SECRET_KEY, MAIL_USER, MAIL_PASSWORD, RABBITMQ_USER/PASSWORD)
    │    └── (sous-charts) waldur-release-postgresql, waldur-release-rabbitmq
    │
    ├──→ CONFIGMAPS
    │    ├── api-override-config       → /etc/waldur/override.conf.py (settings Django)
    │    ├── api-celery-config         → /etc/waldur/celery.conf
    │    ├── mastermind-config-features-json → /etc/waldur/features.json
    │    ├── mastermind-config-auth-yaml     → /etc/waldur/auth.yaml
    │    ├── mastermind-config-permissions-override-yaml → /etc/waldur/permissions-override.yaml
    │    ├── mastermind-whitelabeling-yaml   → whitelabeling.yaml (chargé par init job)
    │    └── mastermind-support-yaml         → support.yaml
    │
    ├──→ DEPLOYMENTS (4 pods)
    │    ├── waldur-mastermind-api   (gunicorn, port 8080)
    │    │   └── volumes: override.conf.py + celery.conf + features.json + auth.yaml + permissions-override.yaml
    │    │   └── env: credentials (DB, RMQ, secrets)
    │    │
    │    ├── waldur-mastermind-worker (celery worker)
    │    │   └── idem que API
    │    │
    │    ├── waldur-mastermind-beat   (celery beat + migrations)
    │    │   └── initContainers: check-db → create-celery-db → migrate
    │    │   └── idem + volumes whitelabeling + notifications
    │    │
    │    └── waldur-homeport (React frontend, port 8080)
    │        └── env: API_URL = "https://waldur.cloud-esr.fr/"
    │
    ├──→ SERVICES (ClusterIP)
    │    ├── waldur-mastermind-api (80 → 8080)
    │    └── waldur-homeport (80 → 8080)
    │
    ├──→ INGRESSES (3 routes)
    │    ├── api-ingress     : waldur.cloud-esr.fr /api → waldur-mastermind-api:80
    │    ├── homeport-ingress: waldur.cloud-esr.fr /    → waldur-homeport:80
    │    └── rabbitmq-ws     : waldur.cloud-esr.fr /ws  → waldur-release-rabbitmq:15674
    │    │
    │    └── Annotations TLS : cert-manager.io/cluster-issuer → letsencrypt-prod-issuer
    │        → cert-manager crée des Certificates et des Secrets TLS automatiquement
    │
    ├──→ CLUSTERISSUER (cert-manager)
    │    └── letsencrypt-prod-issuer
    │        acme.server: https://acme-staging-v02.api.letsencrypt.org/directory
    │        email: ahcene.belhadi@umontpellier.fr
    │        solvers: HTTP-01 via ingress nginx (avec patch ssl-redirect: false)
    │
    └──→ SOUS-CHARTS (PostgreSQL + RabbitMQ)
         ├── bitnami/postgresql 16.7.26
         │   → StatefulSet, Service (port 5432), Secret, PVC 10Gi
         └── bitnami/rabbitmq 16.0.13
             → StatefulSet, Service (ports 5672, 15672, 1883, 61613, 15675, 15674)
             → NetworkPolicy, PVC 10Gi
```

---

## 8. CE QUI SE PASSE AU RUNTIME — Du Pod au comportement

### 8.1 Démarrage de Django (API/Worker/Beat)

```
1. Le conteneur opennode/waldur-mastermind:7.9.8 démarre
   │
   ├── L'entrypoint lit les args: "mastermind" / "worker" / "beat"
   │
   ├── Django charge les settings dans cet ordre :
   │   ├── waldur_core/server/settings.py (defaults Waldur, WALDUR_CORE dict, etc.)
   │   ├── /etc/waldur/override.conf.py ← ★ Notre ConfigMap "api-override-config"
   │   │   ├── SECRET_KEY ← depuis env var GLOBAL_SECRET_KEY
   │   │   ├── DATABASES ← depuis env vars POSTGRESQL_*
   │   │   ├── CELERY_BROKER_URL ← depuis env vars RABBITMQ_*
   │   │   ├── RABBITMQ dict ← HOST, STOMP_PORT, USER, PASSWORD
   │   │   ├── EMAIL_* ← depuis les valeurs inline du template
   │   │   ├── WALDUR_CORE settings ← authMethods, features, etc.
   │   │   └── CORS_ALLOWED_ORIGINS ← depuis homeportHostname
   │   │
   │   ├── /etc/waldur/features.json ← feature flags pour le frontend
   │   ├── /etc/waldur/auth.yaml ← social auth providers
   │   └── /etc/waldur/permissions-override.yaml ← rôles et permissions
   │
   └── Le processus démarre :
       ├── "mastermind" → gunicorn sur port 8080
       ├── "worker" → celery worker (queues: tasks-durable, heavy-durable, background-durable)
       └── "beat" → celery beat (scheduler de tâches périodiques)
```

### 8.2 Comment STOMP publie les événements vers le site-agent

```
1. Un utilisateur fait une action dans Waldur (via le frontend React)
   │
   ▼ Requête HTTP → Ingress api-ingress → Service waldur-mastermind-api → Pod API
   │
   ▼ Django traite la requête, modifie la base de données
   │ Signal post_save déclenché (marketplace_site_agent/handlers.py)
   │
   ▼ Le handler appelle publish_messages.delay(messages)
   │ → Tâche Celery envoyée via AMQP au broker RabbitMQ (port 5672)
   │   CELERY_BROKER_URL = "amqp://waldur:waldur@waldur-release-rabbitmq:5672"
   │
   ▼ Le Worker Celery exécute publish_messages()
   │ → publish_stomp_messages(messages) dans waldur_core/logging/tasks.py
   │ → Connexion STOMP vers RABBITMQ["HOST"]:RABBITMQ["STOMP_PORT"]
   │   = waldur-release-rabbitmq:61613
   │
   ▼ Message STOMP publié sur le topic :
   │ subscription/{sub_uuid}/offering/{offering_uuid}/order
   │ payload: {"order_uuid": "...", "order_state": "..."}
   │
   ▼ RabbitMQ route le message vers les clients STOMP connectés
   │ (via le plugin rabbitmq_web_stomp, port 15674)
   │
   ▼ Le site-agent (waldur-site-agent-openstack) reçoit le message
   │ Connection: wss://waldur.cloud-esr.fr/ws
   │ → Ingress rabbitmq-ws → Service waldur-release-rabbitmq:15674
   │
   ▼ Le plugin OpenStack traite l'événement
   │ → Crée/modifie des ressources dans Keystone
```

---

## 9. POINTS D'ATTENTION ET ANOMALIES DÉTECTÉES

### 9.1 Credentials email non injectés (BUG)

Dans `_helpers.tpl` (lignes 226-240), le bloc qui injecte `EMAIL_USER` et `EMAIL_PASSWORD` comme variables d'environnement est **commenté** :

```go
{{/*
Temporarily disabled as it crashes deployments with ansible installer
{{ if or ... }}
- name: EMAIL_USER
  valueFrom:
    secretKeyRef:
      name: waldur-secret
      key: MAIL_USER
...
*/}}
```

Conséquence : `os.environ.get('EMAIL_USER')` dans `override.conf.py` retourne `None`. Les emails envoyés par Waldur échoueront si le serveur SMTP requiert une authentification (ce qui est le cas avec Gmail).

### 9.2 Secret Key par défaut

`waldur.secretKey` n'est pas surchargé → reste à `"SecretKeyChangeMe"`. C'est une faille de sécurité pour un déploiement en production.

### 9.3 ACME staging

`ingress.tls.acmeServer` pointe vers le serveur **staging** de Let's Encrypt. Les certificats émis sont signés par `(STAGING) Pretend Pear X1` et ne sont **pas reconnus** par les navigateurs/clients.

### 9.4 NetworkPolicy RabbitMQ incomplète dans le custom

Votre fichier custom définit `rabbitmq.networkPolicy.extraIngress` avec seulement les ports 1883 (MQTT) et 15675 (MQTT-WS), mais **pas** 61613 (STOMP) et 15674 (STOMP-WS). Cependant, les défauts du chart `values.yaml` incluent STOMP dans les `extraContainerPorts` et `service.extraPorts`, et la NetworkPolicy bitnami autorise le trafic vers les ports du Service. La connectivité STOMP fonctionne grâce à la NetworkPolicy par défaut du sous-chart bitnami.

### 9.5 `apiTxtraHosts` — Typo

Dans votre custom values (ligne 13) : `apiTxtraHosts: waldur.cloud-esr.fr` — c'est une **typo** (devrait être `apiExtraHosts`). Cette clé n'est reconnue par aucun template et est silencieusement ignorée.

---

## 10. FICHIERS DE RÉFÉRENCE

| Fichier | Rôle |
|---------|------|
| `waldur-complete-custom-values.yaml` | ★ Fichier de configuration principal (131 lignes) |
| `waldur/values.yaml` | Valeurs par défaut du chart (616 lignes) |
| `waldur/Chart.yaml` | Dépendances : postgresql 16.7.26, rabbitmq 16.0.13 |
| `waldur/templates/_helpers.tpl` | Fonctions helper (402 lignes) — calcul des hosts, credentials |
| `waldur/templates/config-override.yaml` | ★ Template ConfigMap → override.conf.py (settings Django) |
| `waldur/templates/secrets.yaml` | Template Secret → waldur-secret |
| `waldur/templates/deployment-api.yaml` | Deployment API (gunicorn) |
| `waldur/templates/deployment-worker.yaml` | Deployment Worker (celery) |
| `waldur/templates/deployment-beat.yaml` | Deployment Beat + initContainers (migrations) |
| `waldur/templates/deployment-homeport.yaml` | Deployment Frontend React |
| `waldur/templates/ingress-api.yaml` | Ingress API (/api, /api-auth) |
| `waldur/templates/ingress-homeport.yaml` | Ingress Frontend (/) |
| `waldur/templates/ingress-rmq-ws.yaml` | Ingress RabbitMQ WebSocket (/ws) |
| `waldur/templates/letsencrypt-issuer.yaml` | ClusterIssuer cert-manager (patché) |
| `waldur/templates/config-features-json.yml` | ConfigMap features.json (feature flags) |
| `waldur/templates/config-permissions-override.yaml` | ConfigMap rôles/permissions |
| `waldur/templates/config-whitelabeling.yaml` | ConfigMap marque blanche |
| `waldur/templates/config-support.yaml` | ConfigMap support (Zammad/Jira) |
| `waldur/templates/config-auth-yaml.yml` | ConfigMap auth providers (OIDC) |
| `upgrade-waldur.sh` | Script d'upgrade (508 lignes) |

> Tous les chemins sont relatifs à `/home/debian/apps_deployments/waldur-helm/`
