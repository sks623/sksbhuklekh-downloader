# UI presentation plan

Follow DESGIN CUES.md and Minimal Village Dashboard Mockup.png, using the installed frontend-design skill. The supplied visual direction takes precedence over the skill's generic aesthetic preferences.

Palette: cream #F6F1E9, warm surface #FFFDF9, charcoal #2D2926, terracotta #D66A4C, neutral border #DED7CF. Green/amber/red communicate completion, partial results and errors only.

Type: Georgia for the understated SKS credit and large primary action; Segoe UI/Nirmala UI for labels, native inputs, Odia names and data. All fonts remain available offline.

Layout: charcoal full-width credit bar; a centered utility canvas containing a deliberate session chooser, three large icon-led configuration fields, a full-width bilingual search, a quiet scrollable village list, export choices and a terracotta action. A bordered lower output panel stays empty until a session is started or explicitly selected.

```text
Designed by SKS                                      Bhulekh
  New session [default]               Resume / Retry
  District           Tahasil             Workers
  Search villages in English, Odia, or by code
  Select all                  Deselect all     Count
  [ ] Odia village (English name)              code
  [ ] Odia village (English name)              code
  All villages / One file per village
                    Start scraping
  ┌──────────────────────────────────────────────┐
  │ Empty until a run; progress, workers, outputs │
  └──────────────────────────────────────────────┘
```

The distinctive element is the three icon-led configuration fields from the user's mockup. Remove unrelated dashboard headings and decorative badges. Keep native dropdowns for reliable keyboard operation; their OS popup animation remains native. Use one subtle page entrance, short input/selection feedback, new-log transitions, an active-work spinner and a smooth thin progress bar. Respect reduced motion. English labels never enter the authoritative catalog/identity validation pipeline.
