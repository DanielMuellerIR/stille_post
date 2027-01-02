# Stille Post

**🌐 Sprache / Language:** [English](README.md) · [Deutsch](README.de.md)

Stille Post records with a global shortcut, transcribes locally with Whisper, and
optionally cleans up the finished text with a language model. It inserts the result
in the focused app or offers it for manual pasting. The macOS interface and CLI
diagnostics are available in English and German.

## Downloads

- **macOS** [Download the signed DMG](https://github.com/DanielMuellerIR/stille_post/releases/latest) for Apple Silicon with macOS 13 or later. Follow the [setup steps below](#set-up-on-macos).
- **Linux** See the [Linux installation guide (German)](docs/linux.md) for x86_64 packages, requirements and device tests on CachyOS/KDE/Wayland and Linux Mint/Cinnamon/X11.
- **iPhone** The [development app (German)](iOS/README.md) records dictations and can send them to your Mac over a paired HTTPS connection. It also offers on-device recognition.

## Dictating on macOS

- Choose Toggle or [Hold to Talk (German)](docs/gedrueckthalten.md), [pause and resume (German)](docs/aufnahme-pausieren.md), or show a [live transcript preview (German)](docs/rohtextvorschau.md) without moving focus.
- Use [spoken formatting](docs/spoken-formatting.md) for paragraphs, lines, lists, and quotation marks in English or German. It also works with cleanup off.
- Use [test dictation (German)](docs/testdiktat.md) to review the transcript and phase timings without inserting text, or [transcribe an audio file (German)](docs/audioimport.md) without changing the original. The [diagnostics window (German)](docs/diagnose.md) checks setup and failures.
- Open [selected text cleanup (German)](docs/auswahl-bereinigen.md) from the menu or a macOS service. The app previews the result and checks the target before replacing the selection.
- Set a language, dictionary, cleanup, and retention policy in [dictation profiles (German)](docs/diktierprofile.md). Assign them to apps or select them manually from the menu.
- Turn on [Silero speech activity detection (German)](docs/silero-vad.md) under **Settings → Recording**. It requires a separate SHA-256-verified model download. RMS is the default and fallback.

## Menu bar & history

| | |
|:---:|:---:|
| ![Menu bar menu](assets/en/menu.png) | ![History window](assets/en/history.png) |
| *Start or stop dictation and open Settings or History* | *Review and copy the raw or cleaned transcript* |

Reopen the running app through Finder or Spotlight to restore a hidden menu bar
icon and open History. When a Stille Post window is active, use **⌘⌥H**.

- [History (German)](docs/verlauf-verwalten.md) searches raw text and results locally, filters by date and status, and deletes individual entries. **⌘F** focuses search and **⌘R** reloads CLI changes. An audio deletion error leaves a text-free reference for retry.
- [Retention (German)](docs/aufbewahrung.md) is configured in **Settings → History**. The temporary mode suppresses text history. Failed recordings have a separate policy and existing entries keep their original policy.
- [Edit (German)](docs/textkorrektur.md) opens word comparison and up to three previous versions alongside the raw text and original output. **Add to Dictionary …** records confirmed spellings. **Clean up again** uses the entire raw transcript and current settings. **Accept new version** saves the result to history.

## Set up on macOS

The signed app runs on Apple Silicon with macOS 13 or later. Whisper handles
speech recognition. You can add Ollama later for optional text cleanup.
See Ollama’s download page for its system requirements.

### 1. Install Homebrew

If Homebrew is not installed yet, follow the short instructions at
[brew.sh](https://brew.sh).

### 2. Install Whisper

```bash
brew install whisper-cpp
```

This installs the local speech-recognition engine. Stille Post downloads its speech
model separately on first launch.

### 3. Set up optional text cleanup

[Download Ollama for macOS](https://ollama.com/download/mac), move it to
`/Applications`, and open it once. Then download the cleanup model.

```bash
ollama pull gemma4:e4b-it-qat
```

The model takes about 6 GB of disk space. The [cleanup model benchmark
(German)](docs/cleanup-model-benchmark.md) records fidelity and timing results
for the models tested.

### 4. Install Stille Post

1. Download the current DMG from
   [GitHub Releases](https://github.com/DanielMuellerIR/stille_post/releases/latest).
2. Open the DMG and drag **Stille Post** to **Applications**.
3. Start Stille Post. Accept the `large-v3-turbo` download (~1.6 GB), then grant
   **Microphone** and **Accessibility** access when macOS asks.

Now place the cursor in a text field, press **⌘⌥D**, speak, and press **⌘⌥D**
again. Stille Post pastes only while the original app, window and text field are
still focused. If an app exposes no focused element through Accessibility, the
unchanged window is sufficient; field changes within that window cannot then be
detected. If the target changes or cannot be identified, a blue notice
confirms that the text is in the clipboard for manual pasting. The app never
switches back to an earlier window. Moving the cursor within the same text field
uses its current position; the original cursor position is not saved.

The optional **“Review the result before inserting”** setting opens a preview
with Insert, Copy and Discard. It does not take keyboard focus when it appears.
**⌘⌥R** focuses an open preview or recalls the last accepted text; the shortcut
can be changed in Settings. **⌘↩** inserts from the focused preview,
**⌘⇧C** copies the entire text, and **⌘.** discards the preview. Inserting
still checks the target. Discarding, silence and errors do not replace a previous
result. This additional result buffer lasts only until the app quits; the normal
dictation history is independent of it.

Stille Post checks for signed updates at most once per day and never installs one
without permission. Use **“Check for Updates …”** in the menu to check immediately;
after confirmation, Sparkle handles download, replacement, and relaunch.

> **Why are there two model downloads?** `large-v3-turbo` recognizes speech and
> produces the raw transcript. `gemma4:e4b-it-qat` then removes filler words, false
> starts, and repetitions. Both run locally.

## Transcription and text cleanup

- **Fast completion:** Whisper transcribes while recording is still in progress.
- **Cleanup without rewriting:** The language model removes speech artifacts but is
  instructed not to shorten, paraphrase, or answer the dictation.
- **Safe fallback:** If the cleaned result looks implausible or the service is
  unavailable, Stille Post uses Whisper's raw transcript.
- Whisper transcribes on the Mac. If you configure a network cleanup service, it
  receives the completed text. History shows the raw text, result and service used.
- **Visible recording state:** An overlay, live microphone meter, menu bar icon, and
  distinct sounds show what is happening.
- The app deletes recordings after successful processing. Failed recordings
  remain on disk according to the [retention policy (German)](docs/aufbewahrung.md).

## How the short wait works

A voice-activity detector splits the recording at natural pauses. Each completed
segment is transcribed immediately while recording continues. After stopping, the
language model cleans up the **complete** transcript exactly once, preserving context
and sentence boundaries. The cleanup model is warmed when recording begins.

## How cleanup is kept in check

1. The system prompt only permits removal of filler words, false starts, stutters,
   and repetitions — no paraphrasing, summarizing, or answering.
2. A word-fidelity check aligns the raw and cleaned words and rejects any adding,
   replacing, translating, or reordering. Allowed are deletions (filler words),
   punctuation, and capitalization, plus tightly bounded repairs of Whisper artifacts
   (compounds split at speech pauses, a single mishearing, a short inflection ending);
   model and version identifiers stay untouchable, as do negations and other
   meaning-critical function words (German "kein" never becomes "ein"). The same
   applies to dropping them: if cleanup swallows a negation, the affected clause
   reverts to what was dictated. The length
   check remains active as an additional safeguard.
3. A failed cleanup also falls back to the raw text.
4. The overlay and history identify backup endpoints and raw-text fallbacks.

Which local models clean most faithfully, and how the check is designed, is
documented with reproducible measurements in
[cleanup model benchmark (German)](docs/cleanup-model-benchmark.md).

### Which Whisper model?

Choose a speech model in Settings → Speech Recognition.

| Model | Size | When |
|---|---|---|
| `large-v3-turbo` | ~1.6 GB | Default and faster of the two models. |
| `large-v3` | ~3.1 GB | Slower. Try it if the default struggles with foreign words or technical terms. |

## Configuration

All settings are available as a dialog in the menu bar menu under **“Settings …”**.
Underneath lives `~/Library/Application Support/StillePost/config.json`
(created on first launch, menu item “Open configuration file”). The file stays
hand-editable.

| Tab | Settings |
|---|---|
| General | Shortcuts, startup, overlay, and home-network bridge |
| Profiles | Dictation profiles and inherited defaults |
| Apps | Assign profiles to individual apps |
| Cleanup | Provider, model, glossary, and fallback endpoints |
| Speech Recognition | Language, Whisper model, and local server |
| Recording | Microphone, speech activity detection, and auto-stop |
| History | Text retention and handling of failed recordings |

The most important switches:

| Section | Field | Meaning |
|---|---|---|
| `hotkey` | `keyCode`, `modifiers` | recording hotkey (default ⌘⌥D). In the General tab, “Record hotkey” records the combination you press — no need to look up key codes |
| `audio` | `inputDeviceUID`, `inputDeviceName` | selected microphone; an empty UID follows the macOS system default. The UI stores the stable CoreAudio UID; the name is only used for a readable display |
| `whisper` | `language` | `"auto"` or fixed, e.g. `"en"`. **Recommendation: Pin it.** With `auto`, Whisper guesses the language per speech segment and silently translates on misdetection |
| `cleanup` | `enabled` | cleanup on/off |
| `cleanup` | `localOnly` | with `true`, only numeric loopback addresses can receive cleanup text, including for fallbacks. [Local processing (German)](docs/diktierprofile.md#ausschließlich-lokale-verarbeitung) |
| `cleanup` | `provider` | `"ollama"` (local/own network) or `"openai"` (cloud, text only) |
| `cleanup` | `model` | Ollama model name |
| `cleanup` | `ollamaURL` | Ollama endpoint; may also be another machine on your own network |
| `cleanup` | `keepAlive` | how long Ollama keeps the model in memory after a dictation: `"2h"` (default), `"20m"`, `"0"` (unload at once) or `"-1"` (never unload). Sent with every request — nothing to configure in Ollama |
| `cleanup.remote` | `baseURL`, `model` | OpenAI-compatible provider |
| `cleanup` | `fallbacks` | backup endpoints tried when the primary does not respond (see below) |
| `cleanup` | `dictionary` | personal glossary of preferred spellings (e.g. `"RAG"`). Passed to the cleanup model, and the word-fidelity check accepts sound-alike corrections to exactly these terms ("Rack" → "RAG") |
| `cleanup` | `dictionaryVariants` | explicitly confirmed, narrowly bounded splits of technical terms, e.g. `[{"source":"Whis per","target":"Whisper"}]`; create in the editor and remove in Settings. [Limits and behavior (German)](docs/textkorrektur.md) |
| `vad` | `autoStopAfterSilenceSec` | absence auto-stop (0 = off) |
| `ui` | `overlayPosition` | `"mouse"` or `"bottomCenter"` |

### Using an iPhone or another microphone

The **Recording** tab can select any input device reported by macOS directly.
**System Default** continues to follow System Settings → Sound → Input. If an
explicitly selected device disappears, Stille Post does not silently record from a
different microphone; it reports the problem when recording starts.

An iPhone appears as a regular input device through Apple’s Continuity Camera:
lock the iPhone and place it stably near the Mac, then refresh the device list in
Stille Post. A USB connection is more reliable than wireless for long dictations.

For an OpenAI-compatible cleanup service, the configuration can look like this. The service receives the transcribed text.

```jsonc
"cleanup": {
  "localOnly": false,
  "provider": "openai",
  "remote": { "baseURL": "https://api.example.com/v1", "model": "model-name" }
}
```

Store the API key in the keychain
(`stillepost-cli set-cleanup-key`) or in the `STILLEPOST_CLEANUP_API_KEY`
environment variable.

### Cleanup on another machine (with fallback)

You can run Ollama on another machine on your own network to reduce memory
use on the Mac while that service is available. You can keep a local model
as a fallback.

**On the serving machine** (it does not need Stille Post):

1. Pull the model: `ollama pull gemma4:e4b-it-qat`
2. Make Ollama listen on the network interface, not just on localhost: set
   `OLLAMA_HOST=0.0.0.0`, or use "Expose Ollama to the network" in the Ollama app.
3. Check from another Mac: `curl http://<ip-of-the-strong-mac>:11434/api/version`

That is all — model, context size and keep-alive are sent by Stille Post with every
request, so there is nothing else to set up in Ollama.

**On every Mac you dictate on:** install Stille Post, then open Settings → Cleanup
and enter the serving machine's endpoint (`http://<ip>:11434`), the model and, if you
like, a keep-alive. `stillepost-cli doctor` checks the whole chain and tells you
whether the endpoint answers and the model is present.

**How long the model stays loaded** is the “Keep loaded” (`keep_alive`) dropdown in
the same tab.
The default of 2 hours is a compromise: dictate again within that window and the
model answers instantly; after that Ollama frees the RAM by itself. "Permanently"
never lets go — the right choice if you have RAM to spare. The wait rarely shows
either way, because Stille Post starts warming the model the moment you press the
hotkey: it loads while you are still speaking.

`fallbacks` lists backup endpoints tried in order when the primary does not respond
(probe timeout 2 s; away from your home network, local Ollama takes over almost
without delay):

```jsonc
"cleanup": {
  "ollamaURL": "http://llm.example.test:11434",   // another machine on the LAN (primary)
  "model": "gemma4:e4b-it-qat",
  "keepAlive": "2h",                          // "-1" = keep loaded forever
  "fallbacks": [
    { "provider": "ollama", "ollamaURL": "http://127.0.0.1:11434", "model": "gemma4:e4b-it-qat" },
    { "provider": "openai", "remote": { "baseURL": "https://api.example.com/v1", "model": "model-name" } }
  ]
}
```

The cleanup service receives the transcribed text. Whisper runs on the Mac
for Mac dictations and for audio the iPhone app explicitly sends to the bridge.
`stillepost-cli cleanup` and the history window show which service handled cleanup.

## Dictation from your iPhone on your home network

Stille Post accepts dictations from your iPhone on your home network. The native
[iPhone app](iOS/README.md) records locally; you explicitly stop and send, then
copy the finished text yourself. The Mac transcribes with local Whisper and
cleans up the complete text once.

Enable Settings → General → Dictation From Your Own Devices, then pair the
phone by scanning the QR code directly from your own Mac. HTTPS requires the
pinned certificate identity and a token; the bridge is off by default. Unknown
identities, redirects and public peers are rejected. The Mac remains only an
audio receiver; no WAN bridge or custom keyboard is provided.

Switch existing HTTP shortcuts to the **Open Dictation** app action and pair the
iPhone again. Rotating the token or renewing the certificate also requires
pairing again. Details and physical-device test results are in the
[bridge guide (German)](docs/ios-bridge.md). The
[offline dictation guide (German)](docs/ios-offline-dictation.md) covers
on-device recognition and the remaining iPhone checks.

## Scriptable without the GUI

The app bundle includes the CLI. This example uses the standard installation path.

```bash
cli=/Applications/StillePost.app/Contents/MacOS/stillepost-cli
"$cli" doctor
"$cli" install-model           # fetch the Whisper model (resumable)
"$cli" transcribe file.wav     # WAV -> cleaned text on stdout
"$cli" transcribe file.wav --raw
printf '%s' "raw text" | "$cli" cleanup -    # read text from stdin
"$cli" history list --json
"$cli" bridge status           # network access: state, address, limits
"$cli" bridge token            # copy the access token to the clipboard
"$cli" bridge serve            # run the network access in the foreground
"$cli" set-cleanup-key         # store API key from stdin in the keychain
```

Diagnostics go to stderr, results to stdout, and failures exit non-zero. Set
`STILLEPOST_CONFIG` to use an alternative configuration file.

Run `"$cli" history clear` only if you intend to permanently delete the entire dictation history, including retained audio recordings.

## Development & tests

Building the macOS app requires Swift 6.2 or newer. For other platforms, see
the [Linux guide (German)](docs/linux.md) and [iPhone guide (German)](iOS/README.md).

```bash
git clone https://github.com/DanielMuellerIR/stille_post.git
cd stille_post
./build.sh            # build the app bundle into build/
./install.sh          # build, notarize, verify, then install atomically
./release.sh          # build, notarize, package and verify the release disk image
swift test            # unit tests (VAD, WAV, sanity check, history …)
scripts/e2e-test.sh   # end to end: say voice -> Whisper -> cleanup -> assertions
```

`install.sh` and `release.sh` need a notarytool keychain profile, taken from
`NOTARY_PROFILE` or from `git config stillePost.notaryProfile` in your clone.
`release.sh` additionally needs the expected Developer Team ID, from
`DEVELOPER_TEAM_ID` or `git config stillePost.teamId`. The release check
compares the signature against that value on purpose — reading it from the very
app it is about to verify would let a build signed with the wrong identity pass.

`scripts/build-icon.sh` turns the SVG sources in `Resources/icon/` into the
finished `Resources/AppIcon.icns`. The result is committed, and `build.sh` only
copies it — so you only need this script after changing the artwork; commit the
new `.icns` along with it. Requires `rsvg-convert` (`brew install librsvg`).

The Sparkle feed and release automation are documented in
[Sparkle release guide (German)](docs/sparkle-release.md).

## License

[MIT](LICENSE). See the [third-party notices (German)](THIRD-PARTY.md) for
components and models. Source version **0.9.65**. [Changelog (German)](CHANGELOG.md).
