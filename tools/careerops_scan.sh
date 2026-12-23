#!/usr/bin/env bash
# careerops_scan.sh — run a career-ops scanner with the sandbox
# egress-proxy env FIXED, so a worker can never run a scan step
# with the broken env again (the user, Dec 22, 2026 — source
# expansion / scanner repair).
#
# Why this exists: on this VM the proxy env vars carry credentials
# in an http:// URL (http://<user>:<pass>@host:3128). career-ops'
# provider HTTP layer (providers/_http.mjs) uses the proxy only
# under CAREER_OPS_TRUST_PROXY_EGRESS=1, and it REFUSES a
# credential-bearing proxy URL over http — so with the trust flag
# set and credentials unstripped, EVERY provider request throws
# ("Proxy URLs containing credentials must use HTTPS..."), and
# without the flag the requests go direct and fail in the sandbox.
# That was the Dec 22, 2026 degradation: scan.mjs failing all 56
# tracked targets and scan-ats-full crawling through retries into
# the 600s bound. The fix was documented in rules.yaml
# (discovery.careerops_env) as prose for the worker to apply by
# hand; workers did not apply it reliably, so it lives here in
# code instead: strip the credentials (the proxy accepts the
# request without them), set the trust flag, cd to the install
# root, and exec the scanner with all arguments passed through.
#
# Usage: careerops_scan.sh <scanner.mjs> [args...]
#   e.g. careerops_scan.sh scan-ats-full.mjs --since 1 --ats greenhouse
#        careerops_scan.sh scan.mjs --since 1
set -euo pipefail

ROOT="${CAREER_OPS_ROOT:-$HOME/workspace/custom-skills/career-ops}"

for v in http_proxy https_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY all_proxy; do
  if [ -n "${!v:-}" ]; then
    export "$v=$(printf %s "${!v}" | sed -E 's#://[^@]*@#://#')"
  fi
done
export CAREER_OPS_TRUST_PROXY_EGRESS=1

cd "$ROOT"
exec node "$@"
