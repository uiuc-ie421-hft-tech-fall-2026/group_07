#pragma once

#include "vendor/mongoose.h"
#include <string>

// /api/thermal-camera/*: relay to the loopback kvm-thermal-camera sidecar (docs/THERMAL-CAMERA.md).
// The router has already checked the session and kept viewers to GET, so POST /snapshot is an
// operator's or admin's; it is audited as `thermal_camera_snapshot` as `user`. Returns true if handled.
bool thermal_camera_handle_http(struct mg_connection *c, struct mg_http_message *hm, const std::string &user);

// Whether the camera is switched on: KVM_THERMAL_CAMERA_CONF (default /etc/kvm/thermal-camera.conf)
// has the line ENABLED=1. Feeds /api/capabilities.thermal_camera.
bool thermal_camera_enabled();
