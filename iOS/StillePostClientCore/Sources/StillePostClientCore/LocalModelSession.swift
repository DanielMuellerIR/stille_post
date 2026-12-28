import Foundation

public protocol LocalModelLoading: Sendable {
    func load(folder: URL) async throws
    func unload() async
}

public enum LocalModelPhase: String, Sendable {
    case checking, missing, partial, downloading, validating, available, loading, loaded, recognizing, stopping, failed
}

public enum LocalModelInterruption: String, Sendable { case paused, background, memory, thermal, closed }

public struct LocalModelState: Equatable, Sendable {
    public internal(set) var phase: LocalModelPhase = .checking
    public internal(set) var downloadedBytes: Int64 = 0
    public let totalBytes: Int64
    public internal(set) var installed = false
    public internal(set) var failure: LocalModelFailure?
    public internal(set) var notice: LocalModelInterruption?
    public var busy: Bool { [.checking, .downloading, .validating, .loading, .recognizing, .stopping].contains(phase) }
    public init(totalBytes: Int64) { self.totalBytes = totalBytes }
    public init(failure: LocalModelFailure) { totalBytes = 0; phase = .failed; self.failure = failure }
}

@MainActor public final class LocalModelSession {
    public private(set) var state: LocalModelState { didSet { onChange?(state) } }
    public var onChange: ((LocalModelState) -> Void)?
    private let store: LocalModelStore
    private let adapter: any LocalModelLoading
    private let downloader: any LocalModelDownloading
    private var task: Task<Void, Never>?
    private var recognition: Task<String, Error>?
    private var generation = UUID()
    private enum Action { case inspect, download, load, release, remove }

    public init(store: LocalModelStore, totalBytes: Int64, adapter: any LocalModelLoading,
                downloader: any LocalModelDownloading = HTTPSModelDownloader()) {
        self.store = store; self.adapter = adapter; self.downloader = downloader
        state = LocalModelState(totalBytes: totalBytes)
    }

    public func refresh() { if state.phase != .loaded { begin(.inspect) } }
    public func download() { if !state.installed { begin(.download) } }
    public func load() { if state.installed, state.phase != .loaded { begin(.load) } }
    public func release() { if state.phase == .loaded { begin(.release) } }
    public func remove() { begin(.remove) }

    public func interrupt(_ reason: LocalModelInterruption) {
        if let recognition {
            state.notice = reason; state.phase = .stopping; recognition.cancel(); return
        }
        guard task != nil || state.phase == .loaded else { return }
        state.notice = reason
        if let task {
            task.cancel(); state.phase = .stopping
        } else { begin(.release, preservingNotice: true) }
    }

    private func begin(_ action: Action, preservingNotice: Bool = false) {
        guard task == nil, recognition == nil else { return }
        generation = UUID(); let current = generation
        var next = state
        next.failure = nil
        if !preservingNotice { next.notice = nil }
        switch action {
        case .inspect: next.phase = .checking
        case .download: next.phase = .downloading
        case .load: next.phase = .validating
        case .release, .remove: next.phase = .stopping
        }
        task = Task { [weak self] in
            guard let self else { return }
            defer { task = nil }
            do {
                switch action {
                case .inspect: break
                case .download:
                    try await store.install(using: downloader) { [weak self] count in
                        Task { @MainActor in
                            guard let self, self.generation == current, self.state.phase == .downloading else { return }
                            self.state.downloadedBytes = min(max(0, count), self.state.totalBytes)
                        }
                    }
                case .load:
                    let folder = try await store.validateInstalled()
                    try Task.checkCancellation()
                    state.phase = .loading
                    try Task.checkCancellation()
                    try await adapter.load(folder: folder)
                    try Task.checkCancellation()
                    state.phase = .loaded
                    return
                case .release: await adapter.unload()
                case .remove:
                    await adapter.unload()
                    try await store.remove()
                }
                try Task.checkCancellation()
                await updateInventory(completingDownload: action == .download)
            } catch is CancellationError {
                // CoreML-Laden kann trotz Cancellation weiterlaufen. Erst nach seiner
                // Rückkehr freigeben und neue Aktionen wieder zulassen.
                if case .load = action { await adapter.unload() }
                await updateInventory(completingDownload: action == .download)
            } catch {
                if case .load = action { await adapter.unload() }
                await updateInventory()
                state.failure = error as? LocalModelFailure ?? .storage
                state.phase = .failed
            }
        }
        state = next
    }

    public func transcribe(samples: [Float], language: DictationLanguage,
                           progress: @escaping @Sendable (Double) -> Void) async throws -> String {
        guard task == nil, recognition == nil else { throw LocalModelFailure.busy }
        guard let recognizer = adapter as? any LocalSpeechRecognizing else { throw LocalModelFailure.recognition }
        let segments = try OfflineSpeech.segments(samples)
        guard !segments.isEmpty else { throw ClientFailure.noSpeech }
        let alreadyLoaded = state.phase == .loaded
        state.failure = nil; state.notice = nil; state.phase = .validating
        let work = Task { [self] in
            let result: Result<String, Error>
            do {
                let folder = try await store.validateInstalled()
                try Task.checkCancellation()
                if !alreadyLoaded {
                    state.phase = .loading
                    try await recognizer.load(folder: folder)
                }
                try Task.checkCancellation()
                state.phase = .recognizing
                var parts: [String] = []
                for (index, segment) in segments.enumerated() {
                    try Task.checkCancellation()
                    parts.append(try await recognizer.recognize(samples: segment, language: language.rawValue))
                    try Task.checkCancellation()
                    progress(Double(index + 1) / Double(segments.count))
                }
                let text = OfflineSpeech.join(parts)
                guard !text.isEmpty else { throw ClientFailure.noSpeech }
                result = .success(text)
            } catch {
                result = .failure(error)
            }
            await recognizer.unload()
            await updateInventory()
            try Task.checkCancellation()
            if case .failure(let failure as LocalModelFailure) = result {
                state.failure = failure
                state.phase = .failed
            }
            return try result.get()
        }
        recognition = work
        defer { recognition = nil }
        return try await withTaskCancellationHandler(operation: { try await work.value }, onCancel: { work.cancel() })
    }

    private func updateInventory(completingDownload: Bool = false) async {
        do {
            let inventory = try await store.inventory()
            state.installed = inventory.installed
            state.downloadedBytes = inventory.downloadedBytes
            if completingDownload, inventory.installed { state.notice = nil }
            state.phase = inventory.installed ? .available : inventory.downloadedBytes > 0 ? .partial : .missing
        } catch {
            state.failure = error as? LocalModelFailure ?? .storage; state.phase = .failed
        }
    }
}
