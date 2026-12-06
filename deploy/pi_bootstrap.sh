#!/usr/bin/env bash
# One-time Pi setup: bare git repo + deploy hook.
# Run from the PC:  ssh student@group2.local "sed '1s/^\xEF\xBB\xBF//' | tr -d '\r' | bash -s" < deploy/pi_bootstrap.sh
# After this, `git push pi main` copies ONLY the runtime files (see NEEDED below)
# into ~/Documents/FinalProject. Docs, README and git files stay on the PC.
set -euo pipefail

BARE="$HOME/trailcam.git"
WORK="$HOME/Documents/FinalProject"

mkdir -p "$WORK"
[ -d "$BARE" ] || git init --bare -b main "$BARE"

cat > "$BARE/hooks/post-receive" <<'HOOK'
#!/usr/bin/env bash
set -e
GIT="$HOME/trailcam.git"
WORK="$HOME/Documents/FinalProject"
NEEDED="backend frontend scripts deploy requirements.txt"
paths=""
for p in $NEEDED; do
  git --git-dir="$GIT" cat-file -e "main:$p" 2>/dev/null && paths="$paths $p"
done
mkdir -p "$WORK"
git --git-dir="$GIT" archive main $paths | tar -x -C "$WORK"
echo "[deploy] copied:$paths -> $WORK"
if systemctl is-enabled trailcam.service >/dev/null 2>&1; then
  sudo -n systemctl restart trailcam.service && echo "[deploy] trailcam.service restarted" \
    || echo "[deploy] restart it yourself: sudo systemctl restart trailcam"
fi
HOOK
chmod +x "$BARE/hooks/post-receive"
echo "Bare repo $BARE -> deploys to $WORK"
