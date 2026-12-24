# Power supplies and hardware profiles

The Servers page shows, for each server, how many power supplies the BMC sees, how many the
reviewed deployment intends to have installed, and the state of each bay or sensor:

    Power supplies: 1 of 2 intended supplies present · 1 OK, 1 not detected
    Power supplies: 2 of 2 intended supplies present · 1 fault, 1 OK
    Power supplies: 1 of 1 intended supply present · 1 OK, 1 not detected (intentional single supply)
    Power supplies: 1 present in 2 bays (intended count unknown) · 1 OK, 1 not detected

A live supply fault or warning always takes precedence. Otherwise a shortfall against the reviewed
intended count means lost redundancy; one present supply against an intended count of one is an
intentional single supply, not a fault. Chassis capacity by itself never proves that missing
redundancy was intended. With no reviewed intended count, the summary says the intent is unknown.

The summary shape keeps four facts independent:

| Field | Meaning |
|---|---|
| `desired`, `desired_source`, `desired_confirmed` | reviewed intended installed supply count; nullable when intent is unknown |
| `expected`, `expected_source`, `expected_confirmed` | compatibility aliases of the `desired` fields for existing consumers |
| `installed` (also `detected` for compatibility) | observed installed supplies, counting present supplies even when faulty |
| `bay_count`, `bay_count_source` | physical chassis bays or slots; nullable when unknown |
| `supplies[]` | per-bay/per-sensor presence, health, detail, model and provenance |

`assessment` compresses those facts for the UI as `failed_supply`, `degraded_supply`,
`lost_redundancy`, `intentional_single`, `redundant` or `unknown_intent`. Live faults win before
the redundancy labels. `numbering_disagreement` is set when supply numbers are not contiguous, so
the product does not silently renumber PSU2 as bay 1.

| Reviewed intent | Observed presence | Live health | Assessment and severity |
|---|---|---|---|
| 2 intended | 1 present | no supply fault or warning | `lost_redundancy`; attention |
| 1 intended | 1 present | no supply fault or warning | `intentional_single`; no redundancy attention |
| 2 intended | 2 present | one supply faulty | `failed_supply`; fault attention takes precedence |
| unknown | any count | no supply fault or warning | `unknown_intent`; no redundancy attention |
| any intent | any count | input lost or another failure | `failed_supply`; live fault attention takes precedence |

A fault, or fewer installed supplies than the reviewed intent, puts the server in attention. It then
shows in the Servers page's attention list, in the hub monitor's notifications (`fleet-servers.json`)
and in the agent's fleet summary. The bar under the server counts adds a fleet line, for example
"1 server with a power supply fault".

## Where bay count and intent come from

The number of supply bays belongs to the **chassis and its power distribution board**, not to the
motherboard. The same X9 board ships in single-supply and in redundant chassis. Supermicro chassis
part numbers with an R before the wattage, such as `CSE-815TQ-R700`, are redundant. The BMC itself
reports only the supplies it sees. So the bay count comes from the server's hardware profile, in
this order:

1. An admin's bay answer, or a bay-count guess an admin confirmed.
2. A Redfish BMC that lists its empty bays (a power supply with `State: Absent`). The length of its
   list is then the number of bays.
3. An AI bay-count guess, shown as unconfirmed capacity evidence only.

The intended installed count is different: it is the reviewed deployment choice stored as
`psu_desired`. Enter 2 when both supplies are required for redundancy, or 1 when one supply is
intentional. It is never inferred from a Redfish slot list, SMBIOS population or an AI chassis
guess. The power-supply question stays open until the intent is answered or skipped, even when the
bay count is already known; saving only the intent does not turn an untouched bay estimate into a
manual override. When both facts are known, the profile rejects an edit that introduces an intended
count greater than the bay count before saving; a multi-field edit is checked atomically. If a later
scan creates that conflict, unrelated profile edits remain possible while the PSU mismatch is still
unresolved. Unknown values stay null rather than being invented.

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
"Presence detected, Failure detected". Each supply is then:

| Status | When |
|---|---|
| fault | failure, input lost, or input lost or out of range |
| warning | predictive failure, input out of range but present, or configuration error |
| ok | presence detected and nothing else |
| not_detected | no presence bit, or a chassis bay with no sensor |
| unknown | no readable state ("No Reading") |

Recent event-log entries about power supplies add detail ("last event: Failure detected, 11/02").
The SEL entry's sensor number (`Power Supply #0xc8`) is matched to the sensor's (`C8h`). The live
state alone decides the status: an old failure that has cleared does not make a supply faulty.

## Hardware profiles

`services/kvm-hub/hardware_profile.py` keeps a few facts per server in
`<state dir>/hardware-profiles.json`: board, chassis and system model, power supply bays, the
reviewed intended power supply count, CPU sockets, DIMM slots, maximum memory, PCIe slots, fan
headers, BMC generation, whether the fans are stock and their RPM range, and whether the VGA is
cabled to the hub's capture.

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

Only a missing file means there are no profiles yet. If the file is there but cannot be read or parsed,
the hub saves nothing over it: the Server info panel and the API answer 503 with the file's path, and no
questions are shown. An admin repairs or restores the file, or moves it aside to start with empty profiles.

## The "info needed" questions

A guessed or unknown fact that matters becomes a question. A triangle marked "Info" appears next to
the server on the Servers page and in the rack view, in 2D and 3D. It uses the accent colour, not
the warning or fault colours, because a missing answer is not a hardware fault. It opens the "Fill
in server info" panel. There an admin confirms the guess, enters a value, or chooses "Don't know /
skip". Skipped questions stop showing the triangle and can be reopened from the panel. Other roles
see the questions read-only, with "ask an admin".

The starter questions (`QUESTIONS` in `hardware_profile.py`; adding one is one entry):

- the chassis model (the bays depend on it);
- how many power supply bays there are and how many supplies are intended, with a hint when the
  chassis part number says redundant ("R");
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
given do not settle a fact. The reply is validated field by field; a value of the wrong type is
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
