#!/usr/bin/env python3
"""Startprüfung mit genau einem lokalen Rückfall auf das geprüfte Vorgängerpaket."""
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import time

DIRECT_FLAGS = {
    "--toggle", "--audio-devices", "--smoke-test", "--cli",
    "--key-event-probe", "--hotkey-probe", "--pipeline-test",
}


def start_and_wait(bundle):
    with tempfile.TemporaryDirectory(prefix="stillepost-start-") as temp:
        ack = pathlib.Path(temp) / "ready"
        env = dict(os.environ, STILLEPOST_STARTUP_ACK=str(ack))
        try:
            child = subprocess.Popen(
                [str(bundle / "AppRun"), *sys.argv[1:]], env=env, start_new_session=True
            )
        except OSError:
            # Auch ein fehlendes oder nicht ausführbares AppRun ist ein Startfehler.
            return False
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if ack.exists():
                return True
            status = child.poll()
            if status is not None:
                # Exit 0: Bestehende Instanz hat den Aufruf übernommen.
                return status == 0 or ack.exists()
            time.sleep(0.1)
        if ack.exists():
            return True
        status = child.poll()
        if status is not None:
            return status == 0 or ack.exists()
        # Bis nach dem letzten Gruppensignal bleibt der Leiter unreaped.
        # So kann seine PID während der Schonfrist nicht neu vergeben werden.
        try:
            os.killpg(child.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        else:
            time.sleep(5)
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        child.wait()
    return False


def main():
    bundle = pathlib.Path(__file__).resolve().parent
    # Diagnose- und Steueraufrufe sollen nicht auf eine GUI-Startbestätigung warten.
    if DIRECT_FLAGS.intersection(sys.argv[1:]):
        try:
            return subprocess.call([str(bundle / "AppRun"), *sys.argv[1:]])
        except OSError:
            print("Stille Post konnte den Diagnoseaufruf nicht starten.", file=sys.stderr)
            return 1
    from update import UpdateError, Updater

    updater = Updater(bundle)
    activation = updater.activation()
    for attempt in range(2):
        if start_and_wait(bundle):
            return 0
        if attempt == 0 and activation is not None:
            try:
                updater.rollback(activation)
            except (OSError, UpdateError):
                pass
            current = (bundle.parent / "current").resolve()
            if current != bundle and (current / "AppRun").is_file():
                bundle = current
                continue
        print(
            "Stille Post konnte nicht starten. Diagnose: AppRun direkt starten.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
