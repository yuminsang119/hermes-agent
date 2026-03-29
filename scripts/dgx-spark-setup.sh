#!/bin/bash
# ============================================================================
# Hermes Agent — DGX Spark 2-Node Stack Setup
# ============================================================================
#
# DGX Spark #1 (INFERENCE): vLLM + Ollama model serving
# DGX Spark #2 (AGENT):     Hermes Agent + Gateway + Cron
#
# Usage:
#   # On Spark #1 (inference server):
#   bash dgx-spark-setup.sh inference
#
#   # On Spark #2 (agent server):
#   bash dgx-spark-setup.sh agent --inference-host 192.168.x.10
#
#   # Single node (both roles):
#   bash dgx-spark-setup.sh all
#
# ============================================================================

set -e

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
CYAN='\033[0;36m'
NC='\033[0m'
BOLD='\033[1m'

# Defaults
ROLE=""
INFERENCE_HOST="localhost"
VLLM_PORT=8000
OLLAMA_PORT=11434
VLLM_MODEL="NousResearch/Hermes-3-Llama-3.1-70B"
OLLAMA_MODEL="hermes3:8b"
HERMES_HOME="$HOME/.hermes"

# ============================================================================
# Argument parsing
# ============================================================================

print_usage() {
    echo "Usage: $0 <role> [OPTIONS]"
    echo ""
    echo "Roles:"
    echo "  inference   Set up as inference server (vLLM + Ollama)"
    echo "  agent       Set up as agent server (Hermes Agent)"
    echo "  all         Set up both on a single node"
    echo ""
    echo "Options:"
    echo "  --inference-host HOST   IP of inference server (default: localhost)"
    echo "  --vllm-port PORT        vLLM port (default: 8000)"
    echo "  --vllm-model MODEL      vLLM model (default: $VLLM_MODEL)"
    echo "  --ollama-model MODEL    Ollama model (default: $OLLAMA_MODEL)"
    echo "  -h, --help              Show this help"
}

if [[ $# -lt 1 ]]; then
    print_usage
    exit 1
fi

ROLE="$1"
shift

while [[ $# -gt 0 ]]; do
    case $1 in
        --inference-host) INFERENCE_HOST="$2"; shift 2 ;;
        --vllm-port)      VLLM_PORT="$2"; shift 2 ;;
        --vllm-model)     VLLM_MODEL="$2"; shift 2 ;;
        --ollama-model)   OLLAMA_MODEL="$2"; shift 2 ;;
        -h|--help)        print_usage; exit 0 ;;
        *) echo -e "${RED}Unknown option: $1${NC}"; print_usage; exit 1 ;;
    esac
done

if [[ "$ROLE" != "inference" && "$ROLE" != "agent" && "$ROLE" != "all" ]]; then
    echo -e "${RED}Invalid role: $ROLE${NC}"
    print_usage
    exit 1
fi

# ============================================================================
# Common utilities
# ============================================================================

log_step() { echo -e "\n${CYAN}${BOLD}[$1]${NC} $2"; }
log_ok()   { echo -e "  ${GREEN}✓${NC} $1"; }
log_warn() { echo -e "  ${YELLOW}!${NC} $1"; }
log_err()  { echo -e "  ${RED}✗${NC} $1"; }

check_dgx_spark() {
    log_step "CHECK" "Verifying DGX Spark environment"

    if command -v nvidia-smi &>/dev/null; then
        GPU_INFO=$(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null || true)
        if [[ -n "$GPU_INFO" ]]; then
            log_ok "GPU detected: $GPU_INFO"
        else
            log_warn "nvidia-smi found but no GPU info — continuing anyway"
        fi
    else
        log_warn "nvidia-smi not found — GPU features may not work"
    fi

    # Check available memory
    TOTAL_MEM_GB=$(free -g 2>/dev/null | awk '/^Mem:/{print $2}' || echo "?")
    log_ok "System memory: ${TOTAL_MEM_GB}GB"

    # Check disk
    DISK_AVAIL=$(df -h "$HOME" 2>/dev/null | awk 'NR==2{print $4}' || echo "?")
    log_ok "Disk available: $DISK_AVAIL"
}

install_uv() {
    if command -v uv &>/dev/null; then
        log_ok "uv already installed: $(uv --version)"
        return
    fi
    log_step "INSTALL" "Installing uv package manager"
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"
    log_ok "uv installed: $(uv --version)"
}

# ============================================================================
# INFERENCE SERVER SETUP (Spark #1)
# ============================================================================

setup_inference() {
    log_step "INFERENCE" "Setting up inference server"

    install_uv

    # --- Ollama ---
    log_step "OLLAMA" "Installing Ollama"
    if command -v ollama &>/dev/null; then
        log_ok "Ollama already installed"
    else
        curl -fsSL https://ollama.com/install.sh | sh
        log_ok "Ollama installed"
    fi

    # Start Ollama if not running
    if ! pgrep -x ollama &>/dev/null; then
        log_step "OLLAMA" "Starting Ollama service"
        # Set listen address to all interfaces for remote access
        OLLAMA_HOST=0.0.0.0 ollama serve &>/dev/null &
        sleep 3
        log_ok "Ollama started on :$OLLAMA_PORT"
    else
        log_ok "Ollama already running"
    fi

    # Pull model
    log_step "OLLAMA" "Pulling model: $OLLAMA_MODEL"
    ollama pull "$OLLAMA_MODEL"
    log_ok "Model ready: $OLLAMA_MODEL"

    # --- vLLM ---
    log_step "VLLM" "Installing vLLM"
    if ! command -v python3.11 &>/dev/null; then
        uv python install 3.11
    fi

    VLLM_VENV="$HOME/.hermes-inference/vllm-venv"
    mkdir -p "$HOME/.hermes-inference"

    if [[ ! -d "$VLLM_VENV" ]]; then
        uv venv "$VLLM_VENV" --python 3.11
    fi
    source "$VLLM_VENV/bin/activate"
    uv pip install vllm
    log_ok "vLLM installed"

    # --- systemd services ---
    log_step "SERVICES" "Creating systemd services"

    # Ollama systemd override for 0.0.0.0 binding
    sudo mkdir -p /etc/systemd/system/ollama.service.d
    cat <<'OLLAMA_OVERRIDE' | sudo tee /etc/systemd/system/ollama.service.d/override.conf >/dev/null
[Service]
Environment="OLLAMA_HOST=0.0.0.0"
OLLAMA_OVERRIDE
    log_ok "Ollama configured to listen on all interfaces"

    # vLLM systemd service
    cat <<VLLM_SERVICE | sudo tee /etc/systemd/system/hermes-vllm.service >/dev/null
[Unit]
Description=Hermes vLLM Inference Server
After=network.target

[Service]
Type=simple
User=$USER
ExecStart=$VLLM_VENV/bin/python -m vllm.entrypoints.openai.api_server \\
    --model $VLLM_MODEL \\
    --port $VLLM_PORT \\
    --host 0.0.0.0 \\
    --tensor-parallel-size 1 \\
    --max-model-len 8192 \\
    --gpu-memory-utilization 0.85
Restart=on-failure
RestartSec=10
Environment="HF_HOME=$HOME/.cache/huggingface"
Environment="CUDA_VISIBLE_DEVICES=0"

[Install]
WantedBy=multi-user.target
VLLM_SERVICE
    log_ok "hermes-vllm.service created"

    sudo systemctl daemon-reload
    sudo systemctl enable ollama hermes-vllm
    log_ok "Services enabled on boot"

    deactivate 2>/dev/null || true

    # --- Health check script ---
    cat <<'HEALTH' > "$HOME/.hermes-inference/health-check.sh"
#!/bin/bash
echo "=== Inference Server Health ==="
echo ""

echo "Ollama (:11434):"
if curl -sf http://localhost:11434/api/tags >/dev/null 2>&1; then
    MODELS=$(curl -sf http://localhost:11434/api/tags | python3 -c "import sys,json; [print(f'  - {m[\"name\"]}') for m in json.load(sys.stdin).get('models',[])]" 2>/dev/null)
    echo "  Status: UP"
    echo "$MODELS"
else
    echo "  Status: DOWN"
fi

echo ""
echo "vLLM (:8000):"
if curl -sf http://localhost:8000/v1/models >/dev/null 2>&1; then
    MODEL=$(curl -sf http://localhost:8000/v1/models | python3 -c "import sys,json; [print(f'  - {m[\"id\"]}') for m in json.load(sys.stdin).get('data',[])]" 2>/dev/null)
    echo "  Status: UP"
    echo "$MODEL"
else
    echo "  Status: DOWN"
fi
HEALTH
    chmod +x "$HOME/.hermes-inference/health-check.sh"
    log_ok "Health check: ~/.hermes-inference/health-check.sh"

    echo ""
    echo -e "${GREEN}${BOLD}=== Inference Server Ready ===${NC}"
    echo ""
    echo "  Start services:"
    echo "    sudo systemctl start ollama hermes-vllm"
    echo ""
    echo "  Check health:"
    echo "    bash ~/.hermes-inference/health-check.sh"
    echo ""
    echo "  Endpoints:"
    echo "    vLLM:   http://$(hostname -I | awk '{print $1}'):$VLLM_PORT/v1"
    echo "    Ollama: http://$(hostname -I | awk '{print $1}'):$OLLAMA_PORT"
    echo ""
    echo "  Note: Run this on Spark #2 next:"
    echo "    bash dgx-spark-setup.sh agent --inference-host $(hostname -I | awk '{print $1}')"
}

# ============================================================================
# AGENT SERVER SETUP (Spark #2)
# ============================================================================

setup_agent() {
    log_step "AGENT" "Setting up Hermes Agent server"

    # Install Hermes Agent
    log_step "HERMES" "Installing Hermes Agent"
    if [[ -d "$HERMES_HOME/hermes-agent" ]]; then
        log_ok "Hermes Agent already cloned — pulling latest"
        cd "$HERMES_HOME/hermes-agent" && git pull origin main
    else
        curl -fsSL https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh | bash -s -- --skip-setup
    fi

    log_ok "Hermes Agent installed"

    # Configure to point at inference server
    log_step "CONFIG" "Configuring model endpoints"

    mkdir -p "$HERMES_HOME"

    # Write .env with inference server endpoints
    ENV_FILE="$HERMES_HOME/.env"
    if [[ -f "$ENV_FILE" ]]; then
        # Append if not already present
        if ! grep -q "VLLM_BASE_URL" "$ENV_FILE" 2>/dev/null; then
            cat <<ENV_APPEND >> "$ENV_FILE"

# === DGX Spark Inference Server ===
VLLM_BASE_URL=http://${INFERENCE_HOST}:${VLLM_PORT}/v1
OLLAMA_BASE_URL=http://${INFERENCE_HOST}:${OLLAMA_PORT}
ENV_APPEND
            log_ok "Inference endpoints added to .env"
        else
            log_warn "Inference endpoints already in .env — skipping"
        fi
    else
        cat <<ENV_NEW > "$ENV_FILE"
# === DGX Spark Inference Server ===
VLLM_BASE_URL=http://${INFERENCE_HOST}:${VLLM_PORT}/v1
OLLAMA_BASE_URL=http://${INFERENCE_HOST}:${OLLAMA_PORT}
ENV_NEW
        log_ok "Created .env with inference endpoints"
    fi

    # Hermes gateway systemd service
    log_step "SERVICES" "Creating Hermes gateway service"

    HERMES_BIN=$(command -v hermes 2>/dev/null || echo "$HERMES_HOME/hermes-agent/hermes")
    HERMES_VENV="$HERMES_HOME/hermes-agent/venv"

    cat <<GATEWAY_SERVICE | sudo tee /etc/systemd/system/hermes-gateway.service >/dev/null
[Unit]
Description=Hermes Agent Gateway (Telegram, Discord, etc.)
After=network.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$HERMES_HOME/hermes-agent
ExecStart=${HERMES_VENV}/bin/python -m hermes_cli.main gateway start
Restart=on-failure
RestartSec=5
Environment="HERMES_HOME=$HERMES_HOME"
Environment="PATH=${HERMES_VENV}/bin:/usr/local/bin:/usr/bin:/bin"
EnvironmentFile=$HERMES_HOME/.env

[Install]
WantedBy=multi-user.target
GATEWAY_SERVICE
    log_ok "hermes-gateway.service created"

    sudo systemctl daemon-reload
    sudo systemctl enable hermes-gateway
    log_ok "Gateway service enabled on boot"

    # Connection test script
    cat <<CONNTEST > "$HERMES_HOME/test-inference.sh"
#!/bin/bash
echo "=== Testing Inference Server Connection ==="
echo ""
echo "vLLM (${INFERENCE_HOST}:${VLLM_PORT}):"
if curl -sf --connect-timeout 5 "http://${INFERENCE_HOST}:${VLLM_PORT}/v1/models" >/dev/null 2>&1; then
    echo "  Status: CONNECTED"
    curl -sf "http://${INFERENCE_HOST}:${VLLM_PORT}/v1/models" | python3 -c "import sys,json; [print(f'  Model: {m[\"id\"]}') for m in json.load(sys.stdin).get('data',[])]" 2>/dev/null
else
    echo "  Status: UNREACHABLE"
fi

echo ""
echo "Ollama (${INFERENCE_HOST}:${OLLAMA_PORT}):"
if curl -sf --connect-timeout 5 "http://${INFERENCE_HOST}:${OLLAMA_PORT}/api/tags" >/dev/null 2>&1; then
    echo "  Status: CONNECTED"
    curl -sf "http://${INFERENCE_HOST}:${OLLAMA_PORT}/api/tags" | python3 -c "import sys,json; [print(f'  Model: {m[\"name\"]}') for m in json.load(sys.stdin).get('models',[])]" 2>/dev/null
else
    echo "  Status: UNREACHABLE"
fi
CONNTEST
    chmod +x "$HERMES_HOME/test-inference.sh"
    log_ok "Connection test: ~/.hermes/test-inference.sh"

    echo ""
    echo -e "${GREEN}${BOLD}=== Agent Server Ready ===${NC}"
    echo ""
    echo "  1. Configure your API keys & platforms:"
    echo "     hermes setup"
    echo ""
    echo "  2. Set local model as default:"
    echo "     hermes model"
    echo "     → Choose 'openai-compatible'"
    echo "     → Base URL: http://${INFERENCE_HOST}:${VLLM_PORT}/v1"
    echo ""
    echo "  3. Test inference connection:"
    echo "     bash ~/.hermes/test-inference.sh"
    echo ""
    echo "  4. Start chatting:"
    echo "     hermes"
    echo ""
    echo "  5. Start gateway (or use systemd):"
    echo "     hermes gateway start"
    echo "     # or: sudo systemctl start hermes-gateway"
}

# ============================================================================
# Main
# ============================================================================

echo -e "${CYAN}${BOLD}"
echo "  ╔═══════════════════════════════════════════════╗"
echo "  ║   Hermes Agent — DGX Spark Stack Setup        ║"
echo "  ╚═══════════════════════════════════════════════╝"
echo -e "${NC}"
echo "  Role: $ROLE"
if [[ "$ROLE" == "agent" || "$ROLE" == "all" ]]; then
    echo "  Inference host: $INFERENCE_HOST"
fi
echo ""

check_dgx_spark

case "$ROLE" in
    inference)
        setup_inference
        ;;
    agent)
        setup_agent
        ;;
    all)
        INFERENCE_HOST="localhost"
        setup_inference
        setup_agent
        ;;
esac

echo ""
echo -e "${GREEN}${BOLD}Done!${NC}"
