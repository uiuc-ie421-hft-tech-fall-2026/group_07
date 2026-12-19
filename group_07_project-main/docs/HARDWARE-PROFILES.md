# Power supplies and hardware profiles

The Servers page shows, for each server, how many power supplies the evidence positively detects,
how many a reviewer says are intended, how many bays the chassis has, and the state of each supply:

    Power supplies: 1 of 2 intended detected in 2 bays · 1 OK, 1 not detected
    Power supplies: 2 of 2 intended detected in 2 bays · 1 fault, 1 OK
    Power supplies: 1 detected in 2 bays (intent unknown) · 1 OK

A live supply fault always comes first. Separately, a reviewed intended count that cannot be
satisfied or verified puts the server in attention. It then shows in the Servers page's attention
list, in the hub monitor's notifications (`fleet-servers.json`) and in the agent's fleet summary.
The bar under the server counts adds a fleet line, for example "1 server with a power supply fault"
or "1 server with unverified power supply redundancy".

## The three PSU counts are different facts

INV06 separates facts that used to share one ambiguous "expected" number:

| Fact | Nullable shape | Meaning | Sources |
|---|---|---|---|
| physical bay count | `bay_count` / `expectation.bay_count`; profile field `psu_expected` | how many PSU bays the chassis physically has | an admin or confirmed guess, a Redfish BMC that lists empty bays, SMBIOS inventory, then an unconfirmed AI guess |
| reviewed desired count | `expected` / `expectation.desired_count`; profile field `psu_desired` | how many supplies are **meant** to be installed | only a person's reviewed answer or confirmation; never chassis capacity and never an AI inference |
| observed installed count | `installed` (same value as legacy `detected`) and `installed_exact` | `installed` is the positive lower bound; `installed_exact` is null unless bay coverage, presence and numbering are complete enough for an exact count | live IPMI/Redfish rows merged with dated SMBIOS inventory |

The legacy profile field name `psu_expected` remains for API compatibility, but it now explicitly
means **power supply bays**. The new `psu_desired` field is the operating intent. Both may be null.
An edit that makes `psu_desired` greater than the known bay count is rejected before the profile is
saved. An unconfirmed AI bay guess does not block a reviewed intent by itself, but confirming the
guess is rejected while it would conflict. Hardware evidence observed later is preserved as
conflicting evidence rather than rewritten.

Per-supply rows keep independent nullable fields:

- `bay`: the one-based bay number when the sensor or inventory row identifies it, else null;
- `presence`: true, false or null — detection/absence evidence, independent of health;
- `health`: `ok`, `fault`, `warning`, `unknown` or null — the supply's health, independent of
  whether presence is known;
- `status`: the backwards-compatible combined display status derived from those fields.

Numbering is never guessed. An unnumbered sensor is not merged into a numbered SMBIOS bay, duplicate
or out-of-range bay numbers set `numbering_conflict`, and `numbering_issues` says why. When numbering
or presence is uncertain, `installed_exact` is null and redundancy is **unverified**, not silently
counted as present or absent. When live evidence explicitly says a supply is absent, dated SMBIOS
presence evidence is kept beside it but cannot erase the live absence; SMBIOS presence fills in
only when the live row cannot say present or absent at all.

## Expectation, presence and severity

`redundancy` is a summary state, not a replacement for the underlying rows:

| Scenario | `redundancy` | Page severity | Example |
|---|---|---|---|
| desired count null | `unknown` | no redundancy attention | intent has not been reviewed |
| desired 1, one supply positively detected, two physical bays | `satisfied` | none | intentional single supply; the extra bay is not a lost-redundancy finding |
| desired 2, one positively detected, second bay explicitly absent and coverage exact | `lost` | warning | missing required second supply |
| desired 2, one positively detected, second bay has no evidence or numbering is ambiguous | `unverified` | warning | cannot prove the required second supply is installed |
| any live failure/input-lost evidence | `fault` | fault | live faults take precedence over SMBIOS/profile facts |
| any live predictive/configuration warning and no fault | `degraded` | warning | degraded supply health |

A faulted or warned supply still counts in the positive **installed** lower bound when the evidence
shows it is physically there; its health remains separate. Thus "two installed, one faulted" is a
failed-supply finding, not a false missing-supply count. Conversely, `installed_exact` null is honest
uncertainty, not zero.

Redfish slot membership is physical bay evidence only when the BMC lists empty slots (`State:
Absent`). It is never operating intent. SMBIOS supply rows likewise provide bay presence, model and
capacity evidence, not intent. With no reviewed desired count, the summary says `intent unknown` and
never invents one.

## Reading the supplies

`power_supply_status` (a kvm-mcp tool; `services/kvm-mcp/psu.py`) reads:

- **IPMI**: `ipmitool sdr type "Power Supply"`, sensor type 0x08. This is quick, and it includes the
  compact sensor records that `sdr elist full` (the fleet's quick sensor read) leaves out. On the
  live X9 it returns one line: `PS1 Status | C8h | ok | 10.1 | Presence detected`.
- **Redfish**: `Chassis/*/Power` `PowerSupplies`, or `Chassis/*/PowerSubsystem/PowerSupplies`.
  `State: Absent` means not detected; `Health` Critical is a fault and Warning a warning.

The IPMI sensor's state is a bitmask of offsets: 0 presence detected, 1 failure detected,
2 predictive failure, 3 input lost, 4 input lost or out of range, 5 input out of range but present,
6 configuration error. The decoder takes every form the parsers produce: the state bytes `0x0100`
from `ipmitool sensor` (first byte offsets 0 to 7), a reading such as `0x1`, or text such as
"Presence detected, Failure detected". Presence and health are decoded independently, then combined
only for the legacy display status:

| Combined status | When |
|---|---|
| fault | health fault: failure, input lost, or input lost or out of range |
| warning | health warning: predictive failure, input out of range but present, or configuration error |
| ok | presence detected with healthy state |
| not_detected | presence explicitly false, or a redundancy-relevant bay has no evidence |
| unknown | no readable state ("No Reading") or health/presence cannot be classified |

Recent event-log entries about power supplies add detail ("last event: Failure detected, 11/02").
The SEL entry's sensor number (`Power Supply #0xc8`) is matched to the sensor's (`C8h`). The live
state alone decides the status: an old failure that has cleared does not make a supply faulty.

## Hardware profiles

`services/kvm-hub/hardware_profile.py` keeps a few facts per server in
`<state dir>/hardware-profiles.json`: board, chassis and system model, power supply bays, the reviewed
number of power supplies intended to be installed, CPU sockets, DIMM slots, maximum memory, PCIe
slots, fan headers, BMC generation, whether the fans are stock and their RPM range, and whether the
VGA is cabled to the hub's capture.

Each fact records where it came from:

| Source | Meaning |
|---|---|
| `fru`, `redfish`, `bmc` | read from the BMC: its FRU data, Redfish, or BMC detection |
| `inventory` | the rescue image's DMI inventory (for a target with `inventory_id`) |
| `config` | `bmc-targets.ini` (`capture = 1`) |
| `manual` | an admin entered it |
| `ai` | the model guessed it, with the model, time, confidence and a short reason |
| `default` | a stock assumption: fans are the OEM ones |

A fact is **known** when it was read, entered or confirmed by an admin. It is **guessed** when it is
an AI value or a default, and **unknown** otherwise. A manual value always wins. A model never
replaces a manual value, a confirmed one or one read from the hardware. The hub reads the BMC's FRU
after a fleet check, at most every 6 hours, and on "Read from the BMC again".

The X9's FRU names only "Supermicro": no board, chassis or serial. On it, automatic identification
fails, and an admin enters the board or chassis model.

## The "info needed" questions

A guessed or unknown fact that matters becomes a question. A triangle marked "Info" appears next to
the server on the Servers page and in the rack view, in 2D and 3D. It uses the accent colour, not
the warning or fault colours, because a missing answer is not a hardware fault. It opens the "Fill
in server info" panel. There an admin confirms the guess, enters a value, or chooses "Don't know /
skip". Skipped questions stop showing the triangle and can be reopened from the panel. Other roles
see the questions read-only, with "ask an admin".

The starter questions (`QUESTIONS` in `hardware_profile.py`; adding one is one entry):

- the chassis model (the bays depend on it);
- how many power supply bays the chassis has, with a hint when the chassis part number says redundant ("R");
- how many power supplies are intended to be installed — a separate reviewed answer, where 1 in a
  two-bay chassis means an intentional single supply and "Don't know / skip" leaves intent unknown;
- the board model, when the FRU and inventory do not name it;
- "Fans: stock (OEM) assumed. Replaced with non-OEM fans? Enter their RPM range." The stock default
  is a guess, so the question stays open until an admin confirms it, enters a range or skips it;
- whether the VGA is cabled to the hub's capture (guessed "no" unless `capture = 1` is set). A "yes"
  answer adds a note to set `capture = 1` in `bmc-targets.ini`; the profile does not change that file.

So every new server shows the triangle at first. Each question needs one click to confirm or skip.

A custom fan RPM range is stored and shown, but the fan controller (`services/kvm-bmc`) does not use
it yet. That needs the sidecar, which reads its own `bmc.conf`, to read the range. It is left as
follow-up work.

## AI lookups

When a model provider is usable (a provider is set, with a saved key or a local endpoint), the hub
fills the missing facts **once per server and identification**. The identification is the board,
chassis or system model, read from the BMC or entered by an admin, never an AI value. The lookup
also runs after an admin enters a board or chassis model. Admins also have **Look up with AI** in
the panel.

One lookup is one call to the chat model, with no tools, for one JSON object. The model answers from
its own knowledge: the provider integration has no web search. The prompt tells it that the number
of supply bays depends on the chassis, never on the board alone, and to answer null when the models
given do not settle a fact. AI may guess only physical capacity; `psu_desired` is operating intent
and is never model-filled. The reply is validated field by field; a value of the wrong type is
dropped. Cost is bounded:

- Answers are cached per identification, provider and model for 30 days, so servers with the same
  model strings share one call.
- At most `HW_MAX_PER_HOUR` calls an hour (agent.conf, default 10), and one per server a minute.
- `HW_LOOKUP_AUTO=0` turns automatic lookups off; the button still works.

Each lookup goes through the `lookup_hardware_profile` tool, so the audit log records who asked, the
status, the filled fields and the model, never a key.

## Agent tools

- `power_supply_status`: the summary above, for one server.
- `hardware_profile`: one server's profile with sources, states and open questions.
- `hardware_questions`: the open questions for every server, so the agent can mention them.
- `lookup_hardware_profile`: fill missing facts with the model (unconfirmed guesses).

The profile tools run only on the hub (kvm-hub). Stdio kvm-mcp has `power_supply_status` without the
profile's count.

## The AI banner

After each sign-in, once per browser session, the console, Servers and Hub pages ask
`GET /hub/api/ai-status`. It reports only whether AI is usable, never key material. If AI is not
usable, a dismissible banner says: "To turn on AI features (hardware lookups, screen reading, the hub
agent), add an API key or a local model endpoint." Admins get a link to the Hub page's API keys;
other roles are told to ask an admin. The banner never blocks the page.

## API

See `plans/API-CATALOG.md`, "Power supplies and hardware profiles". Edits name the profile version
they were made from (`If-Match: "hardware-<n>"` or `version`): none is a 428, and a stale one is a
409 with the current profile.
