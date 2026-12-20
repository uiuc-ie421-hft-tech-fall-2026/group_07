"""MCP tools for fan tuning (SEMESTER-MVP D4). The plans are kept by kvm-hub (thermal_tuning.py), which
sets `hub.thermal`; over stdio, without kvm-hub, the tools say so.

The fan controller runs in the hub's BMC sidecar (services/kvm-bmc) for the one server in
/etc/kvm/bmc.conf. `server` is optional: naming one makes the tool refuse unless the sidecar watches
that server. Each plan records the server it was made for (name, board, serial, system GUID) and is
applied only while the sidecar still reports that hardware.
"""

from ipmi import IpmiError

SERVER = {"type": "string", "maxLength": 64,
          "description": "The server you mean (list_servers). Refused unless the hub's fan controller runs for it; "
                         "without it, the tools act on that server, named in the reply"}


def tool_specs(tool):
    specs = [
        tool("suggest_thermal_tuning", "Suggest a fan tuning change",
             "The fan controller's recent history (per sensor class: hottest reading, target, limit, time over "
             "target; per zone: duty, time at the floor or at 100 %, fan speed) and its rule-based suggestion for "
             "the thermal policy: a lower target for a class that ran at its limit, a target lowered earlier back "
             "towards its default, or a quieter profile when everything sits far below target. Changes nothing. "
             "Explain the suggestion's reasons and warnings to the person in plain words before proposing it. "
             "`machine` is the server the controller runs for; tell the person which one.",
             {"server": SERVER}, required=(), per_target=False),
        tool("propose_thermal_tuning", "Propose a fan tuning change",
             "Put the current suggestion up for an admin's approval on the Hub page, with your explanation as "
             "`note`. Needs fan tuning mode, which an admin turns on. Changes nothing until an admin approves; "
             "then the hub applies it to the thermal policy and checks after a settling window that every sensor "
             "stayed under its limit, putting the previous policy back by itself if a slower-fan change did not. "
             "Never change fan settings any other way to tune them.",
             {"note": {"type": "string", "maxLength": 500,
                       "description": "Why, in a sentence or two, for the person approving"},
              "server": SERVER},
             required=(), per_target=False, idempotent=False),
        tool("validate_thermal_tuning", "Validate a fan tuning suggestion by measurement",
             "Validate the current suggestion by measurement instead of trusting the rules: the suggestion becomes the "
             "change-set of a measurement experiment (boot-to-boot workload runs, baseline against batch) on the server "
             "the controller runs for. The experiment is proposed on the Hub page at once; the plan's own application "
             "approval surfaces only when the baseline is measured, and the change is applied only if an admin approves "
             "it there. When the person records the experiment's decision, the validation ends: validated on keep, "
             "refuted on revert (the rollback is proposed, again approval-gated), inconclusive on inconclusive. This "
             "tool itself changes nothing: every boot, power action and policy change rides the existing approvals.",
             {"workload": {"type": "string", "maxLength": 80,
                           "description": "The benchmark workload (list in the experiment proposal form), e.g. cpu-burn/1"},
              "image": {"type": "string", "maxLength": 80,
                        "description": "The netboot image the bench boots, e.g. alpine-bench"},
              "runs_per_arm": {"type": "integer", "minimum": 1, "maximum": 8,
                               "description": "Runs per arm; more runs separate change from noise (default 2)"},
              "note": {"type": "string", "maxLength": 500,
                       "description": "Why, in a sentence or two, for the people approving"},
              "server": SERVER},
             required=("workload", "image"), per_target=False, idempotent=False),
        tool("apply_thermal_plan", "Apply an approved fan tuning plan",
             "Apply an approved fan tuning plan to the fan controller's thermal policy. Refuses any plan an admin "
             "has not approved on the Hub page, and any plan made for a server other than the one the controller "
             "now runs for.",
             {"plan": {"type": "string", "maxLength": 40}}, required=("plan",), level="full", destructive=True,
             idempotent=False, per_target=False),
    ]
    # Proposing writes a plan on the hub (never to a server), so it is not read-only.
    specs[1]["annotations"]["readOnlyHint"] = False
    specs[2]["annotations"]["readOnlyHint"] = False
    return specs


class ThermalTools:
    """Handlers for the tools above, mixed into server.Hub."""

    def _thermal_tuner(self):
        tuner = getattr(self, "thermal", None)
        if tuner is None:
            raise IpmiError("fan tuning plans are kept by the hub's kvm-hub service; use its /mcp or the hub agent",
                            "unavailable")
        return tuner

    def _thermal_call(self, function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except IpmiError:
            raise
        except Exception as error:  # the tuner's TuningError, as a tool error
            if type(error).__name__ in ("TuningError", "ValueError"):
                raise IpmiError(str(error), "invalid") from error
            raise

    def tool_suggest_thermal_tuning(self, server=None):
        return self._thermal_call(self._thermal_tuner().suggest, "agent", server)

    def tool_propose_thermal_tuning(self, note=None, server=None):
        return self._thermal_call(self._thermal_tuner().propose, "agent", note, server)

    def tool_validate_thermal_tuning(self, workload, image, runs_per_arm=2, note=None, server=None):
        return self._thermal_call(self._thermal_tuner().validate, "agent", workload, image,
                                  runs_per_arm=runs_per_arm, note=note, server=server)

    def tool_apply_thermal_plan(self, plan):
        return self._thermal_call(self._thermal_tuner().apply, plan)
