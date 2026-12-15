# Simulation scripts

Manual/live testing helpers. These talk to a **running** Home Assistant via its
REST API — they are not part of the pytest suite.

## `simulate_movement.py`

Drives the test `device_tracker` entities through movement scenarios so you can
watch Entity Distance sensors react (distance, direction, closing speed, ETA,
proximity, and the grace window).

```sh
export HA_URL=http://localhost:8123
export HA_TOKEN=<long-lived access token>
# optional overrides:
# export SIM_ENTITY_A=device_tracker.test_alice
# export SIM_ENTITY_B=device_tracker.test_bob

python3 scripts/simulate_movement.py walk     # converge on foot
python3 scripts/simulate_movement.py drive    # fast approach then park
python3 scripts/simulate_movement.py flight   # teleport → Max speed check
python3 scripts/simulate_movement.py blip      # brief signal loss → grace hold
python3 scripts/simulate_movement.py all
```

Each step waits ~65 s so the coordinator's 1-minute tick picks up the move.
Coordinates are generic (Dublin area) — no real user data. Re-runnable any time.

**What to watch:**
- `walk` / `drive` → `sensor.<pair>_direction` = `approaching`, distance shrinking,
  `binary_sensor.<pair>_in_proximity` turns on near the end.
- `flight` → the in-flight fix is over Max speed: it is ignored for that device (its last
  accepted fix is used) and the pair stays valid. A fix at the far position is accepted only
  once Max speed x the time since the last accepted fix covers the jump (~1450 km at
  1000 km/h: about 87 min); the re-send 65 s later is still rejected.
- `blip` → while the source is `unavailable`, distance / direction / in_proximity
  should **hold** their last value (grace), not go `unknown`.
