import XCTest
@testable import AICoreSearch

enum Fixture {
    static let runID = "run-fixture-001"
    static let topic = "星港图书馆"
    static let main = "星港图书馆将推迟开放，因为馆内通风系统仍在验收。"
    static let extra = "星港图书馆将优先向已预约的读者开放夜间自习室。"
    static let price = "美国电脑价格指数同比上涨 10.5%，进口零件成本上升。"
    static let english = "Kestrel Library will extend weekend hours after the ventilation inspection."
    static let englishExtra = "Kestrel Library will also open a quiet study room on Sundays."

    static let source1 = SourceReference(
        index: 1,
        id: "S1",
        title: "星港图书馆推迟开放",
        url: "https://news.example/library-ventilation"
    )
    static let source2 = SourceReference(
        index: 2,
        id: "S2",
        title: "星港图书馆夜间自习室安排",
        url: "https://news.example/library-night"
    )
    static let route = ModelRoute(
        protocolVersion: "openai-chat-v1",
        providerID: "fake-provider",
        modelID: "fake-model-exact",
        region: "us",
        adapterVersion: "adapter-1",
        configurationRevision: "cfg-1"
    )

    static func caps(
        listOnly: Bool = true,
        answerOnly: Bool = true,
        jsonBatch: Bool = false,
        nativeBatch: Bool = false,
        canStreamText: Bool = false,
        canResumeTools: Bool = false,
        canStreamToolArgs: Bool = false,
        canSealUnits: Bool = false
    ) -> ModelCapabilities {
        ModelCapabilities(
            route: route,
            listOnly: listOnly,
            answerOnly: answerOnly,
            jsonBatch: jsonBatch,
            nativeBatch: nativeBatch,
            canStreamText: canStreamText,
            canResumeTools: canResumeTools,
            canStreamToolArgs: canStreamToolArgs,
            canSealUnits: canSealUnits
        )
    }

    static func jsonString(_ value: JSONValue) -> String {
        value.compactJSONString()
    }

    static func answer(_ text: String, source: Int = 1) -> ModelReply {
        ModelReply(
            rawText: "{\"kind\":\"answer\",\"source\":\(source),\"text\":\(jsonString(.string(text)))}"
        )
    }

    static func tools(
        _ operations: [(id: String, op: String, ref: String)],
        callID: String? = nil
    ) -> ModelReply {
        let opsArray = operations.map { operation -> JSONValue in
            .object([
                "id": .string(operation.id),
                "op": .string(operation.op),
                "ref": .string(operation.ref)
            ])
        }
        let raw = JSONValue.object([
            "kind": .string("tools"),
            "ops": .array(opsArray)
        ]).compactJSONString()
        return ModelReply(rawText: raw, nativeCallID: callID)
    }

    static func rawTools(_ raw: String, callID: String? = nil) -> ModelReply {
        ModelReply(rawText: raw, nativeCallID: callID)
    }

    static func abort() -> ModelReply {
        ModelReply(rawText: "{\"kind\":\"abstain\"}")
    }

    static let compareGroup = CompareGroup(
        id: "P1",
        left: ComparableFact(
            subject: "星港图书馆",
            metric: "visits",
            period: "Nov",
            unit: "people",
            basis: "yoy",
            value: 3
        ),
        right: ComparableFact(
            subject: "星港图书馆",
            metric: "visits",
            period: "Nov",
            unit: "people",
            basis: "mom",
            value: 3
        )
    )
}

final class ManualClock: @unchecked Sendable {
    private let lock = NSLock()
    private var current: TimeInterval

    init(seconds: TimeInterval = 0) {
        self.current = seconds
    }

    func now() -> TimeInterval {
        lock.lock()
        defer { lock.unlock() }
        return current
    }

    func advance(seconds: TimeInterval) {
        lock.lock()
        current += seconds
        lock.unlock()
    }

    var clock: SearchClock {
        SearchClock { [weak self] in
            self?.now() ?? 0
        }
    }
}

final class ScriptedModel: SearchModelPort, @unchecked Sendable {
    struct Step {
        let reply: ModelReply
        let delay: TimeInterval
        let redeem: Bool
        let failAfterRedeem: Bool

        init(
            reply: ModelReply,
            delay: TimeInterval = 0,
            redeem: Bool = true,
            failAfterRedeem: Bool = false
        ) {
            self.reply = reply
            self.delay = delay
            self.redeem = redeem
            self.failAfterRedeem = failAfterRedeem
        }
    }

    private let lock = NSLock()
    private var steps: [Step]
    private var recorded: [ModelTurn] = []
    private let clock: ManualClock?
    private var dispatchCount = 0

    init(steps: [Step], clock: ManualClock? = nil) {
        self.steps = steps
        self.clock = clock
    }

    convenience init(
        replies: [ModelReply],
        clock: ManualClock? = nil,
        delay: TimeInterval = 0,
        redeem: Bool = true
    ) {
        self.init(
            steps: replies.map { Step(reply: $0, delay: delay, redeem: redeem) },
            clock: clock
        )
    }

    func reply(to turn: ModelTurn, permit: DispatchPermit) async throws -> ModelReply {
        let step: Step? = {
            lock.lock()
            defer { lock.unlock() }
            recorded.append(turn)
            if steps.isEmpty {
                return nil
            }
            return steps.removeFirst()
        }()
        guard let step else {
            throw NSError(domain: "ScriptedModel", code: 1)
        }
        if step.redeem {
            try permit.redeem()
        }
        lock.withLock { dispatchCount += 1 }
        if step.delay > 0 {
            clock?.advance(seconds: step.delay)
        }
        if step.failAfterRedeem {
            throw NSError(domain: "ScriptedModel", code: 2)
        }
        return step.reply
    }

    var turns: [ModelTurn] {
        lock.lock()
        defer { lock.unlock() }
        return recorded
    }

    var callCount: Int {
        lock.lock()
        defer { lock.unlock() }
        return dispatchCount
    }
}

final class ScriptedRetrieval: SearchRetrievalPort, @unchecked Sendable {
    private let lock = NSLock()
    private var searchHandler: @Sendable (QuerySlot, DispatchPermit) async throws -> CandidateBatch
    private var readHandler: @Sendable (CandidateID, DispatchPermit) async throws -> PageResult
    private var searchSlots: [QuerySlot] = []
    private var readIDs: [CandidateID] = []

    init(
        search: @escaping @Sendable (QuerySlot, DispatchPermit) async throws -> CandidateBatch = { _, _ in CandidateBatch([]) },
        read: @escaping @Sendable (CandidateID, DispatchPermit) async throws -> PageResult = { id, _ in
            PageResult(candidateID: id, source: Fixture.source1, text: Fixture.main)
        }
    ) {
        self.searchHandler = search
        self.readHandler = read
    }

    func search(_ slot: QuerySlot, permit: DispatchPermit) async throws -> CandidateBatch {
        lock.withLock { searchSlots.append(slot) }
        return try await searchHandler(slot, permit)
    }

    func read(_ id: CandidateID, permit: DispatchPermit) async throws -> PageResult {
        lock.withLock { readIDs.append(id) }
        return try await readHandler(id, permit)
    }

    var searchedSlots: [QuerySlot] {
        lock.lock()
        defer { lock.unlock() }
        return searchSlots
    }

    var readCandidateIDs: [CandidateID] {
        lock.lock()
        defer { lock.unlock() }
        return readIDs
    }
}

func makeView(
    revision: Int = 1,
    spans: [EvidenceSpan]? = nil,
    sources: [SourceReference]? = nil
) throws -> EvidenceView {
    let resolvedSpans = spans ?? [
        EvidenceSpan(ref: "S1.1", sourceIndex: 1, text: Fixture.main)
    ]
    let resolvedSources = sources ?? [Fixture.source1]
    return try EvidenceView(revision: revision, spans: resolvedSpans, sources: resolvedSources)
}

func makeSnapshot(
    visible: [EvidenceSpan]? = nil,
    sources: [SourceReference]? = nil,
    reserved: [EvidenceSpan] = [],
    groups: [CompareGroup] = [],
    candidates: [SearchCandidate] = [],
    readIDs: [String] = [],
    searchSlots: [QuerySlot] = []
) throws -> EvidenceSnapshot {
    let view = try makeView(spans: visible, sources: sources)
    return EvidenceSnapshot(
        view: view,
        reservedSpans: reserved,
        compareGroups: groups,
        candidates: candidates,
        readCandidateIDs: readIDs,
        searchSlots: searchSlots
    )
}

func makeRequest(
    runID: String = Fixture.runID,
    query: String = Fixture.topic,
    mode: SearchMode,
    capabilities: ModelCapabilities,
    protocolVersion: EventProtocolVersion = .h2,
    evidence: InitialEvidence,
    budgets: SearchBudgets = .default,
    operation: SearchOperation = .initial,
    answerFormat: AnswerFormat = .sentenceEnvelope,
    allowsTools: Bool = true,
    allowsOnlineTools: Bool = false,
    transportPreference: ModelTransportPreference = .buffered,
    initialUsage: RunUsage = .zero
) -> SearchRequest {
    SearchRequest(
        runID: runID,
        query: query,
        language: "zh",
        mode: mode,
        protocolVersion: protocolVersion,
        operation: operation,
        answerFormat: answerFormat,
        evidence: evidence,
        budgets: budgets,
        capabilities: capabilities,
        route: Fixture.route,
        initialUsage: initialUsage,
        allowsTools: allowsTools,
        allowsOnlineTools: allowsOnlineTools,
        transportPreference: transportPreference
    )
}

func makePorts(
    model: ScriptedModel,
    retrieval: ScriptedRetrieval? = nil,
    tools: (any SearchToolPort)? = nil,
    streaming: (any SearchStreamingPort)? = nil,
    clock: ManualClock = ManualClock(),
    policy: any SearchPolicyPort = ExactExtractionPolicy()
) -> SearchPorts {
    SearchPorts(
        retrieval: retrieval,
        model: model,
        policy: policy,
        tools: tools,
        streaming: streaming,
        clock: clock.clock
    )
}

func eventView(_ event: SearchEvent) -> EvidenceView? {
    if case .evidenceReplaced(let payload) = event.payload {
        return payload.view
    }
    return nil
}
