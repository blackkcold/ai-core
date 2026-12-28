"""Build once from Git, then check the same release files on both platforms."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def version():
    value = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    if value != json.loads((ROOT / "RELEASE_MANIFEST.json").read_text("utf-8"))["version"]:
        raise ValueError("Release manifest version mismatch")
    return value


def names(ver):
    stem = "blackkcold_ai_core-" + ver
    return [stem + "-py3-none-any.whl", stem + ".tar.gz", "BUILD.json"]


def checksums(folder, ver):
    return "".join(f"{hashlib.sha256((folder / name).read_bytes()).hexdigest()}  {name}\n"
                   for name in names(ver))


def verify(folder, ver, sha, expected_digest=None):
    expected = set(names(ver)) | {"SHA256SUMS"}
    if {f.name for f in folder.iterdir()} != expected:
        raise ValueError("Unexpected or missing release files")
    if (folder / "SHA256SUMS").read_bytes() != checksums(folder, ver).encode():
        raise ValueError("Distribution checksum mismatch")
    if expected_digest is not None and digest(folder) != expected_digest:
        raise ValueError("Checksum file differs from the build job")
    evidence = json.loads((folder / "BUILD.json").read_bytes())
    if evidence["commit"] != sha or evidence["version"] != ver:
        raise ValueError("Wrong source revision or version")


def digest(folder):
    return hashlib.sha256((folder / "SHA256SUMS").read_bytes()).hexdigest()


def build(folder, ver, sha):
    import setuptools
    folder.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # Always build from committed files, never local build/ or egg-info.
        with zipfile.ZipFile(io.BytesIO(git("archive", "--format=zip", sha))) as archive:
            archive.extractall(root)
        env = dict(os.environ, SOURCE_DATE_EPOCH=git("show", "-s", "--format=%ct", sha).decode().strip())
        subprocess.run([sys.executable, "-c",
                        "import sys, setuptools.build_meta as b; b.build_sdist(sys.argv[1])",
                        str(folder)], cwd=root, check=True, env=env)
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-build-isolation",
                        "--no-cache-dir", "--no-deps", "--no-index", "-w", str(folder),
                        str(folder / names(ver)[1])], cwd=tmp, check=True, env=env)
    evidence = {"version": ver, "commit": sha, "python": sys.version.split()[0],
                "setuptools": setuptools.__version__, "run_id": os.getenv("GITHUB_RUN_ID")}
    (folder / "BUILD.json").write_bytes((json.dumps(evidence, indent=2) + "\n").encode())
    (folder / "SHA256SUMS").write_bytes(checksums(folder, ver).encode())


def smoke(folder, ver):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        subprocess.run([sys.executable, "-m", "venv", "env"], cwd=root, check=True)
        scripts = root / "env" / ("Scripts" if os.name == "nt" else "bin")
        suffix = ".exe" if os.name == "nt" else ""
        python = scripts / ("python" + suffix)
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONPATH": "", "AI_CORE_STATE_DB": ":memory:"}
        # Rebuild offline from the sdist, then reinstall the exact release wheel.
        wheel, source, _ = names(ver)
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-build-isolation",
                        "--no-cache-dir", "--no-deps", "--no-index", "-w", tmp,
                        str(folder / source)], cwd=root, check=True, env=env)
        for path in (root / wheel, folder / wheel):
            subprocess.run([python, "-m", "pip", "install", "--force-reinstall",
                            "--no-index", "--no-deps", str(path)],
                           cwd=root, env=env, check=True)
            subprocess.run([python, "-I", ROOT / "ci/installed_smoke.py", ver],
                           cwd=root, env=env, check=True)
            result = subprocess.check_output([scripts / ("ai-core" + suffix), "search-providers"],
                                             cwd=root, env=env)
            if not json.loads(result)["providers"]:
                raise ValueError("Empty installed provider registry")
            cli = scripts / ("ai-core" + suffix)
            catalog = json.loads(subprocess.check_output([cli, "pricing", "catalog"], cwd=root, env=env))
            if not catalog["candidate_only"] or catalog["requests"] or len(catalog["rows"]) < 6:
                raise ValueError("Missing offline price candidates")
            print("Installed candidate catalog passed", flush=True)
            book = json.loads(subprocess.check_output([cli, "pricing", "list"], cwd=root, env=env))
            route = book["rows"][0]
            args = [cli, "pricing", "quote", "--provider", route["provider"], "--model", route["model"],
                    "--tier", route["tier"], "--input", "1000", "--output", "100",
                    "--cache-read", "100", "--cache-write", "0"]
            quoted = subprocess.run(args, cwd=root, env=env, capture_output=True)
            value = json.loads(quoted.stdout)
            if route["effective_from"] <= value["as_of"] < route["expires"]:
                if quoted.returncode or value["status"] != "estimate" or value["authoritative"]:
                    raise ValueError("Installed quote failed")
            elif quoted.returncode != 2 or value["amount"] is not None:
                raise ValueError("Out-of-window quote accepted")
            ledger = root / "empty.db"
            usage = subprocess.check_output([cli, "billing", "usage", "--tenant", "fixture"], cwd=root,
                                            env={**env, "AI_CORE_STATE_DB": str(ledger)})
            if json.loads(usage)["latest_100"] or ledger.exists():
                raise ValueError("Unexpected shadow data or write")
            print("Installed offline pricing and billing passed", flush=True)
            report = json.loads(subprocess.check_output(
                [scripts / ("ai-core" + suffix), "free-models", "--provider", "openrouter", "--doctor"],
                cwd=root, env={**env, "OPENROUTER_API_KEY": "", "AI_CORE_PORT": "invalid"}))
            row, = report["records"]
            if report["network_checked"] or "missing_credential" not in row["warnings"]:
                raise ValueError("Installed offline access check failed")
            print("Installed offline access doctor passed", flush=True)
            for db in (":memory:", str(root / "ledger.sqlite3")):
                response = subprocess.check_output([scripts / ("ai-core-mcp" + suffix)], cwd=root,
                    env={**env, "AI_CORE_STATE_DB": db},
                    input=b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
                if json.loads(response)["result"] != {}:
                    raise ValueError("Installed MCP ping failed")
            if not (root / "ledger.sqlite3").is_file():
                raise ValueError("Missing persistent ledger")
        # Copy the host and conformance tests out of the checkout. Only the
        # installed wheel supplies aicore. SDK packages remain optional.
        for file in ("examples/private_sdk.py", "tests/test_private_sdk.py"):
            target = root / file
            target.parent.mkdir(exist_ok=True)
            target.write_bytes((ROOT / file).read_bytes())
        subprocess.run([python, "-I", root / "tests/test_private_sdk.py", "-v"],
                       cwd=root, env=env, check=True)
        print("Installed private chat adapters passed (without optional SDKs)", flush=True)
        subprocess.run([python, "-I", ROOT / "ci/search_capsule_smoke.py", scripts / ("ai-core" + suffix)],
                       cwd=root, env=env, check=True)
        subprocess.run([python, "-I", ROOT / "ci/mcp_smoke.py", scripts / ("ai-core-mcp" + suffix)],
                       cwd=root, env=env, check=True)
        subprocess.run([python, "-I", ROOT / "ci/image_smoke.py", scripts / ("ai-core" + suffix)],
                       cwd=root, env=env, check=True)
        subprocess.run([python, "-I", ROOT / "ci/image_capsule_smoke.py", scripts / ("ai-core" + suffix)],
                       cwd=root, env=env, check=True)
        subprocess.run([python, "-I", ROOT / "ci/budget_smoke.py", scripts / ("ai-core" + suffix)],
                       cwd=root, env=env, check=True)
        subprocess.run([python, "-I", ROOT / "ci/profile_smoke.py", scripts / ("ai-core" + suffix)],
                       cwd=root, env=env, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["build", "smoke", "verify", "report"])
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    folder = args.directory.resolve()
    sha = git("rev-parse", "HEAD").decode().strip()
    if sha != os.getenv("GITHUB_SHA", sha):
        raise SystemExit("Checkout does not match the workflow commit")
    ver = version()
    if args.mode == "build":
        build(folder, ver, sha)
    verify(folder, ver, sha, os.getenv("EXPECTED_DIGEST"))
    if args.mode == "build" and "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print(f"digest={digest(folder)}", file=output)
    if args.mode == "report":
        release = json.loads(Path("published.json").read_bytes())
        if (release["isDraft"] or release["isPrerelease"] or release["name"] != f"AI Core v{ver}"
                or release["body"].replace("\r\n", "\n").strip()
                != (ROOT / "RELEASE_NOTES.md").read_text("utf-8").strip()):
            raise SystemExit("Published metadata mismatch")
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            print(f'[{ver}]({release["url"]}) at {sha}\n\n```\n{checksums(folder, ver)}```', file=summary)
    if args.mode in {"build", "smoke"}:
        smoke(folder, ver)
    print("Verified", ver, sha, args.mode)
