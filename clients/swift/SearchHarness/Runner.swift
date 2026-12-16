import Foundation

enum HarnessEngine {
    static func start(
        request: SearchRequest,
        ports: SearchPorts
    ) -> AsyncThrowingStream<SearchEvent, Error> {
        AsyncThrowingStream { continuation in
            let controller = EngineController(
                request: request,
                ports: ports,
                continuation: continuation
            )
            let task = Task {
                await controller.run()
            }
            continuation.onTermination = { @Sendable _ in
                task.cancel()
                controller.revokeActivePermit()
            }
        }
    }
}

private enum BoundaryOutcome {
    case ok
    case cancelled
    case timeout
    case denied
}

private enum SearchSlotOutcome {
    case candidates([SearchCandidate])
    case failed
    case timeout
    case cancelled
    case denied
    case protocolViolation(String)
}

private enum ReadCallOutcome {
    case page(PageResult)
    case failed
    case timeout
    case cancelled
    case denied
    case protocolViolation(String)
}

private enum ModelDispatchResult {
    case reply(ModelReply)
    case cancelled
    case timeout
    case protocolViolation(String)
    case modelFailure(SearchEndReason, String)
}

private enum ReplyInterpretation {
    case answer(Answer)
    case repair(String)
    case tools(ToolBatch, String?)
    case abstain
    case terminal(SearchEndReason, String?)
    case protocolViolation(String)
}

private enum ToolExecutionOutcome {
    case newEvidence
    /// The tool call was accounted for but produced no new visible evidence.
    /// In JSON batch mode the model may still answer from the base evidence.
    case continueWithBase
    case terminal
}

private enum VerifyHandlingOutcome {
    case done
    case repair(String)
}

private enum EvidenceAccumulatorError: Error {
    case invalid(String)
}

private struct EvidenceAccumulator {
    var visibleSpans: [EvidenceSpan] = []
    var reservedSpans: [EvidenceSpan] = []
    var sources: [SourceReference] = []
    var compareGroups: [CompareGroup] = []
    private var visibleRefs = Set<String>()
    private var reservedRefs = Set<String>()
    private var sourceByIndex: [Int: SourceReference] = [:]
    private var sourceIndexByID: [String: Int] = [:]
    private var compareIDs = Set<String>()

    init() {}

    init(view: EvidenceView, reservedSpans initialReserved: [EvidenceSpan], compareGroups initialGroups: [CompareGroup]) throws {
        for source in view.sources {
            sources.append(source)
            sourceByIndex[source.index] = source
            sourceIndexByID[source.id] = source.index
        }
        for span in view.spans {
            visibleSpans.append(span)
            visibleRefs.insert(span.ref)
        }
        for span in initialReserved {
            guard EvidenceView.isValidStableReference(span.ref),
                  !span.text.isEmpty,
                  sourceByIndex[span.sourceIndex] != nil,
                  !visibleRefs.contains(span.ref),
                  !reservedRefs.contains(span.ref) else {
                throw EvidenceAccumulatorError.invalid("reserved")
            }
            self.reservedSpans.append(span)
            reservedRefs.insert(span.ref)
        }
        for group in initialGroups {
            guard !group.id.isEmpty, !compareIDs.contains(group.id) else {
                throw EvidenceAccumulatorError.invalid("compare_group")
            }
            self.compareGroups.append(group)
            compareIDs.insert(group.id)
        }
    }

    mutating func merge(_ admitted: AdmittedEvidence, fallbackSource: SourceReference? = nil) throws {
        var incomingSources = admitted.sources
        if let fallbackSource,
           !incomingSources.contains(where: { $0.index == fallbackSource.index }) {
            if let existing = sourceByIndex[fallbackSource.index] {
                guard existing == fallbackSource else {
                    throw EvidenceAccumulatorError.invalid("source_rebind")
                }
            } else if let existingIndex = sourceIndexByID[fallbackSource.id] {
                guard existingIndex == fallbackSource.index else {
                    throw EvidenceAccumulatorError.invalid("source_id_rebind")
                }
            } else {
                incomingSources.append(fallbackSource)
            }
        }
        for source in incomingSources {
            guard source.index >= 1, source.index <= 64,
                  !source.id.isEmpty, source.id.count <= 512,
                  !source.title.isEmpty, source.title.count <= 300 else {
                throw EvidenceAccumulatorError.invalid("source_shape")
            }
            if let url = source.url {
                guard url.count >= 8, url.count <= 2048, url.hasPrefix("https://") else {
                    throw EvidenceAccumulatorError.invalid("source_url")
                }
            }
            if let existing = sourceByIndex[source.index] {
                guard existing == source else {
                    throw EvidenceAccumulatorError.invalid("source_rebind")
                }
                continue
            }
            if let existingIndex = sourceIndexByID[source.id] {
                guard existingIndex == source.index else {
                    throw EvidenceAccumulatorError.invalid("source_id_rebind")
                }
                continue
            }
            sources.append(source)
            sourceByIndex[source.index] = source
            sourceIndexByID[source.id] = source.index
        }
        for span in admitted.visibleSpans {
            guard EvidenceView.isValidStableReference(span.ref),
                  !span.text.isEmpty,
                  span.text.count <= 3000,
                  span.sourceIndex >= 1, span.sourceIndex <= 64 else {
                throw EvidenceAccumulatorError.invalid("span_shape")
            }
            guard sourceByIndex[span.sourceIndex] != nil else {
                throw EvidenceAccumulatorError.invalid("missing_source")
            }
            if let existing = visibleSpans.first(where: { $0.ref == span.ref }) {
                guard existing == span else {
                    throw EvidenceAccumulatorError.invalid("span_rebind")
                }
                continue
            }
            if reservedRefs.contains(span.ref) {
                guard let reserved = reservedSpans.first(where: { $0.ref == span.ref }),
                      reserved == span else {
                    throw EvidenceAccumulatorError.invalid("reserved_rebind")
                }
                reservedSpans.removeAll { $0.ref == span.ref }
                reservedRefs.remove(span.ref)
            }
            if visibleRefs.contains(span.ref) {
                throw EvidenceAccumulatorError.invalid("duplicate_span")
            }
            visibleSpans.append(span)
            visibleRefs.insert(span.ref)
        }
        for span in admitted.reservedSpans {
            guard EvidenceView.isValidStableReference(span.ref),
                  !span.text.isEmpty,
                  span.text.count <= 3000,
                  sourceByIndex[span.sourceIndex] != nil else {
                throw EvidenceAccumulatorError.invalid("reserved_shape")
            }
            if visibleRefs.contains(span.ref) {
                guard let existing = visibleSpans.first(where: { $0.ref == span.ref }),
                      existing == span else {
                    throw EvidenceAccumulatorError.invalid("reserved_visible_conflict")
                }
                continue
            }
            if let existing = reservedSpans.first(where: { $0.ref == span.ref }) {
                guard existing == span else {
                    throw EvidenceAccumulatorError.invalid("reserved_rebind")
                }
                continue
            }
            reservedSpans.append(span)
            reservedRefs.insert(span.ref)
        }
        for group in admitted.compareGroups {
            guard !group.id.isEmpty else {
                throw EvidenceAccumulatorError.invalid("compare_id")
            }
            if let existing = compareGroups.first(where: { $0.id == group.id }) {
                guard existing == group else {
                    throw EvidenceAccumulatorError.invalid("compare_rebind")
                }
                continue
            }
            compareGroups.append(group)
            compareIDs.insert(group.id)
        }
    }

    func buildView(revision: Int) throws -> EvidenceView {
        let sortedSources = sources.sorted { $0.index < $1.index }
        return try EvidenceView(
            revision: revision,
            spans: visibleSpans,
            sources: sortedSources
        )
    }
}

final class EngineController: @unchecked Sendable {
    private let request: SearchRequest
    private let ports: SearchPorts
    private let clock: SearchClock
    private let budgets: SearchBudgets
    private let emitter: EventEmitter
    private let permitLock = NSLock()
    private var activePermit: DispatchPermit?
    private var permitSerial = 0

    private var ledger: RunLedger
    private var startedAt: TimeInterval = 0
    private var deadline: TimeInterval = 0
    private var readCutoffTime: TimeInterval = 0
    private var localToolFinishTime: TimeInterval = 0
    private var onlineToolOfferCutoffTime: TimeInterval = 0
    private var onlineToolRequestCutoffTime: TimeInterval = 0
    private var onlineToolFinishTime: TimeInterval = 0

    private var effectiveCapabilities: ModelCapabilities = .unknown
    private var effectiveMode: SearchMode = .listOnly
    private var degradationDetail: String?
    private var streamingActive = false
    private var streamDialect: StreamDialect = .sse
    private var toolsAllowedForRun = false
    private var onlineToolsAllowedForRun = false

    private var currentView: EvidenceView?
    private var currentRevision = 0
    private var reservedSpans: [EvidenceSpan] = []
    private var compareGroups: [CompareGroup] = []
    private var candidatePool: [SearchCandidate] = []
    private var candidateIDs = Set<String>()
    private var readCandidateIDs = Set<String>()
    private var pendingSearchSlots: [QuerySlot] = []
    private var snapshotEmittedH1 = false
    private var frozenEmittedH2 = false
    private var usedNativeCallIDs = Set<String>()
    private var lastToolResults: [ModelToolResult]?
    private var terminalEmitted = false

    init(
        request: SearchRequest,
        ports: SearchPorts,
        continuation: AsyncThrowingStream<SearchEvent, Error>.Continuation
    ) {
        self.request = request
        self.ports = ports
        self.clock = ports.clock
        self.budgets = request.budgets
        self.ledger = RunLedger(budgets: request.budgets, initialUsage: request.initialUsage)
        self.emitter = EventEmitter(
            version: request.protocolVersion.rawValue,
            runID: request.runID,
            maxEvents: request.budgets.maxEvents,
            continuation: continuation
        )
    }

    func run() async {
        await execute()
        clearActivePermit()
        emitter.continuation.finish()
    }

    func revokeActivePermit() {
        permitLock.lock()
        let permit = activePermit
        permitLock.unlock()
        permit?.revoke()
    }

    private func makePermit(kind: DispatchKind, deadline permitDeadline: TimeInterval) -> DispatchPermit {
        permitLock.lock()
        permitSerial += 1
        let serial = permitSerial
        let permit = DispatchPermit(
            id: "\(kind.rawValue)-\(serial)",
            runID: request.runID,
            kind: kind,
            deadline: permitDeadline,
            clock: clock
        )
        activePermit = permit
        permitLock.unlock()
        return permit
    }

    private func clearActivePermit() {
        permitLock.lock()
        activePermit = nil
        permitLock.unlock()
    }

    private func clearPermit(_ permit: DispatchPermit) {
        permitLock.lock()
        if activePermit === permit {
            activePermit = nil
        }
        permitLock.unlock()
    }

    private func execute() async {
        startedAt = clock.now()
        deadline = startedAt + budgets.timeLimitSeconds
        readCutoffTime = deadline - budgets.finalReserveSeconds
        localToolFinishTime = deadline - 3.0
        onlineToolOfferCutoffTime = readCutoffTime - 2.0
        onlineToolRequestCutoffTime = readCutoffTime - 1.0
        onlineToolFinishTime = readCutoffTime

        effectiveCapabilities = request.capabilities.effective(for: request.route)
        if request.mode == .listOnly {
            effectiveMode = .listOnly
        } else if effectiveCapabilities.permits(request.mode) {
            effectiveMode = request.mode
        } else {
            effectiveMode = .listOnly
            degradationDetail = "capability_unavailable"
        }

        if effectiveMode != .listOnly, request.transportPreference != .buffered {
            let streamModeAllowed = effectiveMode == .answerOnly || effectiveMode == .jsonBatch
            if streamModeAllowed,
               effectiveCapabilities.canStreamText,
               ports.streaming != nil {
                streamingActive = true
                streamDialect = request.transportPreference == .ndjsonText ? .ndjson : .sse
            } else {
                effectiveMode = .listOnly
                streamingActive = false
                degradationDetail = "streaming_unavailable"
            }
        }

        toolsAllowedForRun = request.allowsTools && request.operation != .summaryRetry
        onlineToolsAllowedForRun = request.allowsOnlineTools
            && toolsAllowedForRun
            && ports.tools != nil

        // Preflight permission. Denial emits only the terminal event.
        let startAllowed = await ports.policy.allows(.start, run: request.runID)
        if Task.isCancelled {
            finishTerminal(.cancelled, detail: "start.cancelled", revision: 0)
            return
        }
        if !startAllowed {
            finishTerminal(.notPermitted, detail: "start", revision: 0)
            return
        }
        if clock.now() >= deadline {
            finishTerminal(.timeout, detail: "start.deadline", revision: 0)
            return
        }
        guard !request.query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            finishTerminal(.notPermitted, detail: "query.empty", revision: 0)
            return
        }
        if request.operation == .summaryRetry {
            guard case .snapshot = request.evidence else {
                finishTerminal(.notPermitted, detail: "summaryRetry.requiresSnapshot", revision: 0)
                return
            }
        }

        emitOptionalStage(.checking, revision: 0)

        switch request.evidence {
        case .none:
            if effectiveMode == .listOnly {
                finishTerminal(.listOnly, detail: degradationDetail, revision: 0)
            } else {
                finishTerminal(.noEvidence, detail: "noEvidenceInput", revision: 0)
            }
        case .snapshot(let snapshot):
            await runWithSnapshot(snapshot)
        case .automatic(let plan):
            await runWithAutomaticPlan(plan)
        }
    }

    // MARK: - Snapshot input path

    private func runWithSnapshot(_ snapshot: EvidenceSnapshot) async {
        let view = snapshot.view
        if view.spans.isEmpty {
            if effectiveMode == .listOnly {
                finishTerminal(.listOnly, detail: degradationDetail, revision: 0)
            } else {
                finishTerminal(.noEvidence, detail: "emptySnapshot", revision: 0)
            }
            return
        }
        guard view.revision == 1 else {
            finishTerminal(.protocolViolation, detail: "evidence.revision", revision: 0)
            return
        }
        do {
            try view.validateBudget(budgets)
        } catch let error as EvidenceValidationError {
            finishTerminal(.evidenceBudgetExceeded, detail: error.localizedDescription, revision: 0)
            return
        } catch {
            finishTerminal(.evidenceBudgetExceeded, detail: "evidence.budget", revision: 0)
            return
        }
        guard validateEvidenceSchemaLimits(view) else {
            finishTerminal(.protocolViolation, detail: "evidence.schema", revision: 0)
            return
        }
        guard let validatedReserved = validateReservedSpans(snapshot.reservedSpans, view: view) else {
            finishTerminal(.protocolViolation, detail: "evidence.reserved", revision: 0)
            return
        }
        guard let validatedGroups = validateCompareGroups(snapshot.compareGroups) else {
            finishTerminal(.protocolViolation, detail: "compare.invalid", revision: 0)
            return
        }
        guard let validatedSlots = validateSearchSlots(snapshot.searchSlots) else {
            finishTerminal(.protocolViolation, detail: "searchSlot.invalid", revision: 0)
            return
        }
        guard prepareSnapshotCandidates(snapshot.candidates, alreadyRead: snapshot.readCandidateIDs) else {
            finishTerminal(.protocolViolation, detail: "candidate.invalid", revision: 0)
            return
        }
        currentView = view
        currentRevision = 1
        reservedSpans = validatedReserved
        compareGroups = validatedGroups
        pendingSearchSlots = validatedSlots
        readCandidateIDs.formUnion(snapshot.readCandidateIDs)

        if effectiveMode == .listOnly {
            currentView = nil
            currentRevision = 0
            finishTerminal(.listOnly, detail: degradationDetail, revision: 0)
            return
        }
        if ledger.availableModelDispatches == 0 {
            currentView = nil
            currentRevision = 0
            finishTerminal(.noPermit, detail: "model.permitUnavailable", revision: 0)
            return
        }

        if !candidatePool.isEmpty {
            _ = emitter.emit(
                revision: 0,
                payload: .candidatePatch(CandidatePatchPayload(candidates: candidatePool))
            )
        }
        if request.protocolVersion == .h2 {
            _ = emitter.emit(
                revision: 1,
                payload: .evidenceReplaced(EvidenceReplacedPayload(view: view))
            )
        }
        await runModelTurns()
    }

    // MARK: - Automatic retrieval path

    private func runWithAutomaticPlan(_ plan: RetrievalPlan) async {
        guard let retrieval = ports.retrieval else {
            if effectiveMode == .listOnly {
                finishTerminal(.listOnly, detail: degradationDetail, revision: 0)
            } else {
                finishTerminal(.noEvidence, detail: "retrieval.portMissing", revision: 0)
            }
            return
        }
        let canSummarizeNow = effectiveMode != .listOnly && ledger.availableModelDispatches > 0
        let searchCutoff = canSummarizeNow ? readCutoffTime : deadline
        var anyVariantStarted = false
        _ = retrieval

        outer: for variant in plan.variants {
            if ledger.remainingVariants <= 0 || ledger.remainingSearches <= 0 || ledger.remainingDailySearches <= 0 {
                break
            }
            let slots = Array(variant.slots.prefix(budgets.maxProvidersPerVariant))
            if slots.isEmpty {
                continue
            }
            var startedVariant = false
            for slot in slots {
                if Task.isCancelled {
                    finishTerminal(.cancelled, detail: "search.cancelled")
                    return
                }
                if clock.now() >= deadline {
                    finishTerminal(.timeout, detail: "search.deadline")
                    return
                }
                if ledger.remainingVariants <= 0
                    || ledger.remainingSearches <= 0
                    || ledger.remainingDailySearches <= 0 {
                    break outer
                }
                if clock.now() >= searchCutoff {
                    finishTerminal(.timeout, detail: "search.cutoff")
                    return
                }
                if !startedVariant {
                    ledger.usage.variants += 1
                    startedVariant = true
                    anyVariantStarted = true
                }
                switch await performSearch(slot: slot, cutoff: searchCutoff) {
                case .candidates(let candidates):
                    for candidate in candidates {
                        _ = acceptAutomaticCandidate(candidate)
                    }
                case .failed:
                    continue
                case .timeout:
                    finishTerminal(.timeout, detail: "search.cutoff")
                    return
                case .cancelled:
                    finishTerminal(.cancelled, detail: "search.cancelled")
                    return
                case .denied:
                    finishTerminal(.notPermitted, detail: "retrievalSearch")
                    return
                case .protocolViolation(let detail):
                    finishTerminal(.protocolViolation, detail: detail)
                    return
                }
            }
        }
        _ = anyVariantStarted

        if !candidatePool.isEmpty {
            _ = emitter.emit(
                revision: 0,
                payload: .candidatePatch(CandidatePatchPayload(candidates: candidatePool))
            )
        }
        if effectiveMode == .listOnly {
            finishTerminal(.listOnly, detail: degradationDetail, revision: 0)
            return
        }
        if ledger.availableModelDispatches == 0 {
            finishTerminal(.noPermit, detail: "model.permitUnavailable", revision: 0)
            return
        }
        if !canSummarizeNow {
            finishTerminal(.noEvidence, detail: "noReadableEvidence", revision: 0)
            return
        }

        if !candidatePool.isEmpty, ledger.canStartReadDispatch {
            emitOptionalStage(.reading, revision: 0)
        }
        var accumulator = EvidenceAccumulator()
        while ledger.canStartReadDispatch {
            guard let next = candidatePool.first(where: { !readCandidateIDs.contains($0.id) }) else {
                break
            }
            if Task.isCancelled {
                finishTerminal(.cancelled, detail: "read.cancelled")
                return
            }
            if clock.now() >= deadline {
                finishTerminal(.timeout, detail: "read.deadline")
                return
            }
            if clock.now() >= readCutoffTime {
                finishTerminal(.timeout, detail: "read.cutoff")
                return
            }
            readCandidateIDs.insert(next.id)
            switch await performRead(candidateID: next.id, cutoff: readCutoffTime) {
            case .page(let page):
                if page.succeeded, page.text.count <= budgets.maxReadCharactersPerPage {
                    let admitted = await ports.policy.admit(page, in: request.runID)
                    if Task.isCancelled {
                        finishTerminal(.cancelled, detail: "admit.cancelled")
                        return
                    }
                    if clock.now() >= deadline {
                        finishTerminal(.timeout, detail: "admit.deadline")
                        return
                    }
                    do {
                        try accumulator.merge(admitted, fallbackSource: page.source)
                    } catch {
                        finishTerminal(.protocolViolation, detail: "admitted.evidence")
                        return
                    }
                }
            case .failed:
                continue
            case .timeout:
                finishTerminal(.timeout, detail: "read.cutoff")
                return
            case .cancelled:
                finishTerminal(.cancelled, detail: "read.cancelled")
                return
            case .denied:
                finishTerminal(.notPermitted, detail: "retrievalRead")
                return
            case .protocolViolation(let detail):
                finishTerminal(.protocolViolation, detail: detail)
                return
            }
        }

        guard !accumulator.visibleSpans.isEmpty else {
            finishTerminal(.noEvidence, detail: "noReadableEvidence", revision: 0)
            return
        }
        let view: EvidenceView
        do {
            view = try accumulator.buildView(revision: 1)
            try view.validateBudget(budgets)
        } catch let error as EvidenceValidationError {
            finishTerminal(.evidenceBudgetExceeded, detail: error.localizedDescription, revision: 0)
            return
        } catch {
            finishTerminal(.protocolViolation, detail: "admitted.evidence", revision: 0)
            return
        }
        guard validateEvidenceSchemaLimits(view) else {
            finishTerminal(.evidenceBudgetExceeded, detail: "evidence.schema", revision: 0)
            return
        }
        currentView = view
        currentRevision = 1
        reservedSpans = accumulator.reservedSpans
        compareGroups = accumulator.compareGroups
        pendingSearchSlots = []
        if request.protocolVersion == .h2 {
            _ = emitter.emit(
                revision: 1,
                payload: .evidenceReplaced(EvidenceReplacedPayload(view: view))
            )
        }
        await runModelTurns()
    }

    private func performSearch(slot: QuerySlot, cutoff: TimeInterval) async -> SearchSlotOutcome {
        guard let retrieval = ports.retrieval else {
            return .denied
        }
        if Task.isCancelled { return .cancelled }
        if clock.now() >= deadline { return .timeout }
        let boundary = await checkBoundary(.retrievalSearch)
        switch boundary {
        case .cancelled: return .cancelled
        case .timeout: return .timeout
        case .denied: return .denied
        case .ok: break
        }
        if Task.isCancelled { return .cancelled }
        if clock.now() >= deadline { return .timeout }
        if clock.now() >= cutoff { return .timeout }
        let permit = makePermit(kind: .search, deadline: cutoff)
        ledger.usage.searches += 1
        ledger.usage.dailyDispatches += 1
        do {
            let batch = try await retrieval.search(slot, permit: permit)
            clearPermit(permit)
            if !permit.isRedeemed {
                ledger.usage.searches -= 1
                ledger.usage.dailyDispatches -= 1
                return .protocolViolation("permit.notRedeemed")
            }
            if Task.isCancelled { return .cancelled }
            if clock.now() >= cutoff { return .timeout }
            return .candidates(batch.candidates)
        } catch {
            clearPermit(permit)
            let redeemed = permit.isRedeemed
            if !redeemed {
                ledger.usage.searches -= 1
                ledger.usage.dailyDispatches -= 1
            }
            if Task.isCancelled || error is CancellationError {
                return .cancelled
            }
            if clock.now() >= cutoff || clock.now() >= deadline {
                return .timeout
            }
            return .failed
        }
    }

    private func performRead(candidateID: String, cutoff: TimeInterval) async -> ReadCallOutcome {
        guard let retrieval = ports.retrieval else {
            return .denied
        }
        if Task.isCancelled { return .cancelled }
        if clock.now() >= deadline { return .timeout }
        let boundary = await checkBoundary(.retrievalRead)
        switch boundary {
        case .cancelled: return .cancelled
        case .timeout: return .timeout
        case .denied: return .denied
        case .ok: break
        }
        if Task.isCancelled { return .cancelled }
        if clock.now() >= deadline { return .timeout }
        if clock.now() >= cutoff { return .timeout }
        let permit = makePermit(kind: .read, deadline: cutoff)
        ledger.usage.reads += 1
        do {
            let page = try await retrieval.read(candidateID, permit: permit)
            clearPermit(permit)
            if !permit.isRedeemed {
                ledger.usage.reads -= 1
                return .protocolViolation("permit.notRedeemed")
            }
            if Task.isCancelled { return .cancelled }
            if clock.now() >= cutoff { return .timeout }
            if page.succeeded {
                ledger.usage.successfulPages += 1
            }
            return .page(page)
        } catch {
            clearPermit(permit)
            let redeemed = permit.isRedeemed
            if !redeemed {
                ledger.usage.reads -= 1
            }
            if Task.isCancelled || error is CancellationError {
                return .cancelled
            }
            if clock.now() >= cutoff || clock.now() >= deadline {
                return .timeout
            }
            return .failed
        }
    }

    private func acceptAutomaticCandidate(_ candidate: SearchCandidate) -> Bool {
        guard isValidCandidate(candidate) else {
            return false
        }
        if candidateIDs.contains(candidate.id) {
            return true
        }
        guard ledger.remainingCandidates > 0 else {
            return false
        }
        candidateIDs.insert(candidate.id)
        candidatePool.append(candidate)
        ledger.usage.candidates += 1
        return true
    }

    // MARK: - Bounded model turns

    private func runModelTurns() async {
        guard currentView != nil else {
            finishTerminal(.noEvidence, detail: "noView")
            return
        }
        var turnNumber = 1
        var purpose: ModelTurnPurpose = .answer
        var repairInstruction: String?
        var continuationResults: [ToolResult]?
        var nativeNextCallID: String?
        var nativeContinuation: ToolContinuation?
        var turnsDispatched = 0

        while true {
            if Task.isCancelled {
                finishTerminal(.cancelled, detail: "model.cancelled")
                return
            }
            if clock.now() >= deadline {
                finishTerminal(.timeout, detail: "model.deadline")
                return
            }
            if turnsDispatched >= 2 || ledger.availableModelDispatches <= 0 {
                finishTerminal(.noPermit, detail: "model.dispatchExhausted")
                return
            }

            // Before a continuation/repair turn the evidence is final. H2 emits
            // its single freeze; H1 emits its single adopted snapshot.
            if turnNumber > 1 || purpose != .answer {
                finalizeEvidenceForAnswerIfNeeded()
                emitOptionalStage(.generating)
            }

            let boundary = await checkBoundary(.modelDispatch)
            switch boundary {
            case .cancelled:
                finishTerminal(.cancelled, detail: "model.cancelled")
                return
            case .timeout:
                finishTerminal(.timeout, detail: "model.deadline")
                return
            case .denied:
                finishTerminal(.notPermitted, detail: "modelDispatch")
                return
            case .ok:
                break
            }
            if Task.isCancelled {
                finishTerminal(.cancelled, detail: "model.cancelled")
                return
            }
            if clock.now() >= deadline {
                finishTerminal(.timeout, detail: "model.deadline")
                return
            }

            let allowedOps: [ToolOperationKind: String]
            if turnNumber == 1, purpose == .answer {
                allowedOps = computeOffers()
            } else {
                allowedOps = [:]
            }

            if turnNumber == 1, purpose == .answer {
                emitOptionalStage(.generating)
            }

            let turnModelResults = continuationResults?.map { $0.modelResult() }
            let turn = ModelTurn(
                turnNumber: turnNumber,
                purpose: purpose,
                query: request.query,
                language: request.language,
                answerFormat: request.answerFormat,
                evidence: currentView!,
                allowedOperations: allowedOps,
                repairInstruction: repairInstruction,
                toolResults: turnModelResults,
                nativeToolCallID: nativeNextCallID,
                maxToolOperations: budgets.maxToolOperations,
                maxToolBatchBytes: budgets.maxToolBatchBytes,
                maxToolJSONDepth: budgets.maxToolJSONDepth
            )

            if let continuation = nativeContinuation {
                do {
                    try ToolContinuationValidator.validateNextTurn(
                        continuation: continuation,
                        expectedRunID: request.runID,
                        allowedOperations: allowedOps,
                        nativeToolCallID: nativeNextCallID,
                        toolResults: turnModelResults,
                        capabilities: effectiveCapabilities
                    )
                } catch {
                    finishTerminal(.protocolViolation, detail: "tool_continuation.nextTurn")
                    return
                }
            }

            let dispatchResult = await dispatchModelTurn(turn)
            switch dispatchResult {
            case .cancelled:
                finishTerminal(.cancelled, detail: "model.cancelled")
                return
            case .timeout:
                finishTerminal(.timeout, detail: "model.deadline")
                return
            case .protocolViolation(let detail):
                finishTerminal(.protocolViolation, detail: detail)
                return
            case .modelFailure(let reason, let detail):
                if reason == .modelError {
                    await finalizeEvidenceAfterRecoverableModelFailureIfNeeded()
                }
                finishTerminal(reason, detail: detail)
                return
            case .reply(let reply):
                turnsDispatched += 1
                if let errorCode = reply.errorCode, !errorCode.isEmpty {
                    if reply.isCurrent && reply.isComplete {
                        await finalizeEvidenceAfterRecoverableModelFailureIfNeeded()
                    }
                    finishTerminal(.modelError, detail: errorCode)
                    return
                }
                if !reply.isCurrent || !reply.isComplete {
                    finishTerminal(.interrupted, detail: "model.incomplete")
                    return
                }
                if reply.rawText.utf8.count > budgets.maxModelReplyBytes {
                    finishTerminal(.protocolViolation, detail: "model.replyTooLarge")
                    return
                }
                let interpretation = interpretReply(
                    reply: reply,
                    turn: turn,
                    turnNumber: turnNumber,
                    purpose: purpose,
                    allowedOps: allowedOps
                )
                switch interpretation {
                case .protocolViolation(let detail):
                    finishTerminal(.protocolViolation, detail: detail)
                    return
                case .terminal(let reason, let detail):
                    finishTerminal(reason, detail: detail)
                    return
                case .abstain:
                    finishTerminal(.noInsight, detail: "abstain")
                    return
                case .repair(let instruction):
                    guard turnNumber == 1,
                          purpose == .answer,
                          ledger.availableModelDispatches >= 1 else {
                        finishTerminal(.format, detail: "repair.unavailable")
                        return
                    }
                    repairInstruction = instruction
                    turnNumber = 2
                    purpose = .formatRepair
                    continuationResults = nil
                    nativeNextCallID = nil
                    nativeContinuation = nil
                    continue
                case .tools(let batch, let callID):
                    let outcome = await executeToolBatch(
                        batch: batch,
                        nativeCallID: callID,
                        offered: allowedOps
                    )
                    switch outcome {
                    case .terminal:
                        return
                    case .newEvidence, .continueWithBase:
                        guard ledger.availableModelDispatches >= 1 else {
                            finishTerminal(.noPermit, detail: "model.continuationPermit")
                            return
                        }
                        let toolResults = pendingContinuationResults ?? []
                        let nextNativeCallID = pendingNativeCallID
                        let nextNativeContinuation = pendingNativeContinuation
                        pendingContinuationResults = nil
                        pendingNativeCallID = nil
                        pendingNativeContinuation = nil
                        turnNumber = 2
                        purpose = .answerAfterTools
                        repairInstruction = nil
                        continuationResults = toolResults
                        nativeNextCallID = nextNativeCallID
                        nativeContinuation = nextNativeContinuation
                        continue
                    }
                case .answer(let answer):
                    let verifyOutcome = await handleAnswer(
                        answer,
                        turnNumber: turnNumber,
                        purpose: purpose
                    )
                    switch verifyOutcome {
                    case .done:
                        return
                    case .repair(let instruction):
                        guard turnNumber == 1,
                              purpose == .answer,
                              ledger.availableModelDispatches >= 1 else {
                            finishTerminal(.format, detail: "repair.unavailable")
                            return
                        }
                        repairInstruction = instruction
                        turnNumber = 2
                        purpose = .formatRepair
                        continuationResults = nil
                        nativeNextCallID = nil
                        nativeContinuation = nil
                        continue
                    }
                }
            }
        }
    }

    private func dispatchModelTurn(_ turn: ModelTurn) async -> ModelDispatchResult {
        guard ledger.availableModelDispatches > 0 else {
            return .modelFailure(.noPermit, "model.permitUnavailable")
        }
        let permit = makePermit(kind: .model, deadline: deadline)
        ledger.usage.models += 1

        if streamingActive, let streaming = ports.streaming {
            let decoder = StrictTextStreamDecoder(
                dialect: streamDialect,
                maxBytes: budgets.maxModelReplyBytes
            )
            do {
                for try await chunk in streaming.frames(for: turn, permit: permit) {
                    if Task.isCancelled {
                        clearPermit(permit)
                        return .cancelled
                    }
                    try decoder.feed(chunk)
                }
                clearPermit(permit)
                if !permit.isRedeemed {
                    ledger.usage.models -= 1
                    return .protocolViolation("permit.notRedeemed")
                }
                if Task.isCancelled {
                    return .cancelled
                }
                if clock.now() >= deadline {
                    return .timeout
                }
                let raw = try decoder.finish()
                if raw.utf8.count > budgets.maxModelReplyBytes {
                    return .protocolViolation("model.replyTooLarge")
                }
                return .reply(ModelReply(rawText: raw))
            } catch {
                clearPermit(permit)
                let redeemed = permit.isRedeemed
                if !redeemed {
                    ledger.usage.models -= 1
                }
                if Task.isCancelled || error is CancellationError {
                    return .cancelled
                }
                if clock.now() >= deadline {
                    return .timeout
                }
                return .protocolViolation("stream.frame")
            }
        }

        do {
            let reply = try await ports.model.reply(to: turn, permit: permit)
            clearPermit(permit)
            if !permit.isRedeemed {
                ledger.usage.models -= 1
                return .protocolViolation("permit.notRedeemed")
            }
            if Task.isCancelled {
                return .cancelled
            }
            if clock.now() >= deadline {
                return .timeout
            }
            return .reply(reply)
        } catch {
            clearPermit(permit)
            let redeemed = permit.isRedeemed
            if !redeemed {
                ledger.usage.models -= 1
            }
            if Task.isCancelled || error is CancellationError {
                return .cancelled
            }
            if clock.now() >= deadline {
                return .timeout
            }
            return .modelFailure(redeemed ? .modelError : .interrupted, "model.transport")
        }
    }

    private func interpretReply(
        reply: ModelReply,
        turn: ModelTurn,
        turnNumber: Int,
        purpose: ModelTurnPurpose,
        allowedOps: [ToolOperationKind: String]
    ) -> ReplyInterpretation {
        let view = turn.evidence
        let raw = reply.rawText
        let isFirst = turnNumber == 1 && purpose == .answer
        let nativeCallID: String?
        if let candidate = reply.nativeCallID, !candidate.isEmpty {
            nativeCallID = candidate
        } else {
            nativeCallID = nil
        }

        if let _ = nativeCallID {
            guard effectiveMode == .nativeBatch,
                  turnNumber == 1,
                  purpose == .answer else {
                return .protocolViolation("call_id.metadata")
            }
        }

        // answerOnly permits plain exact visible sentence extraction in
        // addition to the strict answer envelope. It never guesses tools or
        // accepts a non-visible plain sentence.
        if effectiveMode == .answerOnly, request.answerFormat == .sentenceEnvelope {
            let matches = view.spans.filter { $0.text == raw }
            if matches.count == 1 {
                let span = matches[0]
                let answer = Answer(
                    query: request.query,
                    rawText: raw,
                    kind: .sentence(sourceIndex: span.sourceIndex, text: span.text),
                    evidenceRevision: view.revision,
                    turnNumber: turnNumber,
                    isRepair: purpose == .formatRepair
                )
                return .answer(answer)
            }
            if !looksLikeJSONObject(raw) {
                return .terminal(.format, "answer.plainNotVisible")
            }
        }

        let root: JSONValue
        do {
            root = try StrictJSON.parse(
                raw,
                maxBytes: budgets.maxModelReplyBytes,
                maxDepth: 32
            )
        } catch let error as StrictJSONError {
            switch error {
            case .duplicateKey(let key):
                return .protocolViolation("json.duplicateKey.\(key)")
            case .depthExceeded:
                return .protocolViolation("json.depth")
            case .byteLimitExceeded:
                return .protocolViolation("model.replyTooLarge")
            case .truncated:
                if nativeCallID != nil {
                    return .protocolViolation("call_id.malformed")
                }
                if isFirst,
                   ledger.availableModelDispatches >= 1,
                   isRecognizableAnswerPrefix(raw) {
                    return .repair("Return a complete answer object.")
                }
                if isFirst,
                   ledger.availableModelDispatches >= 1,
                   request.answerFormat == .hostStructured,
                   !raw.contains("\"ops\""),
                   raw.trimmingCharacters(in: .whitespacesAndNewlines).hasPrefix("{") {
                    return .repair("Return a complete JSON answer object.")
                }
                return .terminal(.format, "json.truncated")
            case .invalidSyntax, .invalidNumber, .invalidEscape:
                return .terminal(.format, "json.syntax")
            }
        } catch {
            return .terminal(.format, "json.syntax")
        }

        guard case .object(let object) = root else {
            if nativeCallID != nil {
                return .protocolViolation("call_id.metadata")
            }
            return .terminal(.format, "envelope.type")
        }

        if case .string("tools")? = object["kind"] {
            guard isFirst,
                  effectiveMode == .jsonBatch || effectiveMode == .nativeBatch,
                  toolsAllowedForRun,
                  !allowedOps.isEmpty else {
                return .protocolViolation("tools.notOffered")
            }
            if effectiveMode == .jsonBatch, nativeCallID != nil {
                return .protocolViolation("call_id.metadata")
            }
            do {
                let batch = try ToolBatch.parse(
                    rawText: raw,
                    allowed: allowedOps,
                    mode: effectiveMode,
                    nativeCallID: effectiveMode == .nativeBatch ? nativeCallID : nil,
                    budgets: budgets
                )
                return .tools(batch, effectiveMode == .nativeBatch ? nativeCallID : nil)
            } catch let error as ToolBatchError {
                return .protocolViolation("tool_batch.\(error)")
            } catch {
                return .protocolViolation("tool_batch")
            }
        }

        if nativeCallID != nil {
            // A native call id is valid only for the native tools branch.
            return .protocolViolation("call_id.metadata")
        }

        if request.answerFormat == .hostStructured {
            let answer = Answer(
                query: request.query,
                rawText: raw,
                kind: .structured(root),
                evidenceRevision: view.revision,
                turnNumber: turnNumber,
                isRepair: purpose == .formatRepair
            )
            return .answer(answer)
        }

        guard let kindValue = object["kind"] else {
            return .terminal(.format, "envelope.kind")
        }
        guard case .string(let kind) = kindValue else {
            return .terminal(.format, "envelope.kind")
        }
        switch kind {
        case "abstain":
            guard Set(object.keys) == Set<String>(["kind"]) else {
                return .terminal(.format, "abstain.shape")
            }
            return .abstain
        case "answer":
            let expected: Set<String> = ["kind", "source", "text"]
            let keys = Set(object.keys)
            if keys == expected {
                guard case .int(let sourceIndex)? = object["source"],
                      case .string(let text)? = object["text"] else {
                    return .terminal(.format, "answer.types")
                }
                let answer = Answer(
                    query: request.query,
                    rawText: raw,
                    kind: .sentence(sourceIndex: sourceIndex, text: text),
                    evidenceRevision: view.revision,
                    turnNumber: turnNumber,
                    isRepair: purpose == .formatRepair
                )
                return .answer(answer)
            }
            if keys.isSubset(of: expected), keys != expected {
                if isFirst, ledger.availableModelDispatches >= 1 {
                    return .repair("Return a complete answer object.")
                }
                return .terminal(.format, "answer.missingField")
            }
            return .terminal(.format, "answer.shape")
        default:
            return .terminal(.format, "envelope.kind")
        }
    }

    private func computeOffers() -> [ToolOperationKind: String] {
        guard turnNumberOffersAllowed() else { return [:] }
        guard let view = currentView else { return [:] }
        guard effectiveMode == .jsonBatch || effectiveMode == .nativeBatch else { return [:] }
        guard request.allowsTools, request.operation != .summaryRetry else { return [:] }
        guard ledger.availableModelDispatches >= 2 else { return [:] }
        guard ledger.usage.tools < budgets.maxToolOperations else { return [:] }
        guard budgets.maxToolOperations > 0 else { return [:] }
        guard clock.now() < deadline - 4.0 else { return [:] }
        var offers: [ToolOperationKind: String] = [:]
        if let reserved = reservedSpans.first(where: { view.span(forRef: $0.ref) == nil }) {
            offers[.quote] = reserved.ref
        }
        if let group = compareGroups.first {
            offers[.compare] = group.id
        }
        if onlineToolsAllowedForRun, ports.tools != nil, clock.now() < onlineToolOfferCutoffTime {
            if ledger.remainingReads > 0,
               ledger.remainingPages > 0,
               let unread = candidatePool.first(where: { !readCandidateIDs.contains($0.id) }) {
                offers[.read] = unread.id
            }
            if let slot = pendingSearchSlots.first,
               ledger.remainingSearches > 0,
               ledger.remainingDailySearches > 0,
               ledger.remainingVariants > 0,
               ledger.remainingCandidates > 0,
               ledger.remainingReads > 0,
               ledger.remainingPages > 0 {
                offers[.search] = slot.id
            }
        }
        return offers
    }

    private func turnNumberOffersAllowed() -> Bool {
        // Offers are computed only for the first answer turn in runModelTurns;
        // this guard documents the invariant for callers.
        true
    }

    // MARK: - Tool execution

    private func executeToolBatch(
        batch: ToolBatch,
        nativeCallID: String?,
        offered: [ToolOperationKind: String]
    ) async -> ToolExecutionOutcome {
        guard let baseView = currentView else {
            finishTerminal(.noEvidence, detail: "tool.noView")
            return .terminal
        }
        if Task.isCancelled {
            finishTerminal(.cancelled, detail: "tool.cancelled")
            return .terminal
        }
        guard ledger.usage.tools + batch.ops.count <= budgets.maxToolOperations else {
            finishTerminal(.noPermit, detail: "tool.toolsBudget")
            return .terminal
        }
        let hasNetwork = batch.ops.contains { $0.op.isNetworkOperation }
        let startCutoff = hasNetwork ? onlineToolRequestCutoffTime : localToolFinishTime
        let finishCutoff = hasNetwork ? onlineToolFinishTime : localToolFinishTime
        if clock.now() >= deadline || clock.now() >= startCutoff {
            finishTerminal(.timeout, detail: "tool.startCutoff")
            return .terminal
        }
        for operation in batch.ops {
            switch operation.op {
            case .read:
                guard ledger.remainingReads > 0, ledger.remainingPages > 0 else {
                    finishTerminal(.noPermit, detail: "tool.readBudget")
                    return .terminal
                }
            case .search:
                guard ledger.remainingSearches > 0,
                      ledger.remainingDailySearches > 0,
                      ledger.remainingVariants > 0,
                      ledger.remainingCandidates > 0,
                      ledger.remainingReads > 0,
                      ledger.remainingPages > 0 else {
                    finishTerminal(.noPermit, detail: "tool.searchBudget")
                    return .terminal
                }
            case .quote, .compare:
                break
            }
        }

        let boundary = await checkBoundary(.toolExecution)
        switch boundary {
        case .cancelled:
            finishTerminal(.cancelled, detail: "tool.cancelled")
            return .terminal
        case .timeout:
            finishTerminal(.timeout, detail: "tool.deadline")
            return .terminal
        case .denied:
            finishTerminal(.notPermitted, detail: "toolExecution")
            return .terminal
        case .ok:
            break
        }
        if Task.isCancelled {
            finishTerminal(.cancelled, detail: "tool.cancelled")
            return .terminal
        }
        if clock.now() >= deadline || clock.now() >= startCutoff {
            finishTerminal(.timeout, detail: "tool.startCutoff")
            return .terminal
        }

        emitOptionalStage(.supplementing)

        let permit = makePermit(kind: .tool, deadline: finishCutoff)
        var results: [ToolResult]
        if let toolsPort = ports.tools {
            let context = ToolExecutionContext(
                runID: request.runID,
                mode: effectiveMode,
                view: baseView,
                reservedSpans: reservedSpans,
                compareGroups: compareGroups,
                candidates: candidatePool,
                searchSlots: pendingSearchSlots,
                offeredOperations: offered,
                nativeToolCallID: nativeCallID
            )
            do {
                results = try await toolsPort.execute(batch, context: context, permit: permit)
            } catch {
                clearPermit(permit)
                let redeemed = permit.isRedeemed
                if Task.isCancelled || error is CancellationError {
                    if redeemed {
                        let failed = batch.ops.map { ToolResult(id: $0.id, code: .failed) }
                        chargeToolUsage(batch: batch, results: failed)
                    }
                    finishTerminal(.cancelled, detail: "tool.cancelled")
                    return .terminal
                }
                if !redeemed {
                    if clock.now() >= deadline || clock.now() >= startCutoff || clock.now() >= finishCutoff {
                        finishTerminal(.timeout, detail: "tool.startCutoff")
                        return .terminal
                    }
                    finishTerminal(.interrupted, detail: "tool.preDispatch")
                    return .terminal
                }
                let failed = batch.ops.map { ToolResult(id: $0.id, code: .failed) }
                chargeToolUsage(batch: batch, results: failed)
                let modelResults = failed.map { $0.modelResult() }
                lastToolResults = modelResults
                if clock.now() >= finishCutoff || clock.now() >= deadline {
                    finishTerminal(.timeout, detail: "tool.finishCutoff")
                    return .terminal
                }
                if effectiveMode == .jsonBatch, ledger.availableModelDispatches >= 1 {
                    pendingContinuationResults = failed
                    pendingNativeCallID = nil
                    pendingNativeContinuation = nil
                    return .continueWithBase
                }
                finishTerminal(.noNewEvidence, detail: "tool.failed")
                return .terminal
            }
            clearPermit(permit)
            guard permit.isRedeemed else {
                finishTerminal(.protocolViolation, detail: "permit.notRedeemed")
                return .terminal
            }
        } else {
            guard !hasNetwork else {
                finishTerminal(.protocolViolation, detail: "tool.portMissing")
                return .terminal
            }
            do {
                try permit.redeem()
            } catch {
                clearPermit(permit)
                finishTerminal(.timeout, detail: "tool.permit")
                return .terminal
            }
            results = executeBuiltinToolBatch(batch: batch, baseView: baseView)
            clearPermit(permit)
        }

        if Task.isCancelled {
            chargeToolUsage(batch: batch, results: results)
            finishTerminal(.cancelled, detail: "tool.cancelled")
            return .terminal
        }

        // Validate all result IDs in request order before any state change.
        let resultsShapeValid = results.count == batch.ops.count
            && zip(batch.ops, results).allSatisfy { pair in pair.0.id == pair.1.id }
            && results.allSatisfy { result in
                result.code == .ok || result.admitted == nil
            }
        if !resultsShapeValid {
            chargeToolUsage(batch: batch, results: results)
            finishTerminal(.protocolViolation, detail: "tool.resultsShape")
            return .terminal
        }

        chargeToolUsage(batch: batch, results: results)
        if clock.now() >= finishCutoff || clock.now() >= deadline {
            let modelResults = results.map { $0.modelResult() }
            lastToolResults = modelResults
            finishTerminal(.timeout, detail: "tool.finishCutoff")
            return .terminal
        }

        // Build the next visible revision only from ok results; every other
        // result code (including incomparable) stays in the continuation.
        var accumulator: EvidenceAccumulator
        do {
            accumulator = try EvidenceAccumulator(
                view: baseView,
                reservedSpans: reservedSpans,
                compareGroups: compareGroups
            )
            for result in results where result.code == .ok {
                if let admitted = result.admitted {
                    do {
                        try accumulator.merge(admitted)
                    } catch {
                        finishTerminal(.protocolViolation, detail: "tool.admittedEvidence")
                        return .terminal
                    }
                }
            }
        } catch {
            finishTerminal(.protocolViolation, detail: "tool.accumulator")
            return .terminal
        }

        guard accumulator.visibleSpans.count > baseView.spans.count else {
            lastToolResults = results.map { $0.modelResult() }
            if effectiveMode == .jsonBatch, ledger.availableModelDispatches >= 1 {
                pendingContinuationResults = results
                pendingNativeCallID = nil
                pendingNativeContinuation = nil
                return .continueWithBase
            }
            finishTerminal(.noNewEvidence, detail: "tool.noVisibleEvidence")
            return .terminal
        }
        let nextRevision = currentRevision + 1
        guard nextRevision <= 2 else {
            finishTerminal(.protocolViolation, detail: "evidence.revision")
            return .terminal
        }
        let newView: EvidenceView
        do {
            newView = try accumulator.buildView(revision: nextRevision)
            try newView.validateBudget(budgets)
        } catch let error as EvidenceValidationError {
            finishTerminal(.evidenceBudgetExceeded, detail: error.localizedDescription)
            return .terminal
        } catch {
            finishTerminal(.protocolViolation, detail: "tool.newView")
            return .terminal
        }
        guard validateEvidenceSchemaLimits(newView) else {
            finishTerminal(.evidenceBudgetExceeded, detail: "evidence.schema")
            return .terminal
        }

        // Native continuation validation is mandatory before M2 is offered.
        var validatedNativeCallID: String?
        var validatedContinuation: ToolContinuation?
        if effectiveMode == .nativeBatch {
            guard let callID = nativeCallID, !callID.isEmpty else {
                finishTerminal(.protocolViolation, detail: "tool_continuation.callID")
                return .terminal
            }
            do {
                let continuation = try ToolContinuationValidator.validate(
                    runID: request.runID,
                    batch: batch,
                    callID: callID,
                    results: results,
                    offered: offered,
                    capabilities: effectiveCapabilities,
                    budgets: budgets,
                    consumedCallIDs: usedNativeCallIDs
                )
                usedNativeCallIDs.insert(callID)
                validatedNativeCallID = callID
                validatedContinuation = continuation
            } catch {
                finishTerminal(.protocolViolation, detail: "tool_continuation")
                return .terminal
            }
        }

        currentView = newView
        currentRevision = nextRevision
        reservedSpans = accumulator.reservedSpans
        compareGroups = accumulator.compareGroups
        lastToolResults = nil

        if request.protocolVersion == .h2 {
            _ = emitter.emit(
                revision: nextRevision,
                payload: .evidenceReplaced(EvidenceReplacedPayload(view: newView))
            )
        }

        // Store state consumed by the loop through a short-lived mailbox on
        // self-free helper properties below.
        pendingContinuationResults = results
        pendingNativeCallID = validatedNativeCallID
        pendingNativeContinuation = validatedContinuation
        return .newEvidence
    }

    private var pendingContinuationResults: [ToolResult]?
    private var pendingNativeCallID: String?
    private var pendingNativeContinuation: ToolContinuation?

    private func executeBuiltinToolBatch(batch: ToolBatch, baseView: EvidenceView) -> [ToolResult] {
        var results: [ToolResult] = []
        for operation in batch.ops {
            switch operation.op {
            case .quote:
                if baseView.span(forRef: operation.ref) == nil,
                   let span = reservedSpans.first(where: { $0.ref == operation.ref }) {
                    results.append(
                        ToolResult(
                            id: operation.id,
                            code: .ok,
                            output: .string(span.text),
                            admitted: AdmittedEvidence(visibleSpans: [span])
                        )
                    )
                } else {
                    results.append(ToolResult(id: operation.id, code: .failed))
                }
            case .compare:
                if let group = compareGroups.first(where: { $0.id == operation.ref }) {
                    let code = group.left.compare(to: group.right)
                    let output: JSONValue = .object([
                        "left": group.left.jsonValue(),
                        "right": group.right.jsonValue(),
                        "result": .string(code.rawValue)
                    ])
                    results.append(ToolResult(id: operation.id, code: code, output: output))
                } else {
                    results.append(ToolResult(id: operation.id, code: .failed))
                }
            case .read, .search:
                results.append(ToolResult(id: operation.id, code: .denied))
            }
        }
        return results
    }

    private func chargeToolUsage(batch: ToolBatch, results: [ToolResult]) {
        for (index, operation) in batch.ops.enumerated() {
            ledger.usage.tools += 1
            let result = index < results.count ? results[index] : nil
            switch operation.op {
            case .read:
                ledger.usage.reads += 1
                readCandidateIDs.insert(operation.ref)
                if result?.code.consumedReadablePage ?? false {
                    ledger.usage.successfulPages += 1
                }
            case .search:
                ledger.usage.searches += 1
                ledger.usage.reads += 1
                ledger.usage.dailyDispatches += 1
                pendingSearchSlots.removeAll { $0.id == operation.ref }
                if result?.code.consumedReadablePage ?? false {
                    ledger.usage.successfulPages += 1
                }
            case .quote, .compare:
                break
            }
        }
    }

    // MARK: - Mandatory verification and publication

    private func handleAnswer(
        _ answer: Answer,
        turnNumber: Int,
        purpose: ModelTurnPurpose
    ) async -> VerifyHandlingOutcome {
        finalizeEvidenceForAnswerIfNeeded()
        emitOptionalStage(.verifying)
        guard let view = currentView else {
            finishTerminal(.noEvidence, detail: "verify.noView")
            return .done
        }
        if Task.isCancelled {
            finishTerminal(.cancelled, detail: "verify.cancelled")
            return .done
        }
        if clock.now() >= deadline {
            finishTerminal(.timeout, detail: "verify.deadline")
            return .done
        }
        let allowedBefore = await ports.policy.allows(.publication, run: request.runID)
        if Task.isCancelled {
            finishTerminal(.cancelled, detail: "verify.cancelled")
            return .done
        }
        if !allowedBefore {
            finishTerminal(.notPermitted, detail: "publication")
            return .done
        }
        if clock.now() >= deadline {
            finishTerminal(.timeout, detail: "verify.deadline")
            return .done
        }

        // Host verification is mandatory and cannot be bypassed.
        let verdict = await ports.policy.verify(answer, against: view, in: request.runID)
        if Task.isCancelled {
            finishTerminal(.cancelled, detail: "verify.cancelled")
            return .done
        }
        if clock.now() >= deadline {
            finishTerminal(.timeout, detail: "verify.resultDeadline")
            return .done
        }
        let allowedAfter = await ports.policy.allows(.publication, run: request.runID)
        if Task.isCancelled {
            finishTerminal(.cancelled, detail: "verify.cancelled")
            return .done
        }
        if !allowedAfter {
            finishTerminal(.notPermitted, detail: "publication.afterVerify")
            return .done
        }
        if clock.now() >= deadline {
            finishTerminal(.timeout, detail: "publish.deadline")
            return .done
        }

        switch verdict {
        case .rejected(let reason, let detail):
            finishTerminal(reason, detail: detail)
            return .done
        case .requiresRepair(let instruction):
            let canRepair = turnNumber == 1
                && purpose == .answer
                && ledger.availableModelDispatches >= 1
            if canRepair {
                return .repair(instruction)
            }
            finishTerminal(.format, detail: "repair.unavailable")
            return .done
        case .accepted(let verified):
            let maxUnits = min(max(budgets.maxVerifiedUnits, 0), 2)
            guard maxUnits >= 1, (1...maxUnits).contains(verified.units.count) else {
                finishTerminal(.unsupported, detail: "verified.unitsCount")
                return .done
            }
            var seenRefs = Set<String>()
            var seenTexts = Set<String>()
            for unit in verified.units {
                guard !unit.ref.isEmpty,
                      !unit.text.isEmpty,
                      unit.text.count <= 3000,
                      !seenRefs.contains(unit.ref),
                      !seenTexts.contains(unit.text),
                      view.span(forRef: unit.ref)?.text == unit.text else {
                    finishTerminal(.unsupported, detail: "verified.unitNotVisible")
                    return .done
                }
                seenRefs.insert(unit.ref)
                seenTexts.insert(unit.text)
            }
            let unitsDisplay = verified.units.map(\.text).joined()
            guard !unitsDisplay.isEmpty, unitsDisplay.count <= 9000 else {
                finishTerminal(.protocolViolation, detail: "verified.displayText")
                return .done
            }
            if let explicitDisplay = verified.displayText {
                guard !explicitDisplay.isEmpty,
                      explicitDisplay == unitsDisplay,
                      explicitDisplay.count <= 9000 else {
                    finishTerminal(.protocolViolation, detail: "verified.displayText")
                    return .done
                }
            }

            // Legacy hostStructured answers are verified as a whole payload;
            // their point text may be an approved refinement rather than an
            // original quote, so publish only `complete` and never synthesize
            // per-sentence verifiedUnit events for that format.
            if request.protocolVersion == .h2,
               request.answerFormat == .sentenceEnvelope,
               effectiveCapabilities.canSealUnits {
                for unit in verified.units {
                    guard emitter.remainingCapacity > 2 else { break }
                    _ = emitter.emit(
                        revision: currentRevision,
                        payload: .verifiedUnit(VerifiedUnitPayload(unit: unit))
                    )
                }
            }
            let complete = CompletePayload(
                units: verified.units,
                answer: verified.structured,
                displayText: verified.displayText
            )
            _ = emitter.emit(
                revision: currentRevision,
                payload: .complete(complete)
            )
            lastToolResults = nil
            finishTerminal(.success, detail: nil, revision: currentRevision)
            return .done
        }
    }

    /// A redeemed, in-deadline, still-authorized model error on H2 leaves the
    /// normally adopted evidence usable for a host-side retry. Emit the single
    /// real freeze for the current valid revision before the failure terminal;
    /// never synthesize one for cancellation, timeout, revocation, stale
    /// replies, unredeemed permits, or protocol failures.
    private func finalizeEvidenceAfterRecoverableModelFailureIfNeeded() async {
        guard request.protocolVersion == .h2,
              !frozenEmittedH2,
              !Task.isCancelled,
              clock.now() < deadline,
              let view = currentView,
              currentRevision >= 1,
              currentRevision <= 2,
              view.revision == currentRevision,
              emitter.remainingCapacity > 0 else { return }
        let allowed = await ports.policy.allows(.publication, run: request.runID)
        guard allowed,
              !Task.isCancelled,
              clock.now() < deadline,
              !frozenEmittedH2,
              let current = currentView,
              current.revision == currentRevision else { return }
        if emitter.emit(
            revision: currentRevision,
            payload: .evidenceFrozen(EvidenceFrozenPayload())
        ) {
            frozenEmittedH2 = true
        }
    }

    private func finalizeEvidenceForAnswerIfNeeded() {
        guard let view = currentView else { return }
        if request.protocolVersion == .h2 {
            if !frozenEmittedH2 {
                _ = emitter.emit(
                    revision: currentRevision,
                    payload: .evidenceFrozen(EvidenceFrozenPayload())
                )
                frozenEmittedH2 = true
            }
        } else {
            if !snapshotEmittedH1 {
                _ = emitter.emit(
                    revision: currentRevision,
                    payload: .evidenceReplaced(EvidenceReplacedPayload(view: view))
                )
                snapshotEmittedH1 = true
            }
        }
    }

    // MARK: - Shared helpers

    private func checkBoundary(_ boundary: SearchBoundary) async -> BoundaryOutcome {
        if Task.isCancelled { return .cancelled }
        if clock.now() >= deadline { return .timeout }
        let allowed = await ports.policy.allows(boundary, run: request.runID)
        if Task.isCancelled { return .cancelled }
        if !allowed { return .denied }
        return .ok
    }

    private func emitOptionalStage(_ stage: SearchStage, revision: Int? = nil) {
        guard emitter.remainingCapacity > 5 else { return }
        let resolvedRevision: Int
        if let revision {
            resolvedRevision = revision
        } else if request.protocolVersion == .h1 && !snapshotEmittedH1 {
            resolvedRevision = 0
        } else {
            resolvedRevision = max(currentRevision, 0)
        }
        _ = emitter.emit(
            revision: resolvedRevision,
            payload: .stage(StagePayload(stage: stage))
        )
    }

    private func finishTerminal(
        _ reason: SearchEndReason,
        detail: String? = nil,
        revision: Int? = nil
    ) {
        guard !terminalEmitted else { return }
        terminalEmitted = true
        revokeActivePermit()
        let resolvedRevision: Int
        if let revision {
            resolvedRevision = revision
        } else if request.protocolVersion == .h2 {
            resolvedRevision = max(currentRevision, 0)
        } else {
            resolvedRevision = snapshotEmittedH1 ? max(currentRevision, 0) : 0
        }
        let endedCandidates: [SearchCandidate]? = candidatePool.isEmpty ? nil : candidatePool
        let payload = EndedPayload(
            reason: reason,
            usage: ledger.usage,
            detail: detail.map { String($0.prefix(500)) },
            candidates: endedCandidates,
            toolResults: lastToolResults
        )
        _ = emitter.emit(revision: resolvedRevision, payload: .ended(payload))
    }

    private func prepareSnapshotCandidates(
        _ candidates: [SearchCandidate],
        alreadyRead: [String]
    ) -> Bool {
        candidatePool.removeAll()
        candidateIDs.removeAll()
        readCandidateIDs.removeAll()
        for candidate in candidates {
            guard isValidCandidate(candidate) else {
                return false
            }
            if candidateIDs.contains(candidate.id) {
                continue
            }
            guard ledger.remainingCandidates > 0 else {
                continue
            }
            candidateIDs.insert(candidate.id)
            candidatePool.append(candidate)
            ledger.usage.candidates += 1
        }
        readCandidateIDs.formUnion(alreadyRead)
        return true
    }

    private func isValidCandidate(_ candidate: SearchCandidate) -> Bool {
        guard !candidate.id.isEmpty, candidate.id.count <= 64,
              !candidate.title.isEmpty, candidate.title.count <= 300,
              candidate.snippet.count <= 1000 else {
            return false
        }
        if let url = candidate.url {
            guard url.count >= 8, url.count <= 2048, url.hasPrefix("https://") else {
                return false
            }
        }
        return true
    }

    private func validateReservedSpans(
        _ spans: [EvidenceSpan],
        view: EvidenceView
    ) -> [EvidenceSpan]? {
        var seen = Set<String>()
        let visibleRefs = Set(view.spans.map(\.ref))
        let sourceIndices = Set(view.sources.map(\.index))
        for span in spans {
            guard EvidenceView.isValidStableReference(span.ref),
                  seen.insert(span.ref).inserted,
                  !visibleRefs.contains(span.ref),
                  !span.text.isEmpty,
                  span.text.count <= 3000,
                  span.sourceIndex >= 1,
                  span.sourceIndex <= 64,
                  sourceIndices.contains(span.sourceIndex) else {
                return nil
            }
            if let before = span.contextBefore, before.count > 1000 { return nil }
            if let after = span.contextAfter, after.count > 1000 { return nil }
        }
        return spans
    }

    private func validateCompareGroups(_ groups: [CompareGroup]) -> [CompareGroup]? {
        var seen = Set<String>()
        for group in groups {
            guard !group.id.isEmpty, group.id.count <= 64,
                  seen.insert(group.id).inserted,
                  group.left.value.isFinite,
                  group.right.value.isFinite else {
                return nil
            }
        }
        return groups
    }

    private func validateSearchSlots(_ slots: [QuerySlot]) -> [QuerySlot]? {
        var seen = Set<String>()
        for slot in slots {
            guard !slot.id.isEmpty,
                  slot.id.count <= 64,
                  !slot.query.isEmpty,
                  seen.insert(slot.id).inserted else {
                return nil
            }
        }
        return slots
    }

    private func validateEvidenceSchemaLimits(_ view: EvidenceView) -> Bool {
        guard !view.spans.isEmpty,
              view.spans.count <= 64,
              !view.sources.isEmpty,
              view.sources.count <= 24 else {
            return false
        }
        for source in view.sources {
            guard source.index >= 1,
                  source.index <= 64,
                  !source.id.isEmpty,
                  source.id.count <= 512,
                  !source.title.isEmpty,
                  source.title.count <= 300 else {
                return false
            }
            if let url = source.url {
                guard url.count >= 8, url.count <= 2048, url.hasPrefix("https://") else {
                    return false
                }
            }
        }
        for span in view.spans {
            guard EvidenceView.isValidStableReference(span.ref),
                  !span.text.isEmpty,
                  span.text.count <= 3000,
                  span.sourceIndex >= 1,
                  span.sourceIndex <= 64 else {
                return false
            }
            if let before = span.contextBefore, before.count > 1000 { return false }
            if let after = span.contextAfter, after.count > 1000 { return false }
        }
        return true
    }

    private func looksLikeJSONObject(_ raw: String) -> Bool {
        guard let first = raw.trimmingCharacters(in: .whitespacesAndNewlines).first else {
            return false
        }
        return first == "{"
    }

    private func isRecognizableAnswerPrefix(_ raw: String) -> Bool {
        if raw.contains("\"ops\"") {
            return false
        }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed == "{" {
            return true
        }
        return raw.range(
            of: #"^\s*\{\s*"kind"\s*:\s*"answer""#,
            options: .regularExpression
        ) != nil
    }
}
