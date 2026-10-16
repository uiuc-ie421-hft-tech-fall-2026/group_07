# GUI — Visualizations (Sensors, CAD, Thermal)

## 1. Sensor panel

- Table: name | value | unit | status | locator
- Optional sparkline (last 60 samples client-side ring buffer from WS)
- Sort: faults first, then by value desc for temps
- Click row with `locator` → highlight CAD node

**Lib:** keep charts tiny — pure SVG sparkline or uPlot; avoid Chart.js weight unless needed.

## 2. FRU / server CAD

See also Feature 9. UI-specific implementation:

1. Load SVG inline (so CSS/JS can style paths)
2. `data-locator="DIMM_A2"` attributes on shapes
3. `FruDiagram.setState({ faults: ['DIMM_A2'], warm: ['DIMM_A1'] })`
4. Tooltip on hover: temp + serial from inventory join
5. Legend: fault / warm / ok / unknown

Assets: photograph board → trace in Figma/Inkscape → export SVG per `model` key.

## 3. Thermal preview

- `<img>` MJPEG or `<canvas>` blit
- Optional crosshair for max spot if API sends metadata `{x,y,tempC}`
- “Snap to incident” button → uploads still to audit bundle

## 4. SEL / audit timelines

- Vertical mono log with severity colors
- Filter chips: power / boot / agent / bmc / auth
- Deep-link: click audit row expands JSON meta

## 5. Agent triage visualization

- Ranked hypothesis list with probability bars (simple CSS)
- “Next test” CTA primary button
- Stepper for playbook progress when remediating

## Performance budgets

- Dashboard TTI on Pi-served gzip bundle &lt; 2s on engineer laptop
- Telemetry UI at 2–5 Hz without layout thrash (reuse DOM rows)
- CAD SVG &lt; 300KB per model
