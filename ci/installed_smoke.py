"""Executed by the installed, isolated interpreter outside the source tree."""
from importlib.metadata import distribution
from pathlib import Path
import io
import json
import os
from unittest.mock import patch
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
    from aicore.cli import main
    from aicore.transport import Transport
    raw = (Path(__file__).resolve().parents[1] / "contracts/billing/v1/openrouter.json").read_bytes()
    wire = io.BytesIO(raw)
    wire.headers = {}
    with patch.dict(os.environ, AI_CORE_CAPTURE_OPENROUTER_USAGE="1", OPENROUTER_API_KEY="fixture",
                    AI_CORE_STATE_DB=str(path)), patch.object(Transport, "open", return_value=wire) as calls:
        with patch("sys.stdout", io.StringIO()) as output:
            assert main(["chat", "--provider", "openrouter", "--model", "openrouter/free",
                         "--prompt", "fixture"]) == 0
            assert "cost" not in json.loads(output.getvalue())["usage"]
        with patch("sys.stdout", io.StringIO()) as output:
            assert main(["billing", "usage", "--tenant", "local"]) == 0
            outcome = json.loads(output.getvalue())["latest_100"][0]["outcome"]
            assert outcome["openrouter"]["router_credits"] == "0.000123456789012345678901"
        assert calls.call_count == 1
    print("Installed OpenRouter shadow capture passed with one synthetic request", flush=True)
    with aicore.Core(aicore.Settings(state_db=":memory:"), transport=Offline()) as core:
        request = {"provider": "wikipedia", "query": "offline"}
        assert list(core.search_events(request))[-1]["result"]["hits"][0]["title"] == "Offline"
        assert core.search(request)["cached"]
