#!/usr/bin/env bash
# Push a commit to development with the release App token; never a force push.
# Usage: PUSH_TOKEN=<installation token> push-development.sh <commit>
set -euo pipefail

commit=${1:?usage: push-development.sh <commit>}
if [ -z "${PUSH_TOKEN:-}" ]; then
  echo "::error::A release App token is required; see CONTRIBUTING.md."
  exit 1
fi

# Reset checkout's Authorization header, including credentials in an included config file.
# Keep the replacement scoped to this command; never persist the App token in Git config.
auth=$(printf 'x-access-token:%s' "${PUSH_TOKEN}" | base64 | tr -d '\n')
echo "::add-mask::${auth}"
key="http.${GITHUB_SERVER_URL:-https://github.com}/.extraheader"
git -c "${key}=" -c "${key}=AUTHORIZATION: basic ${auth}" \
  push --quiet origin "$(git rev-parse "${commit}^{commit}"):refs/heads/development"
