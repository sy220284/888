#!/usr/bin/env bash
# Producer only: CI resolves and verifies dependencies; consumers only use its artifacts.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
source "$root/tools/dev/toolchain-versions.env"
stage="$(realpath -m "${1:?usage: prepare-artifacts.sh STAGING ARTIFACTS}")"
artifacts="$(realpath -m "${2:?usage: prepare-artifacts.sh STAGING ARTIFACTS}")"
[[ ! -e "$stage" ]] || { echo "Staging directory must not exist" >&2; exit 1; }
mkdir -p "$stage"/{managed,backend/bin,frontend/bin,mcp}
[[ "$(node --version)" == "v$NODE_VERSION" ]]
[[ "$(uv --version | cut -d' ' -f2)" == "$UV_VERSION" ]]
export UV_PYTHON_INSTALL_DIR="$stage/managed" UV_CACHE_DIR="$stage/backend/uv-cache" UV_LINK_MODE=copy
uv python install "$PYTHON_VERSION" --no-bin
pyruntime="$(dirname "$(uv python find --managed-python "$PYTHON_VERSION")")/.."
cp -a "$pyruntime" "$stage/backend/python"
install -m 0755 "$(command -v uv)" "$stage/backend/bin/uv"
install -m 0755 "$(command -v node)" "$stage/frontend/bin/node"
node_license="$(dirname "$(command -v node)")/../LICENSE"
if [[ -f "$node_license" ]]; then cp "$node_license" "$stage/frontend/NODE-LICENSE"; fi
npm install --global --prefix "$stage/frontend/pnpm" --ignore-scripts "pnpm@$PNPM_VERSION"
export PATH="$stage/frontend/bin:$stage/frontend/pnpm/bin:$PATH"
py="$stage/backend/python/bin/python3"
[[ "$("$py" --version)" == "Python $PYTHON_VERSION" ]]
[[ "$(pnpm --version)" == "$PNPM_VERSION" ]]
(cd "$root/backend"; UV_PROJECT_ENVIRONMENT="$stage/backend-venv" uv sync --python "$py" --frozen --extra dev)
(cd "$root/mcp-server"; UV_CACHE_DIR="$stage/mcp/uv-cache" UV_PROJECT_ENVIRONMENT="$stage/mcp-venv" uv sync --python "$py" --frozen)
(cd "$root/frontend"; pnpm install --frozen-lockfile --store-dir "$stage/frontend/pnpm-store")
for component in backend frontend mcp; do
  bash "$root/tools/dev/ai-toolchain.sh" pack --component "$component" --payload "$stage/$component" --artifacts-dir "$artifacts"
done
