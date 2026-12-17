# Contributing

Use a topic branch and open a pull request. Describe the behavior affected,
why the change matters, and how it was verified. Keep the standalone install
usable without a database, LinkML Store, or telemetry. See [AGENTS.md](AGENTS.md)
for architecture and verification guidance.

## Changelog and releases

We use [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

- Add notable user-visible changes to `[Unreleased]` in [CHANGELOG.md](CHANGELOG.md)
  in the same PR. Use the category that fits: Added, Changed, Deprecated,
  Removed, Fixed, or Security. Omit empty category headings.
- Write concise English entries for users. Explain behavior changes,
  compatibility implications, or limitations. Do not paste commit logs or
  include private integration details. Routine internal work needs no entry
  unless it changes an observable contract.
- At release time, move the pending entries to a dated version section
  (`YYYY-MM-DD`), restore an empty `[Unreleased]` section, and update the
  comparison links. Keep newest versions first and leave past entries intact
  absent a factual correction.
- A release PR bumps the version and updates the changelog. Release notes
  summarize the most useful changes and link to the changelog. Verify the
  distribution before tagging or publishing; follow [RELEASING.md](RELEASING.md).
