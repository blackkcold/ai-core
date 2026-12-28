"""Local test publisher. No production key input, uploader or network client."""
import argparse
from datetime import date
import hashlib
import json
from pathlib import Path

from aicore import __version__
from aicore.catalog_snapshot import sign_snapshot
from aicore.price_candidates import catalog

CHANNEL = "rehearsal"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def preview(as_of, provider, model):
    """Only consult the installed, validated offline candidate file."""
    book = catalog(as_of)
    selected = [r for r in book["rows"] if (r["provider"], r["model"]) == (provider, model)]
    if len(selected) != 1 or selected[0]["stale"] or provider == "openrouter":
        raise ValueError("select one exact, current direct ID for this fixture date")
    row = selected[0]
    # Prices and chat labels are insufficient evidence of specific model features.
    snapshot = {"schema_version": 1, "channel": CHANNEL, "revision": 1,
                "models": [{"provider": provider, "id": model, "features": []}]}
    return {"review_schema": 1, "test_only": True, "core_version": __version__,
            "candidate_revision": book["revision"], "candidate_sha256": digest(book),
            "as_of": book["as_of"], "source": row["source"], "checked": row["checked"],
            "effective": row["effective"], "entitlement": None, "signature_expires_at": None,
            "snapshot": snapshot}


def stage(target, as_of, provider, model, reviewed_sha256):
    """Rebuild from the pinned wheel. Never sign an input document supplied by a caller."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    review = preview(as_of, provider, model)
    if digest(review) != reviewed_sha256:
        raise ValueError("review digest mismatch")
    target.mkdir(mode=0o700)
    host, public = target / "host", target / "public"
    host.mkdir()
    public.mkdir()
    key = Ed25519PrivateKey.generate()
    envelope = sign_snapshot(review["snapshot"], key)
    (target / "review.json").write_bytes(canonical(review))
    (host / "test.pub").write_bytes(key.public_key().public_bytes_raw())
    staged = target / "staged.json"
    staged.write_bytes(canonical(envelope))
    staged.replace(public / "models.json")
    return {"test_only": True, "review_sha256": digest(review),
            "envelope_sha256": digest(envelope), "requests": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--as-of", required=True, type=date.fromisoformat)
    parser.add_argument("--provider", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--stage", type=Path)
    parser.add_argument("--reviewed-sha256")
    args = parser.parse_args()
    if (args.stage is None) != (args.reviewed_sha256 is None):
        parser.error("provide both --stage and --reviewed-sha256 or neither")
    try:
        if args.stage is None:
            review = preview(args.as_of, args.provider, args.model)
            report = {"review": review, "review_sha256": digest(review), "requests": 0}
        else:
            report = stage(args.stage, args.as_of, args.provider, args.model, args.reviewed_sha256)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
