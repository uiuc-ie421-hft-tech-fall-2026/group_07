# Stretch — Android Emulator + Vendor IR App

## Idea

Some thermal cameras only ship full-featured apps on Android. Path: run an Android emulator on a workstation (or heavy Pi alternative), install the vendor app, and **USB-passthrough** the camera into the emulator to view IR.

## Why stretch / maybe skip on-Pi

- Android emulators are heavy; Pi 4 is a poor host
- USB passthrough into emulator works better on an x86 engineer laptop than on the OOB device
- Prefer native Linux capture (03) for the product path

## If pursued (lab demo)

1. Engineer PC: Android Studio emulator or Genymotion
2. `usbip` or vendor passthrough to attach thermal camera
3. Install vendor APK; screen-share IR view next to KVM UI (or scrape via scrcpy)
4. Document as **side-channel visualization**, not core OOB stack

## Acceptance

- Research spike result: works / blocked / superseded by Linux driver
- Decision recorded in this file’s footer after spike
