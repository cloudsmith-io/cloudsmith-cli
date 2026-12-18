set -euo pipefail
# Use the setuptools-scm that pyproject.toml pins for builds.
SPEC=$(python -c '
import tomllib
with open("pyproject.toml", "rb") as f:
    requires = tomllib.load(f)["build-system"]["requires"]
    print(next(r for r in requires if r.startswith("setuptools-scm")))
')
VERSION=$(uvx --from "${SPEC}" setuptools-scm)
test -n "${VERSION}"
echo "version=${VERSION}" >> "$GITHUB_OUTPUT"
