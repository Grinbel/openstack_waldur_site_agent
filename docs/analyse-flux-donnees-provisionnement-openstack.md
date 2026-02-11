# Analyse complète du flux de données : Provisionnement de tenant OpenStack avec limites et facturation à l'usage

## VUE D'ENSEMBLE

Le système comporte 4 couches :

```
Navigateur utilisateur (Frontend)
    ↓ HTTP POST
Waldur Mastermind (Backend Django)
    ↓ STOMP/polling
waldur-site-agent (Daemon Python)
    ↓ API Plugin
Plugin Backend OpenStack → APIs Keystone/Nova/Cinder/Neutron
```

---

## 1. FRONTEND → WALDUR MASTERMIND (Création de commande)

Lorsqu'un utilisateur clique sur « Commander » dans le frontend Waldur pour une offre, le navigateur envoie :

```
POST /api/marketplace-orders/
```

La charge utile inclut :
- **offering** : URL de l'offre (ex. `https://waldur.cloud-esr.fr/api/marketplace-public-offerings/<uuid>/`)
- **project** : URL du projet (ex. `https://waldur.cloud-esr.fr/api/projects/<uuid>/`)
- **plan** : URL du plan de facturation (optionnel)
- **limits** : dictionnaire des limites choisies par l'utilisateur (ex. `{"vcpu": 20, "ram": 51200, "storage": 100}`)
- **attributes** : paires clé-valeur additionnelles (ex. `{"name": "mon-tenant"}`)
- **type** : type de commande (`"Create"`, `"Update"`, `"Terminate"` — défaut : `"Create"`)

### 1.1 Routage URL → ViewSet

Le routage est défini dans `src/waldur_mastermind/marketplace/urls.py:61` :

```python
router.register(
    r"marketplace-orders",
    views.OrderViewSet,
    basename="marketplace-order",
)
```

La requête `POST /api/marketplace-orders/` atterrit dans la classe **`OrderViewSet`** définie dans `src/waldur_mastermind/marketplace/views.py:5441`.

### 1.2 Le ViewSet : OrderViewSet

```
Fichier : src/waldur_mastermind/marketplace/views.py:5441
```

```python
class OrderViewSet(ConnectedOfferingDetailsMixin, BaseMarketplaceView):
    queryset = models.Order.objects.select_related(
        "resource", "project", "project__customer",
        "offering", "offering__customer", "offering__category",
        "plan", "old_plan", "created_by",
        "consumer_reviewed_by", "provider_reviewed_by",
    ).all()
    serializer_class = serializers.OrderDetailsSerializer
    create_serializer_class = serializers.OrderCreateSerializer    # ← pour POST (create)
    update_serializer_class = serializers.OrderUpdateSerializer
    filterset_class = filters.OrderFilter
```

Pour l'action `create` (POST), le ViewSet sélectionne le serializer via `get_serializer_class()` (ligne 5463) :

```python
def get_serializer_class(self):
    if self.action in ["create"]:
        return self.create_serializer_class  # → OrderCreateSerializer
    ...
```

DRF appelle automatiquement `serializer.is_valid()` puis `serializer.save()` → ce qui invoque la méthode `create()` du serializer.

### 1.3 Le Serializer : OrderCreateSerializer

```
Fichier : src/waldur_mastermind/marketplace/serializers.py:4022
```

C'est ici que toute la logique de création se produit. La méthode `create()` (ligne 4118) est le point central :

```python
class OrderCreateSerializer(BaseOrderSerializer, ...):
    class Meta:
        model = models.Order
        fields = BaseOrderSerializer.Meta.fields + (
            "url", "uuid", "created", "created_by", ..., "project", "state", "cost", "type",
        )

    @transaction.atomic
    def create(self, validated_data):
        request = self.context["request"]
        project = validated_data["project"]
        attributes = validated_data.get("attributes", {})

        # 1. Créer d'abord la Resource
        resource = models.Resource(
            project=project,
            offering=validated_data["offering"],
            plan=validated_data.get("plan"),
            limits=validated_data.get("limits") or {},     # ← Les limites du frontend sont stockées ici
            attributes=attributes,
            name=attributes.get("name") or "",
        )
        resource.init_cost()
        # ... validation end_date, resource_options ...
        resource.save()

        # 2. Puis créer l'Order lié à cette Resource
        order = models.Order(
            resource=resource,
            project=project,
            created_by=request.user,
            offering=validated_data["offering"],
            plan=validated_data.get("plan"),
            attributes=attributes,
            limits=validated_data.get("limits", {}),       # ← Aussi stockées sur l'Order
            type=validated_data.get("type"),
            start_date=validated_data.get("start_date"),
        )
        validate_order(order, request)     # Validation métier (offre active, projet valide, etc.)
        self.quotas_validate(order)        # Validation des quotas si applicable
        order.init_cost()                  # Calcul du coût estimé via plan.get_estimate(limits)
        order.save()                       # ← L'Order est créé avec state = PENDING_CONSUMER (défaut)
        return order
```

Le champ `limits` est défini dans `BaseOrderSerializer` (ligne 3696) :

```python
limits = serializers.DictField(child=serializers.IntegerField(), required=False)
```

C'est un dictionnaire libre `{string: int}` — les clés correspondent aux noms des composants de l'offre (ex. `"vcpu"`, `"ram"`, `"storage"`).

### 1.4 Les Modèles Django

#### Modèle Order (`src/waldur_mastermind/marketplace/models.py:1907`)

```python
class Order(UuidMixin, BackendMixin, ErrorMessageMixin, SlugMixin,
            CostEstimateMixin, StructureLoggableMixin, SafeAttributesMixin, TimeStampedModel):
    type = models.PositiveSmallIntegerField(choices=OrderTypes.CHOICES, default=OrderTypes.CREATE)
    project = models.ForeignKey(to=Project)
    resource = models.ForeignKey(to=Resource)         # ← Lien vers la Resource créée
    state = FSMIntegerField(default=OrderStates.PENDING_CONSUMER)  # ← État initial
    created_by = models.ForeignKey(to=User)
    # ... consumer_reviewed_by, provider_reviewed_by, callback_url, start_date, etc.
```

Les `limits` sont hérités du mixin `CostEstimateMixin` (ligne 1311) :

```python
class CostEstimateMixin(models.Model):
    cost = models.DecimalField(max_digits=22, decimal_places=10, null=True, blank=True)
    plan = models.ForeignKey(to=Plan, null=True, blank=True)
    limits = models.JSONField(blank=True, default=dict)  # ← Stockage JSON des limites

    def init_cost(self):
        if self.plan:
            self.cost = self.plan.get_estimate(self.limits)
```

#### Modèle Resource (même mixin)

La `Resource` hérite aussi de `CostEstimateMixin` et possède donc le même champ `limits = JSONField()`. Les limites sont stockées à la fois sur l'Order ET sur la Resource.

#### Les états de commande (`src/waldur_mastermind/marketplace/enums.py:165`)

```python
class OrderStates:
    PENDING_START_DATE = 9
    PENDING_PROJECT = 8
    PENDING_CONSUMER = 1     # ← État initial à la création
    PENDING_PROVIDER = 7     # ← Après approbation consommateur
    EXECUTING = 2            # ← En cours de traitement
    DONE = 3                 # ← Terminé avec succès
    ERRED = 4                # ← Erreur
    CANCELED = 5
    REJECTED = 6
```

### 1.5 Workflow d'approbation après création

L'Order est créé avec l'état `PENDING_CONSUMER`. Un signal Django `post_save` déclenche le handler `notify_approvers_when_order_is_created` (`src/waldur_mastermind/marketplace/handlers.py:231`) :

```python
def notify_approvers_when_order_is_created(sender, instance: Order, created=False, **kwargs):
    order = instance
    if created and order.state in (OrderStates.PENDING_CONSUMER, OrderStates.PENDING_PROVIDER):
        if order_should_not_be_reviewed_by_consumer(order):
            order.review_by_consumer(order.created_by)       # Auto-approbation consommateur
            if order_should_not_be_reviewed_by_provider(order):
                order.set_state_executing()                  # → EXECUTING
                order.save()
                tasks.process_order_on_commit(order, ...)    # → Traitement Celery immédiat
            else:
                order.state = OrderStates.PENDING_PROVIDER   # → Attente approbation fournisseur
                order.save()
```

Si l'approbation consommateur est requise, l'utilisateur doit appeler manuellement `POST /api/marketplace-orders/{uuid}/approve_by_consumer/` qui est géré par `OrderViewSet.approve_by_consumer()` (ligne 5543).

### 1.6 Publication d'événements STOMP vers RabbitMQ

Le module **`marketplace_site_agent`** (`src/waldur_mastermind/marketplace_site_agent/`) est responsable de la communication avec le site-agent via RabbitMQ.

**Enregistrement des signaux** (`src/waldur_mastermind/marketplace_site_agent/apps.py:32`) :

```python
signals.post_save.connect(
    handlers.send_pending_order_to_message_queue,
    sender=marketplace_models.Order,
)
signals.post_save.connect(
    handlers.send_done_order_to_message_queue,
    sender=marketplace_models.Order,
)
```

**Handler : `send_pending_order_to_message_queue`** (`src/waldur_mastermind/marketplace_site_agent/handlers.py:47`) :

Ce handler se déclenche à chaque `save()` d'un Order. Il publie un message quand l'état change vers `PENDING_PROVIDER` ou `PENDING_CONSUMER` :

```python
def send_pending_order_to_message_queue(sender, instance: Order, created=False, **kwargs):
    order = instance
    offering = order.offering
    if offering.type not in [SITE_AGENT_OFFERING, SCRIPT_OFFERING, OPENSTACK_TENANT_OFFERING, BASIC_OFFERING]:
        return
    if not order.tracker.has_changed("state") or order.state not in [
        OrderStates.PENDING_PROVIDER, OrderStates.PENDING_CONSUMER,
    ]:
        return

    payload = {"order_uuid": order.uuid.hex, "order_state": order.get_state_display()}
    messages = marketplace_utils.prepare_messages(
        offering, payload, ObservableObjectType.ORDER
    )
    if messages:
        logging_tasks.publish_messages.delay(messages)  # → Tâche Celery asynchrone
```

**Préparation des messages** (`src/waldur_mastermind/marketplace/utils.py:2351`) :

```python
def prepare_messages(offering, message_payload, affected_object):
    # Cherche les EventSubscription enregistrées pour ce type d'objet
    event_subscriptions = EventSubscription.objects.filter(
        observable_objects__contains=[{"object_type": affected_object.value}]
    )
    messages_to_send = []
    for event_subscription in event_subscriptions:
        user = event_subscription.user
        # Vérifie que l'utilisateur a accès à l'offre
        # Vérifie que la queue RabbitMQ est enregistrée
        topic_name = f"subscription/{sub_uuid}/offering/{offering_uuid}/{affected_object.value}"
        messages_to_send.append({
            "vhost": user.uuid.hex,
            "topic": topic_name,
            "payload": json.dumps(message_payload)
        })
    return messages_to_send
```

**Publication STOMP** (`src/waldur_core/logging/tasks.py:130`) :

```python
@shared_task(name="waldur_core.logging.tasks.publish_messages", ...)
def publish_messages(self, messages):
    # Publie via STOMP (protocole principal) et MQTT (rétrocompatibilité)
    successful, failed = utils.publish_stomp_messages(messages)
```

Le message STOMP arrive au broker RabbitMQ sur un topic du type :
```
subscription/{subscription_uuid}/offering/{offering_uuid}/order
```

avec comme payload :
```json
{"order_uuid": "abc123...", "order_state": "pending-provider", "offering_uuid": "def456..."}
```

### 1.7 Résumé du flux complet côté Waldur

```
Navigateur → POST /api/marketplace-orders/
    │
    ▼
urls.py:61 → router → OrderViewSet (views.py:5441)
    │
    ▼ action="create" → get_serializer_class() → OrderCreateSerializer
    │
    ▼
OrderCreateSerializer.validate() (serializers.py:4198)
    ├── Valide l'offre, le projet, les limites, le plan
    └── Vérifie les politiques de coût et les quotas
    │
    ▼
OrderCreateSerializer.create() (serializers.py:4118)  @transaction.atomic
    ├── 1. Crée Resource(limits=..., offering=..., plan=...)  → resource.save()
    ├── 2. Crée Order(resource=..., limits=..., state=PENDING_CONSUMER) → order.save()
    │       │
    │       ▼ Signal post_save déclenché
    │       ├── handlers.py:231 → notify_approvers_when_order_is_created()
    │       │   └── Si auto-approbation → state = PENDING_PROVIDER → order.save()
    │       │       │
    │       │       ▼ Nouveau signal post_save (state a changé)
    │       │       └── marketplace_site_agent/handlers.py:47
    │       │           → send_pending_order_to_message_queue()
    │       │           → prepare_messages(offering, payload, ORDER)
    │       │           → publish_messages.delay(messages)  [tâche Celery]
    │       │               │
    │       │               ▼
    │       │           publish_stomp_messages() → RabbitMQ
    │       │               → topic: subscription/{sub}/offering/{off}/order
    │       │               → payload: {order_uuid, order_state}
    │       │
    │       └── marketplace/handlers.py:353 → update_resource_state_on_order_creation()
    │
    └── 3. Retourne l'Order sérialisé → HTTP 201 Created
```

### Fichiers clés côté Waldur Mastermind (source GitHub)

| Fichier | Rôle |
|---|---|
| `src/waldur_mastermind/marketplace/urls.py:61` | Routage `marketplace-orders` → `OrderViewSet` |
| `src/waldur_mastermind/marketplace/views.py:5441` | `OrderViewSet` — point d'entrée de la requête |
| `src/waldur_mastermind/marketplace/serializers.py:4022` | `OrderCreateSerializer` — validation + création |
| `src/waldur_mastermind/marketplace/serializers.py:3639` | `BaseOrderSerializer` — champ `limits = DictField(child=IntegerField())` |
| `src/waldur_mastermind/marketplace/models.py:1907` | Modèle `Order` (state FSM, resource FK, limits JSON) |
| `src/waldur_mastermind/marketplace/models.py:1311` | `CostEstimateMixin` — champ `limits = JSONField()` |
| `src/waldur_mastermind/marketplace/enums.py:165` | `OrderStates` — machine à états |
| `src/waldur_mastermind/marketplace/handlers.py:231` | Auto-approbation et transition d'état |
| `src/waldur_mastermind/marketplace_site_agent/handlers.py:47` | Publication STOMP vers RabbitMQ |
| `src/waldur_mastermind/marketplace_site_agent/apps.py:32` | Enregistrement des signaux `post_save` |
| `src/waldur_mastermind/marketplace/utils.py:2351` | `prepare_messages()` — construction des messages |
| `src/waldur_core/logging/tasks.py:130` | `publish_messages()` — envoi STOMP/MQTT via Celery |

> **Note** : Le code source Waldur Mastermind n'est pas installé localement — il tourne dans les pods Kubernetes (namespace `waldur-namespace`). Les fichiers ci-dessus référencent le dépôt GitHub `waldur/waldur-mastermind` branche `develop`. Un clone est disponible dans `/tmp/waldur-mastermind/` pour consultation.

---

## 2. WALDUR MASTERMIND → AGENT (Livraison de la commande)

L'agent prend connaissance des nouvelles commandes de deux manières :

**A) Mode polling** (`/home/debian/wsa/waldur_site_agent/polling_processing/agent_order_process.py`) :
L'agent appelle périodiquement :

```
GET /api/marketplace-orders/?offering_uuid=<UUID>&state=pending-provider,executing
```

**B) Mode événementiel** (STOMP WebSocket sur le port 15674 via RabbitMQ) :
Waldur pousse un événement comme `"marketplace_order_created"` via RabbitMQ → STOMP → l'agent le reçoit en temps réel.

Dans les deux cas, l'agent obtient un objet `OrderDetails` contenant les limites choisies par l'utilisateur.

---

## 3. TRAITEMENT DES COMMANDES PAR L'AGENT — Le flux complet

Fichier : `/home/debian/wsa/waldur_site_agent/common/processors.py`

### Étape 3.1 : OfferingOrderProcessor.process_offering() (ligne 402)

```python
orders = marketplace_orders_list.sync_all(
    client=self.waldur_rest_client,
    offering_uuid=self.offering.uuid,
    state=[PENDING_PROVIDER, EXECUTING],
)
for order in orders:
    self.process_order_with_retries(order)
```

Ceci récupère toutes les commandes en attente de Waldur pour cette offre. C'est comparable à une boucle `for` en C : on itère sur les commandes et on traite chacune d'elles.

### Étape 3.2 : process_order() (ligne 481)

C'est le répartiteur principal. Logique simplifiée :

```python
def process_order(self, order):
    if order.state == "pending-provider":
        # Approuver la commande d'abord (dire à Waldur qu'on l'accepte)
        POST /api/marketplace-orders/{uuid}/approve_by_provider/

    # Répartir selon le type
    if order.type_ == CREATE:
        success = self._process_create_order(order)
    elif order.type_ == UPDATE:
        success = self._process_update_order(order)
    elif order.type_ == TERMINATE:
        success = self._process_terminate_order(order)

    if success:
        POST /api/marketplace-orders/{uuid}/set_state_done/
    else:
        POST /api/marketplace-orders/{uuid}/set_state_erred/
```

### Étape 3.3 : _process_create_order() (ligne 736)

```python
def _process_create_order(self, order):
    # Récupérer les détails de la ressource depuis Waldur
    waldur_resource = marketplace_provider_resources_retrieve.sync(
        uuid=order.marketplace_resource_uuid, client=self.waldur_rest_client
    )
    # waldur_resource.limits contient les limites choisies par l'utilisateur !

    # Créer la ressource dans le backend (projet OpenStack)
    backend_resource_info = self._create_resource(waldur_resource, user_context)
    return True
```

### Étape 3.4 : _create_resource() (ligne 574)

C'est un point critique — cette méthode crée la ressource backend et renvoie les limites à Waldur :

```python
def _create_resource(self, waldur_resource, user_context):
    # 1. Créer la ressource dans OpenStack
    backend_resource_info = self._create_resource_with_uniqueness_check(
        waldur_resource, user_context
    )
    # backend_resource_info.backend_id = UUID du projet OpenStack
    # backend_resource_info.limits = dict des waldur_limits provenant de _collect_resource_limits()

    # 2. Indiquer à Waldur quel backend_id suivre
    POST /api/marketplace-provider-resources/{uuid}/set_backend_id/
    body: { "backend_id": "the-openstack-project-uuid" }

    # 3. Indiquer à Waldur les limites réellement appliquées
    if backend_resource_info.limits:
        POST /api/marketplace-provider-resources/{uuid}/set_limits/
        body: { "limits": {"vcpu": 20, "ram": 51200, "storage": 100} }

    return backend_resource_info
```

### Étape 3.5 : _create_resource_with_uniqueness_check() (ligne 266)

Cette méthode appelle le plugin backend (votre code OpenStack) :

```python
backend_resource_info = self.resource_backend.create_resource_with_id(
    waldur_resource, resource_backend_id, user_context
)
```

### Étape 3.6 : BaseBackend.create_resource_with_id() (ligne 238 dans /home/debian/wsa/waldur_site_agent/backend/backends.py)

C'est la méthode cadre du `BaseBackend`. Elle orchestre :

```python
def create_resource_with_id(self, waldur_resource, resource_backend_id, user_context):
    # Étape A : Hook pré-création (sans effet pour OpenStack)
    self._pre_create_resource(waldur_resource, user_context)

    # Étape B : Créer la ressource backend réelle
    #   Pour OpenStack : crée un projet Keystone
    #   Appelle _create_backend_resource() → votre surcharge dans le plugin → _create_resource_in_backend()
    project_backend_id = self._get_project_backend_id(waldur_resource.project_slug)
    self._create_backend_resource(resource_backend_id, waldur_resource.name, ...)

    # Étape C : CONFIGURER LES LIMITES ← C'est ici que les limites sont appliquées au backend
    waldur_limits = self._setup_resource_limits(resource_backend_id, waldur_resource)

    # Étape D : Hook post-création
    self.post_create_resource(backend_resource_info, waldur_resource, user_context)

    return BackendResourceInfo(backend_id=resource_backend_id, limits=waldur_limits)
```

### Étape 3.7 : _setup_resource_limits() (ligne 284 dans backends.py)

```python
def _setup_resource_limits(self, resource_backend_id, waldur_resource):
    # Appeler la méthode ABSTRAITE que votre plugin doit implémenter
    resource_backend_limits, waldur_limits = self._collect_resource_limits(waldur_resource)

    if not resource_backend_limits:
        return {}  # ← VOTRE PLUGIN ACTUEL S'ARRÊTE ICI (dicts vides)

    # Appliquer les limites au backend (quotas Nova/Cinder)
    self.client.set_resource_limits(resource_backend_id, resource_backend_limits)

    return waldur_limits  # Ceux-ci sont renvoyés à Waldur
```

C'est la lacune critique. Votre `_collect_resource_limits()` actuel à `backends.py:381` renvoie `{}, {}`, donc aucune limite n'est jamais appliquée.

---

## 4. COMMENT FONCTIONNENT LES LIMITES — L'implémentation de référence SLURM

Fichier : `/home/debian/wsa/plugins/slurm/waldur_site_agent_slurm/backend.py`, ligne 157

Le plugin SLURM montre exactement comment implémenter `_collect_resource_limits()` :

```python
def _collect_resource_limits(self, waldur_resource):
    allocation_limits = {}  # Limites à définir sur le backend (SLURM/OpenStack)

    # 1. Obtenir les limites basées sur l'usage depuis la config backend_components
    usage_based_limits = get_usage_based_limits(self.backend_components)
    #    ex. {"cpu": 600000, "mem": 614400}  (limit * unit_factor)

    # 2. Trouver les composants basés sur les limites (où accounting_type == "limit")
    limit_based_components = [
        component for component, data in self.backend_components.items()
        if data["accounting_type"] == "limit"
    ]

    # 3. Obtenir les limites choisies par l'utilisateur depuis la ressource Waldur
    waldur_resource_limits = waldur_resource.limits.to_dict()
    #    ex. {"vcpu": 20, "ram": 51200, "storage": 100}
    #    Ce sont les valeurs que l'UTILISATEUR a choisies sur le frontend !

    # 4. Pour les composants basés sur l'usage : utiliser les limites de la config
    allocation_limits.update(usage_based_limits)

    # 5. Pour les composants basés sur les limites : utiliser les limites de la ressource Waldur × unit_factor
    for component_key in limit_based_components:
        if component_key in waldur_resource_limits:
            allocation_limits[component_key] = (
                waldur_resource_limits[component_key]
                * self.backend_components[component_key]["unit_factor"]
            )

    # 6. Définir les limites Waldur basées sur l'usage au maximum configuré
    for component_key in usage_based_limits:
        waldur_resource_limits[component_key] = self.backend_components[component_key]["limit"]

    return allocation_limits, waldur_resource_limits
```

Explication pour ceux ayant un background C/C++ :

Pensez à `backend_components` comme une définition de structure configurée en YAML :

```c
// En termes C, c'est comme un tableau de structures de configuration :
struct ComponentConfig {
    char* name;           // "vcpu", "ram", "storage"
    char* measured_unit;  // "cores", "GB", "TB"
    char* accounting_type;// "limit" ou "usage"
    int   limit;          // valeur maximale dans la config
    int   unit_factor;    // multiplicateur de conversion
    char* label;          // nom d'affichage
};
```

- `accounting_type == "limit"` : L'utilisateur choisit un maximum. C'est comparable à `malloc(taille_choisie_par_utilisateur)` — l'utilisateur décide de la quantité souhaitée. La ressource est facturée à un tarif fixe par unité.
- `accounting_type == "usage"` : Le système suit la consommation réelle. C'est comparable au comptage des octets de `read()` — vous payez ce que vous consommez réellement.

La fonction renvoie un tuple (en termes C, une structure à deux membres) :
- `allocation_limits` : ce qu'il faut définir sur le backend réel (quotas OpenStack)
- `waldur_limits` : ce qu'il faut rapporter à Waldur pour le suivi/facturation

---

## 5. COMMENT FONCTIONNE LA MISE À JOUR DES LIMITES

Fichier : `/home/debian/wsa/waldur_site_agent/common/processors.py`, ligne 788

Lorsqu'un utilisateur modifie les limites (ex. augmente les vCPU de 20 à 40) :

```python
def _process_update_order(self, order):
    waldur_resource = marketplace_provider_resources_retrieve.sync(...)
    waldur_resource_backend_id = waldur_resource.backend_id

    # order.limits contient les NOUVELLES limites demandées par l'utilisateur
    new_limits = order.limits  # Objet OrderDetailsLimits

    # Définir directement les limites sur le backend
    self.resource_backend.set_resource_limits(
        waldur_resource_backend_id,
        new_limits.to_dict()  # {"vcpu": 40, "ram": 51200, "storage": 100}
    )
```

Ceci appelle `BaseBackend.set_resource_limits()` (ligne 427), qui appelle `self.client.set_resource_limits()` — votre méthode `OpenStackClient` à `openstack_client.py:373`, qui actuellement ne fait qu'écrire un avertissement dans les logs.

---

## 6. RAPPORTS D'UTILISATION ET FACTURATION

Fichier : `/home/debian/wsa/waldur_site_agent/common/processors.py`, lignes 1490-1782

Le `OfferingReportProcessor` s'exécute périodiquement (configuré via `WALDUR_SITE_AGENT_REPORT_PERIOD_MINUTES`).

### Étape 6.1 : Récupérer la ressource depuis le backend (ligne 1744)

```python
backend_resource_info = self.resource_backend.pull_resource(waldur_resource)
```

Ceci appelle `BaseBackend.pull_resource()` (`backends.py:103`), qui appelle :
- `self._pull_backend_resource(backend_id)` (ligne 118)
- Qui appelle `self._get_usage_report([resource_backend_id])` (ligne 131)

Votre `_get_usage_report()` à `backends.py:669` renvoie actuellement des dicts vides. C'est la seconde lacune critique.

### Étape 6.2 : Format attendu du rapport d'utilisation

Le `_get_usage_report()` doit renvoyer un dict structuré comme suit :

```python
{
    "project-backend-id": {
        "TOTAL_ACCOUNT_USAGE": {
            "vcpu": 150.5,     # total d'heures-vCPU consommées
            "ram": 25600.0,    # total d'heures-Go de RAM consommées
            "storage": 50.0,   # total d'heures-To de stockage consommées
        },
        "user1@example.com": {
            "vcpu": 100.0,
            "ram": 20000.0,
            "storage": 30.0,
        },
        "user2@example.com": {
            "vcpu": 50.5,
            "ram": 5600.0,
            "storage": 20.0,
        }
    }
}
```

La clé `"TOTAL_ACCOUNT_USAGE"` est obligatoire — le processeur l'extrait à la ligne 1759 :

```python
total_usage = usages.pop("TOTAL_ACCOUNT_USAGE")
```

### Étape 6.3 : Soumettre l'utilisation à Waldur (ligne 1629)

```python
def _submit_total_usage_for_resource(self, waldur_resource, total_usage, waldur_components):
    # Pour chaque composant (vcpu, ram, storage) :
    usage_objects = [
        ComponentUsageItemRequest(type_=component, amount=str(amount))
        for component, amount in total_usage.items()
    ]

    # POST /api/marketplace-component-usages/set_usage/
    request_body = ComponentUsageCreateRequest(
        usages=usage_objects,
        resource=resource_uuid
    )
    marketplace_component_usages_set_usage.sync_detailed(
        client=self.waldur_rest_client, body=request_body
    )
```

### Étape 6.4 : Utilisation par utilisateur (ligne 1674)

Après l'utilisation totale, l'utilisation par utilisateur est soumise :

```python
# POST /api/marketplace-component-usages/{component_uuid}/set_user_usage/
body = ComponentUserUsageCreateRequest(
    username=username,
    usage=usage_amount,
)
```

### Étape 6.5 : Comment fonctionne la facturation

Waldur Mastermind utilise :
- `plan_unit` (provenant du plan de l'offre) : `per_hour`, `per_day`, `per_month`
- `billing_type` du composant : `"usage"` ou `"limit"`
- Pour les composants `"usage"` : `charges = montant_utilisation × prix_par_unité`
- Pour les composants `"limit"` : `charges = montant_limite × prix_par_unité × période_de_temps`

L'agent ne calcule pas la facturation — il ne fait que rapporter l'utilisation brute. Waldur Mastermind gère le calcul financier basé sur la tarification du plan.

---

## 7. CONFIGURATION DE backend_components

Fichier : `/home/debian/wsa/helm/waldur-site-agent/values.yaml`, ligne 103

Pour OpenStack, vous configureriez `backend_components` comme suit :

```yaml
backend_components:
  vcpu:
    limit: 128        # max de vCPU disponibles sur le cloud
    measured_unit: "cores"
    unit_factor: 1     # 1 cœur = 1 cœur (pas de conversion nécessaire)
    accounting_type: "limit"  # l'utilisateur choisit le max, facturé par limite
    label: "vCPU"
  ram:
    limit: 524288      # max de RAM en Mo
    measured_unit: "MB"
    unit_factor: 1
    accounting_type: "limit"
    label: "RAM"
  storage:
    limit: 10240       # max de stockage en Go
    measured_unit: "GB"
    unit_factor: 1
    accounting_type: "limit"
    label: "Storage"
```

- `accounting_type: "limit"` signifie que l'utilisateur choisit les valeurs maximales sur le formulaire de commande (vCPU, RAM, stockage)
- `accounting_type: "usage"` signifie que le système rapporte la consommation réelle et facture en conséquence
- `unit_factor` : multiplicateur de conversion entre les unités Waldur et les unités backend

Pour une facturation horaire basée sur l'utilisation réelle, il faudrait utiliser `accounting_type: "usage"` avec `measured_unit: "core-hours"`, etc.

---

## 8. CE QUI MANQUE ACTUELLEMENT DANS VOTRE PLUGIN

| Fonctionnalité | État actuel | Ce qui est nécessaire |
|---|---|---|
| `_collect_resource_limits()` | Renvoie `{}`, `{}` (ligne 381) | Lire `waldur_resource.limits.to_dict()`, appeler Nova/Cinder/Neutron pour définir les quotas |
| `set_resource_limits()` | Écrit un avertissement dans les logs (`openstack_client.py:373`) | Appeler l'API Nova `PUT /os-quota-sets/{project_id}` et l'API Cinder |
| `get_resource_limits()` | Renvoie `{}` (`openstack_client.py:396`) | Appeler l'API Nova `GET /os-quota-sets/{project_id}` |
| `_get_usage_report()` | Renvoie un dict vide (`backends.py:669`) | Interroger Nova pour la consommation réelle vCPU/RAM, Cinder pour le stockage |
| Client Nova | N'existe pas | `python-novaclient` pour les quotas et l'utilisation du calcul |
| Client Cinder | N'existe pas | `python-cinderclient` pour les quotas et l'utilisation du stockage |
| Client Neutron | N'existe pas | `python-neutronclient` pour les quotas réseau |

---

## 9. PLAN D'IMPLÉMENTATION — Ce que chaque méthode doit faire

### _collect_resource_limits() dans backends.py

```python
def _collect_resource_limits(self, waldur_resource):
    waldur_limits = waldur_resource.limits.to_dict() if waldur_resource.limits else {}
    # waldur_limits = {"vcpu": 20, "ram": 51200, "storage": 100}

    # Convertir au format de quota OpenStack
    backend_limits = {}
    if "vcpu" in waldur_limits:
        backend_limits["cores"] = waldur_limits["vcpu"]  # Clé de quota Nova
    if "ram" in waldur_limits:
        backend_limits["ram"] = waldur_limits["ram"]       # Clé de quota Nova (Mo)
    if "storage" in waldur_limits:
        backend_limits["gigabytes"] = waldur_limits["storage"]  # Clé de quota Cinder

    return backend_limits, waldur_limits
```

### set_resource_limits() dans openstack_client.py

Devrait appeler :
- Nova : `PUT /v2.1/os-quota-sets/{project_id}` avec `{"cores": N, "ram": N, "instances": N}`
- Cinder : `PUT /v3/os-quota-sets/{project_id}` avec `{"gigabytes": N, "volumes": N}`
- Neutron : `PUT /v2.0/quotas/{project_id}` avec `{"network": N, "port": N}`

### _get_usage_report() dans backends.py

Devrait interroger :
- Nova : `GET /v2.1/os-simple-tenant-usage/{project_id}` pour les heures-vCPU et heures-RAM
- Cinder : `GET /v3/os-quota-sets/{project_id}?usage=true` pour la consommation réelle de stockage
- Ou utiliser Gnocchi/Ceilometer pour les métriques en séries temporelles

Le format de retour doit être :

```python
{
    "project-id": {
        "TOTAL_ACCOUNT_USAGE": {"vcpu": 150.5, "ram": 25600.0, "storage": 50.0},
        "username1": {"vcpu": 100.0, ...},
    }
}
```

---

## 10. RÉSUMÉ COMPLET DE LA CHAÎNE D'APPELS

```
L'utilisateur clique sur « Commander » sur le frontend
  → POST /api/marketplace-orders/ (Waldur crée une Order avec les limites)
  → État de la commande = PENDING_PROVIDER

L'agent interroge/reçoit l'événement
  → GET /api/marketplace-orders/?state=pending-provider
  → process_order() à processors.py:481
    → POST .../approve_by_provider/ (accepter la commande)
    → _process_create_order() à processors.py:736
      → GET /api/marketplace-provider-resources/{uuid}/ (récupérer la ressource avec les limites)
      → _create_resource() à processors.py:574
        → _create_resource_with_uniqueness_check() à processors.py:266
          → resource_backend.create_resource_with_id() à backends.py:238
            → _pre_create_resource() (sans effet pour OpenStack)
            → _create_backend_resource() → VOTRE backends.py:288 → crée le projet Keystone
            → _setup_resource_limits() à backends.py:284
              → _collect_resource_limits() → VOTRE backends.py:381 → RENVOIE ACTUELLEMENT {}, {}
              → client.set_resource_limits() → VOTRE openstack_client.py:373 → ÉCRIT ACTUELLEMENT UN AVERTISSEMENT
            → Renvoie BackendResourceInfo(backend_id, limits)
        → POST .../set_backend_id/ (indiquer à Waldur l'ID du projet OpenStack)
        → POST .../set_limits/ (indiquer à Waldur les limites appliquées)
    → POST .../set_state_done/ (marquer la commande comme terminée)

Toutes les N minutes (cycle de reporting) :
  → OfferingReportProcessor._process_resource() à processors.py:1734
    → resource_backend.pull_resource() → _get_usage_report()
      → VOTRE backends.py:669 → RENVOIE ACTUELLEMENT VIDE
    → _submit_total_usage_for_resource() → POST .../set_usage/
    → _submit_user_usage_for_resource() → POST .../set_user_usage/
  → Waldur calcule la facturation basée sur la tarification du plan × utilisation rapportée
```

Toutes les références de fichiers pointent vers des fichiers réels sur votre système. Les trois méthodes que vous devez implémenter sont :

1. `_collect_resource_limits()` à `/home/debian/openstack_waldur_site_agent/waldur_site_agent_openstack/backends.py:381`
2. `set_resource_limits()` à `/home/debian/openstack_waldur_site_agent/waldur_site_agent_openstack/openstack_client.py:373`
3. `_get_usage_report()` à `/home/debian/openstack_waldur_site_agent/waldur_site_agent_openstack/backends.py:669`

Plus de nouvelles classes client Nova/Cinder/Neutron pour effectuer les appels API OpenStack réels pour les quotas et l'utilisation.
