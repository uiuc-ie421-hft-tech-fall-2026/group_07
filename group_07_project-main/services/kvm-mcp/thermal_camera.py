"""read_thermal_camera: the hub's thermal camera (kvm-thermal-camera, docs/THERMAL-CAMERA.md) for the agent.

Read-only. It asks the camera's loopback sidecar for its latest reading, so it needs no BMC and
changes nothing anywhere. Like every read-level tool it is not written to the audit log; the hosted
agent's conversation records the call.
"""

import base64
import json
import os
import urllib.error
import urllib.request

DEFAULT_URL = "http://127.0.0.1:8005"
MAX_BYTES = 240000


def tool_specs(tool):
    return [
        tool("read_thermal_camera", "Read the thermal camera",
             "The hub's thermal camera, if one is set up: the frame's lowest, highest and mean temperature, the "
             "hottest point (x, y as fractions of the frame), and each named region (for example cpu1, psu) with its "
             "min/max/mean, thresholds and state (ok, warning, critical), plus the regions over a threshold. "
             "Independent of the BMC's sensors. grid=true adds a coarse temperature grid; image=true adds the "
             "false-colour picture. A camera that is not configured answers configured=false.",
             {"grid": {"type": "boolean", "default": False},
              "image": {"type": "boolean", "default": False}},
             required=(), per_target=False),
    ]


class ThermalCameraError(Exception):
    pass


def _get(path, opener=None):
    base = (os.environ.get("KVM_THERMAL_CAMERA_URL") or DEFAULT_URL).rstrip("/")
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(base + path), timeout=5) as response:
            data = response.read(MAX_BYTES + 1)
            kind = response.headers.get("Content-Type", "")
            status = response.status
    except urllib.error.HTTPError as error:
        data, kind, status = error.read(MAX_BYTES + 1), error.headers.get("Content-Type", ""), error.code
    except (urllib.error.URLError, OSError) as error:
        raise ThermalCameraError(f"the thermal camera service is not running ({error})") from None
    if len(data) > MAX_BYTES:
        raise ThermalCameraError("the thermal camera's answer is too large")
    return status, kind, data


def _json_object(data, path):
    """A sidecar JSON object, or a clean error for malformed/non-object JSON."""
    try:
        value = json.loads(data)
    except (TypeError, ValueError, RecursionError):
        raise ThermalCameraError(f"the thermal camera service returned malformed JSON for {path}") from None
    if not isinstance(value, dict):
        raise ThermalCameraError(f"the thermal camera service returned malformed JSON for {path}")
    return value


def read(grid=False, image=False, opener=None):
    """(structured result, extra MCP content items)."""
    try:
        status, _, data = _get("/status", opener)
    except ThermalCameraError as error:
        return {"configured": False, "note": str(error)}, []
    if status != 200:
        detail = f"the thermal camera service answered /status with HTTP {status}"
        return {"configured": False, "error": "http_error", "detail": detail, "note": detail}, []
    try:
        state = _json_object(data, "/status")
    except ThermalCameraError as error:
        return {"configured": False, "error": "malformed_response", "detail": str(error), "note": str(error)}, []
    if not state.get("configured"):
        return {"configured": False, "note": "no thermal camera is set up on this hub (docs/THERMAL-CAMERA.md)"}, []
    try:
        status, _, data = _get("/reading?grid=1" if grid else "/reading", opener)
    except ThermalCameraError as error:
        return {"configured": True, "source": state.get("source"), "error": "service_unavailable",
                "detail": str(error)}, []
    if status != 200:
        try:
            detail = _json_object(data, "/reading")
        except ThermalCameraError:
            detail = {}
        return {"configured": True, "source": state.get("source"), "error": detail.get("error") or f"HTTP {status}",
                "detail": detail.get("detail") or state.get("error")}, []
    try:
        payload = _json_object(data, "/reading")
    except ThermalCameraError as error:
        return {"configured": True, "source": state.get("source"), "error": "malformed_response",
                "detail": str(error)}, []
    result = {"configured": True, "verified_backend": state.get("verified") is not False, **payload}
    regions = result.get("regions", [])
    if isinstance(regions, list):
        for region in regions:
            if isinstance(region, dict):
                region.pop("pixels", None)
    extra = []
    if image:
        try:
            status, kind, data = _get("/frame.png", opener)
        except ThermalCameraError:
            status, kind, data = 0, "", b""
        if status == 200 and kind.startswith("image/png"):
            extra.append({"type": "image", "mimeType": "image/png", "data": base64.b64encode(data).decode()})
    return result, extra


class ThermalCameraTools:
    """The handler, mixed into server.Hub."""

    def tool_read_thermal_camera(self, grid=False, image=False):
        return read(grid=grid, image=image)
