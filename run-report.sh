#!/bin/bash
# ============================================================================
# Lance l'agent en mode REPORT (remontée d'usage vers Waldur).
# Conçu pour tourner EN PARALLÈLE de l'agent event-process — pas besoin de
# l'arrêter (processus indépendants, pas de conflit de PID file).
# Inspiré de test-plugin.sh.
# ============================================================================
# Usage:
#   ./run-report.sh                          — render config + démon report (30 min)
#   REPORT_PERIOD_MINUTES=1 ./run-report.sh  — cadence custom (utile pour tester)
#
# Le 1er cycle de report s'exécute IMMÉDIATEMENT au lancement, puis se répète
# toutes les REPORT_PERIOD_MINUTES. Ctrl-C pour arrêter.
# ============================================================================

set -e

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
RED='\033[0;31m'
NC='\033[0m'

PLUGIN_DIR="$(cd "$(dirname "$0")" && pwd)"
AGENT_DIR="$(cd "$PLUGIN_DIR/../waldur-site-agent" && pwd)"
AGENT_VENV="$AGENT_DIR/.venv"

# -- Pré-checks --
if [ ! -f "$PLUGIN_DIR/test.env" ]; then
    echo -e "${RED}FAIL: test.env introuvable${NC}"; exit 1
fi
if [ ! -x "$AGENT_VENV/bin/waldur_site_agent" ]; then
    echo -e "${RED}FAIL: agent introuvable dans $AGENT_VENV${NC}"; exit 1
fi

# -- Environnement --
source "$PLUGIN_DIR/test.env"

# Le mode report ne remonte RIEN si reporting_enabled est faux (le backend ne
# construit pas le UsageCollector). On force donc l'activation pour ce process.
export ENABLE_REPORTING=true

# Cadence du démon report (défaut agent = 30 min). Surchargée par REPORT_PERIOD_MINUTES.
export WALDUR_SITE_AGENT_REPORT_PERIOD_MINUTES="${REPORT_PERIOD_MINUTES:-30}"

# -- Render la config (envsubst des ${VARS} de test.env) --
envsubst < "$PLUGIN_DIR/test-config.yaml" > "$PLUGIN_DIR/test-config-final.yaml"
echo -e "${GREEN}Config régénérée.${NC} reporting_enabled=${ENABLE_REPORTING}, période=${WALDUR_SITE_AGENT_REPORT_PERIOD_MINUTES} min"

# -- Lancement --
echo -e "${BLUE}Lancement de l'agent en mode ${YELLOW}report${BLUE} (en parallèle de event-process)...${NC}"
echo -e "${YELLOW}1er cycle immédiat, puis toutes les ${WALDUR_SITE_AGENT_REPORT_PERIOD_MINUTES} min. Ctrl-C pour arrêter.${NC}"
exec "$AGENT_VENV/bin/waldur_site_agent" --mode report -c "$PLUGIN_DIR/test-config-final.yaml"
