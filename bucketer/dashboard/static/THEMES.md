# Dashboard themes

Two visual modes share one DOM and one set of section scripts: **Monokai** (the original look, default) and **Frutiger Aero**. The registry is `THEMES` in `render.py`; the toggle is `sections/theme.js` (it reloads the page, so render-time values are re-read).

## Where a difference is allowed to live (pick exactly one)
1. **A value or behaviour in JS** -> add the key to **both** columns of `THEME_VALUES` in `themes.js` and read it with `tv("<key>")`. This is the only place JS differs per theme; sections never check the theme themselves (a test enforces it). Examples: colour palette, heat ramp, list truncation, hover tooltips and click bubbles, the empty-tab note.
2. **Markup that only one theme owns** -> `data-theme-only="<key>"`. One shared rule in `page.html` hides it in the other theme. Examples: scenery, start orb, sound button, the orb sentence under "Suggested buckets".
3. **Pure styling** -> that theme's stylesheet. `monokai.css` is frozen byte-for-byte (hash test); Aero lives in `style.css` + `aero/*.css`. The tab bar is in the original DOM position and only Aero's CSS pins it to the bottom.

Keep the DOM in the original (Monokai) order; Aero relocates with CSS, never by moving markup. Monokai values in `themes.js` are copied from `main` before the redesign.

Styling that is the same in every theme (the toggle button, the Last.fm catalogue links, which inherit each theme's text colour) lives in the shared `<style>` in `page.html`, so neither theme's stylesheet changes.
