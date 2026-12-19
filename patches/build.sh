#!/usr/bin/env bash
# Rebuild the Baseus bridge from upstream plus the stack fixes.
# Run: bash ~/baseus-stack/build.sh
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d src/.git ]; then
  rm -rf src
  git clone --depth 1 https://github.com/pickeld/baseus-cam-bridge.git src
fi

cd src
git fetch --depth 1 origin pull/2/head:pr2 pull/5/head:pr5 pull/6/head:pr6
git checkout -B stack pr6 >/dev/null 2>&1
git reset --hard pr6 >/dev/null
git clean -fd >/dev/null
git merge --no-edit pr2 >/dev/null 2>&1 || true
python3 ../patches/resolve-handle-drw.py
python3 ../patches/host-map.py
python3 ../patches/video-ack-budget.py
python3 ../patches/ppcs-retry.py
python3 ../patches/heartbeat-unreliable.py
python3 ../patches/app-style-commands.py
python3 ../patches/cmd8-after-frame.py
python3 ../patches/ack-tolerance.py
python3 ../patches/ack-batching.py
python3 ../patches/env-watch.py
python3 ../patches/tests-match-patches.py
python3 ../patches/wake.py
python3 ../patches/cloud_p2p.py
python3 ../patches/tests-recovery.py
python3 -c "import ast; [ast.parse(open(f).read()) for f in ('baseus_bridge/bridge.py','baseus_bridge/cloud.py','baseus_bridge/cloud_p2p.py','baseus_bridge/ppcs.py','baseus_bridge/wake.py')]; print('source parses')"
cd ..

docker compose build
echo "image ready: baseus-cam-bridge:stack"
