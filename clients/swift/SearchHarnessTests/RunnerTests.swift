import XCTest
@testable import AICoreSearch

private final class Counter: @unchecked Sendable {
    private let lock = NSLock()
    private var value = 0
    func increment() {
        lock.lock()
        value += 1
        lock.unlock()
    }
    var count: Int {
        lock.lock()
        defer { lock.unlock() }
        return value
    }
}

private struct AdvancingPolicy: SearchPolicyPort, Sendable {
    let clock: ManualClock
    let boundary: SearchBoundary
    let seconds: TimeInterval
    let base = ExactExtractionPolicy()

    func allows(_ boundary: SearchBoundary, run: RunID) async -> Bool {
        if boundary == self.boundary {
            clock.advance(seconds: seconds)
        }
        return true
    }

    func admit(_ page: PageResult, in run: RunID) async -> AdmittedEvidence {
        await base.admit(page, in: run)
    }

    func verify(_ answer: Answer, against view: EvidenceView, in run: RunID) async -> Verdict {
        await base.verify(answer, against: view, in: run)
    }
}

func replay(
    _ result: SearchRunResult,
    protocolVersion: EventProtocolVersion = .h2,
    budgets: SearchBudgets = .default,
    epoch: Int = 7
) -> SearchDeliveryConsumer {
    let consumer = SearchDeliveryConsumer(protocolVersion: protocolVersion)
    consumer.start(runID: Fixture.runID, authorizationEpoch: epoch, budgets: budgets)
    for event in result.events {
        _ = consumer.receive(event, authorizationEpoch: epoch)
    }
    return consumer
}

final class RunnerTests: XCTestCase {
    func testDirectAnswerSingleCallAndH2Delivery() async throws {
        let clock = ManualClock()
        let model = ScriptedModel(replies: [Fixture.answer(Fixture.main)], clock: clock)
        let request = makeRequest(
            mode: .answerOnly,
            capabilities: Fixture.caps(answerOnly: true),
            evidence: .snapshot(try makeSnapshot())
        )
        let result = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: model, clock: clock)
        )
        XCTAssertEqual(result.endReason, .success)
        XCTAssertEqual(result.usage.models, 1)
        XCTAssertEqual(result.usage.tools, 0)
        XCTAssertEqual(result.units, [VerifiedUnit(ref: "S1.1", text: Fixture.main)])
        XCTAssertEqual(model.callCount, 1)
        let turn = try XCTUnwrap(model.turns.first)
        XCTAssertTrue(turn.allowedOperations.isEmpty)
        XCTAssertEqual(turn.evidence, try makeView())
        XCTAssertEqual(result.events.first?.kind, .stage)
        XCTAssertTrue(result.events.contains { $0.kind == .evidenceReplaced })
        XCTAssertTrue(result.events.contains { $0.kind == .evidenceFrozen })
        XCTAssertTrue(result.events.contains { $0.kind == .complete })
        XCTAssertEqual(result.events.last?.kind, .ended)
        let consumer = replay(result)
        XCTAssertEqual(consumer.terminalReason, "success")
        XCTAssertEqual(consumer.displayedText, Fixture.main)
        XCTAssertEqual(consumer.retryableView?.revision, 1)
        XCTAssertEqual(consumer.retryableView?.span(forRef: "S1.1")?.text, Fixture.main)
    }

    func testJsonBatchQuoteRevealsReservedEvidenceForM2() async throws {
        let clock = ManualClock()
        let reserved = EvidenceSpan(ref: "S1.2", sourceIndex: 1, text: Fixture.extra)
        let snapshot = try makeSnapshot(reserved: [reserved])
        let model = ScriptedModel(replies: [
            Fixture.tools([(id: "x1", op: "quote", ref: "S1.2")]),
            Fixture.answer(Fixture.extra, source: 1)
        ])
        let request = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true, canSealUnits: true),
            evidence: .snapshot(snapshot)
        )
        let result = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: model, clock: clock)
        )
        XCTAssertEqual(result.endReason, .success)
        XCTAssertEqual(result.usage.models, 2)
        XCTAssertEqual(result.usage.tools, 1)
        XCTAssertEqual(result.units, [VerifiedUnit(ref: "S1.2", text: Fixture.extra)])
        XCTAssertEqual(model.turns.count, 2)
        let first = model.turns[0]
        XCTAssertEqual(first.allowedOperations[.quote], "S1.2")
        XCTAssertFalse(first.promptJSONString().contains(Fixture.extra))
        let second = model.turns[1]
        XCTAssertEqual(second.purpose, .answerAfterTools)
        XCTAssertTrue(second.allowedOperations.isEmpty)
        XCTAssertTrue(second.promptJSONString().contains(Fixture.extra))
        XCTAssertFalse(second.promptJSONString().contains("\"ops\""))
        XCTAssertEqual(second.toolResults?.map(\.id), ["x1"])
        XCTAssertEqual(second.toolResults?.map(\.code), [.ok])

        let evidenceEvents = result.events.filter { $0.kind == .evidenceReplaced }.compactMap(eventView)
        XCTAssertEqual(evidenceEvents.map(\.revision), [1, 2])
        XCTAssertEqual(evidenceEvents.last?.spans.map(\.ref), ["S1.1", "S1.2"])
        XCTAssertEqual(result.events.filter { $0.kind == .verifiedUnit }.count, 1)

        let consumer = replay(result)
        XCTAssertEqual(consumer.terminalReason, "success")
        XCTAssertEqual(consumer.displayedText, Fixture.extra)
        XCTAssertEqual(consumer.retryableView?.revision, 2)
        XCTAssertEqual(consumer.visible["S1.1"], Fixture.main)
        XCTAssertEqual(consumer.visible["S1.2"], Fixture.extra)
    }

    func testTwoItemBatchPreservesFailedIdAndComparisonOutcome() async throws {
        let model = ScriptedModel(replies: [
            Fixture.tools([
                (id: "x1", op: "compare", ref: "P1"),
                (id: "x2", op: "quote", ref: "S1.2")
            ]),
            Fixture.answer(Fixture.extra, source: 1)
        ])
        let snapshot = try makeSnapshot(
            reserved: [EvidenceSpan(ref: "S1.2", sourceIndex: 1, text: Fixture.extra)],
            groups: [Fixture.compareGroup]
        )
        let request = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .snapshot(snapshot)
        )
        let result = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: model)
        )
        XCTAssertEqual(result.endReason, .success)
        XCTAssertEqual(result.usage.models, 2)
        XCTAssertEqual(result.usage.tools, 2)
        XCTAssertEqual(result.units, [VerifiedUnit(ref: "S1.2", text: Fixture.extra)])
        let continuation = try XCTUnwrap(model.turns.dropFirst().first)
        XCTAssertEqual(continuation.toolResults?.map(\.id), ["x1", "x2"])
        XCTAssertEqual(continuation.toolResults?.map(\.code), [.incomparable, .ok])
    }

    func testNativeBatchCorrelatesCallIDAndRejectsMismetadata() async throws {
        let snapshot = try makeSnapshot(
            reserved: [EvidenceSpan(ref: "S1.2", sourceIndex: 1, text: Fixture.extra)]
        )
        let nativeCaps = Fixture.caps(
            answerOnly: false,
            jsonBatch: false,
            nativeBatch: true
        )
        let request = makeRequest(
            mode: .nativeBatch,
            capabilities: nativeCaps,
            evidence: .snapshot(snapshot)
        )
        let model = ScriptedModel(replies: [
            Fixture.tools([(id: "x1", op: "quote", ref: "S1.2")], callID: "c17"),
            Fixture.answer(Fixture.extra, source: 1)
        ])
        let result = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: model)
        )
        XCTAssertEqual(result.endReason, .success)
        let second = try XCTUnwrap(model.turns.dropFirst().first)
        XCTAssertEqual(second.nativeToolCallID, "c17")
        XCTAssertEqual(second.toolResults?.map(\.id), ["x1"])
        XCTAssertTrue(second.promptJSONString().contains("\"tool_call_id\":\"c17\""))
        XCTAssertTrue(second.allowedOperations.isEmpty)

        let missingCallID = ScriptedModel(replies: [
            Fixture.tools([(id: "x1", op: "quote", ref: "S1.2")])
        ])
        let missingResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: missingCallID)
        )
        XCTAssertEqual(missingResult.endReason, .protocolViolation)
        XCTAssertEqual(missingResult.usage.tools, 0)
        XCTAssertNil(missingResult.complete)

        let jsonRequest = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .snapshot(snapshot)
        )
        let wrongMetadata = ScriptedModel(replies: [
            Fixture.tools([(id: "x1", op: "quote", ref: "S1.2")], callID: "c17")
        ])
        let wrongResult = try await AICoreSearch.collect(
            request: jsonRequest,
            ports: makePorts(model: wrongMetadata)
        )
        XCTAssertEqual(wrongResult.endReason, .protocolViolation)
        XCTAssertNil(wrongResult.complete)

        let answerWithCallID = ScriptedModel(replies: [
            ModelReply(rawText: Fixture.answer(Fixture.main).rawText, nativeCallID: "call-1")
        ])
        let answerResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: answerWithCallID)
        )
        XCTAssertEqual(answerResult.endReason, .protocolViolation)
        XCTAssertEqual(answerResult.usage.models, 1)
        XCTAssertNil(answerResult.complete)
    }

    func testStrictInvalidToolBatchesNeverPartiallyExecute() async throws {
        let longID = String(repeating: "a", count: 2048)
        let validQ = Fixture.tools([(id: "x1", op: "quote", ref: "S1.2")]).rawText
        let invalidRaw: [String] = [
            #"{"kind":"tools","ops":[{"id":"x1","op":"quote","ref":"S1.2"},{"id":"x2","op":"read","ref":"https://x.invalid/"}]}"#,
            #"{"kind":"tools","ops":[{"id":"x1","op":"quote","ref":"S1.2"},{"id":"x2","op":"quote","ref":"S1.2"}]}"#,
            #"{"kind":"tools","ops":[{"id":"x1","op":"quote","ref":"other:S1.2"}]}"#,
            #"{"kind":"tools","ops":[{"id":"x1","op":"exec","ref":"Q2"}]}"#,
            #"{"kind":"tools","ops":[{"id":"x1","op":"quote","ref":"S1.2"},{"id":"x2","op":"quote","ref":"S1.2"},{"id":"x3","op":"quote","ref":"S1.2"},{"id":"x4","op":"quote","ref":"S1.2"}]}"#,
            #"{"kind":"tools","ops":[{"id":"","op":"quote","ref":"S1.2"}]}"#,
            #"{"kind":"tools","ops":[{"id":"x1","op":"quote","other":1,"ref":"S1.2"}]}"#,
            #"{"kind":"tools","text":"yes","ops":[{"id":"x1","op":"quote","ref":"S1.2"}]}"#,
            #"{"kind":"tools","ops":[],"ops":[{"id":"x1","op":"quote","ref":"S1.2"}]}"#,
            "{\"kind\":\"tools\",\"ops\":[{\"id\":\"\(longID)\",\"op\":\"quote\",\"ref\":\"S1.2\"}]}",
            validQ + validQ
        ]
        let snapshot = try makeSnapshot(
            reserved: [EvidenceSpan(ref: "S1.2", sourceIndex: 1, text: Fixture.extra)]
        )
        for (index, raw) in invalidRaw.enumerated() {
            let model = ScriptedModel(replies: [Fixture.rawTools(raw), Fixture.answer(Fixture.main)])
            let request = makeRequest(
                mode: .jsonBatch,
                capabilities: Fixture.caps(jsonBatch: true),
                evidence: .snapshot(snapshot)
            )
            let result = try await AICoreSearch.collect(
                request: request,
                ports: makePorts(model: model)
            )
            XCTAssertEqual(result.usage.models, 1, "case \(index)")
            XCTAssertEqual(result.usage.tools, 0, "case \(index)")
            XCTAssertNil(result.complete, "case \(index)")
            XCTAssertNotEqual(result.endReason, .success, "case \(index)")
        }
    }

    func testToolAndRepairCompeteForOneSecondTurn() async throws {
        let snapshot = try makeSnapshot(
            reserved: [EvidenceSpan(ref: "S1.2", sourceIndex: 1, text: Fixture.extra)]
        )
        let request = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .snapshot(snapshot)
        )
        let quote = Fixture.tools([(id: "x1", op: "quote", ref: "S1.2")])

        let toolThenBroken = ScriptedModel(replies: [quote, ModelReply(rawText: "{"), Fixture.answer(Fixture.main)])
        let toolThenBrokenResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: toolThenBroken)
        )
        XCTAssertEqual(toolThenBrokenResult.usage.models, 2)
        XCTAssertEqual(toolThenBrokenResult.usage.tools, 1)
        XCTAssertEqual(toolThenBrokenResult.endReason, .format)
        XCTAssertNil(toolThenBrokenResult.complete)

        let toolThenTools = ScriptedModel(replies: [quote, quote, Fixture.answer(Fixture.extra)])
        let toolThenToolsResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: toolThenTools)
        )
        XCTAssertEqual(toolThenToolsResult.usage.models, 2)
        XCTAssertEqual(toolThenToolsResult.usage.tools, 1)
        XCTAssertNil(toolThenToolsResult.complete)

        let brokenThenTools = ScriptedModel(replies: [ModelReply(rawText: "{"), quote, Fixture.answer(Fixture.main)])
        let brokenThenToolsResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: brokenThenTools)
        )
        XCTAssertEqual(brokenThenToolsResult.usage.models, 2)
        XCTAssertEqual(brokenThenToolsResult.usage.tools, 0)
        XCTAssertNil(brokenThenToolsResult.complete)
        XCTAssertEqual(brokenThenTools.turns.count, 2)
        XCTAssertEqual(brokenThenTools.turns[1].purpose, .formatRepair)
        XCTAssertTrue(brokenThenTools.turns[1].allowedOperations.isEmpty)
    }

    func testRepairOnlyForRecognizableAnswerStructure() async throws {
        let request = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(answerOnly: false, jsonBatch: true),
            evidence: .snapshot(try makeSnapshot())
        )
        let repairable = [
            #"{"kind":"answer","text":"#,
            #"{"kind":"answer","source":1}"#
        ]
        for raw in repairable {
            let model = ScriptedModel(replies: [ModelReply(rawText: raw), Fixture.answer(Fixture.main)])
            let result = try await AICoreSearch.collect(
                request: request,
                ports: makePorts(model: model)
            )
            XCTAssertEqual(result.endReason, .success, raw)
            XCTAssertEqual(result.usage.models, 2, raw)
            XCTAssertEqual(result.units.first?.text, Fixture.main, raw)
            XCTAssertEqual(model.turns.last?.purpose, .formatRepair)
            XCTAssertTrue(model.turns.last?.allowedOperations.isEmpty ?? false)
        }
        let unsafe = [
            #"{"kind":"tools","ops":["#,
            #"{"kind":"tools"}"#,
            "not an envelope",
            #"{"kind":"answer","ops":[]}"#,
            #"{"kind":"answer","text":"a"}{}"#
        ]
        for raw in unsafe {
            let model = ScriptedModel(replies: [ModelReply(rawText: raw), Fixture.answer(Fixture.main)])
            let result = try await AICoreSearch.collect(
                request: request,
                ports: makePorts(model: model)
            )
            XCTAssertEqual(result.usage.models, 1, raw)
            XCTAssertNil(result.complete, raw)
        }
    }

    func testAbstentionAndSemanticFailureNeverRetry() async throws {
        let snapshot = try makeSnapshot(
            reserved: [EvidenceSpan(ref: "S1.2", sourceIndex: 1, text: Fixture.extra)]
        )
        let request = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .snapshot(snapshot)
        )
        let rejectedReplies: [(ModelReply, SearchEndReason)] = [
            (Fixture.abort(), .noInsight),
            (Fixture.answer(Fixture.source1.title), .unsupported),
            (Fixture.answer(Fixture.extra), .unsupported),
            (Fixture.answer(Fixture.main + "其他部门不受影响。"), .unsupported),
            (Fixture.answer(Fixture.main, source: 2), .unsupported),
            (Fixture.answer("星港图书馆将推迟开放，因为馆内通风系统已验收。"), .unsupported)
        ]
        for (reply, expectedReason) in rejectedReplies {
            let model = ScriptedModel(replies: [reply, Fixture.answer(Fixture.main)])
            let result = try await AICoreSearch.collect(
                request: request,
                ports: makePorts(model: model)
            )
            XCTAssertEqual(result.usage.models, 1)
            XCTAssertNil(result.complete)
            XCTAssertEqual(result.endReason, expectedReason)
        }
    }

    func testOneModelPermitHidesToolsAndBlocksRepair() async throws {
        let snapshot = try makeSnapshot(
            reserved: [EvidenceSpan(ref: "S1.2", sourceIndex: 1, text: Fixture.extra)]
        )
        let budgets = SearchBudgets(maxModelDispatches: 1)
        let request = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .snapshot(snapshot),
            budgets: budgets
        )
        let direct = ScriptedModel(replies: [Fixture.answer(Fixture.main)])
        let directResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: direct)
        )
        XCTAssertEqual(directResult.endReason, .success)
        XCTAssertEqual(directResult.usage.models, 1)
        XCTAssertTrue(try XCTUnwrap(direct.turns.first).allowedOperations.isEmpty)
        XCTAssertFalse(try XCTUnwrap(direct.turns.first).promptJSONString().contains("\"ops\""))

        let broken = ScriptedModel(replies: [ModelReply(rawText: "{"), Fixture.answer(Fixture.main)])
        let brokenResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: broken)
        )
        XCTAssertEqual(brokenResult.endReason, .format)
        XCTAssertEqual(brokenResult.usage.models, 1)
        XCTAssertEqual(broken.callCount, 1)
        XCTAssertNil(brokenResult.complete)
    }

    func testPreflightDenialAndBoundaryVetoesStopBeforeDispatch() async throws {
        let snapshot = try makeSnapshot(
            reserved: [EvidenceSpan(ref: "S1.2", sourceIndex: 1, text: Fixture.extra)]
        )
        let preflightModel = ScriptedModel(replies: [Fixture.answer(Fixture.main)])
        let preflightPolicy = ExactExtractionPolicy(allows: { boundary, _ in
            boundary != .start
        })
        let preflightRequest = makeRequest(
            mode: .answerOnly,
            capabilities: Fixture.caps(answerOnly: true),
            evidence: .snapshot(snapshot)
        )
        let denied = try await AICoreSearch.collect(
            request: preflightRequest,
            ports: makePorts(model: preflightModel, policy: preflightPolicy)
        )
        XCTAssertEqual(denied.events.count, 1)
        XCTAssertEqual(denied.events.first?.kind, .ended)
        XCTAssertEqual(denied.endReason, .notPermitted)
        XCTAssertEqual(denied.usage, .zero)
        XCTAssertEqual(preflightModel.callCount, 0)

        let dispatchModel = ScriptedModel(replies: [Fixture.answer(Fixture.main)])
        let dispatchPolicy = ExactExtractionPolicy(allows: { boundary, _ in
            boundary != .modelDispatch
        })
        let dispatchDenied = try await AICoreSearch.collect(
            request: preflightRequest,
            ports: makePorts(model: dispatchModel, policy: dispatchPolicy)
        )
        XCTAssertEqual(dispatchDenied.endReason, .notPermitted)
        XCTAssertEqual(dispatchDenied.usage.models, 0)
        XCTAssertEqual(dispatchModel.callCount, 0)
        XCTAssertNil(dispatchDenied.complete)

        let verified = Counter()
        let publicationModel = ScriptedModel(replies: [Fixture.answer(Fixture.main)])
        let publicationPolicy = ClosurePolicyPort(
            allows: { boundary, _ in boundary != .publication },
            verify: { _, _, _ in
                verified.increment()
                return .accepted(VerifiedAnswer(units: [VerifiedUnit(ref: "S1.1", text: Fixture.main)]))
            }
        )
        let publicationDenied = try await AICoreSearch.collect(
            request: preflightRequest,
            ports: makePorts(model: publicationModel, policy: publicationPolicy)
        )
        XCTAssertEqual(publicationDenied.endReason, .notPermitted)
        XCTAssertEqual(publicationDenied.usage.models, 1)
        XCTAssertEqual(verified.count, 0)
        XCTAssertNil(publicationDenied.complete)

        let toolModel = ScriptedModel(replies: [
            Fixture.tools([(id: "x1", op: "quote", ref: "S1.2")]),
            Fixture.answer(Fixture.extra, source: 1)
        ])
        let toolPolicy = ExactExtractionPolicy(allows: { boundary, _ in
            boundary != .toolExecution
        })
        let toolRequest = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .snapshot(snapshot)
        )
        let toolDenied = try await AICoreSearch.collect(
            request: toolRequest,
            ports: makePorts(model: toolModel, policy: toolPolicy)
        )
        XCTAssertEqual(toolDenied.endReason, .notPermitted)
        XCTAssertEqual(toolDenied.usage.models, 1)
        XCTAssertEqual(toolDenied.usage.tools, 0)
        XCTAssertNil(toolDenied.complete)
    }

    func testDeadlineBoundariesAndVirtualClock() async throws {
        let snapshot = try makeSnapshot(
            reserved: [EvidenceSpan(ref: "S1.2", sourceIndex: 1, text: Fixture.extra)]
        )
        let request = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .snapshot(snapshot)
        )

        let clockTimeout = ManualClock()
        let timeoutModel = ScriptedModel(
            steps: [ScriptedModel.Step(reply: Fixture.answer(Fixture.main), delay: 6.0)],
            clock: clockTimeout
        )
        let timeoutResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(
                model: timeoutModel,
                clock: clockTimeout,
                policy: AdvancingPolicy(clock: clockTimeout, boundary: .start, seconds: 9.0)
            )
        )
        XCTAssertEqual(timeoutResult.endReason, .timeout)
        XCTAssertEqual(timeoutResult.usage.models, 1)
        XCTAssertNil(timeoutResult.complete)

        let clockJustInTime = ManualClock()
        let justInTimeModel = ScriptedModel(
            steps: [ScriptedModel.Step(reply: Fixture.answer(Fixture.main), delay: 5.999)],
            clock: clockJustInTime
        )
        let justInTimeResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(
                model: justInTimeModel,
                clock: clockJustInTime,
                policy: AdvancingPolicy(clock: clockJustInTime, boundary: .start, seconds: 9.0)
            )
        )
        XCTAssertEqual(justInTimeResult.endReason, .success)
        XCTAssertEqual(justInTimeResult.units.first?.text, Fixture.main)

        let clockAtDeadline = ManualClock()
        let atDeadlineModel = ScriptedModel(replies: [Fixture.answer(Fixture.main)])
        let atDeadlineResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(
                model: atDeadlineModel,
                clock: clockAtDeadline,
                policy: AdvancingPolicy(clock: clockAtDeadline, boundary: .start, seconds: 15.0)
            )
        )
        XCTAssertEqual(atDeadlineResult.endReason, .timeout)
        XCTAssertEqual(atDeadlineResult.usage.models, 0)
        XCTAssertEqual(atDeadlineModel.callCount, 0)
    }

    func testLocalToolDeadlineIsStrictAsInProbe() async throws {
        let snapshot = try makeSnapshot(
            reserved: [EvidenceSpan(ref: "S1.2", sourceIndex: 1, text: Fixture.extra)]
        )
        let request = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .snapshot(snapshot)
        )
        for (toolMilliseconds, shouldSucceed) in [(3000.0, false), (2999.0, true)] {
            let clock = ManualClock()
            let policy = AdvancingPolicy(clock: clock, boundary: .start, seconds: 9.0)
            let model = ScriptedModel(replies: [
                Fixture.tools([(id: "x1", op: "quote", ref: "S1.2")]),
                Fixture.answer(Fixture.extra, source: 1)
            ])
            let extra = EvidenceSpan(ref: "S1.2", sourceIndex: 1, text: Fixture.extra)
            let tools = ClosureToolPort { _, _, permit in
                try permit.redeem()
                clock.advance(seconds: toolMilliseconds / 1000.0)
                return [
                    ToolResult(
                        id: "x1",
                        code: .ok,
                        output: .string(Fixture.extra),
                        admitted: AdmittedEvidence(visibleSpans: [extra])
                    )
                ]
            }
            let result = try await AICoreSearch.collect(
                request: request,
                ports: makePorts(model: model, tools: tools, clock: clock, policy: policy)
            )
            if shouldSucceed {
                XCTAssertEqual(result.endReason, .success)
                XCTAssertEqual(result.usage.models, 2)
                XCTAssertEqual(result.units.first?.text, Fixture.extra)
            } else {
                XCTAssertEqual(result.endReason, .timeout)
                XCTAssertEqual(result.usage.models, 1)
                XCTAssertEqual(result.usage.tools, 1)
                XCTAssertNil(result.complete)
            }
        }
    }

    func testOnlineToolsRequireAllTimeWindowsAndOneNetworkOp() async throws {
        let snapshot = try makeSnapshot(
            sources: [Fixture.source1, Fixture.source2],
            candidates: [
                SearchCandidate(id: "C7", title: "星港图书馆推迟开放", snippet: "通风系统仍在验收。", url: "https://news.example/c7")
            ]
        )
        let request = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .snapshot(snapshot),
            allowsOnlineTools: true
        )
        let newSpan = EvidenceSpan(ref: "S2.1", sourceIndex: 2, text: Fixture.extra)

        for (toolMilliseconds, shouldSucceed) in [(3000.0, false), (2999.0, true)] {
            let clock = ManualClock()
            let policy = AdvancingPolicy(clock: clock, boundary: .start, seconds: 6.0)
            let model = ScriptedModel(replies: [
                Fixture.tools([(id: "x1", op: "read", ref: "C7")]),
                Fixture.answer(Fixture.extra, source: 2)
            ])
            let tools = ClosureToolPort { _, _, permit in
                try permit.redeem()
                clock.advance(seconds: toolMilliseconds / 1000.0)
                return [
                    ToolResult(
                        id: "x1",
                        code: .ok,
                        admitted: AdmittedEvidence(visibleSpans: [newSpan], sources: [Fixture.source2])
                    )
                ]
            }
            let result = try await AICoreSearch.collect(
                request: request,
                ports: makePorts(model: model, tools: tools, clock: clock, policy: policy)
            )
            if shouldSucceed {
                XCTAssertEqual(result.endReason, .success)
                XCTAssertEqual(result.usage.models, 2)
                XCTAssertEqual(result.usage.reads, 1)
                XCTAssertEqual(result.usage.successfulPages, 1)
                XCTAssertEqual(result.usage.searches, 0)
                XCTAssertEqual(result.units.first?.text, Fixture.extra)
                XCTAssertEqual(result.units.first?.ref, "S2.1")
            } else {
                XCTAssertEqual(result.endReason, .timeout)
                XCTAssertEqual(result.usage.models, 1)
                XCTAssertEqual(result.usage.reads, 1)
                XCTAssertEqual(result.usage.successfulPages, 1)
                XCTAssertEqual(result.usage.tools, 1)
                XCTAssertNil(result.complete)
            }
        }

        // Online tools are not even offered once the R-2s offer window closes.
        let lateClock = ManualClock()
        let lateModel = ScriptedModel(replies: [Fixture.answer(Fixture.main)])
        let lateTools = ClosureToolPort { _, _, _ in
            XCTFail("no tool port call expected")
            return []
        }
        let lateResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(
                model: lateModel,
                tools: lateTools,
                clock: lateClock,
                policy: AdvancingPolicy(clock: lateClock, boundary: .start, seconds: 7.0)
            )
        )
        XCTAssertEqual(lateResult.endReason, .success)
        let lateTurn = try XCTUnwrap(lateModel.turns.first)
        XCTAssertNil(lateTurn.allowedOperations[.read])
        XCTAssertNil(lateTurn.allowedOperations[.search])

        // At six seconds both read and one planned search slot are offered.
        let earlyClock = ManualClock()
        let earlyModel = ScriptedModel(replies: [Fixture.answer(Fixture.main)])
        let earlySnapshot = try makeSnapshot(
            sources: [Fixture.source1, Fixture.source2],
            candidates: [
                SearchCandidate(id: "C7", title: "星港图书馆推迟开放", snippet: "通风系统仍在验收。", url: "https://news.example/c7")
            ],
            searchSlots: [
                QuerySlot(id: "Q2", variantID: "v2", query: "夜间自习室", providerID: "fake-provider")
            ]
        )
        let earlyRequest = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .snapshot(earlySnapshot),
            allowsOnlineTools: true
        )
        let earlyResult = try await AICoreSearch.collect(
            request: earlyRequest,
            ports: makePorts(
                model: earlyModel,
                tools: ClosureToolPort { _, _, _ in [] },
                clock: earlyClock,
                policy: AdvancingPolicy(clock: earlyClock, boundary: .start, seconds: 6.0)
            )
        )
        XCTAssertEqual(earlyResult.endReason, .success)
        let earlyTurn = try XCTUnwrap(earlyModel.turns.first)
        XCTAssertEqual(earlyTurn.allowedOperations[.read], "C7")
        XCTAssertEqual(earlyTurn.allowedOperations[.search], "Q2")

        // Model latency can consume the request window before tool dispatch.
        let slowClock = ManualClock()
        let slowModel = ScriptedModel(
            steps: [
                ScriptedModel.Step(
                    reply: Fixture.tools([(id: "x1", op: "read", ref: "C7")]),
                    delay: 2.0
                )
            ],
            clock: slowClock
        )
        let slowTools = ClosureToolPort { _, _, _ in
            XCTFail("tool must not run after online request cutoff")
            return []
        }
        let slowResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(
                model: slowModel,
                tools: slowTools,
                clock: slowClock,
                policy: AdvancingPolicy(clock: slowClock, boundary: .start, seconds: 6.0)
            )
        )
        XCTAssertEqual(slowResult.endReason, .timeout)
        XCTAssertEqual(slowResult.usage.models, 1)
        XCTAssertEqual(slowResult.usage.tools, 0)
        XCTAssertEqual(slowResult.usage.reads, 0)
        XCTAssertNil(slowResult.complete)
    }

    func testBudgetAllowsOneFollowUpPageBeyondInitialThree() async throws {
        XCTAssertEqual(
            SearchBudgets(maxSuccessfulPages: 4).maxSuccessfulPages,
            4,
            "a four-page budget must remain available for one bounded follow-up read"
        )
        let snapshot = try makeSnapshot(
            sources: [Fixture.source1, Fixture.source2],
            candidates: [
                SearchCandidate(
                    id: "C7",
                    title: "星港图书馆推迟开放",
                    snippet: "通风系统仍在验收。",
                    url: "https://news.example/c7"
                )
            ]
        )
        let request = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .snapshot(snapshot),
            budgets: SearchBudgets(maxReadDispatches: 5, maxSuccessfulPages: 4),
            allowsOnlineTools: true,
            initialUsage: RunUsage(searches: 2, reads: 3, successfulPages: 3)
        )
        let newSpan = EvidenceSpan(ref: "S2.1", sourceIndex: 2, text: Fixture.extra)
        let model = ScriptedModel(replies: [
            Fixture.tools([(id: "x1", op: "read", ref: "C7")]),
            Fixture.answer(Fixture.extra, source: 2)
        ])
        let tools = ClosureToolPort { _, _, permit in
            try permit.redeem()
            return [
                ToolResult(
                    id: "x1",
                    code: .ok,
                    output: .string(Fixture.extra),
                    admitted: AdmittedEvidence(
                        visibleSpans: [newSpan],
                        sources: [Fixture.source2]
                    )
                )
            ]
        }
        let result = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: model, tools: tools)
        )
        XCTAssertEqual(result.endReason, .success)
        XCTAssertEqual(result.usage.models, 2)
        XCTAssertEqual(result.usage.tools, 1)
        XCTAssertEqual(result.usage.reads, 4)
        XCTAssertEqual(result.usage.successfulPages, 4)
        XCTAssertEqual(result.units.first?.ref, "S2.1")
    }

    func testFailedOnlineToolStillLetsModelAnswerFromBaseEvidence() async throws {
        let snapshot = try makeSnapshot(
            sources: [Fixture.source1, Fixture.source2],
            candidates: [
                SearchCandidate(
                    id: "C7",
                    title: "星港图书馆推迟开放",
                    snippet: "通风系统仍在验收。",
                    url: "https://news.example/c7"
                )
            ]
        )
        let request = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .snapshot(snapshot),
            allowsOnlineTools: true
        )
        let model = ScriptedModel(replies: [
            Fixture.tools([(id: "x1", op: "read", ref: "C7")]),
            Fixture.answer(Fixture.main, source: 1)
        ])
        let tools = ClosureToolPort { _, _, permit in
            try permit.redeem()
            return [ToolResult(id: "x1", code: .failed)]
        }
        let result = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: model, tools: tools)
        )
        XCTAssertEqual(result.endReason, .success)
        XCTAssertEqual(result.usage.models, 2)
        XCTAssertEqual(result.usage.tools, 1)
        XCTAssertEqual(result.usage.reads, 1)
        XCTAssertEqual(result.units.first?.text, Fixture.main)
    }

    func testLedgerPreventsSearchReadAndToolOverruns() async throws {
        let snapshot = try makeSnapshot(
            sources: [Fixture.source1, Fixture.source2],
            candidates: [
                SearchCandidate(id: "C7", title: "星港图书馆推迟开放", snippet: "通风系统仍在验收。", url: "https://news.example/c7")
            ],
            searchSlots: [
                QuerySlot(id: "Q2", variantID: "v2", query: "夜间自习室", providerID: "fake-provider")
            ]
        )
        let exhaustedSearch = ScriptedModel(replies: [
            Fixture.tools([(id: "x1", op: "search", ref: "Q2")])
        ])
        let exhaustedSearchRequest = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .snapshot(snapshot),
            allowsOnlineTools: true,
            initialUsage: RunUsage(searches: 6)
        )
        let searchDenied = try await AICoreSearch.collect(
            request: exhaustedSearchRequest,
            ports: makePorts(
                model: exhaustedSearch,
                tools: ClosureToolPort { _, _, _ in
                    XCTFail("exhausted search must not execute")
                    return []
                }
            )
        )
        XCTAssertEqual(searchDenied.endReason, .protocolViolation)
        XCTAssertEqual(searchDenied.usage.models, 1)
        XCTAssertEqual(searchDenied.usage.searches, 6)
        XCTAssertEqual(searchDenied.usage.tools, 0)
        XCTAssertNil(searchDenied.complete)

        let newSpan = EvidenceSpan(ref: "S2.1", sourceIndex: 2, text: Fixture.extra)
        let readModel = ScriptedModel(replies: [
            Fixture.tools([(id: "x1", op: "read", ref: "C7")]),
            Fixture.answer(Fixture.extra, source: 2)
        ])
        let readTools = ClosureToolPort { _, _, permit in
            try permit.redeem()
            return [
                ToolResult(
                    id: "x1",
                    code: .ok,
                    output: .string(Fixture.extra),
                    admitted: AdmittedEvidence(visibleSpans: [newSpan], sources: [Fixture.source2])
                )
            ]
        }
        let readRequest = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .snapshot(snapshot),
            allowsOnlineTools: true,
            initialUsage: RunUsage(reads: 4, successfulPages: 2)
        )
        let readResult = try await AICoreSearch.collect(
            request: readRequest,
            ports: makePorts(model: readModel, tools: readTools)
        )
        XCTAssertEqual(readResult.endReason, .success)
        XCTAssertEqual(readResult.usage.reads, 5)
        XCTAssertEqual(readResult.usage.successfulPages, 3)
        XCTAssertEqual(readResult.usage.models, 2)
        XCTAssertEqual(readResult.usage.tools, 1)
        XCTAssertEqual(readResult.units.first?.text, Fixture.extra)

        let noToolBudgetSnapshot = try makeSnapshot(
            reserved: [EvidenceSpan(ref: "S1.2", sourceIndex: 1, text: Fixture.extra)],
            groups: [Fixture.compareGroup]
        )
        let noToolModel = ScriptedModel(replies: [
            Fixture.tools([
                (id: "x1", op: "quote", ref: "S1.2"),
                (id: "x2", op: "compare", ref: "P1")
            ])
        ])
        let toolRequest = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .snapshot(noToolBudgetSnapshot),
            budgets: SearchBudgets(maxToolOperations: 1)
        )
        let toolLimited = try await AICoreSearch.collect(
            request: toolRequest,
            ports: makePorts(model: noToolModel)
        )
        XCTAssertEqual(toolLimited.endReason, .protocolViolation)
        XCTAssertEqual(toolLimited.usage.models, 1)
        XCTAssertEqual(toolLimited.usage.tools, 0)
        XCTAssertNil(toolLimited.complete)
    }

    func testSummaryRetryHasNoToolsOrRetrieval() async throws {
        let snapshot = try makeSnapshot(
            reserved: [EvidenceSpan(ref: "S1.2", sourceIndex: 1, text: Fixture.extra)],
            groups: [Fixture.compareGroup],
            candidates: [
                SearchCandidate(id: "C7", title: "星港图书馆推迟开放", snippet: "通风系统仍在验收。", url: "https://news.example/c7")
            ],
            searchSlots: [
                QuerySlot(id: "Q2", variantID: "v2", query: "夜间自习室", providerID: "fake-provider")
            ]
        )
        let request = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true, canSealUnits: true),
            evidence: .snapshot(snapshot),
            operation: .summaryRetry,
            allowsOnlineTools: true
        )
        let directModel = ScriptedModel(replies: [Fixture.answer(Fixture.main)])
        let directResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(
                model: directModel,
                tools: ClosureToolPort { _, _, _ in
                    XCTFail("summary retry must not offer tools")
                    return []
                }
            )
        )
        XCTAssertEqual(directResult.endReason, .success)
        XCTAssertEqual(directResult.usage.models, 1)
        XCTAssertEqual(directResult.usage.tools, 0)
        let turn = try XCTUnwrap(directModel.turns.first)
        XCTAssertTrue(turn.allowedOperations.isEmpty)
        XCTAssertFalse(turn.promptJSONString().contains("\"ops\""))

        let toolAttemptModel = ScriptedModel(replies: [
            Fixture.tools([(id: "x1", op: "quote", ref: "S1.2")])
        ])
        let toolAttemptResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: toolAttemptModel)
        )
        XCTAssertEqual(toolAttemptResult.endReason, .protocolViolation)
        XCTAssertEqual(toolAttemptResult.usage.models, 1)
        XCTAssertEqual(toolAttemptResult.usage.tools, 0)
        XCTAssertNil(toolAttemptResult.complete)

        let automaticPlan = RetrievalPlan(variants: [
            RetrievalVariant(id: "v1", query: Fixture.topic, providers: ["fake-provider"])
        ])
        let invalidRequest = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .automatic(automaticPlan),
            operation: .summaryRetry
        )
        let retrieval = ScriptedRetrieval(search: { _, _ in
            XCTFail("summary retry must not search")
            return CandidateBatch([])
        })
        let invalidResult = try await AICoreSearch.collect(
            request: invalidRequest,
            ports: makePorts(model: ScriptedModel(replies: []), retrieval: retrieval)
        )
        XCTAssertEqual(invalidResult.endReason, .notPermitted)
        XCTAssertEqual(invalidResult.usage.models, 0)
        XCTAssertTrue(retrieval.searchedSlots.isEmpty)
    }

    func testIndependentCapabilitiesGateModesStreamingAndUnitSealing() async throws {
        let snapshot = try makeSnapshot(
            visible: [
                EvidenceSpan(ref: "S1.1", sourceIndex: 1, text: Fixture.main),
                EvidenceSpan(ref: "S1.2", sourceIndex: 1, text: Fixture.extra)
            ]
        )
        let unknownRequest = makeRequest(
            mode: .answerOnly,
            capabilities: .unknown,
            evidence: .snapshot(snapshot)
        )
        let unknownModel = ScriptedModel(replies: [Fixture.answer(Fixture.main)])
        let unknownResult = try await AICoreSearch.collect(
            request: unknownRequest,
            ports: makePorts(model: unknownModel)
        )
        XCTAssertEqual(unknownResult.endReason, .listOnly)
        XCTAssertEqual(unknownResult.usage.models, 0)
        XCTAssertEqual(unknownModel.callCount, 0)

        // Only answerOnly is proven; requesting jsonBatch must not auto-upgrade.
        let unprovenModeRequest = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(answerOnly: true, jsonBatch: false),
            evidence: .snapshot(snapshot)
        )
        let unprovenModel = ScriptedModel(replies: [Fixture.answer(Fixture.main)])
        let unprovenResult = try await AICoreSearch.collect(
            request: unprovenModeRequest,
            ports: makePorts(model: unprovenModel)
        )
        XCTAssertEqual(unprovenResult.endReason, .listOnly)
        XCTAssertEqual(unprovenResult.usage.models, 0)

        let twoUnits = VerifiedAnswer(units: [
            VerifiedUnit(ref: "S1.1", text: Fixture.main),
            VerifiedUnit(ref: "S1.2", text: Fixture.extra)
        ])
        let verifyClosure: @Sendable (Answer, EvidenceView, RunID) async -> Verdict = { _, _, _ in
            .accepted(twoUnits)
        }
        for canSeal in [false, true] {
            let model = ScriptedModel(replies: [Fixture.answer(Fixture.main)])
            let policy = ClosurePolicyPort(verify: verifyClosure)
            let caps = Fixture.caps(answerOnly: true, canSealUnits: canSeal)
            let request = makeRequest(
                mode: .answerOnly,
                capabilities: caps,
                evidence: .snapshot(snapshot)
            )
            let result = try await AICoreSearch.collect(
                request: request,
                ports: makePorts(model: model, policy: policy)
            )
            XCTAssertEqual(result.endReason, .success)
            XCTAssertEqual(result.units.count, 2)
            let unitEvents = result.events.filter { $0.kind == .verifiedUnit }
            XCTAssertEqual(unitEvents.count, canSeal ? 2 : 0)
            let consumer = replay(result)
            XCTAssertEqual(consumer.terminalReason, "success")
            XCTAssertEqual(consumer.displayedText, Fixture.main + Fixture.extra)
        }

        // A route-bound profile is invalid for another exact route.
        let otherRoute = ModelRoute(
            protocolVersion: "openai-chat-v1",
            providerID: "fake-provider",
            modelID: "fake-model-exact",
            region: "us",
            adapterVersion: "adapter-1",
            configurationRevision: "cfg-2"
        )
        let mismatchedCaps = Fixture.caps(answerOnly: true).bound(to: otherRoute)
        let mismatchRequest = makeRequest(
            mode: .answerOnly,
            capabilities: mismatchedCaps,
            evidence: .snapshot(snapshot)
        )
        let mismatchResult = try await AICoreSearch.collect(
            request: mismatchRequest,
            ports: makePorts(model: ScriptedModel(replies: [Fixture.answer(Fixture.main)]))
        )
        XCTAssertEqual(mismatchResult.endReason, .listOnly)
        XCTAssertEqual(mismatchResult.usage.models, 0)
        XCTAssertEqual(mismatchedCaps.effective(for: Fixture.route), .unknown)

        // Streaming requires its own switch and refuses native tool streaming.
        let streamRequest = makeRequest(
            mode: .answerOnly,
            capabilities: Fixture.caps(answerOnly: true, canStreamText: false),
            evidence: .snapshot(snapshot),
            transportPreference: .sseText
        )
        let streamModel = ScriptedModel(replies: [])
        let streamDenied = try await AICoreSearch.collect(
            request: streamRequest,
            ports: makePorts(model: streamModel)
        )
        XCTAssertEqual(streamDenied.endReason, .listOnly)
        XCTAssertEqual(streamDenied.usage.models, 0)
    }

    func testHostStructuredPointsConflictsH1Bridge() async throws {
        let raw = #"{"points":[{"text":"星港图书馆将推迟开放，因为馆内通风系统仍在验收。","evidence":[{"index":1,"quote":"星港图书馆将推迟开放，因为馆内通风系统仍在验收。"}]}],"conflicts":[]}"#
        let structured = try StrictJSON.parse(raw)
        let policy = ClosurePolicyPort(
            verify: { answer, view, _ in
                guard case .structured(let payload) = answer.kind,
                      view.span(forRef: "S1.1")?.text == Fixture.main else {
                    return .rejected(.unsupported, "bad_structured")
                }
                return .accepted(
                    VerifiedAnswer(
                        units: [VerifiedUnit(ref: "S1.1", text: Fixture.main)],
                        structured: payload
                    )
                )
            }
        )
        let model = ScriptedModel(replies: [ModelReply(rawText: raw)])
        let request = makeRequest(
            mode: .answerOnly,
            capabilities: Fixture.caps(answerOnly: true),
            protocolVersion: .h1,
            evidence: .snapshot(try makeSnapshot()),
            answerFormat: .hostStructured
        )
        let result = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: model, policy: policy)
        )
        XCTAssertEqual(result.endReason, .success)
        XCTAssertEqual(result.complete?.units, [VerifiedUnit(ref: "S1.1", text: Fixture.main)])
        XCTAssertEqual(result.complete?.answer, structured)
        XCTAssertTrue(result.events.allSatisfy { event in
            [.stage, .candidatePatch, .evidenceReplaced, .complete, .ended].contains(event.kind)
        })
        XCTAssertFalse(result.events.contains { $0.kind == .evidenceFrozen })
        XCTAssertFalse(result.events.contains { $0.kind == .verifiedUnit })
        let consumer = replay(result, protocolVersion: .h1)
        XCTAssertEqual(consumer.terminalReason, "success")
        XCTAssertEqual(consumer.displayedText, Fixture.main)
        XCTAssertEqual(consumer.retryableView?.revision, 1)

        let rejectedModel = ScriptedModel(replies: [ModelReply(rawText: raw)])
        let rejectedPolicy = ClosurePolicyPort(
            verify: { _, _, _ in .rejected(.conflict, "conflict") }
        )
        let rejectedResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: rejectedModel, policy: rejectedPolicy)
        )
        XCTAssertEqual(rejectedResult.endReason, .conflict)
        XCTAssertNil(rejectedResult.complete)
    }

    func testH2HostStructuredRefinedPointPublishesCompleteOnlyWithoutVerifiedUnit() async throws {
        let refinedPoint = "星港图书馆因通风系统验收而推迟开放。"
        let raw = "{\"points\":[{\"text\":\(Fixture.jsonString(.string(refinedPoint))),\"evidence\":[{\"index\":1,\"quote\":\(Fixture.jsonString(.string(Fixture.main)))}]}],\"conflicts\":[]}"
        let structured = try StrictJSON.parse(raw)
        let policy = ClosurePolicyPort(
            verify: { answer, view, _ in
                guard case .structured(let payload) = answer.kind,
                      view.span(forRef: "S1.1")?.text == Fixture.main else {
                    return .rejected(.unsupported, "bad_structured")
                }
                return .accepted(
                    VerifiedAnswer(
                        units: [VerifiedUnit(ref: "S1.1", text: Fixture.main)],
                        structured: payload
                    )
                )
            }
        )
        let request = makeRequest(
            mode: .answerOnly,
            capabilities: Fixture.caps(answerOnly: true, canSealUnits: true),
            evidence: .snapshot(try makeSnapshot()),
            answerFormat: .hostStructured
        )
        let result = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(
                model: ScriptedModel(replies: [ModelReply(rawText: raw)]),
                policy: policy
            )
        )
        XCTAssertEqual(result.endReason, .success)
        XCTAssertEqual(result.complete?.units, [VerifiedUnit(ref: "S1.1", text: Fixture.main)])
        XCTAssertEqual(result.complete?.answer, structured)
        XCTAssertEqual(
            result.complete?.answer?["points"]?.arrayValue?.first?["text"]?.stringValue,
            refinedPoint
        )
        XCTAssertFalse(result.events.contains { $0.kind == .verifiedUnit })
        let consumer = replay(result)
        XCTAssertEqual(consumer.terminalReason, "success")
        XCTAssertEqual(consumer.displayedText, Fixture.main)
        XCTAssertEqual(consumer.retryableView?.revision, 1)

        // A refined point text is not an exact citation span; it must not be
        // smuggled into units as if it were an original visible quote.
        let misalignedPolicy = ClosurePolicyPort(
            verify: { _, _, _ in
                .accepted(
                    VerifiedAnswer(
                        units: [VerifiedUnit(ref: "S1.1", text: refinedPoint)],
                        structured: structured
                    )
                )
            }
        )
        let misaligned = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(
                model: ScriptedModel(replies: [ModelReply(rawText: raw)]),
                policy: misalignedPolicy
            )
        )
        XCTAssertEqual(misaligned.endReason, .unsupported)
        XCTAssertNil(misaligned.complete)
    }

    func testModelErrorsIncompleteRepliesAndUnredeemedPermitsStayCharged() async throws {
        let request = makeRequest(
            mode: .answerOnly,
            capabilities: Fixture.caps(answerOnly: true),
            evidence: .snapshot(try makeSnapshot())
        )
        let errorModel = ScriptedModel(replies: [ModelReply(rawText: "", errorCode: "quota")])
        let errorResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: errorModel)
        )
        XCTAssertEqual(errorResult.endReason, .modelError)
        if case .ended(let ended)? = errorResult.terminalEvent?.payload {
            XCTAssertEqual(ended.detail, "quota")
        } else {
            XCTFail("model error must emit an ended event")
        }
        XCTAssertEqual(errorResult.usage.models, 1)
        XCTAssertNil(errorResult.complete)

        for stale in [ModelReply(rawText: Fixture.main, isCurrent: false), ModelReply(rawText: Fixture.main, isComplete: false)] {
            let model = ScriptedModel(replies: [stale, Fixture.answer(Fixture.main)])
            let result = try await AICoreSearch.collect(
                request: request,
                ports: makePorts(model: model)
            )
            XCTAssertEqual(result.endReason, .interrupted)
            XCTAssertEqual(result.usage.models, 1)
            XCTAssertEqual(model.callCount, 1)
            XCTAssertNil(result.complete)
        }

        let throwing = ScriptedModel(steps: [
            ScriptedModel.Step(reply: Fixture.answer(Fixture.main), failAfterRedeem: true)
        ])
        let throwingResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: throwing)
        )
        XCTAssertEqual(throwingResult.endReason, .modelError)
        XCTAssertEqual(throwingResult.usage.models, 1)
        XCTAssertNil(throwingResult.complete)

        let unredeemed = ScriptedModel(steps: [
            ScriptedModel.Step(reply: Fixture.answer(Fixture.main), redeem: false)
        ])
        let unredeemedResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: unredeemed)
        )
        XCTAssertEqual(unredeemedResult.endReason, .protocolViolation)
        XCTAssertEqual(unredeemedResult.usage.models, 0)
        XCTAssertNil(unredeemedResult.complete)
    }

    func testH2RedeemedModelErrorFreezesOriginalWindowOnceBeforeEnded() async throws {
        let request = makeRequest(
            mode: .answerOnly,
            capabilities: Fixture.caps(answerOnly: true),
            evidence: .snapshot(try makeSnapshot())
        )
        let throwing = ScriptedModel(steps: [
            ScriptedModel.Step(reply: Fixture.answer(Fixture.main), failAfterRedeem: true)
        ])
        let thrown = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: throwing)
        )
        XCTAssertEqual(thrown.endReason, .modelError)
        XCTAssertEqual(thrown.usage.models, 1)
        XCTAssertNil(thrown.complete)
        let thrownFrozen = thrown.events.filter { $0.kind == .evidenceFrozen }
        XCTAssertEqual(thrownFrozen.count, 1)
        XCTAssertEqual(thrownFrozen.first?.revision, 1)
        XCTAssertEqual(thrown.events.suffix(2).map(\.kind), [.evidenceFrozen, .ended])
        XCTAssertEqual(thrown.events.last?.kind, .ended)
        let thrownReplaced = try XCTUnwrap(thrown.events.first { $0.kind == .evidenceReplaced })
        XCTAssertEqual(thrownFrozen.first?.revision, thrownReplaced.revision)
        let thrownReplay = replay(thrown)
        XCTAssertEqual(thrownReplay.terminalReason, "modelError")
        XCTAssertNil(thrownReplay.retryableView)

        let errorReply = ScriptedModel(replies: [ModelReply(rawText: "", errorCode: "quota")])
        let replied = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: errorReply)
        )
        XCTAssertEqual(replied.endReason, .modelError)
        XCTAssertEqual(replied.usage.models, 1)
        XCTAssertNil(replied.complete)
        let repliedFrozen = replied.events.filter { $0.kind == .evidenceFrozen }
        XCTAssertEqual(repliedFrozen.count, 1)
        XCTAssertEqual(replied.events.suffix(2).map(\.kind), [.evidenceFrozen, .ended])
        XCTAssertEqual(repliedFrozen.first?.revision, 1)
        XCTAssertNil(replay(replied).retryableView)

        // A later-turn failure reuses the already emitted freeze instead of duplicating it.
        let snapshot = try makeSnapshot(
            reserved: [EvidenceSpan(ref: "S1.2", sourceIndex: 1, text: Fixture.extra)]
        )
        let toolRequest = makeRequest(
            mode: .jsonBatch,
            capabilities: Fixture.caps(jsonBatch: true),
            evidence: .snapshot(snapshot)
        )
        let toolThenError = ScriptedModel(replies: [
            Fixture.tools([(id: "x1", op: "quote", ref: "S1.2")]),
            ModelReply(rawText: "", errorCode: "quota")
        ])
        let toolResult = try await AICoreSearch.collect(
            request: toolRequest,
            ports: makePorts(model: toolThenError)
        )
        XCTAssertEqual(toolResult.endReason, .modelError)
        let toolFrozen = toolResult.events.filter { $0.kind == .evidenceFrozen }
        XCTAssertEqual(toolFrozen.count, 1)
        XCTAssertEqual(toolFrozen.first?.revision, 2)
        let toolFrozenIndex = try XCTUnwrap(toolResult.events.firstIndex { $0.kind == .evidenceFrozen })
        let toolEndedIndex = try XCTUnwrap(toolResult.events.firstIndex { $0.kind == .ended })
        XCTAssertLessThan(toolFrozenIndex, toolEndedIndex)
        XCTAssertEqual(toolResult.events.last?.kind, .ended)

        // H1 keeps its final-answer-only bridge and never emits evidenceFrozen.
        let h1Request = makeRequest(
            mode: .answerOnly,
            capabilities: Fixture.caps(answerOnly: true),
            protocolVersion: .h1,
            evidence: .snapshot(try makeSnapshot())
        )
        let h1Thrown = try await AICoreSearch.collect(
            request: h1Request,
            ports: makePorts(model: ScriptedModel(steps: [
                ScriptedModel.Step(reply: Fixture.answer(Fixture.main), failAfterRedeem: true)
            ]))
        )
        XCTAssertEqual(h1Thrown.endReason, .modelError)
        XCTAssertFalse(h1Thrown.events.contains { $0.kind == .evidenceFrozen })
        let h1Reply = try await AICoreSearch.collect(
            request: h1Request,
            ports: makePorts(model: ScriptedModel(replies: [ModelReply(rawText: "", errorCode: "quota")]))
        )
        XCTAssertEqual(h1Reply.endReason, .modelError)
        XCTAssertFalse(h1Reply.events.contains { $0.kind == .evidenceFrozen })
    }

    func testH2FailureFreezeRefusesUnredeemedStaleTimedOutFailedAndUnauthorizedRuns() async throws {
        let request = makeRequest(
            mode: .answerOnly,
            capabilities: Fixture.caps(answerOnly: true),
            evidence: .snapshot(try makeSnapshot())
        )

        let unredeemedThrow = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: ScriptedModel(steps: [
                ScriptedModel.Step(
                    reply: Fixture.answer(Fixture.main),
                    redeem: false,
                    failAfterRedeem: true
                )
            ]))
        )
        XCTAssertEqual(unredeemedThrow.endReason, .interrupted)
        XCTAssertFalse(unredeemedThrow.events.contains { $0.kind == .evidenceFrozen })

        let unredeemedReply = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: ScriptedModel(steps: [
                ScriptedModel.Step(reply: Fixture.answer(Fixture.main), redeem: false)
            ]))
        )
        XCTAssertEqual(unredeemedReply.endReason, .protocolViolation)
        XCTAssertFalse(unredeemedReply.events.contains { $0.kind == .evidenceFrozen })

        for stale in [
            ModelReply(rawText: "", isCurrent: false, errorCode: "quota"),
            ModelReply(rawText: "", isComplete: false, errorCode: "quota")
        ] {
            let staleResult = try await AICoreSearch.collect(
                request: request,
                ports: makePorts(model: ScriptedModel(replies: [stale]))
            )
            XCTAssertEqual(staleResult.endReason, .modelError)
            XCTAssertFalse(staleResult.events.contains { $0.kind == .evidenceFrozen })
        }

        let timeoutClock = ManualClock()
        let timeoutModel = ScriptedModel(
            steps: [ScriptedModel.Step(
                reply: Fixture.answer(Fixture.main),
                delay: 16.0,
                failAfterRedeem: true
            )],
            clock: timeoutClock
        )
        let timedOut = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: timeoutModel, clock: timeoutClock)
        )
        XCTAssertEqual(timedOut.endReason, .timeout)
        XCTAssertFalse(timedOut.events.contains { $0.kind == .evidenceFrozen })

        let protocolModel = ScriptedModel(replies: [
            ModelReply(rawText: #"{"kind":"tools","ops":[]}"#)
        ])
        let protocolResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: protocolModel)
        )
        XCTAssertEqual(protocolResult.endReason, .protocolViolation)
        XCTAssertFalse(protocolResult.events.contains { $0.kind == .evidenceFrozen })

        let authCalls = Counter()
        let revokedPolicy = ClosurePolicyPort(
            allows: { boundary, _ in
                if boundary == .start { return true }
                if boundary == .modelDispatch, authCalls.count == 0 {
                    authCalls.increment()
                    return true
                }
                return false
            },
            verify: { _, _, _ in .rejected(.unsupported, "unused") }
        )
        let revoked = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(
                model: ScriptedModel(steps: [
                    ScriptedModel.Step(reply: Fixture.answer(Fixture.main), failAfterRedeem: true)
                ]),
                policy: revokedPolicy
            )
        )
        XCTAssertEqual(revoked.endReason, .modelError)
        XCTAssertFalse(revoked.events.contains { $0.kind == .evidenceFrozen })
        XCTAssertNil(revoked.complete)
    }

    func testStrictStreamingPathOnlyPublishesAfterTerminalFrame() async throws {
        let raw = Fixture.answer(Fixture.main).rawText
        let characters = Array(raw)
        let firstPart = String(characters[0..<(characters.count / 2)])
        let secondPart = String(characters[(characters.count / 2)...])
        let sse = ": ping\r\n"
            + "data: " + JSONValue.object(["delta": .string(firstPart)]).compactJSONString() + "\r\n\r\n"
            + "data: " + JSONValue.object(["delta": .string(secondPart)]).compactJSONString() + "\n\n"
            + "data: {\"finish\":\"stop\"}\n\n"
            + "data: [DONE]\n\n"
        let request = makeRequest(
            mode: .answerOnly,
            capabilities: Fixture.caps(answerOnly: true, canStreamText: true),
            evidence: .snapshot(try makeSnapshot()),
            transportPreference: .sseText
        )
        let model = ScriptedModel(replies: [])
        let stream = ClosureStreamingPort { _, permit in
            AsyncThrowingStream<Data, Error> { continuation in
                do {
                    try permit.redeem()
                    _ = continuation.yield(Data(sse.utf8))
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
        }
        let result = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: model, streaming: stream)
        )
        XCTAssertEqual(result.endReason, .success)
        XCTAssertEqual(result.usage.models, 1)
        XCTAssertEqual(result.units.first?.text, Fixture.main)
        XCTAssertEqual(model.callCount, 0)
        XCTAssertTrue(result.events.allSatisfy { event in
            switch event.payload {
            case .stage, .evidenceReplaced, .evidenceFrozen, .verifiedUnit, .complete, .ended:
                return true
            default:
                return false
            }
        })
        XCTAssertEqual(replay(result).terminalReason, "success")

        let truncatedSSE = String(sse.dropLast("data: [DONE]\n\n".count))
        let badStream = ClosureStreamingPort { _, permit in
            AsyncThrowingStream<Data, Error> { continuation in
                do {
                    try permit.redeem()
                    _ = continuation.yield(Data(truncatedSSE.utf8))
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
        }
        let badModel = ScriptedModel(replies: [])
        let badResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: badModel, streaming: badStream)
        )
        XCTAssertEqual(badResult.endReason, .protocolViolation)
        XCTAssertEqual(badResult.usage.models, 1)
        XCTAssertNil(badResult.complete)

        // Native batch cannot silently use a text-stream proof.
        let nativeCaps = Fixture.caps(
            answerOnly: false,
            jsonBatch: false,
            nativeBatch: true,
            canStreamText: true
        )
        let nativeStreamRequest = makeRequest(
            mode: .nativeBatch,
            capabilities: nativeCaps,
            evidence: .snapshot(try makeSnapshot()),
            transportPreference: .sseText
        )
        let nativeStreamResult = try await AICoreSearch.collect(
            request: nativeStreamRequest,
            ports: makePorts(model: ScriptedModel(replies: []), streaming: stream)
        )
        XCTAssertEqual(nativeStreamResult.endReason, .listOnly)
        XCTAssertEqual(nativeStreamResult.usage.models, 0)
    }

    func testAutomaticRetrievalAdmitsPagesAndRespectsListOnly() async throws {
        let plan = RetrievalPlan(variants: [
            RetrievalVariant(id: "v1", query: Fixture.topic, providers: ["fake-provider"])
        ])
        let candidates = [
            SearchCandidate(
                id: "C7",
                title: "星港图书馆推迟开放",
                snippet: "通风系统仍在验收。",
                url: "https://news.example/c7"
            )
        ]
        let retrieval = ScriptedRetrieval(
            search: { _, permit in
                try permit.redeem()
                return CandidateBatch(candidates)
            },
            read: { id, permit in
                try permit.redeem()
                return PageResult(
                    candidateID: id,
                    source: Fixture.source1,
                    text: Fixture.main + Fixture.extra
                )
            }
        )
        let model = ScriptedModel(replies: [Fixture.answer(Fixture.main)])
        let request = makeRequest(
            mode: .answerOnly,
            capabilities: Fixture.caps(answerOnly: true),
            evidence: .automatic(plan)
        )
        let result = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: model, retrieval: retrieval)
        )
        XCTAssertEqual(result.endReason, .success)
        XCTAssertEqual(result.usage.searches, 1)
        XCTAssertEqual(result.usage.reads, 1)
        XCTAssertEqual(result.usage.successfulPages, 1)
        XCTAssertEqual(result.usage.models, 1)
        XCTAssertEqual(result.usage.variants, 1)
        XCTAssertEqual(result.usage.candidates, 1)
        XCTAssertEqual(result.usage.dailyDispatches, 1)
        XCTAssertEqual(retrieval.searchedSlots.map(\.id), ["v1.1"])
        XCTAssertEqual(retrieval.readCandidateIDs, ["C7"])
        let candidateEvent = try XCTUnwrap(result.events.first { $0.kind == .candidatePatch })
        let evidenceEvent = try XCTUnwrap(result.events.first { $0.kind == .evidenceReplaced })
        XCTAssertLessThan(candidateEvent.seq, evidenceEvent.seq)
        XCTAssertEqual(candidateEvent.revision, 0)
        XCTAssertEqual(evidenceEvent.revision, 1)
        XCTAssertEqual(replay(result).terminalReason, "success")

        let listRetrieval = ScriptedRetrieval(
            search: { _, permit in
                try permit.redeem()
                return CandidateBatch(candidates)
            },
            read: { _, _ in
                XCTFail("listOnly must not read pages")
                return PageResult(candidateID: "C7", source: Fixture.source1, text: Fixture.main)
            }
        )
        let listModel = ScriptedModel(replies: [])
        let listRequest = makeRequest(
            mode: .listOnly,
            capabilities: Fixture.caps(listOnly: true),
            evidence: .automatic(plan)
        )
        let listResult = try await AICoreSearch.collect(
            request: listRequest,
            ports: makePorts(model: listModel, retrieval: listRetrieval)
        )
        XCTAssertEqual(listResult.endReason, .listOnly)
        XCTAssertEqual(listResult.usage.searches, 1)
        XCTAssertEqual(listResult.usage.reads, 0)
        XCTAssertEqual(listResult.usage.models, 0)
        XCTAssertEqual(listResult.usage.variants, 1)
        XCTAssertEqual(listResult.usage.candidates, 1)
        XCTAssertEqual(listModel.callCount, 0)
        XCTAssertTrue(listRetrieval.readCandidateIDs.isEmpty)

        let emptyRetrieval = ScriptedRetrieval(search: { _, permit in
            try permit.redeem()
            return CandidateBatch([])
        })
        let emptyResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: ScriptedModel(replies: []), retrieval: emptyRetrieval)
        )
        XCTAssertEqual(emptyResult.endReason, .noEvidence)
        XCTAssertEqual(emptyResult.usage.searches, 1)
        XCTAssertEqual(emptyResult.usage.reads, 0)
        XCTAssertEqual(emptyResult.usage.candidates, 0)
        XCTAssertEqual(emptyResult.usage.models, 0)
        XCTAssertEqual(emptyResult.events.map(\.kind), [.stage, .ended])

        let failingRetrieval = ScriptedRetrieval(search: { _, permit in
            try permit.redeem()
            throw NSError(domain: "ScriptedRetrieval", code: 3)
        })
        let failingResult = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: ScriptedModel(replies: []), retrieval: failingRetrieval)
        )
        XCTAssertEqual(failingResult.endReason, .noEvidence)
        XCTAssertEqual(failingResult.usage.searches, 1)
        XCTAssertEqual(failingResult.usage.models, 0)
        XCTAssertNil(failingResult.complete)
    }

    func testEvidenceWindowCountsCharactersNotUTF8Bytes() async throws {
        let clocks = ManualClock()
        let passingSnapshot = try makeSnapshot()
        let passingRequest = makeRequest(
            mode: .answerOnly,
            capabilities: Fixture.caps(answerOnly: true),
            evidence: .snapshot(passingSnapshot),
            budgets: SearchBudgets(
                maxVisibleCharactersPerPage: 30,
                maxDistinctVisibleCharacters: 30
            )
        )
        XCTAssertLessThanOrEqual(Fixture.main.count, 30)
        XCTAssertGreaterThan(Fixture.main.utf8.count, 30)
        let passing = try await AICoreSearch.collect(
            request: passingRequest,
            ports: makePorts(
                model: ScriptedModel(replies: [Fixture.answer(Fixture.main)]),
                clock: clocks
            )
        )
        XCTAssertEqual(passing.endReason, .success)

        let failingRequest = makeRequest(
            mode: .answerOnly,
            capabilities: Fixture.caps(answerOnly: true),
            evidence: .snapshot(passingSnapshot),
            budgets: SearchBudgets(
                maxVisibleCharactersPerPage: 10,
                maxDistinctVisibleCharacters: 10
            )
        )
        let failing = try await AICoreSearch.collect(
            request: failingRequest,
            ports: makePorts(model: ScriptedModel(replies: [Fixture.answer(Fixture.main)]))
        )
        XCTAssertEqual(failing.endReason, .evidenceBudgetExceeded)
        XCTAssertEqual(failing.usage.models, 0)
        XCTAssertNil(failing.complete)
    }
}
