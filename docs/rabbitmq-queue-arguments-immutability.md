<!-- til/rabbitmq-queue-arguments-immutability.md -->
---
title: "RabbitMQ : queues, arguments immutables et PRECONDITION_FAILED"
date: 2026-02-11
tags:
  - type/til
  - type/debugging
  - tool/rabbitmq
  - tool/kubernetes
  - topic/messaging
  - topic/stomp
source: "https://www.rabbitmq.com/docs/queues#optional-arguments"
---

# RabbitMQ : Cours pratique ancre sur un cas reel

## 1. Pourquoi RabbitMQ existe

### Le probleme fondamental

Imagine deux systemes : **Waldur** (marketplace cloud) et ton **site-agent** (daemon qui pilote OpenStack). Sans broker :

```
Waldur ──HTTP direct──► site-agent
```

Problemes :
- Si le site-agent est down, Waldur perd le message
- Si Waldur envoie 10 000 evenements d'un coup, le site-agent explose
- Si tu as 5 agents differents interesses par le meme evenement, Waldur doit les connaitre tous

### La solution historique : le Message Broker

RabbitMQ (2007, ecrit en Erlang par Rabbit Technologies, rachete par VMware puis Broadcom) implemente **AMQP** (Advanced Message Queuing Protocol), un standard ouvert ne en 2003 chez JPMorgan Chase pour remplacer les brokers proprietaires (IBM MQ, TIBCO) qui coutaient des millions.

L'idee :

```
Producteur ──► Broker (RabbitMQ) ──► Consommateur
                  │
                  └── Le broker GARANTIT la livraison
```

Le producteur ne sait pas qui consomme. Le consommateur ne sait pas qui produit. Le broker decouple tout.

---

## 2. Les concepts fondamentaux

### Architecture interne

```
┌─────────────────────────────────────────────────┐
│                   RabbitMQ                       │
│                                                  │
│  ┌──────────┐     ┌──────────┐     ┌─────────┐ │
│  │ Exchange  │────►│ Binding  │────►│  Queue   │ │
│  │ (routeur) │     │ (regle)  │     │ (buffer) │ │
│  └──────────┘     └──────────┘     └─────────┘ │
│                                         │        │
└─────────────────────────────────────────┼────────┘
                                          │
                                     Consommateur
```

**Exchange** : point d'entree des messages. Ne stocke rien. Route selon des regles.

**Binding** : regle qui dit "les messages avec cette routing key vont dans cette queue".

**Queue** : buffer ordonne (FIFO) qui stocke les messages jusqu'a ce qu'un consommateur les prenne.

### Types d'Exchange

| Type | Routing | Analogie |
|------|---------|----------|
| `direct` | routing_key == binding_key exactement | Courrier postal (adresse exacte) |
| `topic` | routing_key matche un pattern (`*.orange.*`) | Abonnement par theme |
| `fanout` | Envoie a TOUTES les queues bindees | Radio FM (broadcast) |
| `headers` | Match sur les headers du message | Filtre email avance |

### Dans ton cas Waldur

```
Waldur publie sur:  Exchange type=topic
                         │
          ┌──────────────┼──────────────────┐
          │              │                  │
    ┌─────▼─────┐  ┌────▼──────┐  ┌───────▼────────┐
    │ ..._order  │  │..._user   │  │ ..._resource   │
    │   queue    │  │  _role    │  │    queue        │
    └─────┬─────┘  └────┬──────┘  └───────┬────────┘
          │              │                  │
          └──────────────┼──────────────────┘
                         │
                   waldur-site-agent
                   (STOMP consumer)
```

Waldur cree une queue **par type d'objet observable** (order, user_role, resource, service_account, course_account). Chaque queue recoit les evenements de son type.

---

## 3. Les Queue Arguments : pourquoi ca a casse chez toi

### Qu'est-ce qu'un Queue Argument ?

Quand tu **declares** une queue, tu passes des arguments optionnels qui definissent son comportement. Ces arguments sont **immutables** : une fois la queue creee, tu ne peux plus les changer.

```python
# Ce que fait RabbitMQ en pseudo-code quand un client declare une queue :
def declare_queue(name, arguments):
    if name in existing_queues:
        if existing_queues[name].arguments != arguments:
            raise PRECONDITION_FAILED  # <-- TON ERREUR
        else:
            return existing_queues[name]  # OK, meme arguments
    else:
        return create_new_queue(name, arguments)
```

### Les arguments en jeu dans ton cas

| Argument | Role | Valeur dans la queue cassee |
|----------|------|----------------------------|
| `x-queue-type` | Type de stockage interne (classic, quorum, stream) | `classic` |
| `x-dead-letter-exchange` | Ou envoyer les messages rejetes/expires | `""` (default exchange) |
| `x-dead-letter-routing-key` | Routing key pour les messages "morts" | `waldur.dlq.messages` |
| `x-max-length` | Nombre max de messages dans la queue | `10000` |

### Dead Letter Exchange (DLX) : le concept

Un message "meurt" quand :
- Il est **rejete** par le consommateur (nack sans requeue)
- Son **TTL** expire (il attend trop longtemps)
- La queue depasse son **x-max-length**

Au lieu de perdre ce message, RabbitMQ le renvoie vers le DLX :

```
Queue normale ──message mort──► Dead Letter Exchange ──► Queue DLQ
                                                         (pour analyse)
```

C'est un filet de securite. Dans ton cas, une ancienne version de Waldur avait configure ce mecanisme, puis une mise a jour l'a retire.

### Pourquoi certaines queues marchaient et pas d'autres

Voici l'etat reel de tes queues **avant** le fix :

```
QUEUES SAINES (creees par la version actuelle de l'agent) :
  _order            → args: {x-queue-type: classic}           ✓
  _user_role        → args: {x-queue-type: classic}           ✓
  _service_account  → args: {x-queue-type: classic}           ✓
  _course_account   → args: {x-queue-type: classic}           ✓

QUEUES CASSEES (creees par une ancienne version avec DLX) :
  _resource         → args: {x-queue-type: classic,           ✗
                              x-dead-letter-exchange: "",
                              x-dead-letter-routing-key: "waldur.dlq.messages",
                              x-max-length: 10000}
```

L'agent actuel declare toutes les queues avec **seulement** `{x-queue-type: classic}`. Pour les 4 queues saines, soit elles n'existaient pas (creees a neuf), soit elles existaient deja avec les memes arguments (pas de conflit). Mais les 2 queues `_resource` **existaient deja** avec les arguments DLX en plus → **PRECONDITION_FAILED**.

### Pourquoi RabbitMQ est strict la-dessus

C'est un choix de design delibere. Si RabbitMQ acceptait silencieusement des arguments differents :
- Un consommateur pourrait accidentellement changer le comportement DLX d'une queue de production
- Le max-length pourrait etre ecrase, causant une perte de messages
- Le type de queue (classic → quorum) ne peut pas changer a chaud

La stricte immutabilite protege l'integrite du systeme.

---

## 4. Protocoles : AMQP vs STOMP vs MQTT

RabbitMQ parle plusieurs protocoles. Ton setup en utilise deux :

| Protocole | Port | Qui l'utilise | Pourquoi |
|-----------|------|---------------|----------|
| AMQP 0-9-1 | 5672 | Celery (Waldur workers) | Protocole natif, haute performance |
| STOMP | 61613 / 15674 (WS) | waldur-site-agent | Simple, texte, passe par WebSocket/HTTPS |
| MQTT | 1883 / 15675 (WS) | IoT (pas utilise ici) | Ultra-leger |

**STOMP** (Simple Text Oriented Messaging Protocol) est choisi pour le site-agent car :
1. Il est **text-based** (facile a debugger avec tcpdump/wireshark)
2. Il passe par **WebSocket** (traverse les firewalls/ingress HTTPS)
3. Il est plus simple qu'AMQP (SUBSCRIBE/SEND/ACK, c'est tout)

Dans ton setup :
```
site-agent ──WSS (443)──► NGINX Ingress ──/ws──► RabbitMQ (15674 STOMP-WS)
```

---

## 5. VHosts : l'isolation

Le vhost `d4e9897363954903961a3ccf7e88cecb` dans ton erreur est un **Virtual Host**. C'est l'equivalent d'un namespace Kubernetes : isolation complete des queues, exchanges, bindings et permissions.

Waldur cree un vhost par **offering** (identifie par UUID). Cela garantit qu'un agent qui gere l'offering A ne peut pas accidentellement consommer les messages de l'offering B.

```
RabbitMQ
├── vhost / (default, usage interne)
├── vhost 672def59... (un autre offering ou usage)
└── vhost d4e98973... (ton offering openstack)
    ├── exchange: ...
    ├── queue: subscription_..._order
    ├── queue: subscription_..._user_role
    ├── queue: subscription_..._resource      ← celle qui posait probleme
    └── queue: subscription_..._service_account
```

---

## 6. Cycle de vie d'un message dans ton architecture

```
1. Un admin ajoute un user a un projet dans Waldur UI
         │
2. Django view → Celery task → publish message
         │
3. Message arrive dans RabbitMQ :
   Exchange (topic) → routing par type → Queue "_user_role"
         │
4. Queue stocke le message (persistant sur disque si durable=true)
         │
5. Site-agent (STOMP consumer) connecte en WebSocket
   reçoit le message, envoie ACK
         │
6. RabbitMQ supprime le message de la queue (acknowledged)
         │
7. Site-agent → OpenStackBackend.add_users_to_resource()
   → KeystoneClient → PUT /projects/{id}/users/{id}/roles/{id}
```

Si l'agent est down au moment du message : le message **reste dans la queue** jusqu'au retour de l'agent. C'est la garantie fondamentale du broker.

---

## 7. Recapitulatif des commandes de diagnostic

```bash
# Lister les vhosts (un par offering dans Waldur)
kubectl exec waldur-release-rabbitmq-0 -n waldur-namespace -- \
  rabbitmqctl list_vhosts

# Lister les queues avec leurs arguments dans un vhost
# C'est LA commande pour detecter les mismatches d'arguments
kubectl exec waldur-release-rabbitmq-0 -n waldur-namespace -- \
  rabbitmqctl list_queues -p <vhost> name arguments

# Voir les consumers connectes (verifier que l'agent est bien branche)
kubectl exec waldur-release-rabbitmq-0 -n waldur-namespace -- \
  rabbitmqctl list_consumers -p <vhost>

# Voir les messages en attente (utile si l'agent est down)
kubectl exec waldur-release-rabbitmq-0 -n waldur-namespace -- \
  rabbitmqctl list_queues -p <vhost> name messages messages_ready messages_unacknowledged

# Supprimer une queue avec des arguments stale
kubectl exec waldur-release-rabbitmq-0 -n waldur-namespace -- \
  rabbitmqctl delete_queue "<queue_name>" --vhost "<vhost>"

# Voir l'etat global du noeud RabbitMQ
kubectl exec waldur-release-rabbitmq-0 -n waldur-namespace -- \
  rabbitmqctl status
```

---

## 8. Regle d'or

> **Si tu changes la config des queues (DLX, max-length, TTL, queue-type), tu DOIS supprimer les anciennes queues avant de redemarrer les consumers.** RabbitMQ ne fera jamais de migration implicite des arguments. C'est voulu.

## How I Discovered This

Debugging d'un `PRECONDITION_FAILED` en boucle sur le waldur-site-agent en mode event_process. Asked Claude.

## Official Docs

- [RabbitMQ Queue Arguments (immutability)](https://www.rabbitmq.com/docs/queues#optional-arguments)
- [RabbitMQ Dead Letter Exchanges](https://www.rabbitmq.com/docs/dlx)
- [RabbitMQ STOMP Plugin](https://www.rabbitmq.com/docs/stomp)
- [AMQP 0-9-1 Model Explained](https://www.rabbitmq.com/tutorials/amqp-concepts)
- [rabbitmqctl reference](https://www.rabbitmq.com/docs/rabbitmqctl)
