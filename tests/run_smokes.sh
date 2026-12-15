#!/usr/bin/env bash
# Run every live smoke against the dev HA devcontainer with 0 SKIP.
# Restarts HA (v052, v054). Needs: HA token in $HA_TOKEN_FILE, the dev fixtures
# (see smoke_v053 / smoke_v043), docker access to $HA_CTR.
#
#   tests/run_smokes.sh            # all smokes
#   tests/run_smokes.sh v056 v055  # only these (v052/v054 run when listed or for "all")
set -u
cd "$(dirname "$0")" || exit 1
HA_CTR=${HA_CTR:-serene_booth}
PY=${PY:-../.venv/bin/python}
export HA_TOKEN=${HA_TOKEN:-$(cat "${HA_TOKEN_FILE:-/tmp/ha_token.txt}")}
export MIN_DISTANCE_ENTITY=${MIN_DISTANCE_ENTITY:-sensor.entity_distance_test_alice_test_bob_test_carol_min_distance}
HASS='ha-venv/bin/(hass|python3 -m homeassistant)'
FAILED=()

hass_pids() { docker exec "$HA_CTR" pgrep -f "$HASS"; }

restart_ha() {
  for _ in 1 2 3 4 5; do
    docker exec "$HA_CTR" pkill -9 -f "$HASS"; sleep 6
    hass_pids >/dev/null || break
  done
  hass_pids >/dev/null && { echo "HA still running"; return 1; }
  docker exec -d "$HA_CTR" bash -c \
    "cd /workspaces/home-assistant-core && /home/vscode/.local/ha-venv/bin/hass -c config > /tmp/ha.log 2>&1"
  wait_up
}

wait_up() {
  for _ in $(seq 1 60); do
    sleep 3
    [ "$(curl -s -m 3 -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $HA_TOKEN" http://localhost:8123/api/)" = 200 ] && return 0
  done
  echo "HA did not come up"; return 1
}

run() {  # name, command... — a SKIP counts as a failure (goal: 0 skipped)
  local name=$1 log rc; shift
  echo "===== $name"
  log=$(mktemp)
  "$@" 2>&1 | tee "$log"; rc=${PIPESTATUS[0]}
  if [ "$rc" -eq 0 ] && ! grep -q SKIP "$log"; then echo "OK   $name"; else echo "FAIL $name"; FAILED+=("$name"); fi
  rm -f "$log"
}

v052() {  # arm with a pending debounce, real restart, check the OLD process's log
  local out since
  out=$(SMOKE_RESTART=1 "$PY" smoke_v052.py 2>&1); echo "$out"
  since=$(sed -n 's/^SMOKE_SINCE=//p' <<<"$out")
  for _ in $(seq 1 40); do sleep 3; hass_pids >/dev/null || break; done
  docker cp "$HA_CTR:/tmp/ha.log" /tmp/ha_v052_oldboot.log
  restart_ha && sleep 10
  SMOKE_PHASE=check SMOKE_SINCE=$since SMOKE_LOG_FILES=/tmp/ha_v052_oldboot.log "$PY" smoke_v052.py
}

v054() { "$PY" smoke_v054.py prime && restart_ha && "$PY" smoke_v054.py verify; }

ALL=(v057 v056 v055 v053 v051 v050 v049 v048 v047 v046 v045 v043 v052 v054)
for s in "${@:-${ALL[@]}}"; do
  case $s in
    v052) run smoke_v052 v052 ;;
    v054) run smoke_v054 v054 ;;
    *) run "smoke_$s" "$PY" "smoke_$s.py" ;;
  esac
done

echo
if [ ${#FAILED[@]} -eq 0 ]; then echo "ALL SMOKES PASSED"; else echo "FAILED: ${FAILED[*]}"; exit 1; fi
