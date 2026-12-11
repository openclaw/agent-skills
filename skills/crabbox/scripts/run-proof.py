import os
import sys


routes = {"native": ["crabbox"], "openclaw": ["node", "scripts/crabbox-wrapper.mjs"]}
args = sys.argv[2:]
if len(sys.argv) < 2 or sys.argv[1] not in routes or "--" not in args:
    sys.exit("usage: run-proof.py native|openclaw [--flag=value ...] -- command ...")

for arg in args[:args.index("--")]:
    flag, sep, value = arg.partition("=")
    if not flag.startswith("--") or not sep or not value:
        sys.exit("use --flag=value before --, including --flag=true for switches")
    if flag in {"--id", "--lease-id", "--reclaim", "--keep", "--keep-on-failure",
                "--lease-output", "--stop-after", "--pool", "--preset", "--scenario"}:
        sys.exit(f"{flag} is not allowed for a fresh, automatically released run")

cmd = routes[sys.argv[1]]
os.execvp(cmd[0], [*cmd, "run", *args])
