# Undertone design system

The playlist is a **stage setlist**. You write it on a white sheet, order it for flow, and tape it to a matte stage floor. Moods are fluorescent **spike tape**. The world contributes four things: palette, type, density and one signature move, the setlist sheet. Navigation, forms and controls stay standard web components.

Source of truth for the code: `src/undertone/web/static/css/app.css` (tokens at the top).

## Colors

| Token | Dark | Light | Job |
|---|---|---|---|
| `--floor` | `#131316` | `#e9e8e4` | page ground (stage floor / rehearsal-room concrete) |
| `--floor-2` | `#1a1a1f` | `#dfded9` | rail, panels |
| `--floor-3` / `--floor-4` | `#232329` / `#2c2c33` | `#f6f6f3` / `#ffffff` | raised controls, hover |
| `--line` / `--line-2` | `#34343c` / `#44444d` | `#c9c8c1` / `#b3b2ab` | rules, control borders |
| `--ink` / `--ink-2` / `--ink-3` | `#f1f0ec` / `#c3c2cb` / `#93929e` | `#17171a` / `#44444c` / `#5e5d66` | text levels (all at least 4.5:1 on their grounds) |
| `--paper` / `--paper-ink` | `#f4f4f1` / `#141414` | `#ffffff` / `#141414` | the setlist sheet, the same in both themes |
| `--spike` | `#ffd23f` | same | **only** the primary action, the current selection and focus (dark theme) |
| `--spike-edge` / `--focus-line` | `transparent` / spike | `#17171a` / `#17171a` | spike is about 1.3:1 on light concrete, so spike indicators (switch, meters, current step, selected choice) get a 1 px ink edge and the prompt's focus underline turns ink |
| `--ok` / `--warn` / `--danger` | `#5fd08a` / `#f0a742` / `#ff7a6b` | `#196a3b` / `#8a5100` / `#b3261e` | states |

**Mood tape.** Each mood has one fixed colour in every theme. Text on tape is always `#141414` at 4.5:1 or better, and a tape always shows its name, so colour is never the only signal.

| Mood | Colour |
|---|---|
| sadness | `#4d7cff` |
| heartbreak | `#ec3a6e` |
| longing | `#9b6bff` |
| nostalgia | `#d9a441` |
| loneliness | `#7f9db0` |
| love | `#ff5c8a` |
| romance | `#ff9fbf` |
| happiness | `#ffd23f` |
| hope | `#7bd88f` |
| empowerment | `#ff7a1a` |
| anger | `#ff4433` |
| party | `#14d4d4` |
| calm | `#8fd3c1` |
| spiritual | `#efe2bf` |
| patriotic | `#2fbf71` |

## Typography

- **UI and body:** *Readex Pro*, variable 300-700. Latin and Arabic in one family, so mixed-language rows sit on one baseline.
- **Display:** *Big Shoulders Display* 800 (condensed poster), falling back to *Lalezar* for Arabic glyphs. It is used only for page titles, the setlist name, setlist numerals and big numbers. Never on labels or buttons.
- **Scale:** fixed rem, ratio about 1.2: `.75 / .875 / 1 / 1.1875 / 1.5 / 2.25 / 3rem`. Numbers in data use tabular figures (`.num`).
- **Lyrics:** 1.8 line height, or 2 for RTL scripts, with a 60ch measure.
- **Arabic UI:** body line height 1.7 (Latin 1.55), and no Arabic text below 12.5 px (reasons and meta lines step up to 13 px).

## Layout and density

- **Desktop:** a 236 px side rail (brand, nav, coverage meters, Spotify notice) and the content area (max 1320 px).
- **Up to 860 px:** the rail becomes a 5-item bottom tab bar with safe-area padding. The Spotify notice moves from the rail to a footer line under every screen.
- **Library:** a dense table on desktop, two-line rows on phones. Filters sit in a sticky panel on desktop and a bottom drawer under 980 px, with a scrim, Escape to close, and a sticky "Show N songs" button at its foot. Whole rows open the song.
- **Builder:** two columns (more matches | the sheet) on desktop. Under 980 px it switches to a segmented control: Setlist / More matches.
- **Spacing:** steps of 4 / 8 / 12 / 16 / 24 / 32 / 48 / 64. More space above a heading than below it.

## Signature: the setlist sheet

- White paper with two strips of dark gaffer tape at the top. The sheet's tokens flip to paper ink, so controls inside it stay legible.
- The name is set in the condensed display face in capitals.
- Rows are a fixed `64px` tall, which means no layout shift. Each row has: a grip handle, a large numeral, a mood swatch, title / artist / why it fits, running time, and remove.
- An **energy line** drawn in marker runs down the margin, one point per row (energy 1-5).
- An empty sheet is still numbered: line 1 says what to do, lines 2-4 wait to be filled.
- The foot shows the total against the requested size and the running time, a public/private switch, and the spike-yellow **Create on Spotify** button. When the button is disabled, the line under it says why and links to the fix.
- **Covers** are generated on a canvas: crossed tape strips in the playlist's top mood colours on stage black, with the name on a white tape label.

## Components

- **Buttons:**
  - primary (spike), secondary (ink), ghost, danger;
  - "OPEN SPOTIFY" in paper style, with wording and caps per Spotify's guidelines.
  - All are 44 px or taller (36 px for the small variant) and have a loading state.
- **Tape** (`.tape`): mood chips with torn ends, made by SVG end-cap masks (`img/tape-end-*.svg`).
- **Chips:** toggles with `aria-pressed`. **Pills:** read-only facts. **Badges:** job status.
- **Segmented controls:** radio-based. **Switches:** native checkbox underneath. **Range:** a custom track filled in the mood colour.
- **Mood level editor:** 0-3 radio squares on one row with the mood name; the chosen level fills with the tape colour, and a chosen 0 is only outlined, so "absent" is the quietest mark.
- **Panels:** one level of surface, 14 px radius. Never nested cards: lists inside panels (providers, the cost estimate) are ruled rows, not boxes.
- **Choice cards:** a visible radio mark at the inline end, not only a border change.
- **States:** on reload, `js/boot.js` restores theme, language, direction and the nav/no-nav layout before the first paint, and the shell (rail, tab bar, last coverage) is drawn at once; the screen itself appears only when its data is in. If that takes longer than 400 ms, a quiet outline of a page (title, lede, panel) fades in over the empty main, out of flow so nothing shifts. A screen or list that fails to load shows what happened in place, with Try again (or the way back, for a missing song). A whole screen with nothing on it yet (empty library, no playlists, no matches) is an outlined dashed spot with an icon, one line of why, and the next action.
- **Feedback:** toasts (polite live region, alerts for errors) and the native `<dialog>` for confirmations, including type-to-confirm for deletion.
- **Focus:** a 2 px ring in `--focus` with a contrasting halo, in both themes.
- **Credit:** "Made by Eclipse Mods" and a Source code link, small and in the muted ink: in the rail foot (desktop), closing every screen (phone), under the wizard and pairing cards, and in Settings > About. External links open in a new tab with `rel="noopener"`.
- **Brand mark:** two tape strips laid down at unequal angles (-18 deg yellow, 42 deg pink), off-centre, so it never reads as a close (X) icon. Drawn by `scripts/make_icons.py`.

## Motion

150-250 ms ease-out for state changes only: row reorder slides, drawer open, toast in, meter fill. Nothing loops. `prefers-reduced-motion` turns every transition off.

## Bidirectional text

- Arabic sets `dir="rtl"` on `<html>`, and the layout uses logical properties throughout.
- Song titles in another script keep their own direction but align with the UI side.
- Inputs get `dir="auto"` only once they contain text.
- Lyrics follow the song's language: RTL for Arabic, Hebrew, Persian, Urdu and similar.
