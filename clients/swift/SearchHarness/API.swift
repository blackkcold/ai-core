import Foundation

public enum SearchMode: String, Codable, Hashable, Sendable {
    case listOnly
    case answerOnly
    case jsonBatch
    case nativeBatch
}

public enum EventProtocolVersion: Int, Codable, Hashable, Sendable {
    case h1 = 1
    case h2 = 2
}

public enum AnswerFormat: String, Codable, Hashable, Sendable {
    /// Strict `{"kind":"answer","source":1,"text":"..."}` or abstain envelope.
    case sentenceEnvelope
    /// A strict single JSON object owned and verified by the host policy (for
    /// example the existing points/conflicts payload shape).
    case hostStructured
}

public enum ModelTransportPreference: String, Codable, Hashable, Sendable {
    case buffered
    case sseText
    case ndjsonText
}

public enum SearchOperation: String, Codable, Hashable, Sendable {
    case initial
    /// Explicit user retry of a summary: snapshot only, no retrieval, no tools.
    case summaryRetry
}

public enum SearchStage: String, Codable, Hashable, Sendable {
    case checking
    case reading
    case generating
    case supplementing
    case verifying
}

/// Hard safety upper bounds are built into the initializer. Hosts may shrink
/// any value for a run but can never enlarge the library's safety envelope.
public struct SearchBudgets: Codable, Hashable, Sendable {
    public let maxVariants: Int
    public let maxProvidersPerVariant: Int
    public let maxSearches: Int
    public let maxCandidates: Int
    public let maxReadDispatches: Int
    public let maxSuccessfulPages: Int
    public let maxConcurrentReads: Int
    public let maxModelDispatches: Int
    public let dailySearchLimit: Int
    public let maxVisibleCharactersPerPage: Int
    public let maxDistinctVisibleCharacters: Int
    public let maxReadCharactersPerPage: Int
    public let maxToolOperations: Int
    public let maxToolBatchBytes: Int
    public let maxToolJSONDepth: Int
    public let maxModelReplyBytes: Int
    public let maxVerifiedUnits: Int
    public let maxEvents: Int
    public let timeLimitSeconds: Double
    public let finalReserveSeconds: Double

    public init(
        maxVariants: Int = 3,
        maxProvidersPerVariant: Int = 2,
        maxSearches: Int = 6,
        maxCandidates: Int = 24,
        maxReadDispatches: Int = 5,
        maxSuccessfulPages: Int = 3,
        maxConcurrentReads: Int = 2,
        maxModelDispatches: Int = 2,
        dailySearchLimit: Int = 20,
        maxVisibleCharactersPerPage: Int = 3000,
        maxDistinctVisibleCharacters: Int = 9000,
        maxReadCharactersPerPage: Int = 6000,
        maxToolOperations: Int = 3,
        maxToolBatchBytes: Int = 2048,
        maxToolJSONDepth: Int = 5,
        maxModelReplyBytes: Int = 16384,
        maxVerifiedUnits: Int = 2,
        maxEvents: Int = 64,
        timeLimitSeconds: Double = 15.0,
        finalReserveSeconds: Double = 6.0
    ) {
        self.maxVariants = SearchBudgets.clamp(maxVariants, low: 0, high: 3)
        self.maxProvidersPerVariant = SearchBudgets.clamp(maxProvidersPerVariant, low: 0, high: 2)
        self.maxSearches = SearchBudgets.clamp(maxSearches, low: 0, high: 6)
        self.maxCandidates = SearchBudgets.clamp(maxCandidates, low: 0, high: 24)
        self.maxReadDispatches = SearchBudgets.clamp(maxReadDispatches, low: 0, high: 5)
        self.maxSuccessfulPages = SearchBudgets.clamp(maxSuccessfulPages, low: 0, high: 4)
        self.maxConcurrentReads = SearchBudgets.clamp(maxConcurrentReads, low: 0, high: 2)
        self.maxModelDispatches = SearchBudgets.clamp(maxModelDispatches, low: 0, high: 2)
        self.dailySearchLimit = SearchBudgets.clamp(dailySearchLimit, low: 0, high: 20)
        self.maxVisibleCharactersPerPage = SearchBudgets.clamp(maxVisibleCharactersPerPage, low: 0, high: 3000)
        self.maxDistinctVisibleCharacters = SearchBudgets.clamp(maxDistinctVisibleCharacters, low: 0, high: 9000)
        self.maxReadCharactersPerPage = SearchBudgets.clamp(maxReadCharactersPerPage, low: 0, high: 6000)
        self.maxToolOperations = SearchBudgets.clamp(maxToolOperations, low: 0, high: 3)
        self.maxToolBatchBytes = SearchBudgets.clamp(maxToolBatchBytes, low: 0, high: 2048)
        self.maxToolJSONDepth = SearchBudgets.clamp(maxToolJSONDepth, low: 0, high: 5)
        self.maxModelReplyBytes = SearchBudgets.clamp(maxModelReplyBytes, low: 0, high: 16384)
        self.maxVerifiedUnits = SearchBudgets.clamp(maxVerifiedUnits, low: 0, high: 2)
        self.maxEvents = SearchBudgets.clamp(maxEvents, low: 8, high: 64)
        self.timeLimitSeconds = min(max(0.001, timeLimitSeconds), 15.0)
        self.finalReserveSeconds = min(max(0.0, finalReserveSeconds), 6.0)
    }

    public static let `default` = SearchBudgets()

    private static func clamp(_ value: Int, low: Int, high: Int) -> Int {
        min(max(value, low), high)
    }
}

/// Counters charged in one ledger across initial retrieval and every tool
/// operation. `initialUsage` lets the host account for shared/day tickets spent
/// outside this execution without resetting global quotas.
public struct RunUsage: Codable, Hashable, Sendable {
    public var searches: Int
    public var reads: Int
    public var successfulPages: Int
    public var models: Int
    public var tools: Int
    public var variants: Int
    public var candidates: Int
    public var dailyDispatches: Int

    public init(
        searches: Int = 0,
        reads: Int = 0,
        successfulPages: Int = 0,
        models: Int = 0,
        tools: Int = 0,
        variants: Int = 0,
        candidates: Int = 0,
        dailyDispatches: Int = 0
    ) {
        self.searches = searches
        self.reads = reads
        self.successfulPages = successfulPages
        self.models = models
        self.tools = tools
        self.variants = variants
        self.candidates = candidates
        self.dailyDispatches = dailyDispatches
    }

    public static let zero = RunUsage()
}

/// A reason code with closed constants for control flow and an open raw value
/// for provider/error codes. Unknown codes never become a successful terminal.
public struct SearchEndReason: RawRepresentable, Codable, Hashable, Sendable, ExpressibleByStringLiteral {
    public let rawValue: String

    public init(rawValue: String) {
        self.rawValue = rawValue
    }

    public init(_ rawValue: String) {
        self.rawValue = rawValue
    }

    public init(stringLiteral value: String) {
        self.rawValue = value
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        self.rawValue = try container.decode(String.self)
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        try container.encode(rawValue)
    }

    public static let success = SearchEndReason("success")
    public static let listOnly = SearchEndReason("listOnly")
    public static let noEvidence = SearchEndReason("noEvidence")
    public static let interrupted = SearchEndReason("interrupted")
    public static let cancelled = SearchEndReason("cancelled")
    public static let timeout = SearchEndReason("timeout")
    public static let protocolViolation = SearchEndReason("protocol")
    public static let format = SearchEndReason("format")
    public static let unsupported = SearchEndReason("unsupported")
    public static let conflict = SearchEndReason("conflict")
    public static let noInsight = SearchEndReason("noInsight")
    public static let noNewEvidence = SearchEndReason("noNewEvidence")
    public static let notPermitted = SearchEndReason("notPermitted")
    public static let noPermit = SearchEndReason("noPermit")
    public static let incomplete = SearchEndReason("incomplete")
    public static let evidenceBudgetExceeded = SearchEndReason("evidenceBudgetExceeded")
    public static let modelError = SearchEndReason("modelError")
    public static let toolError = SearchEndReason("toolError")
}

public struct SearchRequest: Hashable, Sendable {
    public let runID: String
    public let query: String
    public let language: String
    public let mode: SearchMode
    public let protocolVersion: EventProtocolVersion
    public let operation: SearchOperation
    public let answerFormat: AnswerFormat
    public let evidence: InitialEvidence
    public let budgets: SearchBudgets
    public let capabilities: ModelCapabilities
    public let route: ModelRoute?
    public let initialUsage: RunUsage
    public let allowsTools: Bool
    public let allowsOnlineTools: Bool
    public let transportPreference: ModelTransportPreference

    public init(
        runID: String = UUID().uuidString,
        query: String,
        language: String = "zh",
        mode: SearchMode = .answerOnly,
        protocolVersion: EventProtocolVersion = .h1,
        operation: SearchOperation = .initial,
        answerFormat: AnswerFormat = .sentenceEnvelope,
        evidence: InitialEvidence = .none,
        budgets: SearchBudgets = .default,
        capabilities: ModelCapabilities = .unknown,
        route: ModelRoute? = nil,
        initialUsage: RunUsage = .zero,
        allowsTools: Bool = true,
        allowsOnlineTools: Bool = false,
        transportPreference: ModelTransportPreference = .buffered
    ) {
        self.runID = runID
        self.query = query
        self.language = language
        self.mode = mode
        self.protocolVersion = protocolVersion
        self.operation = operation
        self.answerFormat = answerFormat
        self.evidence = evidence
        self.budgets = budgets
        self.capabilities = capabilities
        self.route = route
        self.initialUsage = initialUsage
        self.allowsTools = allowsTools
        self.allowsOnlineTools = allowsOnlineTools
        self.transportPreference = transportPreference
    }

    /// Returns a copy with a different initial evidence input and the same
    /// run identity/policy. Never changes capabilities or budgets implicitly.
    public func replacingEvidence(_ evidence: InitialEvidence) -> SearchRequest {
        SearchRequest(
            runID: runID,
            query: query,
            language: language,
            mode: mode,
            protocolVersion: protocolVersion,
            operation: operation,
            answerFormat: answerFormat,
            evidence: evidence,
            budgets: budgets,
            capabilities: capabilities,
            route: route,
            initialUsage: initialUsage,
            allowsTools: allowsTools,
            allowsOnlineTools: allowsOnlineTools,
            transportPreference: transportPreference
        )
    }
}

public enum SearchEventKind: String, Codable, Hashable, Sendable, CaseIterable {
    case stage
    case candidatePatch
    case evidenceReplaced
    case evidenceFrozen
    case verifiedUnit
    case complete
    case ended
}

public struct StagePayload: Codable, Hashable, Sendable {
    public let stage: SearchStage

    public init(stage: SearchStage) {
        self.stage = stage
    }
}

public struct CandidatePatchPayload: Codable, Hashable, Sendable {
    public let candidates: [SearchCandidate]

    public init(candidates: [SearchCandidate]) {
        self.candidates = candidates
    }
}

public struct EvidenceReplacedPayload: Codable, Hashable, Sendable {
    public let view: EvidenceView

    public init(view: EvidenceView) {
        self.view = view
    }
}

public struct EvidenceFrozenPayload: Codable, Hashable, Sendable {
    public let revision: Int?
    public let snapshot: EvidenceSnapshot?

    public init(revision: Int? = nil, snapshot: EvidenceSnapshot? = nil) {
        self.revision = revision
        self.snapshot = snapshot
    }
}

public struct VerifiedUnitPayload: Codable, Hashable, Sendable {
    public let ref: String
    public let text: String

    public init(ref: String, text: String) {
        self.ref = ref
        self.text = text
    }

    public init(unit: VerifiedUnit) {
        self.ref = unit.ref
        self.text = unit.text
    }
}

public struct CompletePayload: Codable, Hashable, Sendable {
    public let units: [VerifiedUnit]
    public let answer: JSONValue?
    public let displayText: String?

    public init(units: [VerifiedUnit], answer: JSONValue? = nil, displayText: String? = nil) {
        self.units = units
        self.answer = answer
        self.displayText = displayText
    }
}

public struct EndedPayload: Codable, Hashable, Sendable {
    public let reason: SearchEndReason
    public let usage: RunUsage
    public let detail: String?
    public let candidates: [SearchCandidate]?
    public let toolResults: [ModelToolResult]?

    public init(
        reason: SearchEndReason,
        usage: RunUsage,
        detail: String? = nil,
        candidates: [SearchCandidate]? = nil,
        toolResults: [ModelToolResult]? = nil
    ) {
        self.reason = reason
        self.usage = usage
        self.detail = detail
        self.candidates = candidates
        self.toolResults = toolResults
    }
}

public enum SearchEventPayload: Hashable, Sendable {
    case stage(StagePayload)
    case candidatePatch(CandidatePatchPayload)
    case evidenceReplaced(EvidenceReplacedPayload)
    case evidenceFrozen(EvidenceFrozenPayload)
    case verifiedUnit(VerifiedUnitPayload)
    case complete(CompletePayload)
    case ended(EndedPayload)

    public var kind: SearchEventKind {
        switch self {
        case .stage: return .stage
        case .candidatePatch: return .candidatePatch
        case .evidenceReplaced: return .evidenceReplaced
        case .evidenceFrozen: return .evidenceFrozen
        case .verifiedUnit: return .verifiedUnit
        case .complete: return .complete
        case .ended: return .ended
        }
    }
}

/// Wire/event envelope. Required outer keys are exactly
/// `version`, `runID`, `seq`, `revision`, `kind`, `payload`.
public struct SearchEvent: Codable, Hashable, Sendable {
    public let version: Int
    public let runID: String
    public let seq: Int
    public let revision: Int
    public let kind: SearchEventKind
    public let payload: SearchEventPayload

    public init(version: Int, runID: String, seq: Int, revision: Int, payload: SearchEventPayload) {
        self.version = version
        self.runID = runID
        self.seq = seq
        self.revision = revision
        self.kind = payload.kind
        self.payload = payload
    }

    public enum CodingKeys: String, CodingKey, CaseIterable {
        case version
        case runID
        case seq
        case revision
        case kind
        case payload
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        let keys = Set(container.allKeys)
        let required = Set(CodingKeys.allCases)
        guard keys == required else {
            throw SearchHarnessError.invalidEvent("envelope_keys")
        }
        let version = try container.decode(Int.self, forKey: .version)
        let runID = try container.decode(String.self, forKey: .runID)
        let seq = try container.decode(Int.self, forKey: .seq)
        let revision = try container.decode(Int.self, forKey: .revision)
        let kind = try container.decode(SearchEventKind.self, forKey: .kind)
        guard !runID.isEmpty, seq >= 1, revision >= 0 else {
            throw SearchHarnessError.invalidEvent("envelope_values")
        }
        let payload: SearchEventPayload
        switch kind {
        case .stage:
            payload = .stage(try container.decode(StagePayload.self, forKey: .payload))
        case .candidatePatch:
            payload = .candidatePatch(try container.decode(CandidatePatchPayload.self, forKey: .payload))
        case .evidenceReplaced:
            payload = .evidenceReplaced(try container.decode(EvidenceReplacedPayload.self, forKey: .payload))
        case .evidenceFrozen:
            payload = .evidenceFrozen(try container.decode(EvidenceFrozenPayload.self, forKey: .payload))
        case .verifiedUnit:
            payload = .verifiedUnit(try container.decode(VerifiedUnitPayload.self, forKey: .payload))
        case .complete:
            payload = .complete(try container.decode(CompletePayload.self, forKey: .payload))
        case .ended:
            payload = .ended(try container.decode(EndedPayload.self, forKey: .payload))
        }
        guard payload.kind == kind else {
            throw SearchHarnessError.invalidEvent("kind_payload_mismatch")
        }
        self.init(version: version, runID: runID, seq: seq, revision: revision, payload: payload)
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(version, forKey: .version)
        try container.encode(runID, forKey: .runID)
        try container.encode(seq, forKey: .seq)
        try container.encode(revision, forKey: .revision)
        try container.encode(kind, forKey: .kind)
        switch payload {
        case .stage(let value):
            try container.encode(value, forKey: .payload)
        case .candidatePatch(let value):
            try container.encode(value, forKey: .payload)
        case .evidenceReplaced(let value):
            try container.encode(value, forKey: .payload)
        case .evidenceFrozen(let value):
            try container.encode(value, forKey: .payload)
        case .verifiedUnit(let value):
            try container.encode(value, forKey: .payload)
        case .complete(let value):
            try container.encode(value, forKey: .payload)
        case .ended(let value):
            try container.encode(value, forKey: .payload)
        }
    }

    public func encodedJSON(pretty: Bool = false) throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = pretty
            ? [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
            : [.sortedKeys, .withoutEscapingSlashes]
        return try encoder.encode(self)
    }

    /// Strict decoding for wire fixtures: rejects duplicate JSON keys and
    /// invalid UTF-8 before decoding the typed envelope/payload. Unknown kinds
    /// and mismatched kind/payload pairs fail closed.
    public static func decodeStrict(from data: Data) throws -> SearchEvent {
        guard let text = String(data: data, encoding: .utf8) else {
            throw SearchHarnessError.invalidEvent("invalid_utf8")
        }
        let parsed = try StrictJSON.parse(text, maxBytes: 1_048_576, maxDepth: 64)
        guard case .object(let envelope) = parsed,
              case .string(let kind)? = envelope["kind"],
              case .object(let payload)? = envelope["payload"] else {
            throw SearchHarnessError.invalidEvent("envelope_shape")
        }
        guard Set(envelope.keys) == Set(CodingKeys.allCases.map(\.rawValue)) else {
            throw SearchHarnessError.invalidEvent("envelope_keys")
        }
        let allowedPayloadKeys: Set<String>
        switch kind {
        case "stage":
            allowedPayloadKeys = ["stage"]
        case "candidatePatch":
            allowedPayloadKeys = ["candidates"]
        case "evidenceReplaced":
            allowedPayloadKeys = ["view"]
        case "evidenceFrozen":
            allowedPayloadKeys = ["revision", "snapshot"]
        case "verifiedUnit":
            allowedPayloadKeys = ["ref", "text"]
        case "complete":
            allowedPayloadKeys = ["units", "answer", "displayText"]
        case "ended":
            allowedPayloadKeys = ["reason", "usage", "detail", "candidates", "toolResults"]
        default:
            throw SearchHarnessError.invalidEvent("unknown_kind")
        }
        guard payload.keys.allSatisfy({ allowedPayloadKeys.contains($0) }) else {
            throw SearchHarnessError.invalidEvent("payload_keys")
        }
        return try JSONDecoder().decode(SearchEvent.self, from: data)
    }
}

public enum SearchHarnessError: Error, Equatable, Sendable, LocalizedError {
    case invalidRequest(String)
    case invalidEvent(String)
    case permitExpired
    case permitRevoked
    case permitAlreadyRedeemed
    case streamingRequired
    case streamingUnavailable(String)
    case frameViolation(String)
    case streamIncomplete(String)

    public var errorDescription: String? {
        switch self {
        case .invalidRequest(let reason):
            return "Invalid search request: \(reason)"
        case .invalidEvent(let reason):
            return "Invalid search event: \(reason)"
        case .permitExpired:
            return "Dispatch permit expired before redemption."
        case .permitRevoked:
            return "Dispatch permit was revoked."
        case .permitAlreadyRedeemed:
            return "Dispatch permit was already redeemed."
        case .streamingRequired:
            return "This port only supports strict frame streaming."
        case .streamingUnavailable(let reason):
            return "Streaming is unavailable: \(reason)"
        case .frameViolation(let reason):
            return "Stream frame violation: \(reason)"
        case .streamIncomplete(let reason):
            return "Stream incomplete: \(reason)"
        }
    }
}

public struct SearchRunResult: Sendable {
    public let events: [SearchEvent]

    public init(events: [SearchEvent]) {
        self.events = events
    }

    public var terminalEvent: SearchEvent? {
        events.last { $0.kind == .ended }
    }

    public var endReason: SearchEndReason? {
        guard case .ended(let payload)? = terminalEvent?.payload else { return nil }
        return payload.reason
    }

    public var usage: RunUsage {
        guard case .ended(let payload)? = terminalEvent?.payload else { return .zero }
        return payload.usage
    }

    public var complete: CompletePayload? {
        for event in events.reversed() {
            if case .complete(let payload) = event.payload {
                return payload
            }
        }
        return nil
    }

    public var units: [VerifiedUnit] {
        complete?.units ?? []
    }

    public var answer: JSONValue? {
        complete?.answer
    }

    public var candidates: [SearchCandidate] {
        var latest: [SearchCandidate] = []
        for event in events {
            if case .candidatePatch(let payload) = event.payload {
                latest = payload.candidates
            }
        }
        if !latest.isEmpty { return latest }
        if case .ended(let payload)? = terminalEvent?.payload, let endedCandidates = payload.candidates {
            return endedCandidates
        }
        return []
    }

    public var toolResults: [ModelToolResult] {
        guard case .ended(let payload)? = terminalEvent?.payload else { return [] }
        return payload.toolResults ?? []
    }
}

/// Host closure bundle for a bounded model-turn execution with host-owned
/// evidence. No retrieval port is required or invoked. The same strict budget,
/// one-time permit, tool envelope, repair arbitration and mandatory verification
/// pipeline as `AICoreSearch.run` is used.
public struct ModelTurnExecution: Sendable {
    public let request: SearchRequest
    public let modelReply: @Sendable (ModelTurn, DispatchPermit) async throws -> ModelReply
    public let verify: @Sendable (Answer, EvidenceView, RunID) async -> Verdict
    public let allows: (@Sendable (SearchBoundary, RunID) async -> Bool)?
    public let resolveTools: (@Sendable (ToolBatch, ToolExecutionContext, DispatchPermit) async throws -> [ToolResult])?
    public let streamFrames: (@Sendable (ModelTurn, DispatchPermit) -> AsyncThrowingStream<Data, Error>)?
    public let admit: (@Sendable (PageResult, RunID) async -> AdmittedEvidence)?
    public let clock: SearchClock

    public init(
        request: SearchRequest,
        modelReply: @escaping @Sendable (ModelTurn, DispatchPermit) async throws -> ModelReply,
        verify: @escaping @Sendable (Answer, EvidenceView, RunID) async -> Verdict,
        allows: (@Sendable (SearchBoundary, RunID) async -> Bool)? = nil,
        resolveTools: (@Sendable (ToolBatch, ToolExecutionContext, DispatchPermit) async throws -> [ToolResult])? = nil,
        streamFrames: (@Sendable (ModelTurn, DispatchPermit) -> AsyncThrowingStream<Data, Error>)? = nil,
        admit: (@Sendable (PageResult, RunID) async -> AdmittedEvidence)? = nil,
        clock: SearchClock = .continuous
    ) {
        self.request = request
        self.modelReply = modelReply
        self.verify = verify
        self.allows = allows
        self.resolveTools = resolveTools
        self.streamFrames = streamFrames
        self.admit = admit
        self.clock = clock
    }
}

public enum AICoreSearch {
    /// Primary entry point: returns an H1 or H2 event stream. Sequence numbers
    /// start at 1 and are contiguous; the terminal `ended` event is emitted once.
    public static func run(
        request: SearchRequest,
        ports: SearchPorts
    ) -> AsyncThrowingStream<SearchEvent, Error> {
        HarnessEngine.start(request: request, ports: ports)
    }

    /// Direct bounded model-turn entry for hosts that already own a frozen
    /// evidence snapshot. Host closures supply the raw model reply, mandatory
    /// verification/classification and optional tool resolution. No retrieval
    /// is repeated by the library in this entry.
    public static func runModelTurn(
        _ execution: ModelTurnExecution
    ) -> AsyncThrowingStream<SearchEvent, Error> {
        let tools: (any SearchToolPort)? = execution.resolveTools.map { ClosureToolPort($0) }
        let streaming: (any SearchStreamingPort)? = execution.streamFrames.map { ClosureStreamingPort($0) }
        let policy = ClosurePolicyPort(
            allows: execution.allows ?? { _, _ in true },
            admit: execution.admit ?? { _, _ in AdmittedEvidence() },
            verify: execution.verify
        )
        let ports = SearchPorts(
            retrieval: nil,
            model: ClosureModelPort(execution.modelReply),
            policy: policy,
            tools: tools,
            streaming: streaming,
            clock: execution.clock
        )
        return HarnessEngine.start(request: execution.request, ports: ports)
    }

    public static func collect(
        request: SearchRequest,
        ports: SearchPorts
    ) async throws -> SearchRunResult {
        try await collect(run(request: request, ports: ports))
    }

    public static func collectModelTurn(_ execution: ModelTurnExecution) async throws -> SearchRunResult {
        try await collect(runModelTurn(execution))
    }

    public static func collect(
        _ stream: AsyncThrowingStream<SearchEvent, Error>
    ) async throws -> SearchRunResult {
        var events: [SearchEvent] = []
        for try await event in stream {
            events.append(event)
        }
        return SearchRunResult(events: events)
    }
}
