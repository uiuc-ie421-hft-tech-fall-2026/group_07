#!/usr/bin/env bash
set -u

VIDEO_DEVICE="${KVM_VIDEO_DEVICE:-/dev/video0}"
FRAME_HEARTBEAT="${KVM_FRAME_HEARTBEAT:-/run/kvm/last_frame}"
FRAME_SNAPSHOT="${KVM_FRAME_SNAPSHOT:-/run/kvm/last_frame.jpg}"
LOG_FILE="${KVM_STREAM_LOG:-/dev/shm/ffmpeg_stream.log}"
RTSP_URL="${KVM_RTSP_PUBLISH_URL:-rtsp://127.0.0.1:${RTSP_PORT:-8554}/${MTX_PATH:-hdmi}}"
VIDEO_ENCODER="${KVM_VIDEO_ENCODER:-libx264}"
audio_device=""
if [[ "${KVM_CAPTURE_MODE:-local}" == webcam ]]; then
    audio_device="${KVM_AUDIO_DEVICE:-}"
fi
# A missing or busy microphone must not make the camera unusable. Retry audio
# when the webcam is reattached, or when the stream is explicitly restarted.
audio_failed=0

case "$RTSP_URL" in
    rtsp://*/*) ;;
    *) echo "KVM_RTSP_PUBLISH_URL must be an rtsp:// URL with a path" >&2; exit 1 ;;
esac

case "$VIDEO_ENCODER" in
    libx264) encoder_args=(-c:v libx264 -preset ultrafast -tune zerolatency) ;;
    h264_v4l2m2m) encoder_args=(-c:v h264_v4l2m2m) ;;
    *) echo "Unsupported video encoder: $VIDEO_ENCODER" >&2; exit 1 ;;
esac
command -v ffmpeg >/dev/null || { echo "ffmpeg is not installed" >&2; exit 1; }
mkdir -p "$(dirname "$FRAME_HEARTBEAT")" "$(dirname "$FRAME_SNAPSHOT")"
rm -f "$FRAME_HEARTBEAT" "$FRAME_SNAPSHOT"

child=""
cleanup() {
    if [[ -n "$child" ]] && kill -0 "$child" 2>/dev/null; then
        kill -TERM "$child" 2>/dev/null || true
        wait "$child" 2>/dev/null || true
    fi
}
trap cleanup EXIT
trap 'exit 0' INT TERM

while true; do
    if [[ ! -c "$VIDEO_DEVICE" ]]; then
        audio_failed=0
        echo "Waiting for capture device $VIDEO_DEVICE"
        sleep 2
        continue
    fi

    # Some HDMI bridges expose DV timings; ordinary USB capture devices do not.
    timeout 1s v4l2-ctl -d "$VIDEO_DEVICE" --set-dv-bt-timings query >/dev/null 2>&1 || true
    audio_input=()
    audio_output=()
    video_queue=()
    if [[ -n "$audio_device" && $audio_failed == 0 ]]; then
        video_queue=(-thread_queue_size 256)
        audio_input=(-thread_queue_size 256 -f alsa -sample_rate "${KVM_AUDIO_SAMPLE_RATE:-16000}" \
            -channels "${KVM_AUDIO_CHANNELS:-2}" -i "$audio_device")
        audio_output=(-map 1:a:0 -c:a libopus -ar 48000 -b:a 48k)
    fi
    if [[ "${KVM_CAPTURE_MODE:-local}" == webcam ]]; then
        rm -f "$FRAME_HEARTBEAT" "$FRAME_SNAPSHOT"
    fi
    echo "Starting capture from $VIDEO_DEVICE to $RTSP_URL"
    if (( ${#audio_input[@]} )); then echo "Including the configured webcam microphone"; fi
    start_time=$(date +%s)
    ffmpeg -nostdin -hide_banner -stats_period 1 "${video_queue[@]}" -f v4l2 \
        -fflags nobuffer -flags low_delay -i "$VIDEO_DEVICE" "${audio_input[@]}" \
        -filter_complex '[0:v]split=2[stream][still];[stream]format=yuv420p[encoded];[still]fps=1[shot]' \
        -map '[encoded]' "${encoder_args[@]}" "${audio_output[@]}" \
        -b:v 2500k -g 30 -bf 0 -rtsp_transport tcp -f rtsp "$RTSP_URL" \
        -map '[shot]' -c:v mjpeg -q:v 5 -f image2 -update 1 -atomic_writing 1 "$FRAME_SNAPSHOT" \
        >"$LOG_FILE" 2>&1 &
    child=$!

    while kill -0 "$child" 2>/dev/null; do
        sleep 1
        if [[ -f "$FRAME_SNAPSHOT" && ( ! -f "$FRAME_HEARTBEAT" || "$FRAME_SNAPSHOT" -nt "$FRAME_HEARTBEAT" ) ]]; then
            touch "$FRAME_HEARTBEAT"
        fi
        if [[ -f "$FRAME_HEARTBEAT" ]]; then
            last_frame=$(stat -c %Y "$FRAME_HEARTBEAT" 2>/dev/null || echo 0)
            if (( $(date +%s) - last_frame > 10 )); then
                echo "Capture stalled; restarting FFmpeg"
                kill -TERM "$child" 2>/dev/null || true
                break
            fi
        elif (( ${#audio_input[@]} && $(date +%s) - start_time > 15 )); then
            echo "Webcam audio/video startup timed out; retrying video alone"
            kill -TERM "$child" 2>/dev/null || true
            break
        fi
    done
    wait "$child" 2>/dev/null || true
    child=""
    if (( ${#audio_input[@]} )) && [[ ! -f "$FRAME_HEARTBEAT" ]]; then
        audio_failed=1
        echo "Webcam microphone did not start; falling back to video only"
    fi
    rm -f "$FRAME_HEARTBEAT"
    echo "Capture stopped; retrying in 2 seconds"
    sleep 2
done
