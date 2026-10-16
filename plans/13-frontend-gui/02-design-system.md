# GUI — Design System

## Visual direction

Ops / instrumentation aesthetic — not marketing landing page, not generic purple dashboard.

- **Atmosphere:** dark graphite stage for video (`#0b0d10`), slightly lifted panels (`#14181e`), hairline borders (`#2a313c`)
- **Accent:** single functional accent for interactive/focus (cyan `#3db8de`; amber `#e6a23c` for warnings) + semantic reds/greens
- **Theme note:** Dark ops stage is an explicit product choice for video-first monitoring (not accidental “AI dark mode”). Light panels remain available for print/report exports later.
- **Avoid:** Inter/Roboto defaults as hero type; purple gradients; cream+terracotta; glow spam; pill soup; card-in-card nesting

## Typography

| Role | Suggestion | Use |
|---|---|---|
| UI sans | `"IBM Plex Sans"` or `"Source Sans 3"` | Labels, body |
| Mono | `"IBM Plex Mono"` or `"JetBrains Mono"` | Sensors, SEL, audit, serial |
| Display | sparingly — machine name only | Topbar |

Load via self-hosted fonts under `web/fonts/` (no CDN dependency on air-gapped/WG paths if possible).

## Tokens (CSS variables)

```css
:root {
  --bg-stage: #0b0d10;
  --bg-panel: #14181e;
  --bg-elevated: #1b212b;
  --border: #2a313c;
  --text: #e8ecf1;
  --text-dim: #9aa3b2;
  --accent: #3db8de;
  --ok: #3dd68c;
  --warn: #e6a23c;
  --fault: #e25555;
  --focus-ring: #3db8de;
  --radius: 6px;          /* slight; not pill */
  --space-1: 4px;
  --space-2: 8px;
  --space-3: 12px;
  --space-4: 16px;
  --space-5: 24px;
  --font-ui: "IBM Plex Sans", system-ui, sans-serif;
  --font-mono: "IBM Plex Mono", ui-monospace, monospace;
  --video-aspect: 16 / 9;
}
```

## Density

- Prefer compact ops density: 32px control height, 12–13px labels
- Tables: mono numeric alignment for temps/RPM
- Do not wrap every block in a “card”; use section headers + dividers

## Motion (2–3 intentional)

1. Side rail tab crossfade (120–160ms)
2. Power state pill color transition
3. CAD FRU highlight pulse once when a new fault arrives (then static red)

No continuous parallax or particle backgrounds.

## Accessibility

- Focus visible on all controls
- Don’t rely on color alone for power/fault (icon + text)
- Serial/xterm contrast AA
- Keyboard: capture mode steals keys; document exit combo; Escape closes modals when not capturing

## Branding

Product working name in topbar (e.g. “OOB Recovery” / team name). Machine identity is secondary headline next to it — brand remains readable if video fills the stage.
