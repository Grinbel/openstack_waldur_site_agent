#!/bin/bash
# ============================================================================
# Test script for the OpenStack plugin — monorepo layout (owsapro/)
# ============================================================================
# Usage:
#   ./test-plugin.sh           — full checks + load components
#   ./test-plugin.sh -r        — quick: regenerate config + launch agent
#   ./test-plugin.sh -r -m membership-sync  — quick with different mode
# ============================================================================

set -e

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

PLUGIN_DIR="$(cd "$(dirname "$0")" && pwd)"
AGENT_DIR="$(cd "$PLUGIN_DIR/../waldur-site-agent" && pwd)"
AGENT_VENV="$AGENT_DIR/.venv"

# -- Parse flags --
QUICK_RUN=false
AGENT_MODE="event_process"

while [[ $# -gt 0 ]]; do
    case "$1" in
        -r|--run)   QUICK_RUN=true; shift ;;
        -m)         AGENT_MODE="$2"; shift 2 ;;
        *)          echo -e "${RED}Unknown flag: $1${NC}"; exit 1 ;;
    esac
done

# -- Quick run: envsubst + launch agent --
if [ "$QUICK_RUN" = true ]; then
    source "$PLUGIN_DIR/test.env"
    envsubst < "$PLUGIN_DIR/test-config.yaml" > "$PLUGIN_DIR/test-config-final.yaml"
    echo -e "${GREEN}Config regenerated.${NC} Launching agent in ${YELLOW}${AGENT_MODE}${NC} mode..."
    exec "$AGENT_VENV/bin/waldur_site_agent" --mode "$AGENT_MODE" -c "$PLUGIN_DIR/test-config-final.yaml"
fi

# ============================================================================
# Full checks
# ============================================================================
echo -e "${BLUE}========================================${NC}"
echo -e "${BLUE}  waldur-site-agent-openstack — checks${NC}"
echo -e "${BLUE}========================================${NC}"
echo ""

# -- [1/5] test.env --
echo -e "${YELLOW}[1/5] Loading test.env...${NC}"
if [ ! -f "$PLUGIN_DIR/test.env" ]; then
    echo -e "${RED}FAIL: test.env not found${NC}"; exit 1
fi
source "$PLUGIN_DIR/test.env"
for VAR in WALDUR_API_TOKEN OPENSTACK_AUTH_URL OPENSTACK_PASSWORD; do
    if [ -z "${!VAR}" ]; then
        echo -e "${RED}FAIL: $VAR is empty in test.env${NC}"; exit 1
    fi
done
echo -e "${GREEN}OK${NC}"

# -- [2/5] Agent venv --
echo -e "${YELLOW}[2/5] Agent venv...${NC}"
if [ ! -d "$AGENT_VENV" ]; then
    echo -e "${RED}FAIL: venv not found at $AGENT_VENV${NC}"; exit 1
fi
source "$AGENT_VENV/bin/activate"
echo -e "${GREEN}OK $(python --version)${NC}"

# -- [3/5] Plugin discovery --
echo -e "${YELLOW}[3/5] Plugin discovery...${NC}"
if python -c "from importlib.metadata import entry_points; assert any(ep.name == 'openstack' for ep in entry_points(group='waldur_site_agent.backends'))" 2>/dev/null; then
    echo -e "${GREEN}OK openstack backend found${NC}"
else
    echo -e "${RED}FAIL: openstack backend not in entry_points. Run: uv pip install -e $PLUGIN_DIR${NC}"; exit 1
fi

# -- [4/5] Waldur API --
echo -e "${YELLOW}[4/5] Waldur API...${NC}"
echo -e "  WALDUR_API_URL:    $WALDUR_API_URL"
echo -e "  WALDUR_VERIFY_SSL: $WALDUR_VERIFY_SSL"
CURL_OPTS="-sS"
if [ "${WALDUR_VERIFY_SSL,,}" = "false" ]; then
    CURL_OPTS="$CURL_OPTS --insecure"
    echo -e "  curl mode: ${YELLOW}--insecure${NC} (TLS verification disabled)"
elif [ "${WALDUR_VERIFY_SSL,,}" != "true" ] && [ -f "$WALDUR_VERIFY_SSL" ]; then
    CURL_OPTS="$CURL_OPTS --cacert $WALDUR_VERIFY_SSL"
    echo -e "  curl mode: --cacert $WALDUR_VERIFY_SSL"
elif [ "${WALDUR_VERIFY_SSL,,}" = "true" ]; then
    echo -e "  curl mode: system CAs"
else
    echo -e "  ${RED}WARNING: WALDUR_VERIFY_SSL='$WALDUR_VERIFY_SSL' — not true/false and file not found${NC}"
fi
echo -e "  curl opts: $CURL_OPTS"
HTTP_CODE=$(curl $CURL_OPTS -o /dev/null -w "%{http_code}" \
    -H "Authorization: Token ${WALDUR_API_TOKEN}" \
    "${WALDUR_API_URL}/configuration/")
if [ "$HTTP_CODE" = "200" ]; then
    echo -e "${GREEN}OK HTTP $HTTP_CODE${NC}"
else
    echo -e "${RED}FAIL: HTTP $HTTP_CODE — check WALDUR_API_URL / WALDUR_API_TOKEN${NC}"; exit 1
fi

# -- [5/5] Keystone --
echo -e "${YELLOW}[5/5] Keystone...${NC}"
python << 'PYEOF'
import sys, os
from keystoneauth1.identity import v3
from keystoneauth1 import session

verify = os.environ.get("OPENSTACK_VERIFY_SSL", "True")
if verify.lower() == "true": verify = True
elif verify.lower() == "false": verify = False

auth = v3.Password(
    auth_url=os.environ["OPENSTACK_AUTH_URL"],
    username=os.environ["OPENSTACK_USERNAME"],
    password=os.environ["OPENSTACK_PASSWORD"],
    project_name=os.environ["OPENSTACK_PROJECT_NAME"],
    user_domain_name=os.environ["OPENSTACK_USER_DOMAIN_NAME"],
    project_domain_name=os.environ["OPENSTACK_PROJECT_DOMAIN_NAME"],
)
try:
    token = session.Session(auth=auth, verify=verify).get_token()
    print(f"OK token prefix: {token[:8]}...")
except Exception as e:
    print(f"FAIL: {e}", file=sys.stderr); sys.exit(1)
PYEOF
if [ $? -ne 0 ]; then
    echo -e "${RED}Check OpenStack credentials in test.env${NC}"; exit 1
fi
echo -e "${GREEN}OK${NC}"

# -- Load components --
echo ""
echo -e "${YELLOW}Loading components into Waldur...${NC}"
envsubst < "$PLUGIN_DIR/test-config.yaml" > "$PLUGIN_DIR/test-config-final.yaml"
waldur_site_load_components -c "$PLUGIN_DIR/test-config-final.yaml"
echo -e "${GREEN}Done.${NC}"

# -- Next steps --
echo ""
echo -e "${BLUE}========================================${NC}"
echo -e "${BLUE}  All checks passed. Next steps:${NC}"
echo -e "${BLUE}========================================${NC}"
echo ""
echo -e "  ${YELLOW}Launch the agent in event-process mode (real-time via STOMP):${NC}"
echo -e "    ./test-plugin.sh -r"
echo -e "    ${BLUE}or manually:${NC}"
echo -e "    $AGENT_VENV/bin/waldur_site_agent --mode event_process -c $PLUGIN_DIR/test-config-final.yaml"
