# Plan: Material 3 Expressive progress indicators, an animated splash preview, a custom logo

Status: planned, answers from the user are in section 1. Part of 1.2.0 (nothing is tagged until the release candidate is tried).
I have not been able to read the m3.material.io page from here (it is rendered by script); the shapes below are the Expressive spec as I know it, and the first
thing to do on the user's screen is compare.

## 1. Decisions

- One indicator at a time on the splash: a **ring** around the distro logo or the **straight bar**, chosen by a setting (`PLYMOUTH_INDICATOR=ring|bar`).
  Default `ring` where there is a logo to put it around (list and split: the row's cookie, the left entry; rail: the big cookie), `bar` where there is none
  (`COOKIE=off` in rail). The existing `PLYMOUTH_BAR=indeterminate|progress` stays: it is the behaviour (sweeps, or fills as the boot goes on), whichever shape.
- Not GRUB's countdown: its theme engine draws a straight bar or ticks and cannot animate a wave.
- Also: the editor, the installer TUI, the website (user's choice).
- The splash preview in the editor moves (section 4); the editor can set a custom logo (section 5).

## 2. The shape (both indicators)

What is wrong now: the track is one full-length picture under the wave, so the straight bar stays visible below the wave. In the spec the active part is
the wave, then a **gap**, then the **track for the rest only**; the track ends with a **stop dot** (bar). The amplitude is **flat at 0 and at 100 %** and
grows in between. The ring is the same on a circle: wavy arc from the top, clockwise; a gap on both ends; the track is the rest of the circle (no stop dot).
Indeterminate: a wavy arc of changing length turning round, the wave travelling.

Done with dots (the script's only way to draw): active dots (the wave), track dots (a plain line or circle, half-stroke apart), a stop dot. A dot is shown
when it is outside the gap of the active part, so nothing sits under the wave.

## 3. Where, in order

1. Splash (`material-plymouth`): `theme.py` script and preview, `layers.py` assets (track dot), the setting and its question, tests, the site's GIF.
2. Editor: `WavyProgress` follows the same shape (gap, stop dot, flat ends) and gets a ring variant; the ring runs around a part's icon while it applies.
3. Installer TUI: a text wave on steps that report a fraction (the theme render), spinner and clock on the others.
4. Website: the ring and bar in the hero and the "how it works" steps.

## 4. A preview that moves

The editor's splash preview is one still, rendered from the real layers. Moving it: the still is rendered without the indicator and the browser draws the
indicator over it with the numbers the script has (centre, radius, stroke, wavelength, amplitude, gap), looping 0 to 100 % so the fill is seen; the backgrounds
and the cookie are not turning in it (they would need a frame per turn); the real splash does. The numbers come from the script text, as the preview already
does, so the two cannot drift.

## 5. A custom logo (the cookie's logo, now the firmware's)

Today the logo is the firmware's (BGRT) or the penguin, as a dark silhouette on the cookie. New: `LOGO_FILE` in the shared settings, an image the user
uploads in the editor (PNG, JPEG, WebP or SVG-free: no SVG, it is script-bearing), kept in `/var/lib/material-boot/logo.png`, resized and made a silhouette like
the firmware one (or kept in colour, a choice). `machine_logo` reads it first; the editor shows it in every preview. Needs: an upload endpoint (size limit,
decoded and re-encoded by Pillow, never stored as sent), the helper writes it (root), GRUB's `machine-logo.png` and Plymouth read it. Question left for the
user: silhouette or colour.

## 6. Checks

Unit tests for the geometry (gap, stop dot, flat ends, nothing under the wave), mutation checks, the script run under Plymouth in the Xvfb recorder
(`ci/record_gif.sh`) for a look at the frames, the editor in Chrome (screenshots), a Fedora container for the upload and the helper.
