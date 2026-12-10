#!/usr/bin/env bash
# scripts/release-preflight.sh — Week4 release preflight checks

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
API_DIR="$ROOT/apps/api"
WEB_DIR="$ROOT/apps/web"
MOBILE_WEB_DIR="$ROOT/apps/mobile-web"
PYTHON_BIN="$ROOT/.venv/bin/python"

if [ ! -x "$PYTHON_BIN" ]; then
  echo "ERROR: Python venv not found at $PYTHON_BIN" >&2
  echo "Please run bootstrap first: ./scripts/bootstrap-macos.sh" >&2
  exit 1
fi

if ! command -v npm >/dev/null 2>&1; then
  echo "ERROR: npm not found in PATH" >&2
  exit 1
fi

echo "[preflight] 1/4 backend release guard and core regressions"
cd "$API_DIR"
AUTH_ENABLED=0 "$PYTHON_BIN" -m pytest \
  tests/test_release_audit_guards.py \
  tests/test_auth.py \
  tests/test_project_isolation_endpoints.py \
  tests/test_project_task_app_service.py \
  tests/test_project_faces_endpoints.py \
  tests/test_project_people_endpoints.py \
  tests/test_people_learning_service.py \
  tests/test_runtime_settings_service.py \
  tests/test_prompt_render_and_retry.py \
  tests/test_search_hybrid.py \
  -q

echo "[preflight] 2/4 frontend maturity rendering regressions"
cd "$WEB_DIR"
npm test -- \
  src/components/common/CapabilityMaturityBadge.test.tsx \
  src/components/search/SearchInput.test.tsx \
  src/components/search/SearchResultGrid.groups.test.tsx \
  src/components/tasks/FailedJobsSection.test.tsx \
  src/pages/AIModelsPage.test.tsx \
  src/pages/PeoplePage.test.tsx \
  src/pages/PeopleReviewPage.test.tsx \
  src/pages/SearchPage.test.tsx \
  src/pages/SettingsPage.test.tsx \
  src/pages/TasksPage.test.tsx

echo "[preflight] 3/4 frontend build"
npm run typecheck
npm run build

echo "[preflight] 4/4 mobile frontend build"
cd "$MOBILE_WEB_DIR"
npm run typecheck
npm run build

echo "[preflight] PASS"
