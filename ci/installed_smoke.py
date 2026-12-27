"""Executed by the installed, isolated interpreter outside the source tree."""
from importlib.metadata import distribution
from pathlib import Path
import sys

import aicore
from aicore.openapi import spec
from aicore.search import list_search_providers


class Offline:
    def request_json(self, *args, **kwargs):
        return {"query": {"search": [{"pageid": 1, "title": "Offline"}]}}


if __name__ == "__main__":
    package = distribution("blackkcold-ai-core")
    assert Path(aicore.__file__).is_relative_to(Path(sys.prefix))
    assert aicore.__version__ == package.version == spec()["info"]["version"] == sys.argv[1]
    assert package.metadata["License-Expression"] == "LicenseRef-MITNC-1.0"
    license_file, = [f for f in package.files if f.name == "LICENSE"]
    assert license_file.read_text(encoding="utf-8") == (
        Path(__file__).resolve().parents[1] / "LICENSE").read_text(encoding="utf-8")
    assert aicore.list_providers() and list_search_providers()
    assert (Path(aicore.__file__).parent / "model_catalog.json").is_file()
    from aicore.billing import ShadowLedger, read_usage
    from aicore.pricing import Route
    from aicore.store import Store
    path = Path("shadow-" + sys.argv[1] + ".db")
    store = Store(str(path))
    try:
        ledger = ShadowLedger(store)
        if ledger.begin("demo", "one", Route("openai", "fixture", "standard")):
            ledger.finish("demo", "one", "cancelled")
        assert read_usage(path, "demo")[0]["outcome"]["estimate"]["amount"] is None
        assert not read_usage(path, "other")
    finally:
        store.close()
    with aicore.Core(aicore.Settings(state_db=":memory:"), transport=Offline()) as core:
        request = {"provider": "wikipedia", "query": "offline"}
        assert list(core.search_events(request))[-1]["result"]["hits"][0]["title"] == "Offline"
        assert core.search(request)["cached"]
