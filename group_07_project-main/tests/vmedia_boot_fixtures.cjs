// Sanitized browser fixtures transcribed from the MED01 fake-boot responses in
// tests/test_hub_gateway.py.  They use a lab server name and a non-routable
// example share; no production host, address, credential or image is present.
const SERVER = "x9-lab";
const IMAGE = "smb://hub-vmedia.example/rescue.iso";

const emptyDriveBefore = {
  available: true,
  inserted: false,
  device: "CD1",
  image: null,
  image_known: true,
  method: "fake",
};

function bootDevice(persistent = false, efi = false) {
  return { server: SERVER, device: "cdrom", persistent, efi, bmc_reply: "ok" };
}

function mount() {
  return { method: "fake", image: IMAGE, inserted: true };
}

const acceptedOneTimeReset = {
  server: SERVER,
  image: IMAGE,
  power_before: "on",
  media_before: { ...emptyDriveBefore },
  mount: mount(),
  boot_device: bootDevice(false, false),
  power: { server: SERVER, action: "reset", power_before: "on", bmc_reply: "ok" },
};

const powerDispatchUnknown = {
  error: "boot stopped at power_dispatch: power reply lost; the CD boot override was cleared; " +
    "the image remains inserted; it is uncertain whether the power command reached the BMC; " +
    "no second reset was sent; the media was not speculatively ejected",
  step: "power_dispatch",
  phase: "power_dispatch",
  completed: {
    mount: mount(),
    boot_device: bootDevice(false, false),
  },
  rollback: {
    ok: true,
    actions: {
      boot_override: {
        ok: true,
        result: { server: SERVER, device: "none", persistent: false, efi: false, bmc_reply: "ok" },
      },
    },
    media_was_inserted: false,
    media_before: { ...emptyDriveBefore },
    media_decision: "left_inserted_after_uncertain_power",
    media_left_inserted: true,
  },
  outcome: "uncertain",
  power_result: "uncertain",
  action: "reset",
  power_command_reached_bmc: "uncertain",
  second_reset_sent: false,
  second_power_command_sent: false,
  media_left_inserted: true,
  media_speculatively_ejected: false,
  media: { image: IMAGE, left_inserted: true, speculatively_ejected: false },
  reconciliation_steps: [
    "Treat the power command as possibly delivered; do not retry it automatically.",
    "Read the current BMC power state and inspect the host console or video independently.",
    "If the host is resetting or booting the image, leave the virtual CD inserted until the boot no longer needs it.",
    "If independent evidence proves the command never reached the BMC, restore or eject the media deliberately before any new boot attempt.",
    "Check the audit record for exactly one power dispatch before authorizing another power action.",
  ],
};

// MED01's partial rollback: the override clear failed, while the media inserted
// by this attempt was ejected.  The overall restoration state is still failed.
const partialRollbackOverrideFailure = {
  error: "boot stopped at boot_device: boot write failed; clearing the CD boot override failed: " +
    "boot write failed; the image was ejected again",
  step: "boot_device",
  phase: "boot_device",
  completed: { mount: mount() },
  rollback: {
    ok: false,
    actions: {
      boot_override: { ok: false, error: "boot write failed" },
      media: { ok: true, result: { method: "fake", inserted: false, ejected: IMAGE } },
    },
    media_was_inserted: false,
    media_before: { ...emptyDriveBefore },
    media_decision: "ejected_image_inserted_by_boot",
    media_left_inserted: false,
  },
};

// MED01's other partial rollback: the override was cleared but ejecting the
// image failed, so restoration failed with media possibly still inserted.
const restorationFailureMediaLeft = {
  error: "boot stopped at power_state: power state lost before dispatch; the CD boot override was cleared; " +
    "ejecting the image during rollback failed: unmount reply lost (the image may remain inserted)",
  step: "power_state",
  phase: "power_state",
  completed: {
    mount: mount(),
    boot_device: bootDevice(false, false),
  },
  rollback: {
    ok: false,
    actions: {
      boot_override: {
        ok: true,
        result: { server: SERVER, device: "none", persistent: false, efi: false, bmc_reply: "ok" },
      },
      media: { ok: false, error: "unmount reply lost" },
    },
    media_was_inserted: false,
    media_before: { ...emptyDriveBefore },
    media_decision: "eject_failed",
    media_left_inserted: null,
  },
};

module.exports = {
  SERVER,
  IMAGE,
  emptyDriveBefore,
  acceptedOneTimeReset,
  powerDispatchUnknown,
  partialRollbackOverrideFailure,
  restorationFailureMediaLeft,
};
