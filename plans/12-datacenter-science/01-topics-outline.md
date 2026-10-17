# Datacenter Science — Topics Outline

## Research / write-up topics

1. **Cost of downtime & truck rolls** — refresh Oxford Economics / industry MTTR numbers; map to our “physical presence only for HW replace” goal
2. **Power & thermals** — rack density, ASHRAE envelopes, why fans hit 100% at boot, inlet vs component temps
3. **Memory reliability** — FIT rates, ECC, Chipkill, DIMM failure as top FRU; why localization matters
4. **OOB vs in-band** — when SSH/RDP die; role of BMC vs crash cart vs our KVM
5. **Network boot physics** — why RAM live vs nfsroot vs iSCSI behave differently under lossy/CGNAT links
6. **Human factors** — CAD highlight / red FRU reduces wrong-stick replacement (costly)
7. **AI ops angle** — agent triage vs runbooks; supervision economics

## Where it shows up

| Topic | Plan hooks |
|---|---|
| Thermals / fans | 09, 10, 11 |
| Memory failures | 08, 09 |
| OOB architecture | 01–07, proposal |
| MTTR metrics | plans/README eval hooks |
| Agent economics | 05, 11 |

## Acceptance

- Primer draft exists and is cited from project README / final report
- No need for executable code in this folder
