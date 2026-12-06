#!/usr/bin/env bash
# One-time Pi setup: bare git repo + auto-checkout hook.
# Run from the PC:  ssh student@group2.local 'bash -s' < deploy/pi_bootstrap.sh
set -euo pipefail

BARE="$HOME/trailcam.git"
WORK="$HOME/trailcam"

mkdir -p "$WORK"
if [ ! -d "$BARE" ]; then
  git init --bare -b main "$BARE"
fi

cat > "$BARE/hooks/post-receive" <<'HOOK'
#!/usr/bin/env bash
set -e
WORK="$HOME/trailcam"
git --work-tree="$WORK" --git-dir="$HOME/trailcam.git" checkout -f main
echo "[deploy] checked out to $WORK"
if systemctl list-unit-files trailcam.service >/dev/null 2>&1 && \
   systemctl is-enabled trailcam.service >/dev/null 2>&1; then
  sudo -n systemctl restart trailcam.service && echo "[deploy] trailcam.service restarted" \
    || echo "[deploy] could not restart service (run: sudo systemctl restart trailcam)"
fi
HOOK
chmod +x "$BARE/hooks/post-receive"
echo "Bare repo ready at $BARE, work tree $WORK"
