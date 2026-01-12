#!/bin/bash
#
# RabbitMQ Management UI Port-Forward Script
# This script manages port-forwarding for RabbitMQ management interface
#
# Usage:
#   ./rabbitmq-management-portforward.sh start   # Start port-forward
#   ./rabbitmq-management-portforward.sh stop    # Stop port-forward
#   ./rabbitmq-management-portforward.sh status  # Check status
#   ./rabbitmq-management-portforward.sh creds   # Show credentials
#

NAMESPACE="waldur-namespace"
SERVICE="waldur-release-rabbitmq"
PORT="15672"
PID_FILE="/tmp/rabbitmq-portforward.pid"

# Colors
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

start_portforward() {
    if [ -f "$PID_FILE" ]; then
        PID=$(cat "$PID_FILE")
        if ps -p "$PID" > /dev/null 2>&1; then
            echo -e "${YELLOW}Port-forward is already running (PID: $PID)${NC}"
            return 0
        else
            echo -e "${YELLOW}Removing stale PID file${NC}"
            rm -f "$PID_FILE"
        fi
    fi

    echo -e "${GREEN}Starting RabbitMQ management UI port-forward...${NC}"
    kubectl port-forward -n "$NAMESPACE" "svc/$SERVICE" "$PORT:$PORT" --address=0.0.0.0 > /dev/null 2>&1 &
    PID=$!
    echo "$PID" > "$PID_FILE"

    sleep 2
    if ps -p "$PID" > /dev/null 2>&1; then
        echo -e "${GREEN}✓ Port-forward started successfully (PID: $PID)${NC}"
        echo -e "${GREEN}✓ Access RabbitMQ Management UI at: http://$(hostname -I | awk '{print $1}'):$PORT${NC}"
        echo -e "${GREEN}✓ Or: http://195.220.87.17:$PORT${NC}"
        echo ""
        show_credentials
    else
        echo -e "${RED}✗ Failed to start port-forward${NC}"
        rm -f "$PID_FILE"
        return 1
    fi
}

stop_portforward() {
    if [ ! -f "$PID_FILE" ]; then
        echo -e "${YELLOW}No port-forward is running${NC}"
        return 0
    fi

    PID=$(cat "$PID_FILE")
    if ps -p "$PID" > /dev/null 2>&1; then
        echo -e "${GREEN}Stopping port-forward (PID: $PID)...${NC}"
        kill "$PID"
        rm -f "$PID_FILE"
        echo -e "${GREEN}✓ Port-forward stopped${NC}"
    else
        echo -e "${YELLOW}Port-forward process not found, cleaning up${NC}"
        rm -f "$PID_FILE"
    fi
}

check_status() {
    if [ ! -f "$PID_FILE" ]; then
        echo -e "${RED}✗ Port-forward is NOT running${NC}"
        return 1
    fi

    PID=$(cat "$PID_FILE")
    if ps -p "$PID" > /dev/null 2>&1; then
        echo -e "${GREEN}✓ Port-forward is running (PID: $PID)${NC}"
        echo -e "${GREEN}  URL: http://195.220.87.17:$PORT${NC}"

        # Test if actually accessible
        if curl -s -o /dev/null -w "%{http_code}" http://localhost:$PORT/ | grep -q "200"; then
            echo -e "${GREEN}  Status: Accessible ✓${NC}"
        else
            echo -e "${YELLOW}  Status: Port-forward running but not accessible${NC}"
        fi
        return 0
    else
        echo -e "${RED}✗ Port-forward is NOT running (stale PID file)${NC}"
        rm -f "$PID_FILE"
        return 1
    fi
}

show_credentials() {
    echo -e "${GREEN}Login Credentials:${NC}"
    echo "  Username: waldur"

    # Try to get password from Kubernetes secret
    if command -v kubectl > /dev/null 2>&1; then
        PASSWORD=$(kubectl get secret "$SERVICE" -n "$NAMESPACE" -o jsonpath='{.data.rabbitmq-password}' 2>/dev/null | base64 -d 2>/dev/null)
        if [ -n "$PASSWORD" ]; then
            echo "  Password: $PASSWORD"
        else
            echo "  Password: waldur (or check secret: kubectl get secret $SERVICE -n $NAMESPACE)"
        fi
    else
        echo "  Password: waldur (default)"
    fi
    echo ""
}

show_usage() {
    echo "Usage: $0 {start|stop|status|creds|restart}"
    echo ""
    echo "Commands:"
    echo "  start   - Start port-forward for RabbitMQ management UI"
    echo "  stop    - Stop port-forward"
    echo "  status  - Check if port-forward is running"
    echo "  creds   - Show login credentials"
    echo "  restart - Restart port-forward"
    echo ""
}

# Main
case "$1" in
    start)
        start_portforward
        ;;
    stop)
        stop_portforward
        ;;
    status)
        check_status
        ;;
    creds)
        show_credentials
        ;;
    restart)
        stop_portforward
        sleep 1
        start_portforward
        ;;
    *)
        show_usage
        exit 1
        ;;
esac
