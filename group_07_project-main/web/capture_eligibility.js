// VID02: whether the hub's capture pipeline can be a video source, from evidence alone.
// `hardware.capture_device` is a LOCAL device probe: in remote mode there is no local device
// by design, and in webcam mode the pipeline serves the room camera, never the console. Its
// absence must therefore never read as "no capture". What the states mean:
//   unavailable — nothing configured, invalid configuration, a webcam-only pipeline, or local
//     mode with no device (the one case where the local probe is evidence);
//   fresh / stale — the heartbeat answers for itself;
//   recovering — configured, but no trustworthy heartbeat yet: the pipeline may be starting or
//     silently down, and capture stays selectable because either is possible;
//   unknown — video health has not been read at all.
// Target mapping (which machine the capture is cabled to) is a separate question answered by
// the rack layout, not by this function.
function captureEligibility(video, hardware) {
  if (!video) {
    // No health object at all: the only evidence left is the local probe, and its absence is
    // honestly described as what it is — nothing here suggests any capture exists.
    if (hardware?.capture_device === false)
      return { state: "unavailable", available: false, mode: "local",
               detail: "No video capture device is detected on the hub" };
    return { state: "unknown", available: true, mode: null,
             detail: "Video health has not been read" };
  }
  let mode = video.capture_mode;
  let freshness = video.frame_freshness;
  if (mode === undefined) {
    // A backend older than VID01 carries neither capture_mode nor frame_freshness: the only
    // evidence it ever had was the local probe and the frame age, so read it that way. Newer
    // explicit states are never rewritten here — a configured remote pipeline is healthy
    // without any local device.
    mode = "local";
    freshness = video.ok === true ? "fresh" : typeof video.last_frame_age_s === "number" ? "stale" : "missing";
  } else {
    mode = typeof mode === "string" ? mode : "unknown";
    const modeState = video.capture_mode_state;
    if (mode === "unknown" || modeState === "missing")
      return { state: "unavailable", available: false, mode,
               detail: "No capture pipeline is configured on the hub" };
    if (modeState === "invalid")
      return { state: "unavailable", available: false, mode,
               detail: "The capture pipeline configuration is not a known mode" };
    if (mode === "webcam")
      return { state: "unavailable", available: false, mode,
               detail: "The configured pipeline is the room camera, not server capture" };
  }
  if (freshness === "fresh") return { state: "fresh", available: true, mode, detail: "Capture frames are arriving" };
  if (freshness === "stale") return { state: "stale", available: true, mode, detail: "Capture frames are stale" };
  // The probe is read only when nothing fresher answers first: frames that arrived, even
  // long ago, are stronger evidence of a pipeline than a missing device node is against one.
  if (mode === "local" && hardware?.capture_device === false)
    return { state: "unavailable", available: false, mode,
             detail: "No video capture device is detected on the hub" };
  return { state: "recovering", available: true, mode,
           detail: mode === "remote" ? "The remote capture pipeline has not written a frame"
                                     : "The capture pipeline has not written a frame" };
}

if (typeof module === "object" && module.exports) module.exports = { captureEligibility };
