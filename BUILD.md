# Guide de Build et Déploiement

Ce guide explique comment construire l'image Docker et déployer sur k3s.

## 🏗️ Architecture

```
┌─────────────────────────────────────────────────────────────┐
│  Image Docker: waldur-site-agent-openstack                  │
│                                                              │
│  Contient:                                                   │
│  ├─ waldur-site-agent (daemon principal)                    │
│  │  └─ Installé via: pip install git+https://...           │
│  │                                                           │
│  └─ Plugin OpenStack (votre code)                           │
│     └─ Installé via: pip install .                          │
│                                                              │
│  Processus unique: waldur-site-agent                        │
│                    └─ Charge le plugin via entry-points     │
└─────────────────────────────────────────────────────────────┘
```

## 📦 Build de l'image Docker

### Prérequis

- Docker installé
- Accès au code source du plugin

### Commandes

```bash
# Se placer dans le répertoire du projet
cd /home/ahcene/work/owsa-agent

# Builder l'image
docker build -t waldur-site-agent-openstack:0.1.0 .

# Vérifier que l'image est créée
docker images | grep waldur-site-agent-openstack

# Tester localement (avec une config de test)
docker run --rm \
  -v $(pwd)/examples/waldur-site-agent-config.yaml:/etc/waldur-agent/config.yaml:ro \
  waldur-site-agent-openstack:0.1.0 \
  run --mode event-process --config /etc/waldur-agent/config.yaml
```

### Vérifier que le plugin est découvert

```bash
# Lister les backends disponibles dans l'image
docker run --rm waldur-site-agent-openstack:0.1.0 \
  python -c "from importlib.metadata import entry_points; \
  [print(f'{ep.name}: {ep.value}') for ep in entry_points(group='waldur_site_agent.backends')]"

# Devrait afficher:
# openstack: waldur_site_agent_openstack.backends:OpenStackBackend
```

## 🚀 Push vers un registry

### Registry local (k3s)

```bash
# k3s utilise containerd, pas Docker registry
# Option A: Sauvegarder et charger l'image
docker save waldur-site-agent-openstack:0.1.0 | \
  sudo k3s ctr images import -

# Vérifier
sudo k3s ctr images ls | grep waldur-site-agent-openstack
```

### Registry distant (Docker Hub, Harbor, etc.)

```bash
# Tag pour votre registry
docker tag waldur-site-agent-openstack:0.1.0 \
  your-registry.com/waldur/waldur-site-agent-openstack:0.1.0

# Login au registry
docker login your-registry.com

# Push
docker push your-registry.com/waldur/waldur-site-agent-openstack:0.1.0
```

## 🐳 Déploiement sur k3s

### 1. Créer le namespace (séparé de Waldur)

```bash
kubectl create namespace waldur-agent
```

### 2. Créer les secrets

```bash
# Récupérer le password RabbitMQ de Waldur
RABBITMQ_PASSWORD=$(kubectl get secret waldur-release-rabbitmq \
  -n waldur-namespace \
  -o jsonpath='{.data.rabbitmq-password}' | base64 -d)

# Créer le secret pour l'agent
kubectl create secret generic waldur-agent-secrets \
  --from-literal=WALDUR_API_TOKEN='your-waldur-api-token' \
  --from-literal=OPENSTACK_PASSWORD='your-openstack-password' \
  --from-literal=STOMP_PASSWORD="$RABBITMQ_PASSWORD" \
  -n waldur-agent
```

### 3. Éditer la ConfigMap

```bash
# Éditer kubernetes/configmap.yaml avec vos vraies valeurs
vim kubernetes/configmap.yaml

# Remplacer:
# - waldur.example.com → votre URL Waldur
# - keystone.example.com → votre URL OpenStack
# - your-openstack-offering-uuid-here → UUID réel
# - stomp_host: waldur-release-rabbitmq.waldur-namespace.svc.cluster.local
```

### 4. Exécuter le setup initial (IMPORTANT - À faire UNE FOIS)

Avant de déployer l'agent principal, il faut configurer l'offering dans Waldur avec les composants définis (cpu, ram, etc.).

```bash
# Appliquer la ConfigMap d'abord
kubectl apply -f kubernetes/configmap.yaml

# Lancer le Job de setup (UNE FOIS)
kubectl apply -f kubernetes/setup-job.yaml

# Suivre l'exécution
kubectl get jobs -n waldur-agent
kubectl logs -f job/waldur-load-components -n waldur-agent

# Attendre que le Job soit "Complete"
# Si succès, vous verrez dans les logs:
# ✓ Components loaded successfully for offering <uuid>

# Nettoyer le Job (optionnel, il se supprime automatiquement après 10min)
kubectl delete job waldur-load-components -n waldur-agent
```

### 5. Déployer l'agent principal

Une fois le setup terminé avec succès, déployer l'agent:

```bash
# Déployer l'agent
kubectl apply -f kubernetes/deployment.yaml

# Vérifier
kubectl get pods -n waldur-agent
kubectl logs -f deployment/waldur-site-agent-openstack -n waldur-agent
```

## 🔍 Vérifications

### Vérifier que le pod est running

```bash
kubectl get pods -n waldur-agent

# Devrait afficher:
# NAME                                            READY   STATUS    RESTARTS   AGE
# waldur-site-agent-openstack-xxxx-yyyy          1/1     Running   0          30s
```

### Vérifier les logs

```bash
# Logs en temps réel
kubectl logs -f deployment/waldur-site-agent-openstack -n waldur-agent

# Rechercher ces lignes:
# INFO: OpenStackBackend initialized successfully
# INFO: Connecting to STOMP broker at waldur-release-rabbitmq...
# INFO: Connected to STOMP
# INFO: Listening for events...
```

### Tester la connexion Keystone

```bash
kubectl exec -it deployment/waldur-site-agent-openstack -n waldur-agent -- \
  python -c "
from waldur_site_agent_openstack.config import OpenStackConfig
from waldur_site_agent_openstack.keystone_client import KeystoneClient
import os

config = OpenStackConfig.from_backend_settings({
    'auth_url': 'https://your-keystone:5000/v3',
    'username': 'admin',
    'password': os.environ['OPENSTACK_PASSWORD'],
    'project_name': 'admin',
    'domain_name': 'Default'
})

client = KeystoneClient(config)
token = client.get_token()
print(f'✓ Connecté à Keystone!')
"
```

## 🔧 Troubleshooting

### Le pod ne démarre pas

```bash
# Voir les événements
kubectl describe pod -l app=waldur-site-agent-openstack -n waldur-agent

# Voir les logs d'init
kubectl logs -f deployment/waldur-site-agent-openstack -n waldur-agent --previous
```

### Plugin OpenStack non découvert

```bash
# Vérifier dans le pod
kubectl exec -it deployment/waldur-site-agent-openstack -n waldur-agent -- \
  python -c "from importlib.metadata import entry_points; \
  print([ep.name for ep in entry_points(group='waldur_site_agent.backends')])"
```

### Erreur de connexion STOMP

```bash
# Vérifier la connectivité RabbitMQ
kubectl exec -it deployment/waldur-site-agent-openstack -n waldur-agent -- \
  nc -zv waldur-release-rabbitmq.waldur-namespace.svc.cluster.local 61613
```

## 📝 Notes importantes

1. **SETUP OBLIGATOIRE** : Exécuter `kubernetes/setup-job.yaml` AVANT le deployment pour charger les composants dans Waldur
2. **UN SEUL POD** : L'agent et le plugin tournent dans le même processus
3. **Mode recommandé** : `event-process` (temps réel via STOMP)
4. **Namespace séparé** : `waldur-agent` (différent de `waldur-namespace`)
5. **Configuration** : Via ConfigMap (pas de variables d'environnement hardcodées)
6. **Secrets** : Partagez le password RabbitMQ de Waldur ou créez un user dédié
7. **Ordre de déploiement** : ConfigMap → Setup Job → Deployment

## 🔄 Mise à jour

```bash
# Rebuilder l'image
docker build -t waldur-site-agent-openstack:0.1.1 .

# Mettre à jour le tag dans deployment.yaml
vim kubernetes/deployment.yaml  # Changer :0.1.0 en :0.1.1

# Recharger
kubectl apply -f kubernetes/deployment.yaml

# Ou forcer un redémarrage
kubectl rollout restart deployment waldur-site-agent-openstack -n waldur-agent
```
