"""Select additional jobs. Python and offline contracts always run on Linux."""
import os
import subprocess

SDK = {"swift", "typescript", "kotlin"}
PACKAGE = {"package", "windows"}
ALL = SDK | PACKAGE | {"container"}
SHARED = {
    "aicore/openapi.py", "aicore/service.py", "aicore/mcp.py",
    "aicore/generator.py", "aicore/errors.py", "aicore/search.py",
    "aicore/search_evidence.py", "aicore/llm.py", "aicore/models.py",
    "aicore/providers.json", "aicore/registry.py",
}


def classify(paths, *, full=False):
    if full or not paths:
        return ALL
    jobs = set()
    for path in paths:
        if path == "catalog/README.md" or path.startswith("docs/") or ("/" not in path and (
                path.endswith(".md") or path in {"LICENSE", "NOTICE", "LICENSE.txt"})):
            continue
        if path in {"catalog/stable/models.json", "catalog/stable/manifest.json",
                    "tests/test_catalog_refresh.py", "ci/distributions.py",
                    "ci/installed_smoke.py", "tests/test_distributions.py",
                    "examples/private_sdk.py", "tests/test_private_sdk.py"}:
            jobs.update(PACKAGE)
            continue
        if (path == "tests/test_ci_impact.py" or path in SHARED
                or path.startswith(("contracts/", "ci/", ".github/"))):
            return ALL
        if path in {"Package.swift", "Package.resolved"}:
            jobs.add("swift")
        elif path.startswith(tuple(f"clients/{sdk}/" for sdk in SDK)):
            jobs.add(path.split("/")[1])
        elif path.startswith("aicore/") or path in {"pyproject.toml", "MANIFEST.in"}:
            jobs.update(PACKAGE | {"container"})
        elif path in {"Dockerfile", "compose.yml", ".env.example", ".dockerignore"}:
            jobs.add("container")
        elif not path.startswith(("tests/", "examples/")):
            return ALL  # Unknown build inputs.
    return jobs


def select(event, base, head, subject):
    if event not in {"push", "pull_request"} or subject.startswith("chore(release): v"):
        return ALL
    if not base or not head or not base.strip("0"):
        return ALL
    comparison = base + ("..." if event == "pull_request" else "..") + head
    try:
        diff = subprocess.check_output(
            ["git", "diff", "--name-status", "--no-renames", "-z", comparison, "--"])
    except (OSError, subprocess.CalledProcessError):
        return ALL
    # With rename detection disabled, a move includes a deletion. Only
    # ordinary additions and modifications may use a reduced matrix.
    fields = diff.split(b"\0")
    if fields.pop() or len(fields) % 2:
        return ALL
    paths = []
    for status, path in zip(fields[::2], fields[1::2]):
        if status not in (b"A", b"M") or not path:
            return ALL
        paths.append(os.fsdecode(path))
    return classify(paths)


def verify(selected, results):
    """Fail closed on cancelled, failed, missing or unexpectedly skipped jobs."""
    for name in ALL:
        if selected.get(name) not in {"true", "false"}:
            raise SystemExit(f"Missing selection for {name}")
        expected = "success" if selected[name] == "true" else "skipped"
        if results.get(name) != expected:
            raise SystemExit(f"{name} expected {expected}, got {results.get(name)}")


if __name__ == "__main__":
    import json
    import sys

    if sys.argv[1:] == ["verify"]:
        needs = json.loads(os.environ["NEEDS"])
        for job in ("impact", "quality"):
            if needs[job]["result"] != "success":
                raise SystemExit(job + " did not pass")
        verify(needs["impact"]["outputs"], {k: v["result"] for k, v in needs.items()})
    else:
        jobs = select(os.environ["GITHUB_EVENT_NAME"], os.getenv("BASE"),
                      os.getenv("HEAD_SHA"), os.getenv("SUBJECT", ""))
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            for name in sorted(ALL):
                print(f"{name}={str(name in jobs).lower()}", file=out)
        print("Additional jobs", sorted(jobs))
