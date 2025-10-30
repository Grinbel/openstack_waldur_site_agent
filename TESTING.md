# Guide de Test du Plugin OpenStack

Ce guide vous explique comment tester le plugin localement **depuis le cluster k3s** avant de le containeriser.

## 🎯 Objectif

Valider que le plugin fonctionne correctement en se connectant à Waldur et OpenStack avant de créer l'image Docker.

## 📋 Prérequis

- Accès SSH au cluster k3s
- Waldur déjà déployé sur k3s (accessible via waldur.local)
- OpenStack avec Keystone API v3 accessible
- Python 3.9+ installé sur le nœud k3s
- uv ou pip installé

## 🚀 Méthodologie Complète

### Étape 1 : SSH vers le cluster k3s

```bash
# Depuis votre machine locale
ssh user@195.220.87.17  # ou ssh user@waldur.local

# Vous êtes maintenant sur le nœud k3s
```

### Étape 2 : Copier le code du plugin sur k3s

**Option A : Git clone (si le code est dans un repo)**
```bash
cd ~
git clone <votre-repo-url> owsa-agent
cd owsa-agent
```

**Option B : SCP depuis votre machine de dev**
```bash
# Depuis votre machine locale (pas sur k3s)
cd /home/ahcene/work
scp -r owsa-agent user@195.220.87.17:~/

# Puis sur k3s
ssh user@195.220.87.17
cd ~/owsa-agent
```

### Étape 3 : Installer les outils nécessaires (sur k3s)

```bash
# Installer uv si pas déjà installé
curl -LsSf https://astral.sh/uv/install.sh | sh
source $HOME/.cargo/env

# Ou utiliser pip
# python3 -m pip install --upgrade pip
```

### Étape 4 : Récupérer les credentials nécessaires

#### 4.1 Token API Waldur

```bash
# Option 1 : Via UI
# - Ouvrir https://waldur.local dans un navigateur
# - Se connecter
# - User menu → API tokens → Create token

# Option 2 : Via kubectl (si token admin existe)
kubectl exec -n waldur deployment/waldur-mastermind-api -- \
  waldur createtoken <username>
```

#### 4.2 UUID de l'offering OpenStack

```bash
# Via UI Waldur
# - Marketplace → Public Offerings
# - Cliquer sur votre offering OpenStack
# - L'UUID est dans l'URL
```

#### 4.3 Password RabbitMQ pour STOMP

```bash
# Récupérer le password RabbitMQ
kubectl get secret waldur-release-rabbitmq -n waldur \
  -o jsonpath='{.data.rabbitmq-password}' | base64 -d
echo ""

# Noter ce password pour STOMP_PASSWORD
```

#### 4.4 Credentials OpenStack Keystone

Vous devez connaître :
- URL Keystone (https://KEYSTONE_HOST:5000/v3)
- Username admin
- Password admin
- Project name (généralement "admin")
- Domain name (généralement "Default")

### Étape 5 : Remplir test.env

```bash
cd ~/owsa-agent

# Éditer test.env
vim test.env  # ou nano test.env

# Remplir TOUTES les valeurs (remplacer VOTRE_*_ICI)
```

**Exemple de test.env rempli :**
```bash
export WALDUR_API_URL="https://waldur.local/api"
export WALDUR_API_TOKEN="abc123def456..."
export WALDUR_OFFERING_UUID="12345678-1234-1234-1234-123456789abc"

export OPENSTACK_AUTH_URL="https://192.168.1.100:5000/v3"
export OPENSTACK_USERNAME="admin"
export OPENSTACK_PASSWORD="secret123"
export OPENSTACK_PROJECT_NAME="admin"
export OPENSTACK_USER_DOMAIN_NAME="Default"
export OPENSTACK_PROJECT_DOMAIN_NAME="Default"

export OPENSTACK_DEFAULT_ROLE="_member_"
export OPENSTACK_CREATE_USERS="true"
export OPENSTACK_SYNC_EMAILS="true"
export OPENSTACK_VERIFY_SSL="false"

export STOMP_HOST="localhost"  # On va utiliser port-forward
export STOMP_PORT="61613"
export STOMP_USERNAME="user"
export STOMP_PASSWORD="le_password_rabbitmq_recupere"
```

### Étape 6 : Lancer le script de test

```bash
# Rendre le script exécutable
chmod +x test-plugin.sh

# Lancer les tests
./test-plugin.sh
```

Le script va :
1. ✅ Vérifier test.env
2. ✅ Créer le venv
3. ✅ Installer plugin + waldur-site-agent
4. ✅ Vérifier la découverte du plugin
5. ✅ Tester la connexion Waldur API
6. ✅ Tester la connexion Keystone
7. ✅ Charger les composants dans Waldur

Si tout est ✅, passez à l'étape suivante.

### Étape 7 : Test en mode membership-sync (polling)

```bash
# Activer le venv
source .venv/bin/activate

# Charger les variables
source test.env

# Lancer l'agent en mode membership-sync
waldur-site-agent run --mode membership-sync --config test-config.yaml
```

**Ce que vous devez voir :**
```
INFO: Starting waldur-site-agent in membership-sync mode
INFO: Loaded backend: openstack
INFO: Connecting to Waldur API: https://waldur.local/api
INFO: Found offering: <offering-name> (UUID: ...)
INFO: Synchronizing users for offering...
INFO: [OpenStack] Syncing users to project: test-project
INFO: [OpenStack] User john.doe added to project test-project with role _member_
INFO: Sync completed. Waiting 60s before next sync...
```

**Vérification dans OpenStack :**
```bash
# Vérifier que l'utilisateur a été créé
openstack --os-auth-url $OPENSTACK_AUTH_URL \
  --os-username $OPENSTACK_USERNAME \
  --os-password $OPENSTACK_PASSWORD \
  --os-project-name $OPENSTACK_PROJECT_NAME \
  user list

# Vérifier les rôles sur le projet
openstack --os-auth-url $OPENSTACK_AUTH_URL \
  --os-username $OPENSTACK_USERNAME \
  --os-password $OPENSTACK_PASSWORD \
  --os-project-name $OPENSTACK_PROJECT_NAME \
  role assignment list --user john.doe --project test-project
```

### Étape 8 : Test en mode event-process (temps réel)

#### 8.1 Exposer RabbitMQ via port-forward

Ouvrir un **nouveau terminal SSH** sur k3s :

```bash
ssh user@195.220.87.17

# Port-forward RabbitMQ
kubectl port-forward -n waldur svc/waldur-release-rabbitmq 61613:61613

# Laisser tourner (ne pas fermer ce terminal)
```

#### 8.2 Activer STOMP dans test-config.yaml

Retour dans le premier terminal :

```bash
vim test-config.yaml

# Décommenter les lignes stomp_*:
# stomp_enabled: true
# stomp_host: "${STOMP_HOST}"
# etc.
```

#### 8.3 Lancer l'agent en mode event-process

```bash
source .venv/bin/activate
source test.env

waldur-site-agent run --mode event-process --config test-config.yaml
```

**Ce que vous devez voir :**
```
INFO: Starting waldur-site-agent in event-process mode
INFO: Loaded backend: openstack
INFO: Connecting to STOMP broker: localhost:61613
INFO: Connected to STOMP broker
INFO: Subscribed to exchange: waldur-events
INFO: Listening for events...
```

#### 8.4 Déclencher un événement dans Waldur

Dans Waldur UI :
1. Aller dans un projet lié à votre offering OpenStack
2. Ajouter un utilisateur au projet (Team → Invite user)

**Vous devez voir dans les logs :**
```
INFO: Received event: offering_user_added
INFO: Event data: {
  "offering_uuid": "...",
  "user_id": "alice",
  "resource_id": "my-project",
  ...
}
INFO: [OpenStack] Processing user add: alice → my-project
INFO: [OpenStack] User alice created in Keystone
INFO: [OpenStack] User alice assigned role _member_ on project my-project
INFO: Event processed successfully
```

### Étape 9 : Validation

Si tout fonctionne :

✅ Le plugin est découvert
✅ Connexion Waldur API OK
✅ Connexion Keystone OK
✅ Composants chargés dans Waldur
✅ Mode membership-sync synchronise les utilisateurs
✅ Mode event-process écoute et traite les événements STOMP
✅ Les utilisateurs apparaissent dans OpenStack Keystone

**Vous êtes prêt pour containeriser ! 🎉**

## 🐳 Prochaine Étape : Containerisation

Une fois les tests validés, vous pouvez :

### Option 1 : Installer Docker sur le nœud k3s

```bash
# Sur le nœud k3s
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER
newgrp docker

# Builder l'image
cd ~/owsa-agent
docker build -t waldur-site-agent-openstack:0.1.0 .

# Importer dans k3s
docker save waldur-site-agent-openstack:0.1.0 | sudo k3s ctr images import -
```

### Option 2 : Utiliser buildah (sans Docker)

```bash
# Installer buildah
sudo apt-get update
sudo apt-get install -y buildah

# Builder l'image
cd ~/owsa-agent
buildah bud -t waldur-site-agent-openstack:0.1.0 .

# Exporter et importer dans k3s
buildah push waldur-site-agent-openstack:0.1.0 \
  oci-archive:image.tar
sudo k3s ctr images import image.tar
```

### Option 3 : Builder sur votre machine locale puis copier

```bash
# Sur votre machine locale (avec Docker)
cd /home/ahcene/work/owsa-agent
docker build -t waldur-site-agent-openstack:0.1.0 .
docker save waldur-site-agent-openstack:0.1.0 -o image.tar

# Copier vers k3s
scp image.tar user@195.220.87.17:~/

# Sur k3s
ssh user@195.220.87.17
sudo k3s ctr images import ~/image.tar
```

## 📊 Débogage

### Logs verbeux

```bash
# Ajouter --log-level debug
waldur-site-agent run --mode membership-sync \
  --config test-config.yaml \
  --log-level debug
```

### Test manuel de l'API Waldur

```bash
source test.env

curl -H "Authorization: Token ${WALDUR_API_TOKEN}" \
  ${WALDUR_API_URL}/marketplace-public-offerings/${WALDUR_OFFERING_UUID}/ | jq
```

### Test manuel Keystone

```bash
source test.env

openstack --os-auth-url $OPENSTACK_AUTH_URL \
  --os-username $OPENSTACK_USERNAME \
  --os-password $OPENSTACK_PASSWORD \
  --os-project-name $OPENSTACK_PROJECT_NAME \
  token issue
```

### Tester le plugin Python directement

```bash
source .venv/bin/activate
source test.env

python << EOF
from waldur_site_agent_openstack.backends import OpenStackBackend

backend_settings = {
    'auth_url': '${OPENSTACK_AUTH_URL}',
    'username': '${OPENSTACK_USERNAME}',
    'password': '${OPENSTACK_PASSWORD}',
    'project_name': '${OPENSTACK_PROJECT_NAME}',
    'domain_name': 'Default',
    'default_role': '_member_',
    'create_users_if_not_exist': True
}

backend = OpenStackBackend(backend_settings, {})
print(f"✓ Backend initialisé: {backend.backend_type}")

# Tester la connexion Keystone
token = backend.client.get_token()
print(f"✓ Token Keystone obtenu")
EOF
```

## 🔗 Ressources

- [Documentation Waldur](https://docs.waldur.com)
- [Documentation waldur-site-agent](https://github.com/waldur/waldur-site-agent)
- [Documentation OpenStack Keystone](https://docs.openstack.org/keystone/latest/)
- [BUILD.md](./BUILD.md) - Guide de build et déploiement sur k3s
