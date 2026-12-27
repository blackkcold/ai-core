# Installing and checking AI Core

Choose a stable [GitHub Release](https://github.com/blackkcold/ai-core/releases/latest).
Use its wheel command in an activated Python 3.11+ virtual environment.
The Python wheel includes the registry, CLI, MCP server and embedded runtime.
For the standalone SDKs, SwiftPM and Docker, use the repository at the same tag.
No package is published to PyPI by this workflow.

## Offline checks

Download all four attached files into a fresh directory. Ignore GitHub's
automatically generated repository archives for this check. Run the following
in that directory before installation.

```sh
python -c "import hashlib,pathlib,sys; p=pathlib.Path; lines=p('SHA256SUMS').read_text().splitlines(); sys.exit(0 if len(lines)==3 and all(hashlib.sha256(p(s[66:]).read_bytes()).hexdigest()==s[:64] for s in lines) else 1)"
```

A nonzero exit means stop. Match the commit in BUILD.json against the Git tag
and compare the digests with the main workflow's release summary. Checksums
detect corruption. Anyone able to replace all files could also rewrite the
checksums. The record is unsigned. No signing keys or OIDC claims are used.

Install the downloaded wheel using its actual filename in place of WHEEL_FILE.

```sh
python -m pip install --no-index --no-deps WHEEL_FILE
ai-core search-providers
```

To reinstall, add `--force-reinstall`. For rollback, keep the previous virtual
environment and switch back to it or install a verified earlier wheel there.
The previous source-only baseline is available with Git and build dependencies
using `python -m pip install --force-reinstall --no-deps git+https://github.com/blackkcold/ai-core.git@v1.5.0`.
Check the version with `python -c "import aicore; print(aicore.__version__)"`.
Keep the existing state database and quota history. Test with a separate
synthetic database before switching any live caller.

## Release operations

1. Update pyproject.toml, runtime version, release manifest, changelog and
   release notes together. Use the exact main subject `chore(release): vX.Y.Z`.
2. Linux exports the exact checkout from Git into a temporary directory,
   builds the sdist and derives the wheel from it. Linux and Windows each
   rebuild from the sdist, install, then reinstall the release wheel in a
   clean environment. Both run console scripts and embedded offline search.
   Locally, run `python ci/distributions.py build dist` in a clean committed
   checkout with setuptools 84.2.1 and current pip. Use a new output directory.
3. The full matrix and aggregate gate must pass. The existing release job
   alone has contents write permission. It compares the download to the
   build job's checksum digest, checks main and tag availability, and uploads
   the tested files. It then downloads the assets and checks tag, bytes and
   release notes. Record the run, tag, commit, digests and exceptions.
4. If publication stops, inspect the tag, draft, public release and assets
   before retrying. A read-back failure can occur after publication. Do not
   overwrite existing tags or assets. Recheck downloaded files with
   `python ci/distributions.py verify DIRECTORY` from the exact tagged checkout.
   Correct an issued release with a new patch version.

This repeats the build and verification procedure. Timestamps and build
environments can differ across runs. The workflow promotes the same tested
files and makes no claim of bit-for-bit reproducibility across machines.
