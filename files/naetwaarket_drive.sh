#!/usr/bin/env bash
set -euo pipefail

MOUNT_POINT="/home/gustav/drive"
CAD_LOCAL="/home/gustav/Documents/CAD"
SERVER_DEVICE_ID="BBGE3YT-A32RV7F-55ZB6FY-3FV3AM7-TQXAFEN-P7QAQ75-VGCZHPN-LEJTIQZ"
FOLDER_ID="cad"
PIDS=()

cleanup() {
  echo "Shutting down sync and mount services..."
  for pid in "${PIDS[@]}"; do
    if kill -0 "$pid" 2>/dev/null; then
      kill -TERM "$pid" 2>/dev/null || true
    fi
  done
  wait "${PIDS[@]}" 2>/dev/null || true

  if command -v fusermount3 >/dev/null 2>&1; then
    fusermount3 -u "$MOUNT_POINT" 2>/dev/null || true
  elif command -v fusermount >/dev/null 2>&1; then
    fusermount -u "$MOUNT_POINT" 2>/dev/null || true
  fi
}

trap cleanup SIGINT SIGTERM EXIT

# 1. Start and configure Syncthing if available
if command -v syncthing >/dev/null 2>&1; then
  echo "Starting Syncthing..."
  mkdir -p "$CAD_LOCAL"
  syncthing serve --no-browser &
  ST_PID=$!
  PIDS+=("$ST_PID")

  # Wait briefly for Syncthing's local API/config to become ready
  for _ in {1..20}; do
    if syncthing cli show system >/dev/null 2>&1; then
      break
    fi
    sleep 0.5
  done

  # Declaratively ensure server device and CAD folder exist
  if [[ "$SERVER_DEVICE_ID" != "XXXXXXX-"* ]]; then
    syncthing cli config devices add --device-id "$SERVER_DEVICE_ID" --name "drive-server" 2>/dev/null || true
    syncthing cli config folders add --id "$FOLDER_ID" --label "CAD" --path "$CAD_LOCAL" 2>/dev/null || true
    syncthing cli config folders "$FOLDER_ID" devices add --device-id "$SERVER_DEVICE_ID" 2>/dev/null || true
  else
    echo "SERVER_DEVICE_ID not set; skipping Syncthing auto-configuration."
  fi
else
  echo "syncthing not found, skipping."
fi

# 2. Start Rclone mount if available
if command -v rclone >/dev/null 2>&1; then
  echo "Starting Rclone mount at $MOUNT_POINT..."
  mkdir -p "$MOUNT_POINT"

  export RCLONE_CONFIG_MYCLOUD_TYPE="sftp"
  export RCLONE_CONFIG_MYCLOUD_HOST="drive.naetwaarket.se"
  export RCLONE_CONFIG_MYCLOUD_PORT="22222"
  export RCLONE_CONFIG_MYCLOUD_USER="gustav"
  export RCLONE_CONFIG_MYCLOUD_KEY_FILE="/home/gustav/.ssh/id_rsa"
  export RCLONE_CONFIG_MYCLOUD_SHELL_TYPE="unix"

  rclone mount mycloud:/ "$MOUNT_POINT" \
    --vfs-cache-mode full \
    --vfs-cache-max-size 10G \
    --dir-cache-time 5m \
    --exclude "/CAD/**" &
  PIDS+=($!)
else
  echo "rclone not found, skipping."
fi

if [[ ${#PIDS[@]} -eq 0 ]]; then
  echo "Neither syncthing nor rclone is available. Exiting."
  exit 0
fi

wait -n "${PIDS[@]}"