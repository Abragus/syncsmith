#!/bin/bash

PIPE="/tmp/brightness_pipe"
DEVICE="amdgpu_bl1"
SYS_BRIGHTNESS="/sys/class/backlight/$DEVICE/brightness"

if [ -e "$PIPE" ] && [ ! -p "$PIPE" ]; then
    rm -f "$PIPE"
fi
[ -p "$PIPE" ] || mkfifo "$PIPE"

MAX=$(brightnessctl -d "$DEVICE" max 2>/dev/null || echo 65535)

# 10 steps total (indices 0 to 10), values in PERCENT of MAX.
# Steps 1 and 2 are raised to jump past the panel's low-end deadzones.
# Tweak these numbers if step 1 or 2 still sits inside a deadzone.
PERCENT_CURVE=(0 4 6 10 15 22 31 43 58 77 100)
TOTAL_STEPS=10

# Precompute exact hardware values for each logical step
HW_CURVE=()
for pct in "${PERCENT_CURVE[@]}"; do
    HW_CURVE+=( $(( MAX * pct / 100 )) )
done

set_hw() {
    local val=$1
    if [ -w "$SYS_BRIGHTNESS" ]; then
        echo "$val" > "$SYS_BRIGHTNESS"
    else
        brightnessctl -q -d "$DEVICE" set "$val"
    fi
}

get_hw() {
    if [ -r "$SYS_BRIGHTNESS" ]; then
        cat "$SYS_BRIGHTNESS"
    else
        brightnessctl -d "$DEVICE" get
    fi
}

# Find the closest logical step (0..10) for a given hardware value
hw_to_step() {
    local current=$1
    local best_step=0
    local best_diff=$(( MAX + 1 ))

    for i in "${!HW_CURVE[@]}"; do
        local diff=$(( current - HW_CURVE[i] ))
        (( diff < 0 )) && diff=$(( -diff ))
        if (( diff < best_diff )); then
            best_diff=$diff
            best_step=$i
        fi
    done
    echo "$best_step"
}

show_osd() {
    local step_val=$1
    # Exact 0.0, 0.1, 0.2 ... 1.0
    local level
    level=$(awk -v s="$step_val" -v t="$TOTAL_STEPS" 'BEGIN { printf "%.2f", s / t }')

    gdbus call --session \
        --dest org.gnome.Shell \
        --object-path /org/gnome/Shell/Extensions/SmoothBrightness \
        --method org.gnome.Shell.Extensions.SmoothBrightness.ShowOSD \
        "$level" >/dev/null 2>&1 &
}

animate() {
    local start=$1
    local end=$2
    local dist=$(( end - start ))
    local steps=10   # 10 * 0.015s = 0.15s transition (snappy & smooth)

    if (( dist == 0 )); then
        return
    fi

    for ((i=1; i<=steps; i++)); do
        set_hw $(( start + (dist * i / steps) ))
        sleep 0.015
    done

    set_hw "$end"
}

target_step=$(hw_to_step "$(get_hw)")
anim_pid=""

exec 3<> "$PIPE"

while read -r cmd <&3; do
    if [[ "$cmd" != "up" && "$cmd" != "down" ]]; then
        continue
    fi

    if [[ -n "$anim_pid" ]] && kill -0 "$anim_pid" 2>/dev/null; then
        kill -9 "$anim_pid" 2>/dev/null
        wait "$anim_pid" 2>/dev/null
    else
        target_step=$(hw_to_step "$(get_hw)")
    fi

    if [[ "$cmd" == "up" ]]; then
        (( target_step++ ))
    elif [[ "$cmd" == "down" ]]; then
        (( target_step-- ))
    fi

    (( target_step > TOTAL_STEPS )) && target_step=$TOTAL_STEPS
    (( target_step < 0 )) && target_step=0

    target_hw="${HW_CURVE[$target_step]}"
    show_osd "$target_step"

    current_hw=$(get_hw)
    animate "$current_hw" "$target_hw" &
    anim_pid=$!
done