#!/usr/bin/env bash
# Build the Hatch upload for the website: only the built frontend (Hatch mode, no bundled data), site/app.py,
# its requirements and Dockerfile. Never .env, panel data, LSEG files or model_data.json.
# Output: $TMPDIR/_hatch_site.tar.gz (the upload itself is done with the Hatch deploy token).
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
B="$(mktemp -d "${TMPDIR:-/tmp}/site.XXXXXX")"; trap 'rm -rf "$B"' EXIT
OUT="${TMPDIR:-/tmp}/_hatch_site.tar.gz"
(cd "$HERE" && VITE_RUNTIME_DATA=1 VITE_BASE=/ npx vite build --outDir "$B/dist" --emptyOutDir >/dev/null)
cp "$HERE/site/app.py" "$HERE/site/requirements.txt" "$HERE/site/Dockerfile" "$B/"
find "$B" -name '.DS_Store' -delete
# refuse to pack if anything looks like model data or a secret
if find "$B" \( -name 'model_data*' -o -name '.env*' -o -name '*.config.json' \) | grep -q .; then
  echo "refusing: data or secret file in the build"; exit 1
fi
tar czf "$OUT" -C "$B" .
tar tzf "$OUT"; ls -lh "$OUT"
