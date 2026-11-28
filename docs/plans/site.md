# The one-liner and the website

Decisions (the maintainer, 2026-11-28): the site lives in this repository (`site/`, published by a Pages workflow at `https://lucacraft89.github.io/material-boot-core/`); the script installs the **latest GitHub release** after verifying its checksum; it re-attaches to the terminal so the screen works; the page has the install command with tabs, screenshots, features/how-it-works/FAQ, a light/dark toggle. Base colour: forest green (`#0B3D2E`, the editor's seed).

## The command
```sh
curl -fsSL https://lucacraft89.github.io/material-boot-core/install.sh | bash
curl -fsSL https://lucacraft89.github.io/material-boot-core/install.sh | bash -s -- --with plymouth   # options after `-s --`
```
## What `site/install.sh` does (bash or sh; no root until the installer asks)
1. needs `curl` or `wget`, `tar`, and `sha256sum` or `shasum`; says what is missing.
2. finds the newest release from the redirect of `/releases/latest` (no API, no rate limit); `MATERIAL_BOOT_VERSION=1.2.0` pins one.
3. downloads `material-boot-<v>.tar.gz` and its `.sha256` into a temp directory, **verifies it** (stops on a mismatch), unpacks it.
4. runs the bundle's `install.sh` with your options (which verifies `SHA256SUMS` inside and asks for sudo itself). Stdin is re-attached to `/dev/tty` so the screen works; with no terminal at all it adds `--yes`. The temp directory is removed at the end.
5. `MATERIAL_BOOT_BASE` points the download elsewhere (tests, mirrors). Nothing else is read from the environment.

Honest limit: piping a script to a shell trusts the site and GitHub. The page says so and offers the manual route (download, `sha256sum -c`, read `install.sh`).

## The site (`site/`, no build step, no framework)
One page, Material 3 Expressive in forest green: tonal palette tokens (generated from the seed by `scripts/gen_site_tokens.py` with the vendored colour science, light and dark), Google Sans Flex from `assets/fonts`, large rounded shapes, a morphing "cookie" hero shape, tonal surfaces, spring-like easing, reveal-on-scroll, `prefers-reduced-motion` respected, mobile first (one column, 16 px gutters, no horizontal scroll). Sections: hero with copy-able command and distro tabs · what you get (menu, splash, editor) with screenshots · features · how the installer works (the screen, keep-or-edit, safety nets) · FAQ (update, remove, Ventoy, immutable, trust) · footer with the GitHub link. Screenshots are the real ones from the test suites, copied into `site/img/` (kept small).

## Tests
`tests/test_site.py`: the script against a local HTTP server that serves a bundle (latest resolves, checksum mismatch stops, options pass through, no terminal adds `--yes`, missing tools are named, shellcheck-clean); the page (every image and link exists, the command on the page equals the one in the script's header, tokens are up to date, no external requests). Browser check: Chrome screenshots at phone and desktop width, light and dark.

## Before it goes live
Release 1.2.0 must exist (the script installs the latest release). Pages must be enabled for the repository (Settings → Pages → GitHub Actions), which I cannot do from here.

## State
Built: `site/install.sh` (tested against a local server, shellcheck-clean), `site/` page (Chrome-checked at phone and desktop width, light and dark), `.github/workflows/pages.yml`, `tests/test_site.py`. Not live until release 1.2.0 exists and Pages is enabled (Settings -> Pages -> Source: GitHub Actions).
