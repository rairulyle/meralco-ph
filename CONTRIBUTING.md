# Contributing to MERALCO PH API

Thanks for your interest in contributing! This project benefits from community input, and we'd love to have your help.

## How to Contribute

1. **Fork** the repository
2. **Create a branch** for your feature or fix (`git checkout -b feat/my-feature`)
3. **Make your changes** and test them
4. **Submit a Pull Request** back to this repo

Please open a PR rather than maintaining a separate fork — it helps the whole community benefit from improvements.

## Development Setup

```bash
git clone https://github.com/rairulyle/meralco-ph.git
cd meralco-ph
pipenv install --dev
```

### Running the API

```bash
pipenv run start
```

### Running Tests

```bash
pipenv run test
```

## Guidelines

- **Keep changes focused.** One PR per feature or fix.
- **Write clear commit messages.** Use conventional commits when possible (e.g., `feat:`, `fix:`, `docs:`).
- **Test your changes.** Run `pipenv run test` before submitting.
- **Update the CHANGELOG.** If your change is user-facing, add an entry under `[Unreleased]` in `CHANGELOG.md`.
- **Don't bump the version.** Version bumps are handled by the maintainer during release.

## MERALCO Rates Archive Changes

MERALCO lists the residential bills PDFs on its [rates archive page](https://www.meralco.com.ph/governance/regulatory/rates-archive). The file names are not predictable, so the parser reads the links from the page: entries with `data-category="typical-consumption-level"`, matched to a month by their link text (`December 2026`). If the page changes:

1. Check the markup of a "Typical Consumption Level" entry on the archive page
2. Update `_RatesArchiveParser` in `src/parser.py` and `tests/fixtures/rates_archive.html`
3. Include the old and new markup in your PR description

If the PDF table structure changes (e.g. different row labels or column layout), update `parse_residential_bills()` in `src/parser.py`.

## Reporting Issues

- Use [GitHub Issues](https://github.com/rairulyle/meralco-ph/issues) to report bugs or suggest features.
- Include steps to reproduce for bug reports.
- Check existing issues before opening a new one.

## Release flow (maintainer)

Releases are tag-driven. The `docker-publish.yml` workflow triggers on `v*` tag pushes and publishes two multi-arch images (amd64 + aarch64) to GHCR: `meralco-ph` (standalone) and `meralco-ph-addon` (HA add-on).

The add-on's `config.yaml` uses `image: ghcr.io/rairulyle/meralco-ph-addon`, so HA Supervisor pulls the tag matching `version:`. That tag must exist on GHCR before users can install or update.

To cut a release:

1. On a branch, bump `version:` in `config.yaml` and update `CHANGELOG.md`.
2. Merge the branch into `main`.
3. Tag `main` with `vX.Y.Z` (matching the new version) and push the tag.
4. Wait for CI to finish publishing both images.
5. Users see the new version in the HA add-on store or via `docker pull`.

Steps 2 and 3 must be in that order. If you tag before merging, the workflow builds the old code under the new tag.

## License

By contributing, you agree that your contributions will be licensed under the [MIT License](LICENSE).
