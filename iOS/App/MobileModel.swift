import Combine
import Foundation
import StillePostClientCore
import UIKit
import UniformTypeIdentifiers

@MainActor final class MobileModel: ObservableObject {
    enum ConnectionState: Equatable {
        case unchecked, checking
        case ready(String)
        case failed(ClientFailure)
    }
    private enum BridgeAction {
        case send(Recording)
        case clean(String)
    }

    @Published private(set) var state: MobileState
    @Published private(set) var configuration: BridgeConfiguration
    @Published private(set) var hasToken = false
    @Published private(set) var connection: ConnectionState = .unchecked
    @Published private(set) var setupFailure: ClientFailure?
    @Published private(set) var pendingAction = false
    @Published var copied = false
    private let session: DictationSession
    private let bridge: any BridgeAccess
    private let keychain: BridgeKeychain
    private var connectionTask: Task<Void, Never>?
    private var actionTask: Task<Void, Never>?
    private var actionGeneration = UUID()
    private let configurationKey: String
    let usesTestPairing: Bool
#if DEBUG
    private var resetTestPairingOnLoad = true
#endif

    var busy: Bool {
        pendingAction || [.permission, .recording, .sending, .transcribing, .stopping, .cleaning].contains(state.phase)
    }
    var canSend: Bool {
        state.mode == .mac && !busy && state.recording != nil && state.reply == nil && hasToken
            && (try? configuration.endpoint()) != nil
    }
    var canTranscribe: Bool { state.mode == .offline && !busy && state.recording != nil && state.reply == nil }
    var canCleanText: Bool {
        !busy && state.localText != nil && state.recording == nil && hasToken && (try? configuration.endpoint()) != nil
    }

    init(
        capture: any AudioCapture, files: any RecordingFiles, bridge: any BridgeAccess = BridgeClient(),
        offline: (any OfflineDictating)? = nil
    ) {
        self.bridge = bridge
        let savedMode = UserDefaults.standard.string(forKey: "dictation.mode")
            .flatMap(DictationMode.init(rawValue:)) ?? .mac
#if DEBUG
        let testPairing = ProcessInfo.processInfo.environment["STILLEPOST_MOBILE_TEST_PAIRING"] == "1"
        keychain = BridgeKeychain(testPairing: testPairing)
        configurationKey = testPairing ? "bridge.configuration.uitest" : "bridge.configuration"
        usesTestPairing = testPairing
        let mode = testPairing ? .mac : savedMode
#else
        keychain = BridgeKeychain()
        configurationKey = "bridge.configuration"
        usesTestPairing = false
        let mode = savedMode
#endif
        let language =
            UserDefaults.standard.string(forKey: "dictation.language").flatMap(DictationLanguage.init(rawValue:)) ?? .de
        session = DictationSession(
            capture: capture, files: files, bridge: bridge, offline: offline, mode: mode, language: language)
        state = session.state
        configuration =
            UserDefaults.standard.data(forKey: configurationKey)
            .flatMap { try? JSONDecoder().decode(BridgeConfiguration.self, from: $0) } ?? BridgeConfiguration()
        session.onChange = { [weak self] state in
            self?.state = state
            self?.copied = false
        }
    }

    func load() async {
        guard !busy else { return }
        pendingAction = true
        do {
#if DEBUG
            // Ein abgebrochener Gerätetest darf keinen neuen Eintrag anhäufen.
            if usesTestPairing, resetTestPairingOnLoad {
                try await keychain.delete()
                resetTestPairingOnLoad = false
            }
#endif
            var credentials = try await keychain.load()
#if DEBUG
            if credentials == nil, usesTestPairing {
                let fixture = BridgeCredentials(
                    configuration: BridgeConfiguration(address: "https://127.0.0.1:2",
                        fingerprint: String(repeating: "a", count: 64)),
                    token: UUID().uuidString
                )
                try await keychain.save(fixture)
                credentials = fixture
            }
#endif
            if let credentials {
                try Task.checkCancellation()
                configuration = credentials.configuration
                hasToken = true
            }
        } catch {
            if !Task.isCancelled { setupFailure = error as? ClientFailure ?? .storageFailed }
        }
        pendingAction = false
        #if DEBUG
            if !Task.isCancelled, !usesTestPairing,
                ProcessInfo.processInfo.environment["STILLEPOST_MOBILE_IMPORT_TEST_CONNECTION"] == "1"
            {
                await importDevelopmentConnection()
            }
        #endif
    }

    func save(configuration: BridgeConfiguration, token: String) async -> Bool {
        guard !busy else { return false }
        cancelConnectionCheck()
        pendingAction = true
        defer { pendingAction = false }
        do {
            _ = try configuration.endpoint()
            let newToken = token.trimmingCharacters(in: .whitespacesAndNewlines)
            let chosenToken = newToken.isEmpty ? try await keychain.load()?.token ?? "" : newToken
            guard !chosenToken.isEmpty, chosenToken.utf8.count <= 256,
                chosenToken.utf8.allSatisfy({ $0 >= 0x21 && $0 <= 0x7e })
            else { throw ClientFailure.missingToken }
            try await keychain.save(BridgeCredentials(configuration: configuration, token: chosenToken))
            hasToken = true
            UserDefaults.standard.removeObject(forKey: configurationKey)
            self.configuration = configuration
            setupFailure = nil
            connection = .unchecked
            return true
        } catch {
            setupFailure = error as? ClientFailure ?? .storageFailed
            return false
        }
    }

    func forgetConnection() async {
        guard !busy else { return }
        cancelConnectionCheck()
        pendingAction = true
        defer { pendingAction = false }
        do {
            try await keychain.delete()
            hasToken = false
            configuration = BridgeConfiguration()
            UserDefaults.standard.removeObject(forKey: configurationKey)
            connection = .unchecked
            setupFailure = nil
        } catch { setupFailure = .storageFailed }
    }

    func checkConnection() {
        guard !busy else { return }
        connectionTask?.cancel()
        connection = .checking
        let config = configuration
        connectionTask = Task { [weak self] in
            guard let self else { return }
            do {
                let credentials = try await credentials(config)
                try Task.checkCancellation()
                let health = try await bridge.health(credentials)
                try Task.checkCancellation()
                connection = .ready(health.version)
            } catch {
                guard !Task.isCancelled else { return }
                connection = .failed(error as? ClientFailure ?? .unavailable)
            }
        }
    }

    func record() {
        guard !busy else { return }
        cancelConnectionCheck()
        connection = .unchecked
        setupFailure = nil
        session.record()
    }
    func select(mode: DictationMode, language: DictationLanguage) {
        guard !busy else { return }
        session.configure(mode: mode, language: language)
        UserDefaults.standard.set(mode.rawValue, forKey: "dictation.mode")
        UserDefaults.standard.set(language.rawValue, forKey: "dictation.language")
    }
    func transcribe() {
        guard canTranscribe else { return }
        setupFailure = nil
        session.transcribe()
    }
    func stop() { session.stop() }
    func cancel() {
        cancelBridgeAction()
        session.cancel()
    }
    func discard() {
        guard !busy else { return }
        session.discard()
    }
    func interrupt(failure: ClientFailure = .interrupted) {
        cancelConnectionCheck()
        cancelBridgeAction()
        session.interrupt(failure: failure)
    }

    private func cancelConnectionCheck() {
        connectionTask?.cancel()
        connectionTask = nil
        if connection == .checking { connection = .unchecked }
    }

    private func cancelBridgeAction() {
        guard let actionTask else { return }
        actionGeneration = UUID()
        actionTask.cancel()
        self.actionTask = nil
        pendingAction = false
    }

    func send() {
        guard canSend, let recording = state.recording else { return }
        performBridgeAction(.send(recording))
    }

    func cleanText() {
        guard canCleanText, let text = state.localText else { return }
        performBridgeAction(.clean(text))
    }

    private func performBridgeAction(_ action: BridgeAction) {
        actionGeneration = UUID()
        let current = actionGeneration
        let config = configuration
        actionTask = Task { [weak self] in
            guard let self else { return }
            defer {
                if actionGeneration == current {
                    actionTask = nil
                    pendingAction = false
                }
            }
            do {
                try Task.checkCancellation()
                let credentials = try await credentials(config)
                try Task.checkCancellation()
                guard actionGeneration == current else { return }
                switch action {
                case .send(let recording):
                    guard state.recording == recording else { return }
                    session.send(credentials: credentials)
                case .clean(let originalText):
                    guard state.localText == originalText else { return }
                    session.cleanText(credentials: credentials)
                }
            } catch {
                guard actionGeneration == current, !Task.isCancelled else { return }
                setupFailure = error as? ClientFailure ?? .storageFailed
            }
        }
        pendingAction = true
        setupFailure = nil
    }

    func copyResult() {
        guard let text = state.reply?.text, !text.isEmpty else { return }
        UIPasteboard.general.setItems(
            [[UTType.utf8PlainText.identifier: text]],
            options: [.localOnly: true, .expirationDate: Date().addingTimeInterval(120)])
        copied = true
    }

    private func credentials(_ configuration: BridgeConfiguration) async throws -> BridgeCredentials {
        guard let credentials = try await keychain.load() else { throw ClientFailure.missingToken }
        guard credentials.configuration == configuration else { throw ClientFailure.pairingRequired }
        return credentials
    }

    #if DEBUG
        private func importDevelopmentConnection() async {
            struct Fixture: Decodable {
                let address: String
                let token: String
                let fingerprint: String
            }
            let url = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
                .appendingPathComponent("development-connection.json")
            guard let size = try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize, size <= 4096,
                let data = try? Data(contentsOf: url), let fixture = try? JSONDecoder().decode(Fixture.self, from: data)
            else { return }
            if await save(
                configuration: BridgeConfiguration(address: fixture.address, fingerprint: fixture.fingerprint),
                token: fixture.token)
            {
                try? FileManager.default.removeItem(at: url)
            }
        }
    #endif
}
