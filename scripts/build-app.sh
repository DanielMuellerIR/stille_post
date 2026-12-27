#!/bin/bash
# Baut die fertige App: kompiliert im Release-Modus und verpackt das Binary in ein
# richtiges .app-Bundle (build/StillePost.app). Das Bundle ist nötig, damit macOS
# der App Mikrofon- und Bedienungshilfen-Rechte dauerhaft zuordnen kann.
#
# Signatur: Liegt eine "Developer ID Application"-Identität im Schlüsselbund, wird
# damit signiert (Hardened Runtime + Timestamp) — WICHTIG, denn nur mit stabiler
# Identität bleiben die einmal erteilten macOS-Berechtigungen über App-Updates
# erhalten. Ohne Identität: Ad-hoc-Signatur (Berechtigungen werden dann nach jedem
# Neubau erneut abgefragt).
#
#   scripts/build-app.sh                # bauen + bestmöglich signieren
#   scripts/build-app.sh --notarize     # zusätzlich bei Apple notarisieren + stapeln
#                                       # (braucht NOTARY_PROFILE, siehe unten)
#   scripts/build-app.sh --notarize --install
#                                      # geprüften Build atomar nach /Applications
#                                      # installieren (nur zusammen mit --notarize)
#   (Flags sind kombinierbar)
#
# Umgebungsvariablen:
#   CODESIGN_IDENTITY  Signatur-Identität erzwingen (Default: automatisch erkannt)
#   NOTARY_PROFILE     Name des notarytool-Keychain-Profils für --notarize
#                      (einmalig anlegen: xcrun notarytool store-credentials <name>
#                       --apple-id <apple-id> --team-id <team-id>)
set -euo pipefail
cd "$(dirname "$0")/.."

NOTARIZE=0
INSTALL=0
for arg in "$@"; do
    case "$arg" in
        --notarize) NOTARIZE=1 ;;
        --install) INSTALL=1 ;;
        *) echo "Unbekannte Option: $arg" >&2; exit 2 ;;
    esac
done

if [ "$INSTALL" = "1" ] && [ "$NOTARIZE" != "1" ]; then
    echo "FEHLER: --install ist nur zusammen mit --notarize zulässig." >&2
    exit 2
fi

echo "Kompiliere (Release) …"
swift build -c release
BIN_DIR="$(swift build -c release --show-bin-path)"

APP="build/StillePost.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources" "$APP/Contents/Frameworks"

cp "$BIN_DIR/StillePost" "$APP/Contents/MacOS/StillePost"
cp "$BIN_DIR/stillepost-cli" "$APP/Contents/MacOS/stillepost-cli"

# SwiftPM verpackt die gemeinsame App-/CLI-Lokalisierung in ein Ressourcen-Bundle.
# Das manuell gebaute .app muss es selbst übernehmen; Bundle.module findet es dann
# unter Contents/Resources sowohl aus der GUI als auch aus der eingebetteten CLI.
# Ein alter Architektur-Cache darf nicht das aktuelle Ressourcen-Bundle
# ersetzen. SwiftPM liefert je nach Toolchain verschiedene Verzeichnislayouts.
CORE_RESOURCES="$BIN_DIR/StillePost_StillePostCore.bundle"
if [ ! -d "$CORE_RESOURCES" ]; then
    echo "FEHLER: Lokalisierungs-Bundle fehlt nach dem SwiftPM-Build." >&2
    exit 1
fi
ditto "$CORE_RESOURCES" "$APP/Contents/Resources/StillePost_StillePostCore.bundle"

# Den macOS-Mikrofon-Dialog lokalisiert AppKit aus dem Haupt-Bundle, nicht aus dem
# SwiftPM-Unterbundle. Deshalb die beiden InfoPlist.strings zusätzlich hier ablegen.
for LANGUAGE in de en; do
    mkdir -p "$APP/Contents/Resources/$LANGUAGE.lproj"
    cp "Sources/StillePostCore/Resources/$LANGUAGE.lproj/InfoPlist.strings" \
       "$APP/Contents/Resources/$LANGUAGE.lproj/InfoPlist.strings"
done

# SwiftPM linkt Sparkle, verpackt ein manuell gebautes .app aber nicht selbst.
# `ditto` erhält die für macOS-Frameworks wesentlichen Symlinks und Rechte.
SPARKLE_SOURCE="$(find .build/artifacts/sparkle -type d -name Sparkle.framework -print -quit 2>/dev/null || true)"
if [ -z "$SPARKLE_SOURCE" ]; then
    echo "FEHLER: Sparkle.framework fehlt nach dem SwiftPM-Build." >&2
    exit 1
fi
SPARKLE_FRAMEWORK="$APP/Contents/Frameworks/Sparkle.framework"
ditto "$SPARKLE_SOURCE" "$SPARKLE_FRAMEWORK"

# Stille Post ist nicht sandboxed. Sparkles XPC-Dienste sind dafür weder nötig
# noch aktiviert; ohne sie wird das Bundle kleiner und die Signierfläche enger.
rm -rf "$SPARKLE_FRAMEWORK/Versions/B/XPCServices" "$SPARKLE_FRAMEWORK/XPCServices"

# Eigene Sounds (Start-Blup / Ende-Whoosh) ins Bundle; fehlen sie, nutzt die App
# automatisch macOS-Systemklänge als Ersatz.
if [ -d Resources/sounds ]; then
    mkdir -p "$APP/Contents/Resources/sounds"
    cp Resources/sounds/*.wav "$APP/Contents/Resources/sounds/"
fi

# App-Icon ins Bundle. Das fertige .icns liegt im Repo (erzeugt von
# scripts/build-icon.sh), damit dieser Build kein Zusatzwerkzeug braucht.
# Fehlt es, wird ohne Icon gebaut — macOS zeigt dann den generischen Platzhalter.
if [ -f Resources/AppIcon.icns ]; then
    cp Resources/AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"
else
    echo "Hinweis: Resources/AppIcon.icns fehlt — Bundle bekommt kein Icon."
fi

# Lizenzhinweise der eingebetteten Drittkomponenten gehören auch ins ausgelieferte
# Binärpaket, nicht nur in den Quelltext des Repositories.
cp THIRD-PARTY.md "$APP/Contents/Resources/Third-Party-Licenses.md"
install -m 0644 LICENSE "$APP/Contents/Resources/LICENSE"
cmp LICENSE "$APP/Contents/Resources/LICENSE"

# Versionsnummer aus der zentralen VERSION-Datei übernehmen.
VERSION="$(cat VERSION)"
# Für einen echten Upgrade-Test kann ein separater HTTPS-Testfeed gesetzt werden.
# Normale und Release-Builds verwenden immer den öffentlichen GitHub-Pages-Feed.
SPARKLE_FEED_URL="${SPARKLE_FEED_URL:-https://danielmuellerir.github.io/stille_post/appcast.xml}"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>Stille Post</string>
    <key>CFBundleDisplayName</key><string>Stille Post</string>
    <key>CFBundleIdentifier</key><string>io.github.danielmuellerir.stillepost</string>
    <key>CFBundleExecutable</key><string>StillePost</string>
    <key>CFBundleDevelopmentRegion</key><string>de</string>
    <key>CFBundleLocalizations</key>
    <array>
        <string>de</string>
        <string>en</string>
    </array>
    <!-- Verweist auf Contents/Resources/AppIcon.icns (ohne Endung, so will es macOS).
         Fehlt die Datei, fällt macOS still auf den generischen Platzhalter zurück. -->
    <key>CFBundleIconFile</key><string>AppIcon</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>$VERSION</string>
    <key>CFBundleVersion</key><string>$VERSION</string>
    <key>LSMinimumSystemVersion</key><string>13.0</string>
    <!-- Sparkle prüft automatisch, installiert aber erst nach Zustimmung. Archiv
         und Feed werden mit dem projektspezifischen Ed25519-Schlüssel geprüft. -->
    <key>SUFeedURL</key><string>$SPARKLE_FEED_URL</string>
    <key>SUPublicEDKey</key><string>CUzzR3xWfnUcqvexzIaBo5tJ6jI+6FoAXhs7vXP1x+Q=</string>
    <key>SUEnableAutomaticChecks</key><true/>
    <key>SUAutomaticallyUpdate</key><false/>
    <key>SUAllowsAutomaticUpdates</key><false/>
    <!-- Keine anonymen Hardware-/Systemprofildaten an den Feed anhängen. -->
    <key>SUEnableSystemProfiling</key><false/>
    <key>SUVerifyUpdateBeforeExtraction</key><true/>
    <key>SURequireSignedFeed</key><true/>
    <!-- Menüleisten-App: kein Dock-Symbol, kein App-Switcher-Eintrag. -->
    <key>LSUIElement</key><true/>
    <key>NSServices</key>
    <array><dict>
        <key>NSMenuItem</key><dict><key>default</key><string>Clean Up Selection with Stille Post</string></dict>
        <key>NSMessage</key><string>cleanSelectedTextService</string>
        <key>NSPortName</key><string>Stille Post</string>
        <key>NSSendTypes</key><array><string>public.utf8-plain-text</string><string>NSStringPboardType</string></array>
        <key>NSRequiredContext</key><dict/>
    </dict></array>
    <!-- Begründung für den Mikrofon-Zugriff (zeigt macOS im Berechtigungs-Dialog). -->
    <key>NSMicrophoneUsageDescription</key>
    <string>Stille Post nimmt deine Stimme auf, um sie lokal in Text umzuwandeln. Aufnahmen verlassen den Rechner nicht.</string>
</dict>
</plist>
PLIST
for language in de en; do
    mkdir -p "$APP/Contents/Resources/$language.lproj"
    cp "Resources/Services/$language.lproj/ServicesMenu.strings" "$APP/Contents/Resources/$language.lproj/ServicesMenu.strings"
done

# Debug-Symbole aus den selbst gebauten Binaries entfernen, BEVOR signiert wird
# (strip macht eine vorhandene Signatur ungültig). `swift build -c release` legt
# eine Debug-Map in jede Binärdatei: für jede übersetzte Quelldatei einen Eintrag
# mit dem vollen Pfad ihrer .o-Datei auf DIESEM Mac. Die App braucht das nicht,
# die Map enthält lokale Benutzernamen und den Verzeichnisaufbau.
# `strip -S` nimmt genau diese Debug-Symbole und lässt die normale Symboltabelle
# stehen, damit Absturzberichte lesbar bleiben. Xcode tut das bei Release-Builds
# von sich aus (STRIP_STYLE=debugging), SwiftPM nicht.
#
# Nur Contents/MacOS, also StillePost und stillepost-cli: Sparkle kommt fertig
# gebaut von außen, enthält keinen Pfad dieses Macs und wird nicht angefasst.
echo "Entferne Debug-Symbole aus den eigenen Binaries…"
for macho in "$APP/Contents/MacOS/"*; do
    case "$(file -b "$macho")" in
        Mach-O*) strip -S "$macho" ;;
    esac
done

# Signatur-Identität wählen: erzwungene, sonst automatisch erkannte Developer ID,
# sonst Ad-hoc ("-").
IDENTITY="${CODESIGN_IDENTITY:-}"
if [ -z "$IDENTITY" ]; then
    # Kein Zertifikat ist ein regulärer Ad-hoc-Fall. awk liefert dann erfolgreich
    # eine leere Ausgabe und liest auch bei mehreren Treffern die Pipeline fertig.
    IDENTITY="$(security find-identity -v -p codesigning 2>/dev/null \
        | awk -F '"' '/"Developer ID Application: / && !found { print $2; found = 1 }')"
fi

if [ -n "$IDENTITY" ]; then
    echo "Signiere mit: $IDENTITY"
    # Reihenfolge wichtig: INNERE Binaries zuerst, dann das Bundle — sonst lehnt
    # die Notarisierung ab ("binary is not signed with a valid Developer ID").
    # Sparkles Helfer und Framework müssen dieselbe Team-ID wie die App erhalten;
    # `--deep` wäre hier falsch, weil verschachtelte Ziele eigene Regeln haben.
    codesign --force --options runtime --timestamp \
        --sign "$IDENTITY" "$SPARKLE_FRAMEWORK/Versions/B/Autoupdate"
    codesign --force --options runtime --timestamp \
        --sign "$IDENTITY" "$SPARKLE_FRAMEWORK/Versions/B/Updater.app"
    codesign --force --options runtime --timestamp \
        --sign "$IDENTITY" "$SPARKLE_FRAMEWORK"
    codesign --force --options runtime --timestamp \
        --sign "$IDENTITY" "$APP/Contents/MacOS/stillepost-cli"
    # Hardened Runtime + Timestamp (Notarisierungs-Voraussetzungen); das
    # Entitlement erlaubt den Mikrofon-Zugriff unter Hardened Runtime.
    codesign --force --options runtime --timestamp \
        --entitlements Resources/StillePost.entitlements \
        --sign "$IDENTITY" "$APP"
    codesign --verify --deep --strict "$APP"
else
    echo "Keine Developer-ID-Identität gefunden — signiere ad-hoc."
    echo "(Hinweis: macOS fragt Berechtigungen dann nach jedem Neubau erneut ab.)"
    codesign --force --sign - "$APP"
fi

if [ "$NOTARIZE" = "1" ]; then
    if [ -z "${NOTARY_PROFILE:-}" ]; then
        echo "FEHLER: --notarize braucht NOTARY_PROFILE (notarytool-Keychain-Profil)." >&2
        exit 1
    fi
    echo "Notarisiere (Profil: $NOTARY_PROFILE) …"
    ditto -c -k --keepParent "$APP" build/StillePost.zip
    xcrun notarytool submit build/StillePost.zip --keychain-profile "$NOTARY_PROFILE" --wait
    xcrun stapler staple "$APP"
    rm -f build/StillePost.zip
    # Ein erfolgreicher Upload allein beweist weder ein angeheftetes Ticket noch
    # die lokale Gatekeeper-Akzeptanz. Beides ist vor Installation verpflichtend.
    xcrun stapler validate "$APP"
    spctl --assess --type execute --verbose=4 "$APP"
    echo "Notarisierung abgeschlossen und angeheftet."
fi

if [ "$INSTALL" = "1" ]; then
    DESTINATION_APP="/Applications/StillePost.app"
    STAGED_APP="/Applications/.StillePost.app.install-$$"
    if [ -e "$STAGED_APP" ]; then
        echo "FEHLER: Installations-Zwischenpfad existiert bereits: $STAGED_APP" >&2
        exit 1
    fi
    cleanup_staged_app() {
        if [ -e "$STAGED_APP" ]; then
            rm -rf -- "$STAGED_APP"
        fi
    }
    trap cleanup_staged_app EXIT

    # Erst vollständig in dasselbe Dateisystem kopieren und die Kopie erneut
    # prüfen. So kann ein Fehler weder eine halbe noch gar keine Installation
    # hinterlassen.
    ditto "$APP" "$STAGED_APP"
    codesign --verify --deep --strict "$STAGED_APP"
    xcrun stapler validate "$STAGED_APP"
    spctl --assess --type execute --verbose=4 "$STAGED_APP"

    # Laufende Instanz erst unmittelbar vor dem atomaren Austausch beenden.
    pkill -x StillePost 2>/dev/null || true
    /usr/bin/swift - "$STAGED_APP" "$DESTINATION_APP" <<'SWIFT'
import Foundation

let fileManager = FileManager.default
let source = URL(fileURLWithPath: CommandLine.arguments[1])
let destination = URL(fileURLWithPath: CommandLine.arguments[2])
if fileManager.fileExists(atPath: destination.path) {
    _ = try fileManager.replaceItemAt(
        destination,
        withItemAt: source,
        backupItemName: nil,
        options: [.usingNewMetadataOnly]
    )
} else {
    try fileManager.moveItem(at: source, to: destination)
}
SWIFT
    trap - EXIT
    echo "Installiert: $DESTINATION_APP"
    APP="$DESTINATION_APP"
fi

echo "Fertig: $APP"
echo "Starten:  open $APP"
