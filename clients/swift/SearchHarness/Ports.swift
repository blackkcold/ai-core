import Foundation
import Dispatch

/// Monotonic time source in seconds. Tests inject a virtual clock; production
/// hosts use the default continuous clock. The library owns the 15 second
/// deadline and never trusts provider-reported durations.
public struct SearchClock: Sendable {
    private let provider: @Sendable () -> TimeInterval

    public init(_ provider: @escaping @Sendable () -> TimeInterval) {
        self.provider = provider
    }

    public func now() -> TimeInterval {
        provider()
    }

    public static let continuous = SearchClock {
        TimeInterval(DispatchTime.now().uptimeNanoseconds) / 1_000_000_000
    }
}

public enum DispatchKind: String, Codable, Hashable, Sendable {
    case model
    case search
    case read
    case tool
}

/// A one-dispatch authorization. It is issued by the library after budget,
/// capability and policy checks. The host must atomically redeem it immediately
/// before performing the real I/O (or pass it to the port method, which redeems
/// it before dispatching). It cannot be redeemed twice or after revocation or
/// expiry. Revocation is best-effort for in-flight work; the library also
/// discards late results and refuses publication.
public final class DispatchPermit: @unchecked Sendable {
    public let id: String
    public let runID: String
    public let kind: DispatchKind
    public let deadline: TimeInterval

    private let clock: SearchClock
    private let lock = NSLock()
    private enum State {
        case active
        case redeemed
        case revoked
    }
    private var state: State = .active

    public init(
        id: String,
        runID: String,
        kind: DispatchKind,
        deadline: TimeInterval,
        clock: SearchClock
    ) {
        self.id = id
        self.runID = runID
        self.kind = kind
        self.deadline = deadline
        self.clock = clock
    }

    /// One-time exchange for a real dispatch. Throws without dispatching when
    /// already used, revoked, or expired.
    public func redeem() throws {
        lock.lock()
        defer { lock.unlock() }
        switch state {
        case .redeemed:
            throw SearchHarnessError.permitAlreadyRedeemed
        case .revoked:
            throw SearchHarnessError.permitRevoked
        case .active:
            guard clock.now() < deadline else {
                state = .revoked
                throw SearchHarnessError.permitExpired
            }
            state = .redeemed
        }
    }

    public func revoke() {
        lock.lock()
        defer { lock.unlock() }
        state = .revoked
    }

    public var isRedeemed: Bool {
        lock.lock()
        defer { lock.unlock() }
        return state == .redeemed
    }

    public var isRevoked: Bool {
        lock.lock()
        defer { lock.unlock() }
        return state == .revoked
    }

    public var isActive: Bool {
        lock.lock()
        defer { lock.unlock() }
        return state == .active
    }
}

public struct QuerySlot: Codable, Hashable, Sendable {
    public let id: String
    public let variantID: String
    public let query: String
    public let providerID: String?

    public init(id: String, variantID: String, query: String, providerID: String? = nil) {
        self.id = id
        self.variantID = variantID
        self.query = query
        self.providerID = providerID
    }
}

public struct RetrievalVariant: Codable, Hashable, Sendable {
    public let id: String
    public let query: String
    public let providers: [String]

    public init(id: String, query: String, providers: [String]) {
        self.id = id
        self.query = query
        self.providers = providers
    }

    /// Stable slot IDs for automatic initial retrieval. At most two slots are
    /// dispatched per variant by the executor.
    public var slots: [QuerySlot] {
        if providers.isEmpty {
            return [QuerySlot(id: "\(id).1", variantID: id, query: query, providerID: nil)]
        }
        return providers.enumerated().map { index, provider in
            QuerySlot(
                id: "\(id).\(index + 1)",
                variantID: id,
                query: query,
                providerID: provider
            )
        }
    }
}

public struct RetrievalPlan: Codable, Hashable, Sendable {
    public let variants: [RetrievalVariant]

    public init(variants: [RetrievalVariant]) {
        self.variants = variants
    }
}

public enum InitialEvidence: Hashable, Sendable {
    /// No evidence was gathered. The run can still be `listOnly` (nothing to
    /// answer) and never invents evidence.
    case none
    /// The host already ran retrieval/admission and owns the frozen input.
    case snapshot(EvidenceSnapshot)
    /// The library drives initial search and bounded page reading through
    /// `SearchRetrievalPort` and `SearchPolicyPort.admit`.
    case automatic(RetrievalPlan)
}

public struct ModelReply: Codable, Hashable, Sendable {
    public let rawText: String
    public let nativeCallID: String?
    public let isCurrent: Bool
    public let isComplete: Bool
    public let errorCode: String?

    public init(
        rawText: String = "",
        nativeCallID: String? = nil,
        isCurrent: Bool = true,
        isComplete: Bool = true,
        errorCode: String? = nil
    ) {
        self.rawText = rawText
        self.nativeCallID = nativeCallID
        self.isCurrent = isCurrent
        self.isComplete = isComplete
        self.errorCode = errorCode
    }
}

public enum ModelTurnPurpose: String, Codable, Hashable, Sendable {
    case answer
    case answerAfterTools
    case formatRepair
}

/// The complete provider-facing turn projection. It intentionally contains no
/// run ID, authorization epoch, account identity, hidden spans, or full-page
/// text. `promptObject()` is the only payload a host should send to a model.
public struct ModelTurn: Hashable, Sendable {
    public let turnNumber: Int
    public let purpose: ModelTurnPurpose
    public let query: String
    public let language: String
    public let answerFormat: AnswerFormat
    public let evidence: EvidenceView
    /// Offered `(operation, reference)` pairs. Empty means no tools are defined
    /// for this turn (M2, repair and answerOnly always carry an empty map).
    public let allowedOperations: [ToolOperationKind: String]
    public let repairInstruction: String?
    public let toolResults: [ModelToolResult]?
    public let nativeToolCallID: String?
    public let maxToolOperations: Int
    public let maxToolBatchBytes: Int
    public let maxToolJSONDepth: Int

    public init(
        turnNumber: Int,
        purpose: ModelTurnPurpose,
        query: String,
        language: String,
        answerFormat: AnswerFormat,
        evidence: EvidenceView,
        allowedOperations: [ToolOperationKind: String] = [:],
        repairInstruction: String? = nil,
        toolResults: [ModelToolResult]? = nil,
        nativeToolCallID: String? = nil,
        maxToolOperations: Int = 3,
        maxToolBatchBytes: Int = 2048,
        maxToolJSONDepth: Int = 5
    ) {
        self.turnNumber = turnNumber
        self.purpose = purpose
        self.query = query
        self.language = language
        self.answerFormat = answerFormat
        self.evidence = evidence
        self.allowedOperations = allowedOperations
        self.repairInstruction = repairInstruction
        self.toolResults = toolResults
        self.nativeToolCallID = nativeToolCallID
        self.maxToolOperations = maxToolOperations
        self.maxToolBatchBytes = maxToolBatchBytes
        self.maxToolJSONDepth = maxToolJSONDepth
    }

    public func promptObject() -> JSONValue {
        var payload: [String: JSONValue] = [
            "query": .string(query),
            "lead": .string(evidence.sources.first?.title ?? ""),
            "language": .string(language),
            "evidence": evidence.promptEvidenceObject()
        ]
        if !allowedOperations.isEmpty {
            var ops: [String: JSONValue] = [:]
            for (operation, reference) in allowedOperations {
                ops[operation.rawValue] = .string(reference)
            }
            payload["ops"] = .object(ops)
        }
        if let repairInstruction {
            payload["repair"] = .string(repairInstruction)
        }
        if let toolResults {
            payload["results"] = .array(toolResults.map { $0.jsonValue() })
        }
        if let nativeToolCallID {
            payload["tool_call_id"] = .string(nativeToolCallID)
        }
        return .object(payload)
    }

    /// Deterministic compact JSON for adapters/tests. The provider payload is
    /// derived solely from this value.
    public func promptJSONString() -> String {
        promptObject().compactJSONString()
    }
}

public struct ModelToolResult: Codable, Hashable, Sendable {
    public let id: String
    public let code: ToolResultCode
    public let output: JSONValue?
    public let text: String?

    public init(id: String, code: ToolResultCode, output: JSONValue? = nil, text: String? = nil) {
        self.id = id
        self.code = code
        self.output = output
        self.text = text
    }

    public func jsonValue() -> JSONValue {
        var object: [String: JSONValue] = [
            "id": .string(id),
            "code": .string(code.rawValue)
        ]
        if let output {
            object["output"] = output
        }
        if let text {
            object["text"] = .string(text)
        }
        return .object(object)
    }
}

/// Typed answer candidate handed to the mandatory host verifier.
public enum AnswerKind: Hashable, Sendable {
    case sentence(sourceIndex: Int, text: String)
    case structured(JSONValue)
}

public struct Answer: Hashable, Sendable {
    public let query: String
    public let rawText: String
    public let kind: AnswerKind
    public let evidenceRevision: Int
    public let turnNumber: Int
    public let isRepair: Bool

    public init(
        query: String,
        rawText: String,
        kind: AnswerKind,
        evidenceRevision: Int,
        turnNumber: Int,
        isRepair: Bool
    ) {
        self.query = query
        self.rawText = rawText
        self.kind = kind
        self.evidenceRevision = evidenceRevision
        self.turnNumber = turnNumber
        self.isRepair = isRepair
    }
}

public struct VerifiedUnit: Codable, Hashable, Sendable {
    public let ref: String
    public let text: String

    public init(ref: String, text: String) {
        self.ref = ref
        self.text = text
    }
}

/// Host-verified output. `units` are the exact, individually checked visible
/// sentences for H2 streaming. `structured` is an optional host-owned JSON
/// payload (for example a points/conflicts object) that the host verifier has
/// already validated; the library never invents or rewrites it.
public struct VerifiedAnswer: Codable, Hashable, Sendable {
    public let units: [VerifiedUnit]
    public let structured: JSONValue?
    public let displayText: String?

    public init(
        units: [VerifiedUnit] = [],
        structured: JSONValue? = nil,
        displayText: String? = nil
    ) {
        self.units = units
        self.structured = structured
        self.displayText = displayText
    }

    public var resolvedDisplayText: String {
        if let displayText { return displayText }
        return units.map(\.text).joined()
    }
}

public enum Verdict: Hashable, Sendable {
    case accepted(VerifiedAnswer)
    /// Semantic/verification rejection. It is final: no repair, no second
    /// answer attempt and no publication.
    case rejected(SearchEndReason, String?)
    /// Only for a fixable structural/format problem on M1. The library permits
    /// at most one M2 repair turn (without tools) and only if a second model
    /// dispatch was pre-reserved. M2 repair failure is final.
    case requiresRepair(String)
}

public struct PageResult: Codable, Hashable, Sendable {
    public let candidateID: String
    public let source: SourceReference
    public let text: String
    public let succeeded: Bool
    public let failureCode: String?

    public init(
        candidateID: String,
        source: SourceReference,
        text: String,
        succeeded: Bool = true,
        failureCode: String? = nil
    ) {
        self.candidateID = candidateID
        self.source = source
        self.text = text
        self.succeeded = succeeded
        self.failureCode = failureCode
    }
}

public enum SearchBoundary: String, Codable, Hashable, Sendable {
    case start
    case retrievalSearch
    case retrievalRead
    case modelDispatch
    case toolExecution
    case publication
}

public protocol SearchModelPort: Sendable {
    func reply(to turn: ModelTurn, permit: DispatchPermit) async throws -> ModelReply
}

public protocol SearchStreamingPort: SearchModelPort {
    func frames(for turn: ModelTurn, permit: DispatchPermit) -> AsyncThrowingStream<Data, Error>
}

public extension SearchStreamingPort {
    func reply(to turn: ModelTurn, permit: DispatchPermit) async throws -> ModelReply {
        throw SearchHarnessError.streamingRequired
    }
}

public protocol SearchRetrievalPort: Sendable {
    func search(_ slot: QuerySlot, permit: DispatchPermit) async throws -> CandidateBatch
    func read(_ id: CandidateID, permit: DispatchPermit) async throws -> PageResult
}

/// Host-owned admission, permission, capability and mandatory verification.
/// The default implementation of a run still requires `verify` to return
/// `.accepted`; there is no library bypass.
public protocol SearchPolicyPort: Sendable {
    func allows(_ boundary: SearchBoundary, run: RunID) async -> Bool
    func admit(_ page: PageResult, in run: RunID) async -> AdmittedEvidence
    func verify(_ answer: Answer, against view: EvidenceView, in run: RunID) async -> Verdict
}

public struct ToolExecutionContext: Sendable {
    public let runID: String
    public let mode: SearchMode
    public let view: EvidenceView
    public let reservedSpans: [EvidenceSpan]
    public let compareGroups: [CompareGroup]
    public let candidates: [SearchCandidate]
    public let searchSlots: [QuerySlot]
    public let offeredOperations: [ToolOperationKind: String]
    public let nativeToolCallID: String?

    public init(
        runID: String,
        mode: SearchMode,
        view: EvidenceView,
        reservedSpans: [EvidenceSpan],
        compareGroups: [CompareGroup],
        candidates: [SearchCandidate],
        searchSlots: [QuerySlot],
        offeredOperations: [ToolOperationKind: String],
        nativeToolCallID: String?
    ) {
        self.runID = runID
        self.mode = mode
        self.view = view
        self.reservedSpans = reservedSpans
        self.compareGroups = compareGroups
        self.candidates = candidates
        self.searchSlots = searchSlots
        self.offeredOperations = offeredOperations
        self.nativeToolCallID = nativeToolCallID
    }
}

/// Host tool resolver. It receives a strictly validated batch; its results are
/// untrusted data and must preserve every op ID in request order, including
/// failures. It must redeem the permit before real retrieval/IO.
public protocol SearchToolPort: Sendable {
    func execute(
        _ batch: ToolBatch,
        context: ToolExecutionContext,
        permit: DispatchPermit
    ) async throws -> [ToolResult]
}

public struct SearchPorts: Sendable {
    public let retrieval: (any SearchRetrievalPort)?
    public let model: any SearchModelPort
    public let policy: any SearchPolicyPort
    public let tools: (any SearchToolPort)?
    public let streaming: (any SearchStreamingPort)?
    public let clock: SearchClock

    public init(
        retrieval: (any SearchRetrievalPort)? = nil,
        model: any SearchModelPort,
        policy: any SearchPolicyPort,
        tools: (any SearchToolPort)? = nil,
        streaming: (any SearchStreamingPort)? = nil,
        clock: SearchClock = .continuous
    ) {
        self.retrieval = retrieval
        self.model = model
        self.policy = policy
        self.tools = tools
        self.streaming = streaming
        self.clock = clock
    }
}

/// Convenience closure-backed ports used by `AICoreSearch.runModelTurn`.
public struct ClosureModelPort: SearchModelPort, Sendable {
    public let handler: @Sendable (ModelTurn, DispatchPermit) async throws -> ModelReply

    public init(_ handler: @escaping @Sendable (ModelTurn, DispatchPermit) async throws -> ModelReply) {
        self.handler = handler
    }

    public func reply(to turn: ModelTurn, permit: DispatchPermit) async throws -> ModelReply {
        try await handler(turn, permit)
    }
}

public struct ClosureStreamingPort: SearchStreamingPort, Sendable {
    public let frameHandler: @Sendable (ModelTurn, DispatchPermit) -> AsyncThrowingStream<Data, Error>

    public init(
        _ frameHandler: @escaping @Sendable (ModelTurn, DispatchPermit) -> AsyncThrowingStream<Data, Error>
    ) {
        self.frameHandler = frameHandler
    }

    public func frames(for turn: ModelTurn, permit: DispatchPermit) -> AsyncThrowingStream<Data, Error> {
        frameHandler(turn, permit)
    }

    public func reply(to turn: ModelTurn, permit: DispatchPermit) async throws -> ModelReply {
        let decoder = StrictTextStreamDecoder(dialect: .sse)
        for try await chunk in frames(for: turn, permit: permit) {
            try decoder.feed(chunk)
        }
        return ModelReply(rawText: try decoder.finish())
    }
}

public struct ClosurePolicyPort: SearchPolicyPort, Sendable {
    public let allowsHandler: @Sendable (SearchBoundary, RunID) async -> Bool
    public let admitHandler: @Sendable (PageResult, RunID) async -> AdmittedEvidence
    public let verifyHandler: @Sendable (Answer, EvidenceView, RunID) async -> Verdict

    public init(
        allows: @escaping @Sendable (SearchBoundary, RunID) async -> Bool = { _, _ in true },
        admit: @escaping @Sendable (PageResult, RunID) async -> AdmittedEvidence = { _, _ in AdmittedEvidence() },
        verify: @escaping @Sendable (Answer, EvidenceView, RunID) async -> Verdict
    ) {
        self.allowsHandler = allows
        self.admitHandler = admit
        self.verifyHandler = verify
    }

    public func allows(_ boundary: SearchBoundary, run: RunID) async -> Bool {
        await allowsHandler(boundary, run)
    }

    public func admit(_ page: PageResult, in run: RunID) async -> AdmittedEvidence {
        await admitHandler(page, run)
    }

    public func verify(_ answer: Answer, against view: EvidenceView, in run: RunID) async -> Verdict {
        await verifyHandler(answer, view, run)
    }
}

public struct ClosureToolPort: SearchToolPort, Sendable {
    public let handler: @Sendable (ToolBatch, ToolExecutionContext, DispatchPermit) async throws -> [ToolResult]

    public init(
        _ handler: @escaping @Sendable (ToolBatch, ToolExecutionContext, DispatchPermit) async throws -> [ToolResult]
    ) {
        self.handler = handler
    }

    public func execute(
        _ batch: ToolBatch,
        context: ToolExecutionContext,
        permit: DispatchPermit
    ) async throws -> [ToolResult] {
        try await handler(batch, context, permit)
    }
}
