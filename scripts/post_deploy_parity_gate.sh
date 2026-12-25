#!/usr/bin/env bash
# ============================================================
# Post-Deploy Parity Gate: Critical Surface Verification
# ============================================================
# Runs after deployment to verify critical surfaces are live
# and sampled long tail drift is within acceptable bounds.
# 
# Exit codes:
#   0 = all critical surfaces pass (may proceed)
#   1 = critical surface failure (blocks rollout, must rollback)
#   2 = invalid input or configuration error
# ============================================================

set -euo pipefail

# --- Configuration ---
LANE="${PARITY_GATE_LANE:-active-oahu-tours}"
SITEMAP_PATH="${PARITY_GATE_SITEMAP:-$HOME/work/active-oahu-tours/sitemap.xml}"
SAMPLE_N="${PARITY_GATE_SAMPLE_N:-10}"
SEED="${PARITY_GATE_SEED:-12345}"
GATE_SCRIPT="$HOME/work/deploy-hook-public/scripts/parity_gate.py"

# --- Colors ---
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

info() { printf "${CYAN}%s${NC}\n" "$*"; }
ok()   { printf "${GREEN}✓ %s${NC}\n" "$*"; }
warn() { printf "${YELLOW}⚠ %s${NC}\n" "$*"; }
err()  { printf "${RED}✗ %s${NC}\n" "$*"; }

# --- Pre-flight checks ---
info "=== Post-Deploy Parity Gate ==="
info "Lane: $LANE"
info "Sitemap: $SITEMAP_PATH"
info "Sample: n=$SAMPLE_N, seed=$SEED"

if [ ! -f "$GATE_SCRIPT" ]; then
    err "Gate script not found: $GATE_SCRIPT"
    exit 2
fi

if [ ! -f "$SITEMAP_PATH" ]; then
    err "Sitemap not found: $SITEMAP_PATH"
    exit 2
fi

# --- Run parity gate ---
info "Running parity gate verification..."
echo ""

# Capture output and exit code
GATE_OUTPUT=$(python3 "$GATE_SCRIPT" "$LANE" "$SITEMAP_PATH" "$SAMPLE_N" "$SEED" 2>&1)
GATE_EXIT_CODE=$?

# Print output
echo "$GATE_OUTPUT"

# --- Evaluate result ---
echo ""
if [ $GATE_EXIT_CODE -eq 0 ]; then
    ok "Parity gate PASSED: critical surfaces verified"
    info "Deployment can proceed"
    exit 0
elif [ $GATE_EXIT_CODE -eq 1 ]; then
    err "Parity gate FAILED: critical surface drift detected"
    err "Deployment MUST be blocked or rolled back"
    err "Check deploy-proof JSON for details"
    exit 1
else
    err "Parity gate ERROR: invalid configuration or input"
    err "Check gate script and sitemap"
    exit 2
fi