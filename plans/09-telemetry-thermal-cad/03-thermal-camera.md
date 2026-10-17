# Thermal — USB Thermal Camera on the Pi

## Problem

Independent thermal evidence when BMC sensors are missing, wrong, or you want spatial hotspots (VRMs, one chip on a DIMM).

## Approach

1. Pick a Linux-friendly USB camera (e.g. Seek/FLIR models with community drivers, or UVC thermal if available)
2. On Pi: capture via V4L2/ffmpeg → second MediaMTX path or MJPEG endpoint `/api/thermal/stream`
3. Mount camera physically aimed at open chassis / grille; document FOV
4. Optional: overlay max-temp spot reading if SDK provides radiometric data
5. Correlate with CAD: operator clicks hotspot ≈ slot (manual); later agent suggests

## Constraints

- Pi CPU: keep thermal stream low FPS (1–5)
- Radiometric accuracy is secondary; **relative** hot spots matter for diagnosis

## Acceptance

- Live thermal preview beside HDMI video in dashboard
- Snapshot saved into incident audit bundle
