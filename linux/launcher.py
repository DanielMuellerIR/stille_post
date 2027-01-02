#!/usr/bin/env python3
"""Startprüfung mit genau einem lokalen Rückfall auf das geprüfte Vorgängerpaket."""
import enum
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
HANDOFF_FAILED_EXIT_CODE = 75


class StartupStatus(enum.Enum):
    STARTED = "started"
    HANDOFF_FAILED = "handoff_failed"
    FAILED = "failed"

    def __bool__(self):
        return self is StartupStatus.STARTED


def _ack_status(ack):
    try:
        return ack.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _is_ready_ack(status):
    # "starting" markiert erst die Primärübernahme, noch nicht die Bereitschaft.
    return status is not None and status != "starting"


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
            return StartupStatus.FAILED
        deadline = time.monotonic() + 15
        primary_started = False
        while time.monotonic() < deadline:
            ack_state = _ack_status(ack)
            if _is_ready_ack(ack_state):
                return StartupStatus.STARTED
            if ack_state == "starting" and not primary_started:
                # Nach einer späten Primärübernahme (auslaufender Vorgänger)
                # bekommt die neue Instanz die volle Startfrist von 15 s.
                primary_started = True
                deadline = time.monotonic() + 15
            status = child.poll()
            if status is not None:
                # Exit 0: Bestehende Instanz hat den Aufruf übernommen.
                if status == 0 or _is_ready_ack(_ack_status(ack)):
                    return StartupStatus.STARTED
                return (
                    StartupStatus.HANDOFF_FAILED
                    if status == HANDOFF_FAILED_EXIT_CODE
                    else StartupStatus.FAILED
                )
            time.sleep(0.1)
        if _is_ready_ack(_ack_status(ack)):
            return StartupStatus.STARTED
        status = child.poll()
        if status is not None:
            if status == 0 or _is_ready_ack(_ack_status(ack)):
                return StartupStatus.STARTED
            return (
                StartupStatus.HANDOFF_FAILED
                if status == HANDOFF_FAILED_EXIT_CODE
                else StartupStatus.FAILED
            )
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
        returncode = child.wait()
        # Nach erzwungener Beendigung zählt nur eine bestätigte Übergabe an eine
        # andere Instanz, nicht die eigene Bereitschaft des getöteten Prozesses.
        if _ack_status(ack) == "handoff":
            return StartupStatus.STARTED
        if returncode == HANDOFF_FAILED_EXIT_CODE:
            return StartupStatus.HANDOFF_FAILED
        return StartupStatus.FAILED


def main():
    bundle = pathlib.Path(__file__).resolve().parent
    # Diagnose- und Steueraufrufe sollen nicht auf eine GUI-Startbestätigung warten.
    if DIRECT_FLAGS.intersection(sys.argv[1:]):
        try:
            return subprocess.call([str(bundle / "AppRun"), *sys.argv[1:]])
        except OSError:
            print("Stille Post konnte den Diagnoseaufruf nicht starten.", file=sys.stderr)
            return 1
    from update import UpdateError, Updater, migrate_desktop_entries

    updater = Updater(bundle)
    activation = updater.activation()
    if activation is not None:
        try:
            migrate_desktop_entries(bundle)
        except (OSError, RuntimeError, UnicodeError):
            print("Stille Post konnte den bisherigen Starter nicht aktualisieren.", file=sys.stderr)
    for attempt in range(2):
        outcome = start_and_wait(bundle)
        if outcome is StartupStatus.STARTED or outcome is True:
            return 0
        if outcome is StartupStatus.HANDOFF_FAILED:
            print(
                "Eine bestehende Instanz von Stille Post antwortet nicht. "
                "Die aktive Version bleibt unverändert.",
                file=sys.stderr,
            )
            return HANDOFF_FAILED_EXIT_CODE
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
