# Building and publishing

## Local build and checks

From a clean checkout, using Python 3.12:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install build twine
python -m build
python -m twine check --strict dist/*
```

The project version lives in `pyproject.toml`. Build the source distribution
and wheel together; by default `python -m build` builds the wheel from the
source distribution. Install the exact wheel in a separate environment for a
smoke test. The package is an external LinkML Validator plugin and a Python
library, not a separate CLI. LinkML loads it by dotted class path; see the
configuration files in `examples/`.

## Configure Trusted Publishing and release

1. Confirm the public repository, license, distribution name, and version.
   Create the GitHub `pypi` environment before publishing; restrict deployments
   to reviewed release tags and enable reviewer protection if available.
2. Create a [pending PyPI Trusted Publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
   for `linkml-incremental-validator` with the actual GitHub owner, repository
   `linkml-incremental-validator`, workflow filename `package.yml`, and
   environment `pypi`. If the project already exists under your PyPI account,
   configure a trusted publisher on that project instead. Do not create an API token.
3. Run **Build and check Python distributions** without selecting **Publish**
   to review the artifacts. Pull requests also build and test without uploading
   to PyPI.
4. Open a release PR to update `pyproject.toml` and move the relevant
   `[Unreleased]` notes to a dated release in `CHANGELOG.md`. After CI passes
   and the PR merges, publish a stable GitHub Release with the matching
   `v<version>` tag on that exact commit and use the dated changelog as the
   release notes. The workflow checks the tag, changelog and main ancestry,
   then publishes the checked distributions to PyPI. Drafts, prereleases,
   tags without a published release and ordinary PRs do not auto-publish.
5. Verify the files and provenance on PyPI, then install the pinned version in a
   fresh environment. PyPI does not allow replacing an already uploaded file;
   if a released file is wrong, use a new version.

If automatic publication fails, check the release's workflow run and fix the
cause before retrying. If no files have reached PyPI, you can also run Actions
against the same tag with **Publish** selected. Never move a published tag.

No PyPI project or Trusted Publisher is created by the build-only workflow.
