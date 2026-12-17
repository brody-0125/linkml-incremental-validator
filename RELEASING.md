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

## First PyPI release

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
4. Once public release is approved, create the tag matching the project version
   (for example, `v0.1.0`). Dispatch the workflow against that tag with
   **Publish** selected. The build checks the full tag against the version before
   the publication job can upload the checked artifacts.
5. Verify the files and provenance on PyPI, then install the pinned version in a
   fresh environment. PyPI does not allow replacing an already uploaded file;
   if a released file is wrong, use a new version.

No PyPI project or Trusted Publisher is created by the build-only workflow.
