# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.2.0] - 2026-12-22

### Added
- `--report` writes an illustrated, self-contained HTML report
  (`psn_report_<date>.html`) and a 1200x1200 share card (`psn_card_<date>.svg`).
  It has six charts, each with a table view under it. Implies `--analyze`.
- The card is also saved as `psn_card_<date>.png` when Chrome or Chromium is
  already installed. No new dependency. `--no-png` skips it.
- `--card-label TEXT` sets the heading on the share card.
- `--wishlist` keeps a local price history in `wishlist_price_log.jsonl`. Sony
  only reports today's price, so this is how you find out whether a discount is
  any good. It adds a row only when a price moves, and skips unreleased games.
  `psnstats.pricelog.price_summary()` reads it back. `--no-price-log` opts out.
- The wishlist export has nine new columns, mostly PS Plus fields Sony was
  already sending: `sku_id`, `service_branding`, `upsell_service_branding`,
  `upsell_text`, `is_plus_price`, `has_plus_upsell`, `is_free`, `is_exclusive`
  and `is_tied_to_subscription`. "This is the member price" and "there's a
  member price you're not getting" are separate columns on purpose. In the CSV
  they sit before `box_art_url`, so read columns by name.
- `--enrich` adds how-long-to-beat hours and genres to the wishlist, as six more
  columns (`hours_main`, `hours_complete`, `hours_source`, `genres`,
  `matched_title`, `match_confidence`). Hours come from HowLongToBeat with IGDB
  as fallback, genres from IGDB. Requires `--wishlist`, and sends your wishlist's
  game titles to those two services.
- Enrichment matches by title, so it runs through a confidence gate. Anything
  below the gate is left unmatched instead of guessed. Results are cached in
  `wishlist_enrichment.json`.
- Optional extra `awesome-psnstats[hltb]` for HowLongToBeat. IGDB needs a free
  Twitch client ID and secret and no extra dependency. Either one is enough.

### Security
- CSV exports now neutralize formula injection: any text cell that
  starts with a spreadsheet formula trigger (`= + - @` or tab/CR) is prefixed
  with `'` so a crafted game title or wishlist name can't execute as a formula
  when the file is opened in Excel/Sheets.
- Redact the NPSSO token from any unexpected error surfaced during
  authentication, so it can never echo back to the terminal, shell logs, or CI.

### Fixed
- `--wishlist` on a forbidden wishlist now reports the error and still prints
  the files-written summary instead of an "unexpected failure".
- `--trophies` skips a batch that hits a rate limit (429), a server error, or a
  dropped connection, as documented, instead of aborting the run. A rejected
  session token still aborts.
- `--limit 0` is rejected; it used to silently mean "no limit".
- The friction-tolerance abandon rate counts a game once even when it is both
  early- and late-abandoned, so it can no longer exceed 100%.

[1.2.0]: https://github.com/t3chnaztea/awesome-psnstats/releases/tag/v1.2.0

## [1.1.1] - 2026-07-12

Docs-only release; no code changes.

### Changed
- README rewritten in a plain, instructional style modeled on psnawp's:
  install, getting started with the npsso steps and a worked example, then
  reference sections. Competitive positioning removed; a Credit section
  (psnawp, andshrew's endpoint documentation) added. This refreshes the
  PyPI project page.

[1.1.1]: https://github.com/t3chnaztea/awesome-psnstats/releases/tag/v1.1.1

## [1.1.0] - 2026-07-12

### Added
- `--wishlist`: export your store wishlist to `wishlist.csv` / `wishlist.json`
  (stable, un-dated filenames, like `preferences.json`). Own account only;
  Sony exposes no public wishlist, so it cannot combine with `--user`. Items
  carry name, product id, kind (Product vs pre-release Concept), platforms,
  edition classification, current base/discounted price with sale text, and
  box art URL.
- A wishlist-ranking starter prompt in the README: hand `wishlist.json` plus
  `preferences.json` to an LLM and get the wishlist ranked against how you
  actually play.

### Notes
- The wishlist endpoint is an undocumented persisted GraphQL query (the one
  the PS App uses). If Sony rotates it, `--wishlist` fails with a clear error
  and exit `1`; the library export still completes first.

[1.1.0]: https://github.com/t3chnaztea/awesome-psnstats/releases/tag/v1.1.0

## [1.0.1] - 2026-07-12

Hardening pass from a post-ship review. No behavior change to a normal run.

### Added
- `--format md` now implies `--analyze` instead of silently writing nothing.
- Warning when the NPSSO token file is group/world-readable, and a distinct
  message when it exists but can't be read (no longer silently ignored).

### Changed
- Unexpected errors now print one clean line and exit `1` instead of dumping a
  raw traceback; the full traceback prints only with `--verbose`.
- `--npsso` help and the README security section note that inline tokens land
  in shell history and `ps` output; prefer `--npsso-file` or `$PSN_NPSSO`.
- Release workflow publishes to PyPI via Trusted Publishing (OIDC) again, with
  least-privilege `permissions` blocks; no stored PyPI token.

[1.0.1]: https://github.com/t3chnaztea/awesome-psnstats/releases/tag/v1.0.1

## [1.0.0] - 2026-07-12

Initial public release.

### Added
- Export PS4/PS5 play history (playtime, play count, last played) to CSV and JSON.
- `--analyze`: per-game enjoyment scoring, five player traits, and a stable
  `preferences.json` taste profile with an `agent_features` block for AI agents.
- `--trophies`: optional trophy-completion enrichment (fills completion and
  abandonment signals).
- `--compare PATH`: diff a run against a previous `preferences.json`
  (new titles, hours gained, trait drift).
- `--user`, `--platforms`, `--min-hours`, `--limit`, `--top`, `--sort`,
  `--format csv,json,md,all`, and verbosity/color controls.
- Markdown and ASCII reports; NPSSO auth via flag, file, or environment variable.
- Meaningful exit codes: `0` ok, `1` fatal, `2` auth, `3` nothing matched.

[1.0.0]: https://github.com/t3chnaztea/awesome-psnstats/releases/tag/v1.0.0
