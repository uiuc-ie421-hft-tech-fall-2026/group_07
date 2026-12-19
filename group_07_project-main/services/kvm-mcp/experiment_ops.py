"""MCP tools for measurement experiments (the experiment loop, EXP03; design:
plans/EXPERIMENT-LOOP-2026-12-19.md). The runs are driven by kvm-hub (experiment_orchestrator.py),
which sets `hub.experiments`; over stdio, without kvm-hub, the tools say so.

These tools are the experiment's machine-touching steps, and they exist so that each step can be
one approval in the hub's proposal machinery: the digest of the exact call is what a person
approves, and the orchestrator runs the step only after that approval. Both refuse anything the
orchestrator is not waiting to do right now, so calling them directly never runs ahead of an
experiment's approvals.

`experiment_boot` is one composite: it arms the hub's netboot menu with the bench image, points
the server's next boot at the network and power-cycles it into the bench, and the previous
netboot selection is restored once the boot has had its window. One approval covers exactly that
sequence, spelt out in the proposal text.
"""

from ipmi import IpmiError

EXPERIMENT = {"type": "string", "maxLength": 40,
              "description": "The experiment id (x..., from the hub's experiment list)"}
ARM = {"type": "string", "enum": ["baseline", "batch"],
       "description": "The arm the run belongs to"}


def tool_specs(tool):
    return [
        tool("experiment_boot", "Boot an experiment run",
             "Boot the server into the experiment bench for one measurement run: arm the netboot menu "
             "with the experiment's bench image (the menu is hub-wide, so anything else netbooting in "
             "the same window would get it too), point the server's next boot at the network and power "
             "it into the image. The previous netboot selection is restored when the run's report "
             "arrives, when the boot window passes, or when the run is aborted. Refuses unless the "
             "experiment is waiting for exactly this run's boot and a person approved it on the Hub page.",
             {"experiment": EXPERIMENT, "arm": ARM,
              "run": {"type": "integer", "minimum": 1, "maximum": 99,
                      "description": "The run's 1-based index within its arm"}},
             required=("experiment", "arm", "run"), level="control", destructive=True, idempotent=False,
             per_target=False),
        tool("experiment_apply_change", "Record the experiment's change",
             "Record that the experiment's change is in effect, confirmed by the person who approved "
             "this step, and check the machine is still the one the experiment was created on. The "
             "change itself is applied by the person (or by the BIOS/fan-tuning plan machinery, which "
             "asks its own approval); this tool never mutates the server. Refuses unless the experiment "
             "waits for this confirmation and it was approved on the Hub page.",
             {"experiment": EXPERIMENT},
             required=("experiment",), level="control", destructive=True, idempotent=False,
             per_target=False),
    ]


class ExperimentOps:
    """Handlers for the tools above, mixed into server.Hub."""

    def _experiment_orchestrator(self):
        orchestrator = getattr(self, "experiments", None)
        if orchestrator is None:
            raise IpmiError("experiments are driven by the hub's kvm-hub service; use its /mcp or the hub agent",
                            "unavailable")
        return orchestrator

    def _experiment_call(self, function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except IpmiError:
            raise
        except Exception as error:  # the orchestrator's ExperimentError, as a tool error
            if type(error).__name__ in ("ExperimentError", "ValueError"):
                raise IpmiError(str(error), "invalid") from error
            raise

    def tool_experiment_boot(self, experiment, arm, run):
        return self._experiment_call(self._experiment_orchestrator().boot_run, experiment, arm, run)

    def tool_experiment_apply_change(self, experiment):
        return self._experiment_call(self._experiment_orchestrator().apply_change, experiment)
