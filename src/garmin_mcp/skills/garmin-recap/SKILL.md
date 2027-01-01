---
name: garmin-recap
description: Build a Garmin Recap deck, a celebratory slide deck of the user's year from their Garmin data. Use when the user asks for a recap, wrapped, year in review, year of sport, year in sport, annual or yearly summary, highlights reel or similar look back at a year of their Garmin data.
---

# Garmin Recap

Turn a year of Garmin data into a short, celebratory slide deck: one big idea per
slide, bold color, big numbers, a little humor, and a shareable summary at the end.
The user picks one of two looks: bold color blocks or a comic book.

Users may ask for this by many names (a recap, "wrapped", a year in review, a year
of sport, a summary). Whatever they call it, build the deck with the default title,
"Garmin Recap <year>", and don't name or compare it to other platforms' year-end
recaps. Once it is built, offer the user a custom title (section 7).

**Ask for the style first**, before fetching anything, unless the user already named
one. Use the client's question or choice tool if it has one, otherwise a short numbered
list:

1. **Color block** (default): full-bleed bright backgrounds, giant numbers, clean type.
2. **Comic book:** inked panels, halftone dots, caption boxes and sound effects.

Wait for the answer. If the user has no preference or can't be asked, use color block
and mention the other style when you hand over. Section 3 describes both.

## 1. Get the data: in stages, and set expectations

A year of Garmin data takes a lot of requests, and Garmin allows about 100 a minute.
The server spaces its requests out to stay under that limit (and waits and retries if
Garmin still says to slow down), so **the whole fetch takes a few minutes**. That is
expected, not a fault.

**Before the first call, tell the user**, in one or two plain sentences: gathering a
year of Garmin data takes a few minutes because Garmin limits how fast it can be
read, so please be patient. Then fetch in four stages, one `get_year_in_review` call
each, with the same `year` (and `end_date`, if any) every time:

| Stage | `sections` | What it reads | Rough time |
|---|---|---|---|
| 1 | `["profile", "activities", "fitness_age"]` | Every activity of the year | Seconds |
| 2 | `["steps", "sleep"]` | Daily steps and sleep | Under a minute |
| 3 | `["wellness"]` | Daily heart rate, stress, intensity minutes | Under a minute |
| 4 | `["devices"]` | The device behind each activity, one file each | About 2 minutes per 100 activities |

Between stages:

- Give a one-line progress note, such as "Activities are in: 145 of them. Now
  reading steps and sleep...". Use a real number from the stage you just finished.
- **Pause briefly before the next call** (a few seconds; if you have a shell, `sleep
  5` works). The server already paces each request, so this is just breathing room,
  never a reason to skip a stage. Do not run stages in parallel.
- Before stage 4, say how many activities it will read and roughly how long that
  takes. Mention that later runs are faster, as devices are cached for the session.
- **If a stage is slow or your client moves it to the background, wait for its
  result.** It is still running. Don't start it again: a second copy doubles the
  requests to Garmin. Tell the user it is still going, and use the time to build the
  slides that don't need it.

Merge the four results yourself; each returns its sections under the same keys
(`activities`, `steps`, `sleep`, `wellness`, `fitness_age`, `devices`,
`record_devices`). `record_devices` names the device behind each record (for example
`longest_distance`), for that record's attribution.

Do not page through `search_activities` or the daily tools yourself: the stages
already chunk the requests and return compact summaries. Only reach for other tools
to fill a gap, such as `get_activity` for detail on the record-setting activity.

If a stage fails or lists a section in `unavailable`, keep going with the other
stages: skip the slides that depend on the missing data and say so in one line when
you hand over. If `devices` is unavailable, use plain `Garmin` in the attribution
(section 4). Never retry a stage in a loop: Garmin's rate limit is shared by every
tool, and hammering it only makes things slower.

Read `profile.measurementSystem`: `statute_us` → miles, feet, mph; otherwise km, m,
km/h. Every distance and elevation in the summary already carries both units, so
pick the right key and never convert yourself.

If the year has no activities, say so after stage 1, skip stage 4, and offer a
smaller deck built from steps and sleep.

## 2. Plan the story (12–16 slides)

Pick the slides the data supports, in this order. Leave out any slide whose numbers
are missing or too small to celebrate (a "top 5" with two sports becomes "top 2").

| Slide | Source fields | Idea |
|---|---|---|
| Cover | `year`, `activities.count`, `first`/`last` | "<Name>'s Garmin Recap 2026" (first name only if the profile or user gives it) |
| You showed up | `active_days`, `active_weeks`, `weeks_in_range` | One huge number: days on the move |
| By the numbers | `activities.totals` | 4 big stats: distance, hours, elevation, calories |
| Put another way | `totals.distance`, `totals.elevation_gain` | Real-world comparisons (see rules) |
| Sport of the year | `sports[0]`, or `cycling` when rides dominate | Giant sport name + 3 stats + share of distance |
| Top sports | `sports` (sorted by hours) | Ranked list |
| Biggest day | `records.longest_distance` (or `most_elevation`) | Name, date, 6 stats |
| Month by month | `months` | Bar chart; call out the peak month |
| When you move | `weekdays`, `start_hours` | Weekday bars; a persona ("Weekend warrior", "Early bird", "Lunch-break athlete") |
| Indoor / virtual | `virtual` | Places ridden without leaving home (from `names`) |
| Your gear | `devices` | Activities per device as bars, with what each recorded and when; call out a new device ("New watch, since September 23") |
| Steps | `steps` | Total, daily average, best day (name the holiday if it is one) |
| Sleep | `sleep` | Total hours, average night, stage bar, typical bed/wake |
| Heart | `wellness.resting_hr_monthly_average`, `intensity_minutes` | Trend line; weekly intensity vs. the 150-minute guideline |
| Looking ahead | `fitness_age` | Fitness age, achievable age, the activity levers as "now → target" |
| Your year in one card | the best of the above | A shareable summary card of 6–8 lines |

Adapt to the athlete: a runner gets pace and longest run, a swimmer gets laps, a
hiker gets elevation. Personas should be earned by the data, not generic.

## 3. Design direction

Follow the shared rules plus the one style the user chose. Don't mix the two.

### Both styles

- **One idea per slide.** A giant number with a short label beats a bullet list.
  Use simple bar charts (months, weekdays), a stacked bar (sleep stages) and a line
  (resting heart rate) drawn from the summary's values, with the value printed on
  each bar so color is never the only cue.
- **Type:** one scale, such as 300 / 200 / 120 / 72 / 40 / 28 px on a 1920×1080 slide;
  nothing under 24 px.
- **Contrast:** body text at 4.5:1 or better. Change the background color most slides.
- **Attribution:** a small outlined label (`Garmin`, or `Garmin + Zwift`) beside each
  slide's eyebrow or heading; see section 4.
- **Motion:** elements arrive one after another, all done within about a second; bars
  grow from the baseline. Respect reduced-motion settings where the tooling allows.
- Add a one-line source note where a slide makes a comparison.

### Style 1: color block

- **Color:** high energy. A near-black (`#14121A`), a warm off-white (`#F6F2EA`) and
  2–3 loud accents (e.g. lime `#D4F55A`, orange `#FF6A3D`, violet `#5B3BE8`). Dark text
  on lime and orange; light text on violet and near-black.
- **Lettering:** an expressive display face for numbers and headings (e.g. Bricolage
  Grotesque at 800) and a clean text face (e.g. DM Sans).
- **Attribution label:** a pill.
- **Motion and decoration:** elements rise or pop in. Decorative circles add energy.

### Style 2: comic book

The deck reads like a vintage printed comic, with the user's year as the story: the
cover is an issue cover, each slide is a page or a splash panel, and the share card is
the back cover. Keep it original: no existing comic characters, logos, publishers or
catchphrases.

- **Color:** flat, four-color print. No gradients, glows or soft shadows.

  | Background | Text | Large display type only (72 px or more) |
  |---|---|---|
  | Paper `#FFF6DC` | Ink `#14110F`, red or blue | |
  | Yellow `#FFD320` | Ink | Red or blue |
  | Sky `#6CC5F0` | Ink | |
  | Red `#D3202B` | Paper or white | Yellow, outlined in ink |
  | Blue `#1769C2` | Paper or white | Yellow, outlined in ink |
  | Ink `#14110F` (one or two slides, for drama) | Paper, yellow or sky | |

- **Panels:** thick ink borders (6–8 px) with even gutters between them. Use one splash
  panel for a giant number and 2–4 panels for a set of stats. Shadows are solid ink,
  offset, with no blur.
- **Print texture:** halftone dots, and speed lines or sunbursts behind a big number.
  Keep them out from behind small text, which sits on a flat fill.
- **Hero art:** a simple, original drawing of the user's top sport (a caped cyclist, for
  example) on the cover, reused on the sport slide and the back cover.
- **Lettering:** a comic display face for headings and numbers (e.g. Bangers) and a
  readable comic text face (e.g. Comic Neue at 700), with plain fallbacks. Capitals for
  headings only.
- **Storytelling devices:** narrator caption boxes for context ("Meanwhile, in
  July..."), speech balloons for the humor, and starburst sound effects ("WHOOSH!",
  "ZZZ") that suit the sport or topic. At most one sound effect and one balloon per
  slide. They carry jokes and labels, never an invented fact or a quote credited to the
  user.
- **Attribution label:** a small ink-outlined caption box, level and in the text face,
  never a sound effect or balloon.
- **Charts** sit in a flat paper panel, with ink outlines on bars. Use one color for a
  single series, with the peak picked out in a second. For several series, use these in
  this order, which keeps neighbors distinct for color-blind viewers: `#D3202B`,
  `#1769C2`, `#B97A0A`, `#1E9A78`. Keep bars straight and to scale: no tilting or
  halftone on the data itself.
- **Motion:** panels snap in and sound effects pop.

## 4. Garmin attribution (required on every slide)

Garmin's API brand guidelines
(<https://developer.garmin.com/brand-guidelines/api-brand-guidelines/>) require a
"Garmin [device model]" attribution on every view, export and shared image built
from Garmin device-sourced data, including aggregated and derived data. For a deck:

- **Every slide** carries the attribution, so each exported page and each screenshot
  keeps it. Put it **directly beneath or next to the slide's title or heading**, in
  readable text (24 px or more on a 1920×1080 slide). Never put it only in a footer,
  a footnote, speaker notes or a tooltip.
- **Text:** use the device names from `devices[].device` (for example
  `Garmin Edge 530`) for the devices whose data the slide shows: the ride slides name
  the bike computer, steps, sleep and heart rate name the watches (several watches:
  `Garmin Forerunner 245 + 170`), a record names its device from
  `record_devices`. A slide that mixes every device, such as the totals, may name
  the main devices or say `Garmin`. With no device data, write `Garmin`. Ignore
  "Unknown device" when naming.
- **Mixed sources:** `devices` and `activities.sources` show every source. When a
  slide's numbers include another source (`ZWIFT`, for example), name both, such as
  `Garmin + Zwift`. A slide built only from another source credits that source
  (`Zwift, via Garmin Connect`), not Garmin. Never present another source's data as
  Garmin's. Steps, sleep, heart rate, stress, Body Battery and fitness age come from
  Garmin devices.
- **The share card** gets its own attribution inside the card, under its title,
  because it is the part people screenshot and post.
- Use text, not the Garmin logo: the logo may not be altered or animated and has its
  own usage rules.

## 5. Rules

- **Never invent a number.** Every figure on a slide comes from the summary (or a
  tool call you made). Round sensibly (1,307.7 mi → 1,308) and keep the same number
  identical everywhere it appears.
- **Comparisons must be true.** Use well-known reference values and state them on the
  slide: Mount Everest 8,849 m / 29,032 ft; marathon 42.2 km / 26.2 mi; Tour de
  France ≈ 3,400 km / 2,100 mi; Earth's circumference 40,075 km / 24,901 mi. Pick a
  road trip from the user's home area only if you know it and the distance is right.
- **Privacy.** Leave out weight, body fat and other body composition, GPS
  coordinates and street-level places, unless the user asks for them. City names
  from `top_locations` are fine. Virtual-ride "locations" (France, New York,
  Watopia) are game worlds, not travel.
- **Partial years:** if `end_date` is before December 31, say "so far" where it
  matters and mark the current month as partial on charts.
- Day-of-week and holidays: work them out from the date, carefully.

## 6. Build and hand over

Build the deck with whatever slide or page tooling the client offers (a slides
artifact type, a deck skill, or a single self-contained HTML file with one 16:9
section per slide). Put a short speaker note on any slide with a caveat (for example
"cycling combines road, mountain, gravel and virtual rides").

When you hand over, give the link or file, list the slides in one line each, and name
anything you left out (missing data, privacy) so the user can ask for it. Then offer
the title choice below.

## 7. Offer a custom title

Once the deck is complete, show the user its current title and ask whether they want
to customize it. Offer, in this order:

1. **The default:** "Garmin Recap <year>" (keep it as is).
2. **Three titles you make up** from their main activities of the year: the top
   entries in `activities.sports`, plus a standout record, total or habit. For a
   cyclist who also runs and rides indoors: "Two Wheels, One Big Year", "1,308 Miles
   and Counting", "Road, Run, Repeat". Write new ones for each user. Make the three
   clearly different, keep them to about 5 words so they fit the cover, and follow the
   rules in section 5: true numbers, nothing private, no other platform's recap name.
3. **Their own:** let them type any title.

Use the client's question or choice tool if it has one. If that tool adds a free-text
option itself (often called "Other"), don't add a second one. Otherwise, send a short
numbered list and say they can reply with a number or their own title.

Wait for the answer; don't pick for them. If they keep the default or don't want to
choose, the deck is already done. Otherwise use their title exactly as typed and:

- Change it everywhere it appears: the cover, the share card and the deck's own name
  or page title. Keep the year visible on the cover if the new title leaves it out.
- Leave the Garmin attribution labels in place (section 4). A custom title never
  replaces them.
- Check that a long title still fits the cover and share card, and reduce its size if
  it doesn't.
- Update the same deck. Don't fetch the Garmin data again.
