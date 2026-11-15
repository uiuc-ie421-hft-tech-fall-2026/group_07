#!/bin/bash

# --- Configuration ---
LOG_FILE="/dev/shm/ffmpeg_stream.log"
FRAME_HEARTBEAT="${KVM_FRAME_HEARTBEAT:-/run/kvm/last_frame}"
FRAME_SNAPSHOT="${KVM_FRAME_SNAPSHOT:-/run/kvm/last_frame.jpg}"
mkdir -p "$(dirname "$FRAME_HEARTBEAT")"
mkdir -p "$(dirname "$FRAME_SNAPSHOT")"
rm -f "$FRAME_HEARTBEAT"
rm -f "$FRAME_SNAPSHOT"
RTSP_URL="rtsp://127.0.0.1:$RTSP_PORT/$MTX_PATH"

run_ffmpeg() {
    ffmpeg -f v4l2 \
        -fflags nobuffer -flags low_delay \
        -strict experimental \
        -input_format uyvy422 \
        -i /dev/video0 \
        -filter_complex '[0:v]split=2[stream][still];[still]fps=1[shot]' \
        -map '[stream]' -c:v h264_v4l2m2m -b:v 4000k -g 15 -bf 0 \
        -rtsp_transport tcp -f rtsp "$RTSP_URL" \
        -map '[shot]' -c:v mjpeg -q:v 5 -f image2 \
        -update 1 -atomic_writing 1 "$FRAME_SNAPSHOT"
}

cleanup() {
    echo "[Stream Loop] Exiting..."
    if [ -n "$FFMPEG_PID" ]; then
        kill -9 $FFMPEG_PID 2>/dev/null
    fi
}
trap cleanup EXIT INT TERM

echo "--- [Stream Loop] v4: Internal Retry ---"

# 1. CLEANUP
if command -v fuser >/dev/null 2>&1; then
    fuser -k -9 /dev/video0 >/dev/null 2>&1
fi

# 2. SIGNAL WAIT
while true; do
    if timeout 0.5s v4l2-ctl --set-dv-bt-timings query > /dev/null 2>&1; then
        echo "[Stream Loop] Signal Detected!"
        break
    else
        sleep 0.2
    fi
done

# 3. ROBUST STARTUP LOOP (The Fix)
# We loop here until FFmpeg successfully starts. 
# This prevents the script from crashing and waiting for MediaMTX to restart it.
while true; do
    echo "" > $LOG_FILE
    echo "[Stream Loop] Launching FFmpeg..."
    run_ffmpeg > "$LOG_FILE" 2>&1 &
    FFMPEG_PID=$!

    # Wait 0.3s to see if it crashes immediately (Device Busy)
    sleep 0.3

    if kill -0 $FFMPEG_PID 2>/dev/null; then
        echo "[Stream Loop] FFmpeg started successfully!"
        break # Exit the startup loop and go to watchdog
    else
        echo "[Stream Loop] Startup Failed (Device Busy?). Retrying immediately..."
        
        # Force clear the device again
        if command -v fuser >/dev/null 2>&1; then
             fuser -k -9 /dev/video0 >/dev/null 2>&1
        fi
        
        # Apply timings again just in case
        v4l2-ctl --set-dv-bt-timings query > /dev/null 2>&1
        
        sleep 0.2
        # Loop continues -> fast retry
    fi
done

# 4. TURBO WATCHDOG LOOP
last_frame=0
stalls=0

while kill -0 $FFMPEG_PID 2>/dev/null; do
    sleep 0.25
    
    curr_frame=$(tail -n 10 $LOG_FILE | grep -o 'frame=[ ]*[0-9]*' | tail -n 1 | awk -F= '{print $2}' | tr -d ' ')
    if [ -z "$curr_frame" ]; then curr_frame=0; fi
    
    # If frames are stuck > 1.5s
    if [ "$curr_frame" -eq "$last_frame" ] && [ "$curr_frame" -gt 0 ]; then
        ((stalls++))
        if [ $stalls -ge 6 ]; then
            echo "[Stream Loop] FROZEN. Restarting..."
            kill -9 $FFMPEG_PID
            break
        fi
    else
        stalls=0
        if [ "$curr_frame" -gt "$last_frame" ]; then
            touch "$FRAME_HEARTBEAT"
        fi
        last_frame=$curr_frame
        # Log rotation
        if [ $(stat -c%s $LOG_FILE) -gt 1000000 ]; then
             > $LOG_FILE
        fi
    fi
done

exit 0
