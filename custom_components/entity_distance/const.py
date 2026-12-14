from __future__ import annotations

DOMAIN = "entity_distance"

CONF_ENTITIES = "entities"  # list of entity IDs for group tracking
MAX_GROUP_ENTITIES = 5
CONF_PROXIMITY_ZONE = "proximity_zone"
CONF_DEBOUNCE_S = "debounce_s"
CONF_MAX_ACCURACY_M = "max_accuracy_m"
CONF_MAX_SPEED_KMH = "max_speed_kmh"
CONF_RESYNC_SILENCE_S = "resync_silence_s"
CONF_RESYNC_HOLD_S = "resync_hold_s"
CONF_GRACE_WINDOW_S = "grace_window_s"
CONF_MIN_UPDATES_RELIABLE = "min_updates_reliable"
CONF_UPDATES_WINDOW_S = "updates_window_s"
CONF_REQUIRE_RELIABLE = "require_reliable"
CONF_ZONE_VERY_NEAR_M = "zone_very_near_m"
CONF_ZONE_NEAR_M = "zone_near_m"
CONF_ZONE_MID_M = "zone_mid_m"
CONF_ZONE_FAR_M = "zone_far_m"

DEFAULT_DEBOUNCE_S = 0
DEFAULT_MAX_ACCURACY_M = 300
DEFAULT_MAX_SPEED_KMH = 1000
DEFAULT_RESYNC_SILENCE_S = 600
DEFAULT_RESYNC_HOLD_S = 60
DEFAULT_GRACE_WINDOW_S = 900
DEFAULT_MIN_UPDATES_RELIABLE = 3
DEFAULT_UPDATES_WINDOW_S = 1800
DEFAULT_REQUIRE_RELIABLE = False
DEFAULT_PROXIMITY_ZONE = "very_near"
DEFAULT_ZONE_VERY_NEAR_M = 200
DEFAULT_ZONE_NEAR_M = 1000
DEFAULT_ZONE_MID_M = 5000
DEFAULT_ZONE_FAR_M = 20000

MIN_GRACE_WINDOW_S = 60
MAX_GRACE_WINDOW_S = 3600
MIN_RESYNC_SILENCE_S = 60
MAX_RESYNC_SILENCE_S = 3600
MIN_RESYNC_HOLD_S = 0
MAX_RESYNC_HOLD_S = 300
MAX_DEBOUNCE_S = 60

# Half the 4-accuracy noise budget. The sub-threshold baseline is held (accumulates), so
# one baseline fix is compared against many later fixes: a thinner line lets parked GPS
# noise cross it repeatedly. A real move still crosses it, just one or two fixes later.
STATIONARY_THRESHOLD_FACTOR = 0.5
STATIONARY_THRESHOLD_MIN_M = 15.0
# A sub-threshold move commits stationary only once its baseline is this old and its rate
# is below the walking floor (15 m in 54 s, 1 km/h; or half the threshold if larger), so
# slow motion accumulates instead of reading still.
STATIONARY_CONFIRM_S = 54.0
# A fix from the still partner holds the mover's direction for 3x the interval of the
# crossing that made it the mover, never longer than this; also bounds the hold on a
# sparse mover's sub-5 s burst.
# ponytail: fitted to the 2026-12-12..14 prod replay (one iOS arrival after a 15-min
# silence held a stale approaching for 30+ min uncapped); revisit if sparse trackers starve.
MOVER_HOLD_MAX_S = 180.0

# A distance delta at least this many × the per-tick stationary threshold is an
# unambiguous move — commit approaching/diverging immediately instead of waiting for the
# N=2 hysteresis confirmation (required for a CHANGE of direction, or while no mover is
# known after a restart). Keeps the 0.4.6 indoor-flicker fix (small ±noise flips still
# need 2 consecutive fixes) while letting a real drive latch on the first fix.
# Calibration knob: raise to demand a larger confident move, lower to commit sooner.
CONFIDENT_MOVE_FACTOR = 4.0

# Minimum real-fix interval (seconds) for computing direction / closing speed. Two genuine
# GPS fixes arriving only a second or two apart (rapid-fire trackers, debounce=0) often
# carry a GPS position jump that, divided by the tiny interval, yields an impossible speed
# (observed 510 km/h over a 1.9s pair). The speed/teleport FILTER already ignores sub-5s
# pairs; mirror that floor here so the DISPLAYED direction/speed are not derived from a
# sub-interval the physics can't support. On a too-short interval the tick holds the last
# direction and does NOT advance the baseline, so the interval accumulates until the next
# fix spans a meaningful window.
DIRECTION_MIN_INTERVAL_S = 5.0
# Approach speed below which ETA is unknown (walking-pace GPS jitter, not a real approach).
ETA_MIN_SPEED_KMH = 1.0

# Minimum elapsed seconds between _calc_pair calls to credit zone/proximity buckets.
# Guards against rapid-fire recalculates (real GPS bursts or debounce=0 back-to-back
# events) where near-zero _elapsed_s would silently leak time into today_unaccounted.
MIN_CALC_ELAPSED_S = 0.1

DIRECTION_APPROACHING = "approaching"
DIRECTION_DIVERGING = "diverging"
DIRECTION_STATIONARY = "stationary"
DIRECTIONS = [DIRECTION_APPROACHING, DIRECTION_DIVERGING, DIRECTION_STATIONARY]

BUCKET_VERY_NEAR = "very_near"
BUCKET_NEAR = "near"
BUCKET_MID = "mid"
BUCKET_FAR = "far"
BUCKET_VERY_FAR = "very_far"
BUCKETS = [BUCKET_VERY_NEAR, BUCKET_NEAR, BUCKET_MID, BUCKET_FAR, BUCKET_VERY_FAR]

# Altitude
ALTITUDE_MIN_M = -500.0
ALTITUDE_MAX_M = 15000.0
CONF_ALTITUDE_ALIGNED_THRESHOLD_M = "altitude_aligned_threshold_m"
DEFAULT_ALTITUDE_ALIGNED_THRESHOLD_M = 5.0
MIN_ALTITUDE_ALIGNED_THRESHOLD_M = 0.0
MAX_ALTITUDE_ALIGNED_THRESHOLD_M = 100.0
CONF_MAX_VERTICAL_ACCURACY_M = "max_vertical_accuracy_m"
DEFAULT_MAX_VERTICAL_ACCURACY_M = 0.0  # 0 = disabled (mirrors max_accuracy_m)

# Upper bound on a converted tracker speed (km/h); anything above is treated as garbage.
MAX_TRACKER_SPEED_KMH = 1000.0
