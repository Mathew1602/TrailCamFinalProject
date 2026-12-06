#!/usr/bin/env bash
# One-time Pi setup: make ~/Documents/FinalProject a git repo that accepts pushes
# from the PC and updates its files in place.
# Run from the PC:  ssh student@group2.local "sed '1s/^\xEF\xBB\xBF//' | tr -d '\r' | bash -s" < deploy/pi_bootstrap.sh
# Then on the PC:   git remote add pi student@group2.local:Documents/FinalProject
#                   git push -u pi main
set -euo pipefail

WORK="$HOME/Documents/FinalProject"
mkdir -p "$WORK"
cd "$WORK"
[ -d .git ] || git init -q -b main
git config receive.denyCurrentBranch updateInstead
echo "Pi repo ready at $WORK"
