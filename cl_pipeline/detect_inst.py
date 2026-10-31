#!/usr/bin/env python3
"""Which outright carries the session's volume (all-outrights batch)."""
import datetime
import sys

from session_inst import describe_inst, detect_session_inst

source = sys.argv[1]
day = datetime.date.fromisoformat(sys.argv[2])
inst, share = detect_session_inst(source, day, outright_only=True)
print(inst)
if share < 0.98:
    print(f"# {describe_inst(inst, source)} share={share:.2f}", file=sys.stderr)
