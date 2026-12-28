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
import shlex
import subprocess
import sys
import tempfile

sys.path.insert(0, sys.argv[1])
from update import PRODUCT, data_home

def publish(path, content, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content)
            handle.close()
            temporary.chmod(mode)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

def desktop_string(value):
    return (value.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")
            .replace("\t", "\\t"))

def desktop_exec(path):
    # Exec wertet erst Desktop-Escapes und dann die gequotete Argumentliste aus.
    quoted = "".join("\\" + char if char in '\\"$`' else char for char in str(path))
    return desktop_string('"' + quoted.replace("%", "%%") + '"')

result = json.loads(sys.argv[2])
version = result["version"]
root = Path(result["root"])
installed_dir = root / version
current = data_home() / "stillepost/app/current"
launcher = Path.home() / ".local/bin/stillepost"
desktop = data_home() / "applications" / (PRODUCT + ".desktop")
fields = {"Exec": desktop_exec(launcher), "Icon": desktop_string(str(current / "icon.png"))}
template = (installed_dir / "stillepost.desktop").read_text(encoding="utf-8")
entry = "\n".join(f"{key}={fields[key]}" if (key := line.partition("=")[0]) in fields else line
                  for line in template.splitlines()) + "\n"
publish(launcher, f'#!/bin/sh\nexec python3 {shlex.quote(str(current / "launcher.py"))} "$@"\n', 0o755)
publish(desktop, entry, 0o644)
if os.environ.get("STILLEPOST_SKIP_MODEL_SETUP") != "1":
    subprocess.run([sys.executable, installed_dir / "setup-models.py"], check=True)
if result.get("resumed"):
    print(f"Vorhandene Installation von Stille Post {version} vervollständigt. Start: {launcher}")
else:
    print(f"Stille Post {version} installiert. Start: {launcher}")
PY
