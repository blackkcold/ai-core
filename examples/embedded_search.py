"""Offline search with the default Wikipedia profile and synthetic records."""
from aicore import Core, Settings
from aicore.search_evidence import evidence_id


class FixtureTransport:
    def request_json(self, method, url, **kwargs):
        assert method == "GET" and url.startswith("https://en.wikipedia.org/w/api.php?")
        return {"query": {"search": [
            {"pageid": 42, "title": "Synthetic record", "snippet": "Fixture only"}
        ]}}


if __name__ == "__main__":
    request = {"query": "demo", "provider": "wikipedia"}
    with Core(Settings(state_db=":memory:"), transport=FixtureTransport()) as core:
        for event in core.search_events(request):
            print(event)
        result = core.search(request)
        assert result["cached"]
        hit = result["hits"][0]
        assert evidence_id(hit) == hit["evidence_id"]
