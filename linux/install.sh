#!/bin/sh
# Benutzerlokale Installation; Config, Verlauf und Modelle bleiben separat.
set -eu
source_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if ! result=$(python3 "$source_dir/update.py" install-local); then
    printf '%s\n' "$result" >&2
    exit 1
fi
python3 - "$source_dir" "$result" <<'PY'
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, sys.argv[1])
from update import install_desktop_entries

result = json.loads(sys.argv[2])
version = result["version"]
installed_dir = Path(result["root"]) / version
launcher = Path.home() / ".local/bin/stillepost"
install_desktop_entries(installed_dir)
if os.environ.get("STILLEPOST_SKIP_MODEL_SETUP") != "1":
    subprocess.run([sys.executable, installed_dir / "setup-models.py"], check=True)
if result.get("resumed"):
    print(f"Vorhandene Installation von Stille Post {version} vervollständigt. Start: {launcher}")
else:
    print(f"Stille Post {version} installiert. Start: {launcher}")
PY
