# Source and dimension register

Checked 2026-11-12. Links are original manufacturer documentation; documents are not redistributed in this package. The statements below separate published specifications from engineering assumptions.

| Source | Verified information used |
|---|---|
| [Supermicro X10DRU-X/XLL manual, MNL-1689](https://www.supermicro.com/manuals/motherboard/C600/MNL-1689.pdf) | 431.8 × 426.72 mm envelope (printed p.1-9); fifteen mounting holes (p.2-5); motherboard connector labels. The illustrated hole map is not a dimensioned fabrication drawing. |
| [X10DRU-XLL product page](https://www.supermicro.com/en/products/motherboard/x10dru-xll) | Product identity. Its 7 × 17-inch size conflicts with the manual; not used for mechanical sizing. |
| [X10DRU-i+ product page](https://www.supermicro.com/en/products/motherboard/x10dru-i%2B) | Same published 17 × 16.8-inch overall envelope. No assertion of identical hole or connector positions follows. |
| [SYS-1028UX-CR-LL1 factory parts list](https://www.supermicro.com/en/products/system/1u/1028/SYS-1028UX-CR-LL1.php?parts=SHOW) | CSE-119UTS-R751P-T; RSC-R1UW-2E16; RSC-R1UW-E8R; Ultra NIC and SAS controller; two PWS-751P-1R; candidate original power harness. |
| [QRG-1702](https://www.supermicro.com/QuickRefs/superserver/1U/QRG-1702.pdf) | Rear arrangement; two full-height 10.5-inch cards, low-profile slot and internal controller. Rear image is not used as a precision scale drawing. |
| [BPN-SAS-815TQ manual](https://www.supermicro.com/manuals/other/BPN-SAS-815TQ.pdf) | Four individual data inputs J5–J8; drive-side connectors; JP10 +12/GND/GND/+5 power; legacy management headers. Mechanical connector coordinates and a speed qualification for this new chassis are not supplied. |
| [SC815TQ-R500WB parts list](https://www.supermicro.com/en/products/chassis/1u/815/sc815tq-r500wb) | BPN-SAS-815TQ is a factory four-drive 3.5-inch hot-swap backplane. This documents its intended drive application, not OEM approval of the new eight-drive chassis. |
| [NH-D9DX i4 3U specifications](https://www.noctua.at/en/products/nh-d9dx-i4-3u/specifications) | 110 mm height; 95 × 95 mm plan dimensions; LGA2011-3 square/narrow ILM support; own 92 mm fan. |
| [Noctua mounting instructions](https://noctua.at/pub/media/blfa_files/manual/noctua_nh_d9dx_i4_3u_manual_en.pdf) | Correct ILM mounting hardware; hardware-specific clearance still required. |
| [NF-A12x25 PWM specifications](https://www.noctua.at/en/products/nf-a12x25-pwm/specifications) | 120 mm frame; 25 mm body / 27 mm with pads; 105 mm screw pitch; 12 V PWM. |
| [Seagate Video 3.5 HDD manual, 100799402G](https://www.seagate.com/content/dam/seagate/migrated-assets/www-content/product-content/video_3_5_pipeline-fam/pipeline-hd/video-3-5-hdd/en-us/docs/100799402g.pdf) | Example maximum body 101.85 × 147 × 26.11 mm, side mounting dimensions and 6-32 screws; 3.56 mm maximum penetration for the documented drives. Check the actual selected drive. |

## Proposed, not manufacturer dimensions

Body 445 × 730 × 132; nominal backplane PCB 428 × 38; nominal bay pitch 107.95; row spacing 50; rear zone coordinates; motherboard preview recess; cooler centre positions; PSU-case location and guides; adapter locations; 4 mm standoffs; 1.6 mm PCB and 8 mm PCB-to-IHS assumptions. These are explicitly design choices or placeholders.

The interface reasoning is: independent SATA/SAS channels can be wired to each backplane individually; the eight-drive configuration is an engineering integration. No source above certifies the complete proposed combination, prints, structural strength, acoustics or thermal performance.
