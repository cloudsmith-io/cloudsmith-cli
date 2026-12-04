set -euo pipefail

index="${DOWNLOAD_DOMAIN}/basic/${ORG}/${REPO}/python/simple/"
cli="$(command -v cloudsmith)"
wrapper_dir="${RUNNER_TEMP}/cloudsmith-index"
mkdir -p "${wrapper_dir}"

# The job environment must not hold these settings: the CLI under test and its
# tests read them. cloudsmith-keyring runs the CLI through this wrapper instead.
if [[ "${RUNNER_OS}" == "Windows" ]]; then
  wrapper="$(cygpath -w "${wrapper_dir}/cloudsmith.cmd")"
  {
    echo "@echo off"
    echo "set \"CLOUDSMITH_API_HOST=https://${API_HOST}\""
    echo "set \"CLOUDSMITH_ORG=${ORG}\""
    echo "set \"CLOUDSMITH_SERVICE_SLUG=${SERVICE_SLUG}\""
    echo "set \"CLOUDSMITH_OIDC_AUDIENCE=${AUDIENCE}\""
    echo "\"$(cygpath -w "${cli}")\" %*"
  } > "${wrapper_dir}/cloudsmith.cmd"
else
  wrapper="${wrapper_dir}/cloudsmith"
  {
    echo "#!/bin/sh"
    echo "export CLOUDSMITH_API_HOST='https://${API_HOST}'"
    echo "export CLOUDSMITH_ORG='${ORG}'"
    echo "export CLOUDSMITH_SERVICE_SLUG='${SERVICE_SLUG}'"
    echo "export CLOUDSMITH_OIDC_AUDIENCE='${AUDIENCE}'"
    echo "exec '${cli}' \"\$@\""
  } > "${wrapper}"
  chmod 700 "${wrapper}"
fi

token="$(
  CLOUDSMITH_API_HOST="https://${API_HOST}" \
    CLOUDSMITH_ORG="${ORG}" \
    CLOUDSMITH_SERVICE_SLUG="${SERVICE_SLUG}" \
    CLOUDSMITH_OIDC_AUDIENCE="${AUDIENCE}" \
    "${cli}" credential-helper generic \
    | python -c 'import json, sys; print(json.load(sys.stdin)["password"])'
)"
echo "::add-mask::${token}"

# keyring is not installed yet, so a token in the URL authenticates this install.
uv tool install keyring --with "${KEYRING_SOURCE}" \
  --default-index "https://token:${token}@${index}"
uv tool dir --bin >> "${GITHUB_PATH}"

{
  echo "CLOUDSMITH_CLI_PATH=${wrapper}"
  echo "UV_DEFAULT_INDEX=https://token@${index}"
  echo "UV_KEYRING_PROVIDER=subprocess"
  echo "PIP_INDEX_URL=https://token@${index}"
  echo "PIP_KEYRING_PROVIDER=subprocess"
} >> "${GITHUB_ENV}"
