# Dashboard themes

Two visual modes share one DOM and one set of section scripts: **Frutiger Aero** (default) and **Monokai** (the original look). The toggle is `sections/theme.js`; the registry is `THEMES` in `render.py`.

## Rules
1. **Monokai is frozen.** `monokai.css` must stay byte-identical to the pre-Aero stylesheet; a hash test enforces it. Never add Monokai fixes there. If it must change, change it deliberately and update the hash in `tests/test_dashboard_themes.py`.
2. **Keep the DOM in the original (Monokai) order.** Aero relocates things with CSS (e.g. the tab bar is `position:fixed` at the bottom), never by moving markup, so Monokai layout stays exactly as before.
3. **Markup that exists for one theme only** gets `data-theme-only="<key>"`. One shared rule in `page.html` hides it elsewhere. No per-theme hide rules inside a theme's CSS, no JS branching on the theme.
4. **Add a row below** for every deliberate difference, and a test if it is structural.

## Deliberate differences
| Thing | Aero | Monokai | Mechanism |
|---|---|---|---|
| Scenery (sky, hero, water, animals, bubbles) | shown | absent | `#scenery[data-theme-only=aero]` |
| Start orb (home button) | shown | absent | `data-theme-only=aero` |
| Sound button | shown | absent | `data-theme-only=aero`, set in `fx.js` |
| Tab bar (`.dock`) | fixed to the bottom of the window | in flow under the stats, as originally | `.dock` styles exist only in `aero/polish.css` |
