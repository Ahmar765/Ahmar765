# Animated GitHub profile cards

Copy the contents of `profile-ready/` (or extract `animated-profile-ready.zip`) into **Ahmar765/Ahmar765** and push. The package includes only the new profile system, README and workflow. This workspace's previous README is preserved separately in `profile/previous-readme.md`.

## Render

```sh
python -m pip install fonttools pillow
python profile/render.py
```

Set `GITHUB_TOKEN` in your environment to enable GitHub GraphQL. Never put a token in a file or commit it. The supplied GitHub Action injects the repository's built-in token, runs daily at 06:23 UTC, on a manual dispatch, and on changes to `profile/**`. It commits **only `profile/cards/`**, and only if those files changed. No additional secret is required for public profile statistics. A token's access controls determine whether private contribution counts are available.

The checked-in preview explicitly uses **sample GitHub statistics and sample achievements** because this development session has no GraphQL token. Your name, saved GitHub avatar, contacts, repository names and project descriptions are real. Running the workflow replaces sample statistics with live results. A network or permission error preserves the last successful GraphQL snapshot and marks it **CACHED GITHUB** with its original date. With no prior successful snapshot, the renderer uses deterministic, clearly labelled sample values. Achievements have their own independent source label.

```sh
# Motionless final scene (same output filenames)
STATIC=1 python profile/render.py

# Reproducible offline fixtures in a separate directory
PROFILE_OFFLINE=1 PROFILE_DATE=2026-12-02 PROFILE_OUTPUT=build/profile-static STATIC=1 python profile/render.py
```

PowerShell equivalents use `$env:STATIC='1'` and `$env:GITHUB_TOKEN='…'` before running Python. Clear `STATIC` to generate animated cards again. `PROFILE_OFFLINE=1` forces fixtures and makes no network requests.

## Personal details

Edit `profile/config.json`, then rerun the script and commit `README.md`, the configuration and the rendered cards together. College, years and location are omitted as requested. The five confirmed core skills are Flutter, React Native, React, PHP and Python. The 36-tool ring is explicitly labelled as core skills plus an editable ecosystem inventory, rather than a claim of proficiency in every tool.

The four selected recent repositories are **Reporting-System**, **opportunity-radar**, **Billing-system** and **job-finder**. Reporting-System has no API description, so its concise summary comes from its public README. The configured projects stay fixed so the card and README link always point at the same repository; the daily API refresh updates matching project metadata. Choose new projects in the config and rerender README when you want to rotate them.

Your email is `ahmersohail4567@gmail.com`; LinkedIn is `https://www.linkedin.com/in/m-ahmarr/`. The other five buttons lead to GitHub destinations. Coding-platform cards say **Not connected**; no accounts or competitive-programming counts were invented. If you later add those accounts, extend the configuration and the `platform()` renderer together.

## Data definitions

- Commit count: contributions during GitHub's trailing-year contribution collection. PR and issue counts: account totals. Stars: sum across owned public repositories, paginated in batches of 100. Public repo count, followers, contributed-to repo count and account creation date come from GraphQL.
- Languages: bytes across owned public non-fork repositories, with a percentage legend. Languages beyond the first five are grouped into Other. Byte share measures repository content, not skill.
- Calendar: the latest 53 Sunday-first weeks, with days outside the actual API range omitted. The final week can be partial. Hover titles include each date/count; the busiest day is identified. GitHub may suppress SVG tooltips when displayed as an image, so the peak also has a visible caption.
- Current streak: counts backward from the latest calendar day; an unfinished today with zero contributions still allows a streak ending yesterday. Longest streak and total contributions are limited to the fetched calendar window; both date ranges are shown.
- Rank coin and trophies are local heuristics, explicitly labelled. They are not official GitHub awards. Trophy thresholds are in `trophies()`; rank thresholds are in `rank()`.
- Achievement names and tier chips are parsed from the public achievements HTML, an undocumented surface that can change. Glyphs are original drawings, not copied GitHub badge artwork. An unavailable or unparseable page produces labelled sample badges.

## Image sandbox and accessibility

Every SVG is self-contained: one inline style block, base64 subset WOFF fonts, embedded PNG avatar and local vector paths. There is no JavaScript, `foreignObject`, remote image, external CSS or external font dependency. README owns the clickable project and contact links. The profile-view badge is the one external README image.

The renderer measures text with the source fonts' `hmtx` advances, disables kerning and ligatures for matching layout, and embeds per-card, per-weight character subsets. All text and attributes are escaped as XML. Each SVG has an accessible title and description; README images have alternative text.

For reduced motion, SVGs switch to a complete static copy of the scene. The SMIL-animated branch is hidden, since CSS alone cannot pause SMIL consistently. The visible static scene has no SMIL nodes, and CSS motion selectors are scoped to the animated branch. `STATIC=1` removes the animated branch and all animation elements entirely.

## Verification

```sh
python -m unittest discover -s profile -p 'test_*.py'
npm install --no-save playwright
npx playwright install chromium
node profile/verify.cjs
```

`verify.cjs` opens **all 26 SVGs in headless Chromium**, checks text bounds and overlap, compares browser widths to source-font measurements, captures reduced-motion and animated views, and loads every SVG through an `<img>` data URI. It also checks all static cards if `build/profile-static/` exists. `CHROME_PATH` selects an installed Chrome, and `PLAYWRIGHT_MODULE` optionally points to an installed Playwright module. QA screenshots and the JSON report are written to `build/profile-qa/`.

The Python checks cover GraphQL pagination and language aggregation, streak boundaries, achievement tier parsing, XML escaping, exact subset character maps, SMIL timeline consistency, self-contained image dependencies and README file references. Browser rendering is verified locally; GitHub's image cache and playback timing remain controlled by GitHub.

When merging into an existing profile repository, retain unrelated files. The older `update-profile-art.yml` workflow in this development workspace is unrelated to the new card system and is deliberately excluded from the ready-to-push package.
