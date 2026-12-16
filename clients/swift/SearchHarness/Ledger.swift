import Foundation

public enum DeliveryReceipt: String, Codable, Hashable, Sendable {
    case ignored
    case applied
    case duplicate
    case protocolViolation
    case ended
}

/// H1/H2 delivery consumer that enforces frame size, version, sequence,
/// revision, freeze, exact visible-text, source stability and verified-prefix
/// consistency. It is a pure value consumer: it never calls a model, starts
/// retrieval or exposes an unverified prefix.
///
/// A foreign run ID arriving at the next expected sequence fails closed; a
/// stale frame at an older sequence or a foreign authorization epoch is
/// dropped. Same-run gaps/conflicts, rebinding, unseen/changed text, events
/// after freeze and duplicate completion fail closed with reason `protocol`
/// and clear displayed material. `revoke()` synchronously clears even an
/// already-completed answer and its retryable view.
public final class SearchDeliveryConsumer: @unchecked Sendable {
    private struct FrameFingerprint: Hashable {
        let version: Int
        let revision: Int
        let kind: SearchEventKind
        let payload: SearchEventPayload
    }

    public let protocolVersion: EventProtocolVersion
    public let maxSequence: Int

    private let lock = NSLock()
    private var identityRunID: String?
    private var identityEpoch: Int?
    private var activeBudgets: SearchBudgets = .default
    private var seen: [Int: FrameFingerprint] = [:]
    private var currentRevision = 0
    private var visibleMap: [String: String] = [:]
    private var viewSpans: [EvidenceSpan] = []
    private var viewSources: [SourceReference] = []
    private var frozenFlag = false
    private var completedFlag = false
    private var units: [VerifiedUnit] = []
    private var text = ""
    private var reason: String?
    private var detail: String?
    private var currentPhase: SearchStage?
    private var candidateList: [SearchCandidate] = []
    private var runUsage: RunUsage?
    private var droppedFrames = 0

    public init(protocolVersion: EventProtocolVersion = .h2, maxSequence: Int = 64) {
        self.protocolVersion = protocolVersion
        self.maxSequence = min(max(maxSequence, 8), 64)
    }

    public func start(
        runID: String,
        authorizationEpoch: Int,
        budgets: SearchBudgets = .default
    ) {
        lock.lock()
        defer { lock.unlock() }
        identityRunID = runID
        identityEpoch = authorizationEpoch
        activeBudgets = budgets
        seen.removeAll()
        currentRevision = 0
        visibleMap.removeAll()
        viewSpans.removeAll()
        viewSources.removeAll()
        frozenFlag = false
        completedFlag = false
        units.removeAll()
        text = ""
        reason = nil
        detail = nil
        currentPhase = nil
        candidateList.removeAll()
        runUsage = nil
        droppedFrames = 0
    }

    /// Synchronous invalidation: clears everything, including a completed
    /// answer, while preserving already-charged usage for diagnostics.
    public func revoke() {
        lock.lock()
        defer { lock.unlock() }
        reason = "revoked"
        detail = nil
        clearMaterial()
        frozenFlag = false
        completedFlag = false
        candidateList.removeAll()
        seen.removeAll()
    }

    @discardableResult
    public func receive(_ event: SearchEvent, authorizationEpoch: Int) -> DeliveryReceipt {
        lock.lock()
        defer { lock.unlock() }

        if reason != nil {
            droppedFrames += 1
            return .ignored
        }
        guard let identityRunID, let identityEpoch else {
            droppedFrames += 1
            return .ignored
        }
        if event.runID != identityRunID {
            if event.seq == seen.count + 1 {
                failProtocol("event.runID")
                return .protocolViolation
            }
            droppedFrames += 1
            return .ignored
        }
        if authorizationEpoch != identityEpoch {
            droppedFrames += 1
            return .ignored
        }
        guard event.version == protocolVersion.rawValue else {
            failProtocol("event.version.unsupported")
            return .protocolViolation
        }
        guard let frameData = try? event.encodedJSON(pretty: false),
              frameData.count <= 16_384 else {
            failProtocol("frame.tooLarge")
            return .protocolViolation
        }
        let fingerprint = FrameFingerprint(
            version: event.version,
            revision: event.revision,
            kind: event.kind,
            payload: event.payload
        )
        if let existing = seen[event.seq] {
            if existing == fingerprint {
                droppedFrames += 1
                return .duplicate
            }
            failProtocol("event.seq.conflict")
            return .protocolViolation
        }
        guard event.seq <= maxSequence else {
            failProtocol("event.seq.limit")
            return .protocolViolation
        }
        guard event.seq == seen.count + 1 else {
            failProtocol("event.seq.gap")
            return .protocolViolation
        }

        // Stages only record progress. They never alter evidence revision or
        // publish answer text and are accepted only before completion.
        if case .stage(let payload) = event.payload {
            guard !completedFlag else {
                failProtocol("complete.duplicate")
                return .protocolViolation
            }
            seen[event.seq] = fingerprint
            currentPhase = payload.stage
            return .applied
        }

        if protocolVersion == .h1 {
            switch event.kind {
            case .stage, .candidatePatch, .evidenceReplaced, .complete, .ended:
                break
            case .evidenceFrozen, .verifiedUnit:
                failProtocol("event.unknownKind")
                return .protocolViolation
            }
        }

        switch event.payload {
        case .stage:
            return .ignored

        case .candidatePatch(let payload):
            if frozenFlag {
                failProtocol("candidate.frozen")
                return .protocolViolation
            }
            guard !completedFlag else {
                failProtocol("complete.duplicate")
                return .protocolViolation
            }
            guard event.revision == currentRevision,
                  !payload.candidates.isEmpty else {
                failProtocol("event.revision")
                return .protocolViolation
            }
            seen[event.seq] = fingerprint
            candidateList = payload.candidates
            return .applied

        case .evidenceReplaced(let payload):
            let view = payload.view
            if protocolVersion == .h1 {
                guard currentRevision == 0, !frozenFlag, !completedFlag else {
                    failProtocol("evidence.revision")
                    return .protocolViolation
                }
                guard event.revision >= 1, event.revision <= 2 else {
                    failProtocol("evidence.revision")
                    return .protocolViolation
                }
                guard view.revision == event.revision else {
                    failProtocol("evidence.revision")
                    return .protocolViolation
                }
                guard !view.spans.isEmpty else {
                    failProtocol("evidence.empty")
                    return .protocolViolation
                }
                seen[event.seq] = fingerprint
                currentRevision = event.revision
                visibleMap = view.visible
                viewSpans = view.spans
                viewSources = view.sources
                frozenFlag = true
                return .applied
            }
            if frozenFlag {
                failProtocol("evidence.frozen")
                return .protocolViolation
            }
            guard !completedFlag else {
                failProtocol("complete.duplicate")
                return .protocolViolation
            }
            guard event.revision == currentRevision + 1,
                  event.revision <= 2 else {
                failProtocol("evidence.revision")
                return .protocolViolation
            }
            guard view.revision == event.revision else {
                failProtocol("evidence.revision")
                return .protocolViolation
            }
            guard !view.spans.isEmpty else {
                failProtocol("evidence.empty")
                return .protocolViolation
            }
            let nextVisible = view.visible
            for (ref, existingText) in visibleMap {
                guard nextVisible[ref] == existingText else {
                    failProtocol("evidence.mutation")
                    return .protocolViolation
                }
            }
            for existingSpan in viewSpans {
                guard let nextSpan = view.span(forRef: existingSpan.ref), nextSpan == existingSpan else {
                    failProtocol("evidence.mutation")
                    return .protocolViolation
                }
            }
            for existingSource in viewSources {
                guard view.sources.contains(where: { $0 == existingSource }) else {
                    failProtocol("evidence.mutation")
                    return .protocolViolation
                }
            }
            seen[event.seq] = fingerprint
            currentRevision = event.revision
            visibleMap = nextVisible
            viewSpans = view.spans
            viewSources = view.sources
            return .applied

        case .evidenceFrozen(let payload):
            guard !frozenFlag else {
                failProtocol("evidence.frozen")
                return .protocolViolation
            }
            guard !completedFlag else {
                failProtocol("complete.duplicate")
                return .protocolViolation
            }
            guard currentRevision >= 1, !visibleMap.isEmpty else {
                failProtocol("evidence.empty")
                return .protocolViolation
            }
            guard event.revision == currentRevision else {
                failProtocol("event.revision")
                return .protocolViolation
            }
            if let payloadRevision = payload.revision, payloadRevision != event.revision {
                failProtocol("event.revision")
                return .protocolViolation
            }
            if let snapshot = payload.snapshot {
                guard snapshot.view.revision == event.revision,
                      snapshot.view.visible == visibleMap,
                      snapshot.view.sources == viewSources else {
                    failProtocol("evidence.mutation")
                    return .protocolViolation
                }
            }
            seen[event.seq] = fingerprint
            frozenFlag = true
            return .applied

        case .verifiedUnit(let payload):
            guard !frozenFlag else {
                // already frozen continues below
                return handleVerifiedUnit(
                    payload: payload,
                    event: event,
                    fingerprint: fingerprint
                )
            }
            failProtocol("publish.beforeFreeze")
            return .protocolViolation

        case .complete(let payload):
            if !frozenFlag {
                failProtocol(protocolVersion == .h1 ? "publish.beforeEvidence" : "publish.beforeFreeze")
                return .protocolViolation
            }
            guard !completedFlag else {
                failProtocol("complete.duplicate")
                return .protocolViolation
            }
            guard event.revision == currentRevision else {
                failProtocol("event.revision")
                return .protocolViolation
            }
            guard (1...2).contains(payload.units.count) else {
                failProtocol("publish.unitsCount")
                return .protocolViolation
            }
            guard payload.units.count >= units.count else {
                failProtocol("publish.prefix")
                return .protocolViolation
            }
            for (index, existing) in units.enumerated() {
                guard payload.units[index].ref == existing.ref else {
                    failProtocol("publish.prefix")
                    return .protocolViolation
                }
                guard payload.units[index].text == existing.text else {
                    failProtocol("publish.text")
                    return .protocolViolation
                }
            }
            var seenRefs = Set<String>()
            var seenTexts = Set<String>()
            for unit in payload.units {
                guard visibleMap[unit.ref] != nil else {
                    failProtocol("publish.unknownRef")
                    return .protocolViolation
                }
                guard visibleMap[unit.ref] == unit.text else {
                    failProtocol("publish.text")
                    return .protocolViolation
                }
                guard !unit.ref.isEmpty,
                      !unit.text.isEmpty,
                      seenRefs.insert(unit.ref).inserted,
                      seenTexts.insert(unit.text).inserted else {
                    failProtocol("publish.text")
                    return .protocolViolation
                }
            }
            let joinedText = payload.units.map(\.text).joined()
            if let displayText = payload.displayText, displayText != joinedText {
                failProtocol("publish.display")
                return .protocolViolation
            }
            seen[event.seq] = fingerprint
            units = payload.units
            text = joinedText
            completedFlag = true
            return .applied

        case .ended(let payload):
            guard event.revision == currentRevision else {
                failProtocol("event.revision")
                return .protocolViolation
            }
            if let budgetIssue = budgetViolation(payload.usage) {
                runUsage = payload.usage
                detail = budgetIssue
                reason = "budgetRejected"
                clearMaterial()
                frozenFlag = false
                completedFlag = false
                seen.removeAll()
                return .protocolViolation
            }
            if let endedCandidates = payload.candidates {
                candidateList = endedCandidates
            }
            if payload.reason == .success {
                guard completedFlag else {
                    failProtocol("ended.successWithoutComplete")
                    return .protocolViolation
                }
                seen[event.seq] = fingerprint
                reason = "success"
                detail = payload.detail
                runUsage = payload.usage
                return .ended
            }
            if payload.reason == .interrupted ||
                payload.reason == .cancelled ||
                payload.reason == .noEvidence {
                seen[event.seq] = fingerprint
                reason = payload.reason.rawValue
                detail = payload.detail
                runUsage = payload.usage
                clearMaterial()
                frozenFlag = false
                completedFlag = false
                return .ended
            }
            let knownTerms: Set<String> = [
                "timeout", "format", "unsupported", "conflict",
                "noInsight", "noNewEvidence", "notPermitted", "noPermit",
                "incomplete", "evidenceBudgetExceeded", "modelError", "toolError",
                "listOnly", "protocol"
            ]
            if knownTerms.contains(payload.reason.rawValue) {
                seen[event.seq] = fingerprint
                reason = payload.reason.rawValue
                detail = payload.detail
                runUsage = payload.usage
                clearMaterial()
                frozenFlag = false
                completedFlag = false
                return .ended
            }
            failProtocol("ended.unknownReason")
            runUsage = payload.usage
            return .protocolViolation
        }
    }

    private func handleVerifiedUnit(
        payload: VerifiedUnitPayload,
        event: SearchEvent,
        fingerprint: FrameFingerprint
    ) -> DeliveryReceipt {
        guard protocolVersion == .h2,
              !completedFlag,
              event.revision == currentRevision,
              units.count < 2 else {
            failProtocol(completedFlag ? "complete.duplicate" : "publish.beforeFreeze")
            return .protocolViolation
        }
        guard visibleMap[payload.ref] != nil else {
            failProtocol("publish.unknownRef")
            return .protocolViolation
        }
        guard visibleMap[payload.ref] == payload.text else {
            failProtocol("publish.text")
            return .protocolViolation
        }
        guard !payload.ref.isEmpty, !payload.text.isEmpty else {
            failProtocol("publish.text")
            return .protocolViolation
        }
        let unit = VerifiedUnit(ref: payload.ref, text: payload.text)
        guard !units.contains(where: { $0.ref == unit.ref || $0.text == unit.text }) else {
            failProtocol("publish.duplicateUnit")
            return .protocolViolation
        }
        seen[event.seq] = fingerprint
        units.append(unit)
        text = units.map(\.text).joined()
        return .applied
    }

    public var displayedText: String {
        lock.lock()
        defer { lock.unlock() }
        return text
    }

    public var verifiedUnits: [VerifiedUnit] {
        lock.lock()
        defer { lock.unlock() }
        return units
    }

    /// `nil` while active; otherwise `success`, `protocol`, `revoked`,
    /// `interrupted`, `cancelled`, `noEvidence`, `budgetRejected` or a known
    /// terminal error reason.
    public var terminalReason: String? {
        lock.lock()
        defer { lock.unlock() }
        return reason
    }

    public var visible: [String: String] {
        lock.lock()
        defer { lock.unlock() }
        return visibleMap
    }

    public var sources: [SourceReference] {
        lock.lock()
        defer { lock.unlock() }
        return viewSources
    }

    public var revision: Int {
        lock.lock()
        defer { lock.unlock() }
        return currentRevision
    }

    public var isFrozen: Bool {
        lock.lock()
        defer { lock.unlock() }
        return frozenFlag
    }

    public var isCompleted: Bool {
        lock.lock()
        defer { lock.unlock() }
        return completedFlag
    }

    public var phase: SearchStage? {
        lock.lock()
        defer { lock.unlock() }
        return currentPhase
    }

    public var candidates: [SearchCandidate] {
        lock.lock()
        defer { lock.unlock() }
        return candidateList
    }

    public var usage: RunUsage? {
        lock.lock()
        defer { lock.unlock() }
        return runUsage
    }

    public var endDetail: String? {
        lock.lock()
        defer { lock.unlock() }
        return detail
    }

    public var droppedEventCount: Int {
        lock.lock()
        defer { lock.unlock() }
        return droppedFrames
    }

    /// Frozen view currently held by the consumer (cleared on failure/revoke).
    public var frozenView: EvidenceView? {
        lock.lock()
        defer { lock.unlock() }
        guard frozenFlag, !viewSpans.isEmpty else { return nil }
        return try? EvidenceView(
            revision: max(currentRevision, 1),
            spans: viewSpans,
            sources: viewSources
        )
    }

    /// The frozen retry view remains available for a successful or in-flight
    /// frozen run and is synchronously cleared by failure, interruption,
    /// budget rejection or revocation.
    public var retryableView: EvidenceView? {
        lock.lock()
        defer { lock.unlock() }
        guard (reason == nil || reason == "success"),
              frozenFlag,
              !viewSpans.isEmpty else {
            return nil
        }
        return try? EvidenceView(
            revision: max(currentRevision, 1),
            spans: viewSpans,
            sources: viewSources
        )
    }

    private func budgetViolation(_ usage: RunUsage) -> String? {
        if usage.searches < 0 || usage.reads < 0 || usage.successfulPages < 0
            || usage.models < 0 || usage.tools < 0 || usage.variants < 0
            || usage.candidates < 0 || usage.dailyDispatches < 0 {
            return "budget.negative"
        }
        if usage.models > activeBudgets.maxModelDispatches {
            return "budget.maxModelDispatches"
        }
        if usage.searches > activeBudgets.maxSearches {
            return "budget.maxSearches"
        }
        if usage.reads > activeBudgets.maxReadDispatches {
            return "budget.maxReadDispatches"
        }
        if usage.successfulPages > activeBudgets.maxSuccessfulPages {
            return "budget.maxSuccessfulPages"
        }
        if usage.tools > activeBudgets.maxToolOperations {
            return "budget.maxToolOperations"
        }
        if usage.variants > activeBudgets.maxVariants {
            return "budget.maxVariants"
        }
        if usage.candidates > activeBudgets.maxCandidates {
            return "budget.maxCandidates"
        }
        if usage.dailyDispatches > activeBudgets.dailySearchLimit {
            return "budget.dailySearchLimit"
        }
        return nil
    }

    private func clearMaterial() {
        visibleMap.removeAll()
        viewSpans.removeAll()
        viewSources.removeAll()
        units.removeAll()
        text = ""
    }

    private func failProtocol(_ protocolDetail: String) {
        detail = protocolDetail
        reason = "protocol"
        clearMaterial()
        frozenFlag = false
        completedFlag = false
        seen.removeAll()
    }
}

struct RunLedger {
    let budgets: SearchBudgets
    var usage: RunUsage

    init(budgets: SearchBudgets, initialUsage: RunUsage) {
        self.budgets = budgets
        self.usage = initialUsage
    }

    var availableModelDispatches: Int {
        max(0, budgets.maxModelDispatches - usage.models)
    }

    var remainingSearches: Int {
        max(0, budgets.maxSearches - usage.searches)
    }

    var remainingReads: Int {
        max(0, budgets.maxReadDispatches - usage.reads)
    }

    var remainingPages: Int {
        max(0, budgets.maxSuccessfulPages - usage.successfulPages)
    }

    var remainingVariants: Int {
        max(0, budgets.maxVariants - usage.variants)
    }

    var remainingCandidates: Int {
        max(0, budgets.maxCandidates - usage.candidates)
    }

    var remainingDailySearches: Int {
        max(0, budgets.dailySearchLimit - usage.dailyDispatches)
    }

    var canStartSearchDispatch: Bool {
        remainingSearches > 0 && remainingDailySearches > 0 && remainingVariants > 0
    }

    var canStartReadDispatch: Bool {
        remainingReads > 0 && remainingPages > 0 && budgets.maxConcurrentReads > 0
    }
}

final class EventEmitter {
    let version: Int
    let runID: String
    let maxEvents: Int
    let continuation: AsyncThrowingStream<SearchEvent, Error>.Continuation
    private var nextSeq = 1
    private(set) var emittedCount = 0

    var remainingCapacity: Int {
        max(0, maxEvents - emittedCount)
    }

    init(
        version: Int,
        runID: String,
        maxEvents: Int,
        continuation: AsyncThrowingStream<SearchEvent, Error>.Continuation
    ) {
        self.version = version
        self.runID = runID
        self.maxEvents = min(max(maxEvents, 8), 64)
        self.continuation = continuation
    }

    @discardableResult
    func emit(revision: Int, payload: SearchEventPayload) -> Bool {
        guard emittedCount < maxEvents else {
            return false
        }
        let event = SearchEvent(
            version: version,
            runID: runID,
            seq: nextSeq,
            revision: revision,
            payload: payload
        )
        nextSeq += 1
        emittedCount += 1
        _ = continuation.yield(event)
        return true
    }
}
