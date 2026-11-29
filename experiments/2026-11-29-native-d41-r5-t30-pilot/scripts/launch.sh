#!/bin/bash
set -euo pipefail
base=/data/marketclash-native/2026-11-29-d41-r5-t30
source_dir="$base/source"
cd "$source_dir"
for repetition in 01 02; do
  run_id="d41-s5-r05-t30-rep${repetition}"
  unit="marketclash-native-${run_id}"
  test ! -e "$base/operator/${run_id}.launched"
  test ! -d "$base/runs/${run_id}"
  mkdir -p "$base/runs/${run_id}"
  systemd-run --unit="$unit" \
    --description="Native CodeClash authorized two-run trial ${run_id}" \
    --property="WorkingDirectory=$source_dir" \
    --property=EnvironmentFile=/opt/marketclash-generalization/credentials.env \
    --property=Restart=no \
    --property="StandardOutput=append:$base/operator/${run_id}.log" \
    --property="StandardError=append:$base/operator/${run_id}.log" \
    --setenv=PYTHONUNBUFFERED=1 --setenv=PYTHONDONTWRITEBYTECODE=1 \
    --setenv=LITELLM_LOCAL_MODEL_COST_MAP=True --setenv=MSWEA_COST_TRACKING=default \
    --setenv="TMPDIR=$base/tmp" \
    "$source_dir/.venv/bin/codeclash" run \
    "experiments/2026-11-29-native-d41-r5-t30-pilot/configs/${run_id}.yaml" \
    --output-dir "$base/runs/${run_id}" --keep-containers
  date -u +%FT%TZ > "$base/operator/${run_id}.launched"
  systemctl show "$unit" --property=ActiveState,SubState,MainPID,ExecMainStartTimestamp --no-pager
 done
