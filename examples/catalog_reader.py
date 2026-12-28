"""Independent offline host. Only the test mirror is replaceable, never its pin."""
import argparse
from contextlib import closing
import json
from pathlib import Path

from aicore.catalog_snapshot import SignedCatalog
from aicore.store import Store

URL = "https://rehearsal.invalid/models.json"


class LocalMirror:
    def __init__(self, path):
        self.path = path
        self.calls = 0

    def request_json(self, method, url, *, timeout, max_bytes):
        if (method, url) != ("GET", URL):
            raise ValueError("unexpected fixture request")
        self.calls += 1
        with self.path.open("rb") as source:
            data = source.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError("oversized fixture")
        return json.loads(data.decode("utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--pin", type=Path, required=True)
    parser.add_argument("--mirror", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    mirror = LocalMirror(args.mirror)
    with closing(Store(args.state)) as db:
        catalog = SignedCatalog(db, url=URL, public_key=args.pin.read_bytes(),
                                channel="rehearsal", transport=mirror)
        result = catalog.refresh() if args.refresh else catalog.read()
    print(json.dumps({"fixture_gets": mirror.calls, "network_requests": 0, "result": result},
                     sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
