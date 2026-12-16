#!/usr/bin/env bash
# Copyright 2026 Cloudsmith Ltd
set -euo pipefail

# Fail when the Cloudsmith scan of a platform image finds a fixable critical or high vulnerability.
# Usage: check-image-scan.sh <owner/repo> <image:tag>
repo="$1"
image="$2"
deadline=$((SECONDS + ${SCAN_TIMEOUT_SECONDS:-900}))
scan="$(mktemp)"
failed=0

digests="$(docker buildx imagetools inspect "${image}" --raw \
  | jq -r '.manifests[] | select(.platform.os == "linux") | .digest')"
test -n "${digests}"

for digest in ${digests}; do
  query="format:docker AND name:^cloudsmith-cli$ AND version:^${digest#sha256:}$"
  # Cloudsmith syncs and scans each pushed image in the background.
  until slug="$(cloudsmith ls packages "${repo}" -q "${query}" -F json | jq -r '.data[0].slug_perm // empty')" \
    && [ -n "${slug}" ] \
    && cloudsmith vulnerabilities "${repo}/${slug}" --severity critical,high --fixable -F json \
      > "${scan}" 2>/dev/null \
    && jq -e '.data.scans | type == "array" and length > 0' "${scan}" >/dev/null; do
    if [ "${SECONDS}" -ge "${deadline}" ]; then
      echo "FAIL: Cloudsmith has no scan result for ${digest}"
      exit 1
    fi
    sleep 30
  done
  findings="$(jq -r '.data.scans[].results[]
    | "  \(.severity) \(.vulnerability_id) \(.package_name) \(.affected_version.raw_version) -> \(.fixed_version.raw_version)"' \
    "${scan}")"
  if [ -n "${findings}" ]; then
    echo "FAIL: ${digest} has fixable critical or high vulnerabilities:"
    echo "${findings}"
    failed=1
  else
    echo "OK: ${digest} has no fixable critical or high vulnerabilities"
  fi
done
exit "${failed}"
