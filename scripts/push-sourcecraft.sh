#!/usr/bin/env bash
# Push current branch to Sourcecraft (GitHub remains SSOT; run after git push origin).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export PATH="${HOME}/sourcecraft/bin:${PATH}"
BRANCH="$(git branch --show-current)"
if ! git remote get-url sourcecraft >/dev/null 2>&1; then
  git remote add sourcecraft 'https://git.sourcecraft.dev/al-cherepanov/ddx-fitness.git'
fi
git push sourcecraft "HEAD:refs/heads/${BRANCH}"
echo "pushed ${BRANCH} → sourcecraft (al-cherepanov/ddx-fitness)"
