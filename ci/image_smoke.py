"""Installed binary guards and installed CLI dispatch with only HTTPS I/O replaced."""
import base64
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from unittest.mock import patch
import zlib

from aicore.cli import main
from aicore.transport import Transport


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def fixture(width=1024, extra=b""):
    header = struct.pack(">IIBBBBB", width, 1024, 8, 2, 0, 0, 0)
    pixels = bytes((width * 3 + 1) * 1024) + extra
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


if __name__ == "__main__":
    os.environ.update(AI_CORE_STATE_DB=str(Path.cwd() / "image.db"),
                      AI_CORE_IMAGE_DAILY_LIMIT="0", OPENAI_API_KEY="")
    cli = [sys.argv[1], "image"]
    route = json.loads(subprocess.check_output(cli + ["capabilities"]))
    args = cli + ["generate", "--provider", route["provider"], "--model", route["model"]]
    prompt = "synthetic private prompt ../../escape.png"
    for flags, reason in [([], "approve-paid"), (["--approve-paid"], "limit")]:
        blocked = subprocess.run(args + flags, input=prompt, text=True, capture_output=True)
        assert blocked.returncode == 2 and reason in blocked.stderr and prompt not in blocked.stderr
    png = fixture()
    encoded = base64.b64encode(png).decode()
    os.environ.update(AI_CORE_IMAGE_DAILY_LIMIT="1", OPENAI_API_KEY="fixture-secret")
    with patch.object(Transport, "request_json", return_value={"data": [{"b64_json": encoded}]}) as post, \
            patch("sys.stdin", io.StringIO(prompt)), patch("sys.stdout", io.StringIO()) as output:
        assert main(args[1:] + ["--approve-paid"]) == 0
        assert post.call_count == 1 and post.call_args.kwargs["body"]["prompt"] == prompt
        raw = output.getvalue()
        assert all(secret not in raw for secret in (prompt, encoded, "fixture-secret"))
        path = Path(json.loads(raw)["file"])
        assert path.parent == Path(".") and path.name.startswith("image-") and path.read_bytes() == png
        with patch("sys.stdin", io.StringIO(prompt)), patch("sys.stderr", io.StringIO()) as error:
            assert main(args[1:] + ["--approve-paid"]) == 2
            assert "limit" in error.getvalue() and post.call_count == 1
    print("Installed image CLI gates and synthetic dispatch passed")
