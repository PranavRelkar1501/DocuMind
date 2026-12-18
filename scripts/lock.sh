#!/usr/bin/env bash
# Regenerate the hash-pinned locks from the .in files.
# Every package (transitive ones too) is pinned with hashes, so pip installs
# exactly what was reviewed. The dev lock is constrained to the runtime lock,
# so tests run the same versions the image ships.
# Requires uv: pip install uv. Pass --upgrade to move versions deliberately.
set -euo pipefail
cd "$(dirname "$0")/.."
common=(--python-version 3.12 --python-platform linux --generate-hashes
        --custom-compile-command "scripts/lock.sh" --quiet)
uv pip compile requirements.in -o requirements.txt "${common[@]}" "$@"
uv pip compile requirements-dev.in -o requirements-dev.txt "${common[@]}" "$@"
