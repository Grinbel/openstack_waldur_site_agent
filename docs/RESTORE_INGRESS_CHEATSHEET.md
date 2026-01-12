# Waldur RabbitMQ Ingress & Network Policy Restoration Cheat Sheet

## Problem
- RabbitMQ ingress was simplified during STOMP troubleshooting
- Original ingress had two paths (/rmqws and /rmqws-stomp)
- Network policy was missing critical STOMP websocket port (15674)

## Solution Overview
1. Pull the Waldur Helm chart
2. Restore original ingress template
3. Fix network policy configuration
4. Upgrade Helm deployment

---

## Step-by-Step Commands

### 1. Pull the Waldur Helm Chart
```bash
# Pull the specific version of waldur chart
helm pull waldur-charts/waldur --version 7.8.4 --untar

# Verify the ingress template exists
ls -la waldur/templates/ingress-rmq-ws.yaml
```

### 2. Restore Original Ingress Template
```bash
# Edit: waldur/templates/ingress-rmq-ws.yaml
# Add the conditional wrapper and OpenShift annotations:
```

**Key changes to ingress template:**
- Add conditional rendering based on MQTT/STOMP enabled flags
- Add support for OpenShift/HAProxy ingress classes
- Add proper TLS configuration with cluster source support
- Define two paths: /rmqws (15675) and /rmqws-stomp (15674)

**Template structure:**
```yaml
{{ if (.Values.waldur.rabbitmqEvents.mqttEnabled | default false) | or ( .Values.waldur.rabbitmqEvents.stompEnabled | default false ) }}
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: rabbitmq-ws
  annotations:
    # Nginx annotations
    {{ if eq .Values.ingress.className "nginx" }}
    nginx.ingress.kubernetes.io/enable-cors: "true"
    nginx.ingress.kubernetes.io/rewrite-target: /ws
    # HAProxy/OpenShift annotations
    {{ else if or (eq .Values.ingress.className "openshift-default") (eq .Values.ingress.className "haproxy") }}
    haproxy.org/cors-enable: "true"
    haproxy.org/path-rewrite: "/ws"
    {{ end }}
spec:
  rules:
  - host: {{ .Values.apiHostname }}
    http:
      paths:
      - path: /rmqws
        backend:
          service:
            name: {{ include "waldur.rabbitmq.rmqHost" . | quote }}
            port:
              number: 15675  # MQTT websocket
      - path: /rmqws-stomp
        backend:
          service:
            name: {{ include "waldur.rabbitmq.rmqHost" . | quote }}
            port:
              number: 15674  # STOMP websocket
{{ end }}
```

### 3. Fix Network Policy in Values File
```bash
# Edit: current-values.yaml
# Navigate to rabbitmq.networkPolicy.extraIngress section (around line 1145)
```

**Before (incorrect):**
```yaml
extraIngress:
- ports:
  - containerPort: 1883    # ❌ Invalid field
    port: 1883
  - containerPort: 15675   # ❌ Invalid field
    port: 15675
  # ❌ Missing ports 15674 and 61613
```

**After (correct):**
```yaml
extraIngress:
- ports:
  - port: 1883      # MQTT
    protocol: TCP
  - port: 15675     # MQTT websocket
    protocol: TCP
  - port: 15674     # STOMP websocket ✅ CRITICAL
    protocol: TCP
  - port: 61613     # STOMP TCP
    protocol: TCP
```

### 4. Upgrade Helm Deployment
```bash
# Upgrade with modified chart and values
helm upgrade waldur-release ./waldur \
  -n waldur-namespace \
  -f current-values.yaml

# Wait for upgrade to complete (watch for "deployed" status)
```

### 5. Verify the Changes

**Check ingress paths:**
```bash
kubectl get ingress rabbitmq-ws -n waldur-namespace -o yaml | grep -A 20 "paths:"
```
Expected output: Two paths (/rmqws → 15675, /rmqws-stomp → 15674)

**Check network policy ports:**
```bash
kubectl get networkpolicy waldur-release-rabbitmq -n waldur-namespace -o yaml | grep -A 30 "spec:"
```
Expected: Second ingress rule should include ports 1883, 15675, 15674, 61613

**Quick verification:**
```bash
# Verify ingress ports
kubectl get ingress rabbitmq-ws -n waldur-namespace -o jsonpath='{.spec.rules[0].http.paths[*].backend.service.port.number}' && echo

# Expected output: 15675 15674
```

---

## Critical Ports Reference

| Port  | Protocol | Purpose                    | Required For |
|-------|----------|----------------------------|--------------|
| 1883  | TCP      | MQTT                       | MQTT clients |
| 15675 | TCP      | MQTT over WebSocket        | MQTT WS      |
| 15674 | TCP      | STOMP over WebSocket       | STOMP WS ⚠️  |
| 61613 | TCP      | STOMP                      | STOMP clients|
| 5672  | TCP      | AMQP                       | Standard MQ  |
| 15672 | TCP      | Management UI              | Admin UI     |

**⚠️ Port 15674 is critical for STOMP WebSocket connections!**

---

## Files Modified

1. **waldur/templates/ingress-rmq-ws.yaml**
   - Restored original template with conditional rendering
   - Added OpenShift/HAProxy support
   - Added both /rmqws and /rmqws-stomp paths

2. **current-values.yaml** (lines 1145-1154)
   - Fixed `rabbitmq.networkPolicy.extraIngress`
   - Removed invalid `containerPort` fields
   - Added missing ports 15674 and 61613

---

## Future Deployments

### To preserve these settings:
1. Always use `current-values.yaml` when upgrading:
   ```bash
   helm upgrade waldur-release waldur-charts/waldur \
     -n waldur-namespace \
     -f current-values.yaml
   ```

2. Or if using custom chart directory:
   ```bash
   helm upgrade waldur-release ./waldur \
     -n waldur-namespace \
     -f current-values.yaml
   ```

### Important Values to Check:
```yaml
# Ensure STOMP is enabled
waldur:
  rabbitmqEvents:
    stompEnabled: true    # ✅ Must be true
    mqttEnabled: false    # Optional

# Ensure network policy includes all ports
rabbitmq:
  networkPolicy:
    enabled: true
    extraIngress:
    - ports:
      - port: 15674       # ✅ STOMP websocket - CRITICAL!
      - port: 61613       # ✅ STOMP TCP
      - port: 15675       # MQTT websocket
      - port: 1883        # MQTT
```

---

## Troubleshooting

### If STOMP connection fails after upgrade:
```bash
# 1. Check network policy has port 15674
kubectl get networkpolicy waldur-release-rabbitmq -n waldur-namespace -o yaml | grep 15674

# 2. Check ingress has /rmqws-stomp path
kubectl get ingress rabbitmq-ws -n waldur-namespace -o yaml | grep rmqws-stomp

# 3. Check RabbitMQ service exposes port 15674
kubectl get svc waldur-release-rabbitmq -n waldur-namespace -o yaml | grep 15674

# 4. Test connectivity to STOMP websocket endpoint
curl -i http://<apiHostname>/rmqws-stomp
```

### Common Issues:
- **Missing port 15674 in network policy** → Re-run helm upgrade with corrected values
- **Ingress only has /ws path** → Restore ingress template and upgrade
- **containerPort warnings** → Remove containerPort fields from values file

---

## Quick Reference Commands

```bash
# View current helm release
helm list -n waldur-namespace

# Get deployed values
helm get values waldur-release -n waldur-namespace

# View ingress details
kubectl describe ingress rabbitmq-ws -n waldur-namespace

# View network policy details
kubectl describe networkpolicy waldur-release-rabbitmq -n waldur-namespace

# Check RabbitMQ pods
kubectl get pods -n waldur-namespace -l app.kubernetes.io/name=rabbitmq

# View RabbitMQ logs
kubectl logs -n waldur-namespace -l app.kubernetes.io/name=rabbitmq --tail=50
```

---

**Note:** Port 15647 mentioned initially was likely a typo. The correct STOMP websocket port is **15674**.

**Revision:** Helm release upgraded from revision 10 → 12
**Date:** 2025-11-18
