#!/usr/bin/env bash
# Guard: no new hand-rolled retry loops in prismatic/ (gardener-retry-helper).
#
# The shared retry helpers live in prismatic/fleet/db.py (execute_with_retry,
# retry_transient_call) and prismatic/jev/resilience.py (backoff_delay). Every
# new retry need must use them. This script fails when a `for attempt in range`
# retry loop appears in a prismatic/ file outside:
#   - the 12 grandfathered call-site loops (kept as-is by design), and
#   - the two helper homes (exempt by design).
# Test files (test_*.py, */tests/*) are out of scope: the 2026-12-04 census
# counts non-test files only.
#
# Usage: bash scripts/check-no-new-retry-loops.sh
# Exit 0 = pass, 1 = a new hand-rolled loop was found.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

# Grandfathered call-site loops (do not migrate; kept as-is by design).
# Census 2026-12-04: 14 `for attempt in range` loops in prismatic/
# (non-test files) = these 12 + prismatic/fleet/db.py + the migrated gate.
ALLOWLIST=(
  "prismatic/client/interceptor.py"
  "prismatic/fleet/telegram.py"
  "prismatic/network/rate_limiter.py"
  "prismatic/providers/signals/http.py"
  "prismatic/review_factory/replay.py"
  "prismatic/security/credential_rotator.py"
  "prismatic/shipped_plugins/pwp/capabilities/provision_site/cloudflare_client.py"
  "prismatic/shipped_plugins/pwp/capabilities/provision_site/github_client.py"
  "prismatic/shipped_plugins/pwp/capabilities/provision_site/google_client.py"
  "prismatic/shipped_plugins/pwp/capabilities/provision_site/linear_client.py"
  "prismatic/shipped_plugins/pwp/capabilities/provision_site/stripe_client.py"
  "prismatic/shipped_plugins/pwp/capabilities/provision_site/vercel_client.py"
)

# Helper homes: the shared retry machinery itself. Exempt by design.
HELPER_HOMES=(
  "prismatic/fleet/db.py"
  "prismatic/jev/resilience.py"
)

is_exempt() {
  local file="$1"
  local entry
  for entry in "${ALLOWLIST[@]}" "${HELPER_HOMES[@]}"; do
    if [[ "$file" == "$entry" ]]; then
      return 0
    fi
  done
  # Test files are out of the census scope.
  local base
  base="$(basename "$file")"
  if [[ "$base" == test_*.py || "$file" == */tests/* ]]; then
    return 0
  fi
  return 1
}

violations=()
while IFS= read -r match; do
  file="${match%%:*}"
  if ! is_exempt "$file"; then
    violations+=("$match")
  fi
done < <(grep -rn "for attempt in range" prismatic/ --include="*.py" || true)

if (( ${#violations[@]} > 0 )); then
  echo "FAIL: hand-rolled retry loop(s) found outside the allowlist:" >&2
  printf '%s\n' "${violations[@]}" >&2
  echo "Use the shared helpers (prismatic/fleet/db.py retry_transient_call / execute_with_retry, prismatic/jev/resilience.py backoff_delay) instead." >&2
  exit 1
fi

echo "OK: no new hand-rolled retry loops in prismatic/."
