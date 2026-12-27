"""Private build experiment. Keep the host's local command set small."""
import os
import sys
from aicore.cli import main

allowed = {"capsule": {"example", "doctor", "invoke"},
           "budget": {"configure", "audit", "status"}}
if (len(sys.argv) < 3 or sys.argv[2] not in allowed.get(sys.argv[1], ())
        or not os.path.isabs(os.getenv("AI_CORE_STATE_DB", ""))):
    raise SystemExit(2)
raise SystemExit(main())
