Below is a **copy-paste-ready interaction, animation, and color-state specification** for your AI vibe coder. It follows the latest layout: warm Claude-inspired cream + charcoal + terracotta, no unnecessary section headings, and **“Designed by SKS” at the top**.

# UI Interaction + Animation Specification

## 1. Overall visual direction

The interface should feel like a **professional desktop utility**, not a flashy consumer app.

Use:
- warm off-white / cream background
- charcoal text
- terracotta as the primary interaction color
- muted borders
- subtle shadows
- restrained animation
- large comfortable click targets
- minimal visual noise

Avoid:
- neon colors
- blue SaaS-style gradients
- exaggerated glassmorphism
- bouncing animations
- large pulsing elements
- excessive borders
- animation on every element simultaneously

The UI should feel **calm when idle and visibly alive only when work is happening**.

---

# 2. Core color system

Use CSS variables rather than hardcoded colors throughout the application.

```css
:root {
  /* Base */
  --bg-main: #F6F1E9;
  --bg-secondary: #EFE8DE;

  --surface: #FFFDF9;
  --surface-hover: #FAF6F0;
  --surface-active: #F5E9E1;

  /* Text */
  --text-primary: #2D2926;
  --text-secondary: #6F6862;
  --text-muted: #99918A;
  --text-disabled: #B8B0A8;

  /* Claude-inspired warm accent */
  --primary: #D66A4C;
  --primary-hover: #C85E42;
  --primary-active: #B95036;
  --primary-soft: #F5DFD6;
  --primary-ultrasoft: #FBF1ED;

  /* Borders */
  --border: #DED7CF;
  --border-hover: #C9BFB5;
  --border-focus: #D66A4C;

  /* Functional */
  --success: #397A5A;
  --success-soft: #E5F1E9;

  --warning: #B47A2A;
  --warning-soft: #F6ECD8;

  --error: #C44F4F;
  --error-soft: #F8E4E4;

  --info: #557A95;
  --info-soft: #E7EFF4;

  /* Scraping / activity */
  --processing: #D66A4C;
  --processing-soft: #F7E4DD;

  /* Shadows */
  --shadow-sm: 0 2px 8px rgba(45, 41, 38, 0.05);
  --shadow-md: 0 8px 24px rgba(45, 41, 38, 0.08);
}
```

### Color hierarchy

**Charcoal = structure**

Use charcoal for:
- headings
- field labels
- village names
- important values

**Terracotta = interaction**

Use terracotta for:
- selected items
- active controls
- focus
- primary button
- progress
- running state

**Green = completed only**

Do not use green decoratively.

Use it only for:
- successful village scraping
- completed process
- valid connection/status

**Red = errors only**

Do not use red for normal warnings.

---

# 3. Global animation system

Use only four primary motion durations.

```css
--motion-fast: 120ms;
--motion-normal: 180ms;
--motion-medium: 260ms;
--motion-slow: 400ms;

--ease-standard: cubic-bezier(0.2, 0, 0, 1);
--ease-enter: cubic-bezier(0, 0, 0, 1);
--ease-exit: cubic-bezier(0.4, 0, 1, 1);
```

Default:

```css
transition:
  background-color 180ms var(--ease-standard),
  border-color 180ms var(--ease-standard),
  color 180ms var(--ease-standard),
  box-shadow 180ms var(--ease-standard),
  transform 120ms var(--ease-standard);
```

### Important rule

Animations should communicate:

> **Something changed. Something started. Something finished. Something failed.**

Do not animate just because an element exists.

---

# 4. Initial page load

When the program opens, avoid having every component fly onto the screen.

Use one subtle entrance.

### Container

```text
Opacity: 0 → 1
TranslateY: 6px → 0
Duration: 300ms
```

Then stop.

Do **not** repeatedly animate the interface.

### “Designed by SKS”

Keep this understated.

```text
Color: muted charcoal
Opacity: 0.55–0.65
Font size: 12–13px
No animation after initial load
```

It should be visible when someone looks for it, but not compete with the application.

---

# 5. District / Tahasil / No. of Workers dropdowns

## Idle

```text
Background: surface
Border: neutral
Icon: muted terracotta / charcoal
Label: charcoal
Selected value: secondary text
```

## Hover

On mouse hover:

```text
Border → slightly darker
Background → very subtle warm tint
Shadow → slightly stronger
```

Animation:

```text
180ms
```

Do not move the entire card significantly.

Optional:

```css
transform: translateY(-1px);
```

Maximum 1px.

---

## Dropdown opened

When clicked:

### Main field

```text
Border → terracotta
Icon → terracotta
Label → charcoal
```

Optional focus ring:

```css
box-shadow: 0 0 0 3px rgba(214,106,76,.12);
```

### Dropdown menu

Opening animation:

```text
Opacity: 0 → 1
TranslateY: -4px → 0
Scale: .985 → 1
Duration: 160ms
```

Do not use a dramatic dropdown animation.

---

## Hovering an option

```text
Background: #FBF1ED
Text: charcoal
```

## Selected option

```text
Background: primary-soft
Text: charcoal
Check icon: terracotta
```

The selected option may show:

```text
✓
```

on the right.

---

# 6. Cascading dropdown behavior

Since **Tahasil depends on District**, communicate dependency visually.

Before District is selected:

```text
Tahasil opacity: 0.55
Cursor: not-allowed
```

After District selection:

```text
Opacity 0.55 → 1
Duration: 200ms
```

The same logic can be applied to any future dependent field.

Do not flash the control.

---

# 7. Village search field

The village search is one of the most frequently used controls, so it should have strong but elegant feedback.

## Idle

```text
White/warm surface
Muted border
Gray search icon
Placeholder gray
```

## Hover

```text
Border slightly darker
```

## Focus

```text
Border → terracotta
Search icon → terracotta
Subtle focus halo
```

Use:

```css
box-shadow: 0 0 0 3px rgba(214,106,76,.10);
```

Transition:

```text
150–180ms
```

---

# 8. Search typing behaviour

Do not animate every typed character.

Instead, animate only the filtered results.

When results change:

```text
Old unmatched row:
opacity 1 → 0
height collapse
120–150ms

Matching rows:
opacity 0 → 1
translateY 3px → 0
150ms
```

Prefer a smooth list reflow.

### Search match highlighting

If user types:

```text
pur
```

and village is:

```text
Purunapani
```

highlight only:

```text
Pur
```

using a subtle terracotta-tinted background.

Example:

```css
background: var(--primary-soft);
border-radius: 3px;
```

Do not make highlighted text bright orange.

---

# 9. Village row — idle

Each village row should be simple.

```text
[ checkbox ]   Village Name
```

Background:

```text
transparent / surface
```

Divider:

```text
very light neutral border
```

Do not put every row inside a heavy separate card.

---

# 10. Village row hover

When hovering:

```text
Background → subtle warm tint
```

Example:

```css
background: #FBF6F1;
```

Optional movement:

```text
none
```

Rows should remain stable.

---

# 11. Village checkbox animation

The checkbox should provide a small tactile response.

### Unselected

```text
Border: muted gray
Background: transparent
```

### Hover

```text
Border → terracotta
```

### Selected

Animate:

```text
Background → terracotta
Border → terracotta
Checkmark opacity 0 → 1
Checkmark scale .7 → 1
```

Duration:

```text
140ms
```

Selected village row simultaneously becomes:

```text
background: var(--primary-ultrasoft);
```

Optional:

```text
2px terracotta indicator at left edge
```

But keep it thin.

---

# 12. Multiple village selection

When multiple villages are selected, consider displaying a tiny count near the action button:

```text
7 villages selected
```

Use secondary charcoal.

Do not display a large badge.

When selection count changes:

```text
cross-fade
150ms
```

---

# 13. Start Scraping button — idle

Primary action:

```text
Background: terracotta
Text: white/off-white
Icon: white
```

Suggested:

```css
background: #D66A4C;
color: #FFFDF9;
```

The button should visually dominate the page, but not glow.

---

# 14. Start button hover

```text
Background:
#D66A4C → #C85E42

Shadow:
slightly stronger

Transform:
translateY(-1px)
```

Duration:

```text
120–160ms
```

---

# 15. Start button pressed

On mouse down:

```text
Background → #B95036
Transform:
translateY(0)
scale(.995)
```

Duration:

```text
80–100ms
```

This creates a tactile feeling.

---

# 16. Start button disabled

Disable when:

- District not selected
- Tahasil not selected
- no village selected
- number of workers invalid

Appearance:

```text
Background: warm gray
Text: muted gray
Cursor: not-allowed
No shadow
```

Never use terracotta on a disabled primary button.

---

# 17. Scraping starts

This is the most important state transition.

When the user clicks:

```text
Start Scraping
```

change button to:

```text
Scraping…
```

and replace the normal icon with a spinner.

### Animation

Spinner:

```css
animation: spin 0.9s linear infinite;
```

Button changes:

```text
Terracotta → slightly darker terracotta
```

Do **not** flash green or blue just because work started.

---

# 18. Locking configuration during scraping

Once scraping begins:

District, Tahasil, Worker count and selected villages should usually become temporarily locked.

Instead of making them disappear:

```text
Opacity: 0.70
Pointer events: none
```

Optional small lock icon.

This prevents the user changing the job configuration while it is running.

---

# 19. Active village being scraped

The village currently being processed should be visually distinguishable.

Example:

```text
Village A      ● Scraping
```

Row:

```text
Background: processing-soft
Left indicator: terracotta
```

The activity indicator can use a tiny animated dot.

### Dot animation

```text
opacity .35 → 1 → .35
1.2 seconds
```

Do NOT pulse the entire row.

---

# 20. Queued villages

Villages waiting for a worker:

```text
Text color: secondary charcoal
Small status: Queued
```

Optional small gray dot.

Do not use orange for queued items.

---

# 21. Worker-assigned state

Since the application supports multiple workers, you can show:

```text
Village A      Worker 1
Village B      Worker 2
Village C      Queued
```

Worker assignment badge:

```text
Background: #EFE8DE
Text: charcoal
```

Do not give every worker a random color.

That quickly creates visual clutter.

---

# 22. Village completed successfully

Once a village finishes:

Transition row from:

```text
terracotta processing
```

to:

```text
green success
```

Example:

```text
✓ Completed
```

Background:

```text
--success-soft
```

Icon:

```text
--success
```

Animation:

```text
checkmark scale .8 → 1
opacity 0 → 1
200ms
```

Then after about **800ms**, reduce the background intensity so completed rows don't dominate.

For example:

```text
green tint 12% → 5%
```

---

# 23. Village failure

If a village fails:

```text
✕ Failed
```

Use:

```text
Text/icon: error red
Background: error-soft
```

No shaking animation.

A tiny horizontal error indicator is enough.

Optional action:

```text
Retry
```

Use red only for the status icon/text.

The Retry button itself can remain neutral.

---

# 24. Retry behaviour

When clicking Retry:

```text
Failed
↓
Retrying…
↓
Completed
```

Transition from red to terracotta.

Do not jump directly from red to green without the processing state.

---

# 25. Large bottom output area

You specifically wanted this area to remain visually blank initially.

Correct behaviour:

### Before scraping

Blank.

No:

```text
Status Area
Logs appear here
No activity
Waiting…
```

Leave it empty.

Its existence is obvious from the layout.

---

# 26. When scraping begins

Only then populate the panel.

For example:

```text
09:32:14  Job started
09:32:15  Worker 1 → Village A
09:32:15  Worker 2 → Village B
09:32:26  Village A completed
```

New log rows should enter with:

```text
opacity 0 → 1
translateY 3px → 0
150ms
```

Do not animate the old logs.

---

# 27. Log colors

Do not color entire lines unless necessary.

Use colored status markers.

### Normal

```text
● gray
```

### Running

```text
● terracotta
```

### Success

```text
● green
```

### Warning

```text
● amber
```

### Error

```text
● red
```

Example:

```text
● 09:42:13  Downloading village data…
✓ 09:42:21  Completed
✕ 09:42:25  Connection failed
```

---

# 28. Overall scraping progress

If there are many villages, add a very thin progress bar **inside or immediately above the bottom panel**.

Do not make it large.

Example:

```text
12 / 30 completed
████████░░░░░░░░
```

Track:

```text
#E7DED5
```

Progress:

```text
terracotta
```

Animation:

```text
width transition 300ms ease-out
```

---

# 29. Overall completion state

When every selected village finishes successfully:

Button changes:

```text
Scraping…
↓
✓ Completed
```

Color:

```text
terracotta → success green
```

Transition:

```text
300ms
```

Keep the successful state visible for approximately:

```text
1.5–2 seconds
```

Then return button to:

```text
Start Scraping
```

if the workflow allows another run.

---

# 30. Partial success

Example:

```text
28 completed
2 failed
```

Do not turn the entire screen red.

Use amber for overall partial completion:

```text
Completed with 2 errors
```

Village rows with failures remain red.

---

# 31. Network or fatal system error

If the entire scraper stops:

Primary action becomes:

```text
Retry Scraping
```

Button can temporarily use muted red:

```text
#C44F4F
```

But after user dismisses/acknowledges the error, return primary controls to terracotta.

---

# 32. Worker number behavior

Suppose workers range from:

```text
1
2
3
4
5
```

When a worker count is chosen:

```text
No. of Workers
3
```

Do not animate numbers dramatically.

A quick:

```text
opacity .5 → 1
120ms
```

is sufficient.

If the selected count is unsafe or exceeds an internally recommended value, use an **amber warning**, not red.

Example:

```text
⚠ High worker count may increase request failures
```

---

# 33. Loading village list

After Tahasil is selected, the village list may need to load.

Use skeleton rows rather than a large spinner.

Example:

```text
□ ▬▬▬▬▬▬▬
□ ▬▬▬▬▬
□ ▬▬▬▬▬▬▬▬
```

Skeleton shimmer should be extremely subtle.

Duration:

```text
1.5s
```

Colors:

```text
#EFE9E2
→
#F7F3EE
→
#EFE9E2
```

---

# 34. Empty search result

If village search returns nothing:

Use simple centered text:

```text
No villages found
```

Muted gray.

No illustrations or large icons.

---

# 35. Hover philosophy

Clickable elements:

```text
slightly darker / slightly raised
```

Non-clickable elements:

```text
do nothing
```

This is important because hover animation communicates affordance.

---

# 36. Cursor behaviour

Use consistently:

```css
cursor: pointer;
```

for:

- dropdowns
- checkboxes
- village rows if entire row is selectable
- primary button
- Retry

Use:

```css
cursor: not-allowed;
```

for disabled controls.

---

# 37. Focus accessibility

Keyboard focus must be clearly visible.

Use:

```css
outline: none;
box-shadow:
  0 0 0 3px rgba(214,106,76,.18);
```

Do not remove focus indication simply because mouse interaction looks cleaner.

---

# 38. Reduced motion

Support users who disable motion.

```css
@media (prefers-reduced-motion: reduce) {
  *,
  *::before,
  *::after {
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.01ms !important;
  }
}
```

---

# 39. Recommended application state model

Tell the coder not to determine colors independently inside each component.

Create global semantic states:

```ts
type JobState =
  | "idle"
  | "preparing"
  | "running"
  | "partial"
  | "success"
  | "error";

type VillageState =
  | "unselected"
  | "selected"
  | "queued"
  | "running"
  | "success"
  | "error";
```

Then map states to visuals centrally.

Example:

```ts
const villageStateColors = {
  unselected: "neutral",
  selected: "primarySoft",
  queued: "neutral",
  running: "processing",
  success: "success",
  error: "error"
};
```

This avoids inconsistent coloring across the app.

---

# 40. Recommended visual sequence

The application should visually behave like this:

```text
IDLE
Cream + charcoal
        ↓
CONFIGURATION
Terracotta focus/select indicators
        ↓
START
Terracotta primary action
        ↓
RUNNING
Terracotta processing indicators
        ↓
PER-VILLAGE RESULT
Green / red
        ↓
JOB COMPLETE
Green if fully successful
Amber if partially successful
Red only if fatal failure
```

That hierarchy is important.

---

# Copy-paste instruction for your AI vibe coder

You can give the following directly to the coding AI:

> Implement the UI using a warm Claude-inspired visual language: cream/off-white backgrounds, charcoal typography, muted warm borders, and terracotta as the main interactive accent.
>
> Keep “Designed by SKS” subtly visible at the top of the page. Do not add headings such as “Village Population Area”, “Village Search”, or “Status Area” where the purpose of the UI element is already obvious. The lower output/log card must remain completely blank before a scraping process starts.
>
> Use semantic UI states rather than arbitrary colors. Charcoal is the default structural color, terracotta indicates interactive/selected/running states, green indicates successful completion, amber indicates warnings or partial completion, and red must be reserved strictly for errors.
>
> Dropdown controls should have subtle hover effects, terracotta focus borders, and 150–180ms opening animations. Dependent controls should remain muted/disabled until their parent selection is available.
>
> The village search field should gain a terracotta border and subtle focus halo when active. Search results should filter with a short opacity/height transition rather than dramatic movement.
>
> Village rows should have a subtle warm hover background. When selected, the checkbox should animate into a terracotta fill with a white checkmark and the row should receive an ultra-light terracotta background. During scraping, queued rows remain neutral, the currently processing rows use a soft terracotta background with a small animated activity indicator, completed villages transition to soft green with a checkmark, and failed villages use soft red with an error indicator.
>
> The Start Scraping button should be terracotta at rest, darker on hover, slightly compressed on press, and gray when disabled. Once scraping begins, replace its icon with a spinner and change the text to “Scraping…”. Lock configuration controls while the process is active.
>
> The large bottom panel should contain no placeholder text when idle. Once scraping begins, populate it progressively with timestamped log entries. New log entries may fade/slide upward over approximately 150ms. Use colored status dots/icons rather than coloring entire log lines.
>
> Add a thin progress indicator when multiple villages are being processed. Animate progress width over approximately 300ms. When the job completes completely, briefly change the main action to a green “Completed” state. If some villages fail, use amber for the overall completion state while individual failed rows remain red.
>
> Keep animations functional and subtle. Use approximately 120ms for press feedback, 180ms for normal transitions, 250–300ms for state changes, and around 400ms only for major completion transitions. Avoid bounce effects, large pulsing effects, excessive shadows, neon colors, glassmorphism, or unnecessary animation.
>
> Implement `prefers-reduced-motion`. Maintain visible keyboard focus rings and adequate contrast. Use shared CSS design tokens and centralized semantic states so that colors and animations remain consistent across every component.

The most important design rule for this app is: **terracotta means “active/work happening,” green means “done,” red means “problem,” and everything else stays calm charcoal/cream.**