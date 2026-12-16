import XCTest
@testable import AICoreSearch

private let sampleUsage = RunUsage(
    searches: 3,
    reads: 3,
    successfulPages: 2,
    models: 2,
    tools: 1,
    variants: 2,
    candidates: 7,
    dailyDispatches: 3
)

private let sevenFrameCandidate = SearchCandidate(
    id: "C7",
    title: "星港图书馆推迟开放",
    snippet: "馆内通风系统仍在验收。",
    url: "https://news.example/library-ventilation"
)

private func makeEvent(
    version: Int = 2,
    runID: String = Fixture.runID,
    seq: Int,
    revision: Int,
    payload: SearchEventPayload
) -> SearchEvent {
    SearchEvent(version: version, runID: runID, seq: seq, revision: revision, payload: payload)
}

private func makeV1() throws -> EvidenceView {
    try makeView(
        revision: 1,
        spans: [EvidenceSpan(ref: "S1.1", sourceIndex: 1, text: Fixture.main)],
        sources: [Fixture.source1]
    )
}

private func makeV2() throws -> EvidenceView {
    try makeView(
        revision: 2,
        spans: [
            EvidenceSpan(ref: "S1.1", sourceIndex: 1, text: Fixture.main),
            EvidenceSpan(ref: "S2.1", sourceIndex: 2, text: Fixture.extra)
        ],
        sources: [Fixture.source1, Fixture.source2]
    )
}

private func h2TrajectoryEvents() throws -> [SearchEvent] {
    let v1 = try makeV1()
    let v2 = try makeV2()
    return [
        makeEvent(seq: 1, revision: 1, payload: .evidenceReplaced(EvidenceReplacedPayload(view: v1))),
        makeEvent(seq: 2, revision: 1, payload: .candidatePatch(CandidatePatchPayload(candidates: [sevenFrameCandidate]))),
        makeEvent(seq: 3, revision: 2, payload: .evidenceReplaced(EvidenceReplacedPayload(view: v2))),
        makeEvent(seq: 4, revision: 2, payload: .evidenceFrozen(EvidenceFrozenPayload())),
        makeEvent(seq: 5, revision: 2, payload: .verifiedUnit(VerifiedUnitPayload(ref: "S2.1", text: Fixture.extra))),
        makeEvent(
            seq: 6,
            revision: 2,
            payload: .complete(
                CompletePayload(units: [VerifiedUnit(ref: "S2.1", text: Fixture.extra)])
            )
        ),
        makeEvent(
            seq: 7,
            revision: 2,
            payload: .ended(EndedPayload(reason: .success, usage: sampleUsage))
        )
    ]
}

private func h1TrajectoryEvents() throws -> [SearchEvent] {
    let v1 = try makeV1()
    let pointsPayload = try StrictJSON.parse(
        #"{"points":[{"text":"星港图书馆将推迟开放，因为馆内通风系统仍在验收。","evidence":[{"index":1,"quote":"星港图书馆将推迟开放，因为馆内通风系统仍在验收。"}]}],"conflicts":[]}"#
    )
    return [
        makeEvent(version: 1, seq: 1, revision: 0, payload: .stage(StagePayload(stage: .checking))),
        makeEvent(version: 1, seq: 2, revision: 0, payload: .candidatePatch(CandidatePatchPayload(candidates: [sevenFrameCandidate]))),
        makeEvent(version: 1, seq: 3, revision: 1, payload: .evidenceReplaced(EvidenceReplacedPayload(view: v1))),
        makeEvent(
            version: 1,
            seq: 4,
            revision: 1,
            payload: .complete(
                CompletePayload(
                    units: [VerifiedUnit(ref: "S1.1", text: Fixture.main)],
                    answer: pointsPayload
                )
            )
        ),
        makeEvent(
            version: 1,
            seq: 5,
            revision: 1,
            payload: .ended(EndedPayload(reason: .success, usage: sampleUsage))
        )
    ]
}

private func startConsumer(
    protocolVersion: EventProtocolVersion = .h2,
    budgets: SearchBudgets = .default,
    epoch: Int = 7
) -> SearchDeliveryConsumer {
    let consumer = SearchDeliveryConsumer(protocolVersion: protocolVersion)
    consumer.start(runID: Fixture.runID, authorizationEpoch: epoch, budgets: budgets)
    return consumer
}

@discardableResult
private func feed(
    _ events: [SearchEvent],
    into consumer: SearchDeliveryConsumer,
    epoch: Int = 7
) -> DeliveryReceipt {
    var receipt = DeliveryReceipt.ignored
    for event in events {
        receipt = consumer.receive(event, authorizationEpoch: epoch)
    }
    return receipt
}

final class FixtureConsumerTests: XCTestCase {
    func testH2SevenFrameTrajectoryAndStrictRoundtrip() throws {
        let events = try h2TrajectoryEvents()
        let consumer = startConsumer()
        for (index, event) in events.enumerated() {
            let encoded = try event.encodedJSON()
            let decoded = try SearchEvent.decodeStrict(from: encoded)
            XCTAssertEqual(decoded, event)
            XCTAssertEqual(
                consumer.receive(event, authorizationEpoch: 7),
                index == events.count - 1 ? .ended : .applied
            )
        }
        let ended = events.last
        XCTAssertEqual(ended?.kind, .ended)
        if case .ended(let endedPayload)? = ended?.payload {
            XCTAssertEqual(endedPayload, EndedPayload(reason: .success, usage: sampleUsage))
        } else {
            XCTFail("last event must be ended")
        }
        // The last receipt was applied; ended returns .ended when fed alone.
        let consumer2 = startConsumer()
        for event in events.dropLast() {
            XCTAssertNotEqual(consumer2.receive(event, authorizationEpoch: 7), .protocolViolation)
        }
        XCTAssertEqual(consumer2.receive(try XCTUnwrap(ended), authorizationEpoch: 7), .ended)
        XCTAssertEqual(consumer2.terminalReason, "success")
        XCTAssertEqual(consumer2.displayedText, Fixture.extra)
        XCTAssertEqual(consumer2.verifiedUnits, [VerifiedUnit(ref: "S2.1", text: Fixture.extra)])
        XCTAssertEqual(consumer2.retryableView?.revision, 2)
        XCTAssertEqual(consumer2.retryableView?.span(forRef: "S2.1")?.text, Fixture.extra)
        XCTAssertEqual(consumer2.usage, sampleUsage)
        XCTAssertEqual(consumer2.droppedEventCount, 0)

        let encoded = try events[3].encodedJSON()
        let text = String(decoding: encoded, as: UTF8.self)
        XCTAssertTrue(text.contains("\"kind\":\"evidenceFrozen\""))
        XCTAssertTrue(text.contains("\"payload\":{}"))
    }

    func testH1BridgeSnapshotAndCompleteWithLegacyPointsConflicts() throws {
        let events = try h1TrajectoryEvents()
        let consumer = startConsumer(protocolVersion: .h1)
        for event in events {
            let decoded = try SearchEvent.decodeStrict(from: try event.encodedJSON())
            XCTAssertEqual(decoded, event)
            _ = consumer.receive(event, authorizationEpoch: 7)
        }
        XCTAssertEqual(consumer.terminalReason, "success")
        XCTAssertEqual(consumer.displayedText, Fixture.main)
        XCTAssertEqual(consumer.retryableView?.revision, 1)
        XCTAssertEqual(consumer.retryableView?.span(forRef: "S1.1")?.text, Fixture.main)
        XCTAssertEqual(consumer.usage, sampleUsage)

        // H1 rejects H2-only control events fail-closed.
        let h1WithFreeze = startConsumer(protocolVersion: .h1)
        let freeze = makeEvent(
            version: 1,
            seq: 1,
            revision: 1,
            payload: .evidenceFrozen(EvidenceFrozenPayload())
        )
        XCTAssertEqual(h1WithFreeze.receive(freeze, authorizationEpoch: 7), .protocolViolation)
        XCTAssertEqual(h1WithFreeze.terminalReason, "protocol")
        XCTAssertEqual(h1WithFreeze.endDetail, "event.unknownKind")

        let h1WithUnit = startConsumer(protocolVersion: .h1)
        let unit = makeEvent(
            version: 1,
            seq: 1,
            revision: 1,
            payload: .verifiedUnit(VerifiedUnitPayload(ref: "S1.1", text: Fixture.main))
        )
        XCTAssertEqual(h1WithUnit.receive(unit, authorizationEpoch: 7), .protocolViolation)
        XCTAssertEqual(h1WithUnit.endDetail, "event.unknownKind")

        // A revision-2 replacement is not accepted by the one-snapshot bridge.
        // Feed the full legal H1 prefix first, then the incompatible next seq.
        let secondEvidenceConsumer = startConsumer(protocolVersion: .h1)
        for index in 0..<3 {
            XCTAssertEqual(
                secondEvidenceConsumer.receive(events[index], authorizationEpoch: 7),
                .applied
            )
        }
        let secondV2 = makeEvent(
            version: 1,
            seq: 4,
            revision: 2,
            payload: .evidenceReplaced(EvidenceReplacedPayload(view: try makeV2()))
        )
        XCTAssertEqual(secondEvidenceConsumer.receive(secondV2, authorizationEpoch: 7), .protocolViolation)
        XCTAssertEqual(secondEvidenceConsumer.endDetail, "evidence.revision")
        XCTAssertEqual(secondEvidenceConsumer.displayedText, "")
        XCTAssertNil(secondEvidenceConsumer.retryableView)

        let beforeEvidence = startConsumer(protocolVersion: .h1)
        let complete = makeEvent(
            version: 1,
            seq: 1,
            revision: 0,
            payload: .complete(
                CompletePayload(units: [VerifiedUnit(ref: "S1.1", text: Fixture.main)])
            )
        )
        XCTAssertEqual(beforeEvidence.receive(complete, authorizationEpoch: 7), .protocolViolation)
        XCTAssertEqual(beforeEvidence.endDetail, "publish.beforeEvidence")

        let successWithoutComplete = startConsumer(protocolVersion: .h1)
        for index in 0..<3 {
            XCTAssertEqual(
                successWithoutComplete.receive(events[index], authorizationEpoch: 7),
                .applied
            )
        }
        let ended = makeEvent(
            version: 1,
            seq: 4,
            revision: 1,
            payload: .ended(EndedPayload(reason: .success, usage: sampleUsage))
        )
        XCTAssertEqual(successWithoutComplete.receive(ended, authorizationEpoch: 7), .protocolViolation)
        XCTAssertEqual(successWithoutComplete.endDetail, "ended.successWithoutComplete")
        XCTAssertEqual(successWithoutComplete.terminalReason, "protocol")
    }

    func testH2SequenceVersionRunAndSourceNegatives() throws {
        let v1 = try makeV1()

        let gap = startConsumer()
        _ = gap.receive(makeEvent(seq: 1, revision: 1, payload: .evidenceReplaced(EvidenceReplacedPayload(view: v1))), authorizationEpoch: 7)
        let gapReceipt = gap.receive(makeEvent(seq: 3, revision: 1, payload: .evidenceFrozen(EvidenceFrozenPayload())), authorizationEpoch: 7)
        XCTAssertEqual(gapReceipt, .protocolViolation)
        XCTAssertEqual(gap.terminalReason, "protocol")
        XCTAssertEqual(gap.endDetail, "event.seq.gap")

        let conflict = startConsumer()
        _ = conflict.receive(makeEvent(seq: 1, revision: 1, payload: .evidenceReplaced(EvidenceReplacedPayload(view: v1))), authorizationEpoch: 7)
        let c7 = CandidatePatchPayload(candidates: [sevenFrameCandidate])
        let c8 = CandidatePatchPayload(candidates: [
            SearchCandidate(id: "C8", title: "星港图书馆夜间开放", snippet: "夜间自习室需预约。", url: "https://news.example/library-night")
        ])
        _ = conflict.receive(makeEvent(seq: 2, revision: 1, payload: .candidatePatch(c7)), authorizationEpoch: 7)
        XCTAssertEqual(
            conflict.receive(makeEvent(seq: 2, revision: 1, payload: .candidatePatch(c8)), authorizationEpoch: 7),
            .protocolViolation
        )
        XCTAssertEqual(conflict.endDetail, "event.seq.conflict")

        let duplicate = startConsumer(protocolVersion: .h2)
        let v1Event = makeEvent(seq: 1, revision: 1, payload: .evidenceReplaced(EvidenceReplacedPayload(view: v1)))
        XCTAssertEqual(duplicate.receive(v1Event, authorizationEpoch: 7), .applied)
        XCTAssertEqual(duplicate.receive(v1Event, authorizationEpoch: 7), .duplicate)
        XCTAssertEqual(duplicate.droppedEventCount, 1)
        for event in try h2TrajectoryEvents().dropFirst() {
            _ = duplicate.receive(event, authorizationEpoch: 7)
        }
        XCTAssertEqual(duplicate.terminalReason, "success")
        XCTAssertEqual(duplicate.displayedText, Fixture.extra)

        let crossRun = startConsumer()
        _ = crossRun.receive(v1Event, authorizationEpoch: 7)
        let foreign = makeEvent(
            runID: "run-fixture-other",
            seq: 2,
            revision: 1,
            payload: .evidenceFrozen(EvidenceFrozenPayload())
        )
        XCTAssertEqual(crossRun.receive(foreign, authorizationEpoch: 7), .protocolViolation)
        XCTAssertEqual(crossRun.endDetail, "event.runID")
        XCTAssertEqual(crossRun.displayedText, "")
        XCTAssertNil(crossRun.retryableView)

        let stale = startConsumer()
        let oldRun = makeEvent(
            runID: "old-run",
            seq: 9,
            revision: 1,
            payload: .evidenceFrozen(EvidenceFrozenPayload())
        )
        XCTAssertEqual(stale.receive(oldRun, authorizationEpoch: 7), .ignored)
        XCTAssertEqual(stale.droppedEventCount, 1)
        XCTAssertNil(stale.terminalReason)

        let foreignEpoch = startConsumer()
        XCTAssertEqual(foreignEpoch.receive(v1Event, authorizationEpoch: 6), .ignored)
        XCTAssertEqual(foreignEpoch.receive(v1Event, authorizationEpoch: 7), .applied)
        XCTAssertNil(foreignEpoch.terminalReason)

        let wrongVersion = startConsumer()
        let versionOneStage = makeEvent(
            version: 1,
            seq: 1,
            revision: 0,
            payload: .stage(StagePayload(stage: .checking))
        )
        XCTAssertEqual(wrongVersion.receive(versionOneStage, authorizationEpoch: 7), .protocolViolation)
        XCTAssertEqual(wrongVersion.endDetail, "event.version.unsupported")

        let mutation = startConsumer()
        _ = mutation.receive(v1Event, authorizationEpoch: 7)
        let mutatedV2 = try makeView(
            revision: 2,
            spans: [
                EvidenceSpan(ref: "S1.1", sourceIndex: 1, text: Fixture.main + "改写"),
                EvidenceSpan(ref: "S2.1", sourceIndex: 2, text: Fixture.extra)
            ],
            sources: [Fixture.source1, Fixture.source2]
        )
        let mutationReceipt = mutation.receive(
            makeEvent(seq: 2, revision: 2, payload: .evidenceReplaced(EvidenceReplacedPayload(view: mutatedV2))),
            authorizationEpoch: 7
        )
        XCTAssertEqual(mutationReceipt, .protocolViolation)
        XCTAssertEqual(mutation.endDetail, "evidence.mutation")
        XCTAssertEqual(mutation.displayedText, "")
        XCTAssertNil(mutation.retryableView)

        let sourceChange = startConsumer()
        _ = sourceChange.receive(v1Event, authorizationEpoch: 7)
        let changedSource = SourceReference(
            index: 1,
            id: "S1",
            title: "被换掉的来源",
            url: "https://news.example/library-ventilation"
        )
        let changedSourceV2 = try makeView(
            revision: 2,
            spans: [
                EvidenceSpan(ref: "S1.1", sourceIndex: 1, text: Fixture.main),
                EvidenceSpan(ref: "S2.1", sourceIndex: 2, text: Fixture.extra)
            ],
            sources: [changedSource, Fixture.source2]
        )
        XCTAssertEqual(
            sourceChange.receive(
                makeEvent(seq: 2, revision: 2, payload: .evidenceReplaced(EvidenceReplacedPayload(view: changedSourceV2))),
                authorizationEpoch: 7
            ),
            .protocolViolation
        )
        XCTAssertEqual(sourceChange.endDetail, "evidence.mutation")

        XCTAssertThrowsError(
            try EvidenceView(
                revision: 1,
                spans: [EvidenceSpan(ref: "S2.1", sourceIndex: 2, text: Fixture.extra)],
                sources: [Fixture.source1]
            )
        )
        let missingSourceJSON = #"{"version":2,"runID":"run-fixture-001","seq":1,"revision":1,"kind":"evidenceReplaced","payload":{"view":{"revision":1,"spans":[{"ref":"S2.1","sourceIndex":2,"text":"星港图书馆将优先向已预约的读者开放夜间自习室。"}],"sources":[{"index":1,"id":"S1","title":"星港图书馆推迟开放"}]}}}"#
        XCTAssertThrowsError(try SearchEvent.decodeStrict(from: Data(missingSourceJSON.utf8)))
    }

    func testH2FreezePublishAndPrefixNegatives() throws {
        let v1 = try makeV1()
        let v2 = try makeV2()
        let v1Event = makeEvent(seq: 1, revision: 1, payload: .evidenceReplaced(EvidenceReplacedPayload(view: v1)))

        let freezeWithoutEvidence = startConsumer()
        _ = freezeWithoutEvidence.receive(
            makeEvent(seq: 1, revision: 0, payload: .stage(StagePayload(stage: .checking))),
            authorizationEpoch: 7
        )
        XCTAssertEqual(
            freezeWithoutEvidence.receive(
                makeEvent(seq: 2, revision: 1, payload: .evidenceFrozen(EvidenceFrozenPayload())),
                authorizationEpoch: 7
            ),
            .protocolViolation
        )
        XCTAssertEqual(freezeWithoutEvidence.endDetail, "evidence.empty")

        let freezeRevisionMismatch = startConsumer()
        _ = freezeRevisionMismatch.receive(v1Event, authorizationEpoch: 7)
        XCTAssertEqual(
            freezeRevisionMismatch.receive(
                makeEvent(seq: 2, revision: 1, payload: .evidenceFrozen(EvidenceFrozenPayload(revision: 2))),
                authorizationEpoch: 7
            ),
            .protocolViolation
        )
        XCTAssertEqual(freezeRevisionMismatch.endDetail, "event.revision")

        let verifiedBeforeFreeze = startConsumer()
        _ = verifiedBeforeFreeze.receive(v1Event, authorizationEpoch: 7)
        XCTAssertEqual(
            verifiedBeforeFreeze.receive(
                makeEvent(seq: 2, revision: 1, payload: .verifiedUnit(VerifiedUnitPayload(ref: "S1.1", text: Fixture.main))),
                authorizationEpoch: 7
            ),
            .protocolViolation
        )
        XCTAssertEqual(verifiedBeforeFreeze.endDetail, "publish.beforeFreeze")

        let completeBeforeFreeze = startConsumer()
        _ = completeBeforeFreeze.receive(v1Event, authorizationEpoch: 7)
        XCTAssertEqual(
            completeBeforeFreeze.receive(
                makeEvent(
                    seq: 2,
                    revision: 1,
                    payload: .complete(CompletePayload(units: [VerifiedUnit(ref: "S1.1", text: Fixture.main)]))
                ),
                authorizationEpoch: 7
            ),
            .protocolViolation
        )
        XCTAssertEqual(completeBeforeFreeze.endDetail, "publish.beforeFreeze")

        let frozen = startConsumer()
        _ = frozen.receive(v1Event, authorizationEpoch: 7)
        _ = frozen.receive(makeEvent(seq: 2, revision: 1, payload: .evidenceFrozen(EvidenceFrozenPayload())), authorizationEpoch: 7)
        let candidateAfterFreeze = frozen.receive(
            makeEvent(seq: 3, revision: 1, payload: .candidatePatch(CandidatePatchPayload(candidates: [sevenFrameCandidate]))),
            authorizationEpoch: 7
        )
        XCTAssertEqual(candidateAfterFreeze, .protocolViolation)
        XCTAssertEqual(frozen.endDetail, "candidate.frozen")
        XCTAssertEqual(frozen.displayedText, "")
        XCTAssertNil(frozen.retryableView)

        let evidenceAfterFreeze = startConsumer()
        _ = evidenceAfterFreeze.receive(v1Event, authorizationEpoch: 7)
        _ = evidenceAfterFreeze.receive(makeEvent(seq: 2, revision: 1, payload: .evidenceFrozen(EvidenceFrozenPayload())), authorizationEpoch: 7)
        XCTAssertEqual(
            evidenceAfterFreeze.receive(
                makeEvent(seq: 3, revision: 2, payload: .evidenceReplaced(EvidenceReplacedPayload(view: v2))),
                authorizationEpoch: 7
            ),
            .protocolViolation
        )
        XCTAssertEqual(evidenceAfterFreeze.endDetail, "evidence.frozen")

        func frozenConsumerWithUnit() -> SearchDeliveryConsumer {
            let consumer = startConsumer()
            _ = consumer.receive(v1Event, authorizationEpoch: 7)
            _ = consumer.receive(makeEvent(seq: 2, revision: 1, payload: .evidenceFrozen(EvidenceFrozenPayload())), authorizationEpoch: 7)
            _ = consumer.receive(
                makeEvent(seq: 3, revision: 1, payload: .verifiedUnit(VerifiedUnitPayload(ref: "S1.1", text: Fixture.main))),
                authorizationEpoch: 7
            )
            return consumer
        }

        let rewrite = frozenConsumerWithUnit()
        XCTAssertEqual(
            rewrite.receive(
                makeEvent(
                    seq: 4,
                    revision: 1,
                    payload: .complete(CompletePayload(units: [VerifiedUnit(ref: "S1.1", text: Fixture.main + "改")]))
                ),
                authorizationEpoch: 7
            ),
            .protocolViolation
        )
        XCTAssertEqual(rewrite.endDetail, "publish.text")
        XCTAssertEqual(rewrite.displayedText, "")
        XCTAssertNil(rewrite.retryableView)

        let droppedPrefix = frozenConsumerWithUnit()
        XCTAssertEqual(
            droppedPrefix.receive(
                makeEvent(
                    seq: 4,
                    revision: 1,
                    payload: .complete(CompletePayload(units: [VerifiedUnit(ref: "S2.1", text: Fixture.extra)]))
                ),
                authorizationEpoch: 7
            ),
            .protocolViolation
        )
        XCTAssertEqual(droppedPrefix.endDetail, "publish.prefix")

        let unknownRef = startConsumer()
        _ = unknownRef.receive(v1Event, authorizationEpoch: 7)
        _ = unknownRef.receive(makeEvent(seq: 2, revision: 1, payload: .evidenceFrozen(EvidenceFrozenPayload())), authorizationEpoch: 7)
        XCTAssertEqual(
            unknownRef.receive(
                makeEvent(seq: 3, revision: 1, payload: .verifiedUnit(VerifiedUnitPayload(ref: "S3.1", text: Fixture.extra))),
                authorizationEpoch: 7
            ),
            .protocolViolation
        )
        XCTAssertEqual(unknownRef.endDetail, "publish.unknownRef")

        let duplicateComplete = frozenConsumerWithUnit()
        let unitComplete = makeEvent(
            seq: 4,
            revision: 1,
            payload: .complete(CompletePayload(units: [VerifiedUnit(ref: "S1.1", text: Fixture.main)]))
        )
        XCTAssertEqual(duplicateComplete.receive(unitComplete, authorizationEpoch: 7), .applied)
        XCTAssertEqual(
            duplicateComplete.receive(makeEvent(seq: 5, revision: 1, payload: unitComplete.payload), authorizationEpoch: 7),
            .protocolViolation
        )
        XCTAssertEqual(duplicateComplete.endDetail, "complete.duplicate")
        XCTAssertEqual(duplicateComplete.displayedText, "")
        XCTAssertNil(duplicateComplete.retryableView)

        let successWithoutComplete = startConsumer()
        _ = successWithoutComplete.receive(v1Event, authorizationEpoch: 7)
        _ = successWithoutComplete.receive(makeEvent(seq: 2, revision: 1, payload: .evidenceFrozen(EvidenceFrozenPayload())), authorizationEpoch: 7)
        XCTAssertEqual(
            successWithoutComplete.receive(
                makeEvent(seq: 3, revision: 1, payload: .ended(EndedPayload(reason: .success, usage: sampleUsage))),
                authorizationEpoch: 7
            ),
            .protocolViolation
        )
        XCTAssertEqual(successWithoutComplete.endDetail, "ended.successWithoutComplete")
        XCTAssertEqual(successWithoutComplete.terminalReason, "protocol")
    }

    func testInterruptionRevocationAndTerminalFrameDropping() throws {
        let events = try h2TrajectoryEvents()
        let interrupted = startConsumer()
        for event in events.prefix(5) {
            _ = interrupted.receive(event, authorizationEpoch: 7)
        }
        XCTAssertEqual(interrupted.displayedText, Fixture.extra)
        let interruptedEnd = makeEvent(
            seq: 6,
            revision: 2,
            payload: .ended(EndedPayload(reason: .interrupted, usage: sampleUsage))
        )
        XCTAssertEqual(interrupted.receive(interruptedEnd, authorizationEpoch: 7), .ended)
        XCTAssertEqual(interrupted.terminalReason, "interrupted")
        XCTAssertEqual(interrupted.displayedText, "")
        XCTAssertEqual(interrupted.verifiedUnits, [])
        XCTAssertNil(interrupted.retryableView)
        XCTAssertEqual(interrupted.usage, sampleUsage)
        XCTAssertEqual(interrupted.receive(events[5], authorizationEpoch: 7), .ignored)

        let terminal = startConsumer()
        for event in events {
            _ = terminal.receive(event, authorizationEpoch: 7)
        }
        XCTAssertEqual(terminal.terminalReason, "success")
        let lateComplete = makeEvent(
            seq: 8,
            revision: 2,
            payload: .complete(CompletePayload(units: [VerifiedUnit(ref: "S1.1", text: Fixture.main)]))
        )
        XCTAssertEqual(terminal.receive(lateComplete, authorizationEpoch: 7), .ignored)
        XCTAssertEqual(terminal.displayedText, Fixture.extra)
        XCTAssertEqual(terminal.terminalReason, "success")
        XCTAssertNotNil(terminal.retryableView)
        XCTAssertEqual(terminal.droppedEventCount, 1)

        terminal.revoke()
        XCTAssertEqual(terminal.terminalReason, "revoked")
        XCTAssertEqual(terminal.displayedText, "")
        XCTAssertNil(terminal.retryableView)
        XCTAssertEqual(terminal.usage, sampleUsage)
        XCTAssertEqual(terminal.receive(lateComplete, authorizationEpoch: 7), .ignored)

        let midStreamRevoke = startConsumer()
        for event in events.prefix(5) {
            _ = midStreamRevoke.receive(event, authorizationEpoch: 7)
        }
        XCTAssertEqual(midStreamRevoke.displayedText, Fixture.extra)
        midStreamRevoke.revoke()
        XCTAssertEqual(midStreamRevoke.terminalReason, "revoked")
        XCTAssertEqual(midStreamRevoke.displayedText, "")
        XCTAssertNil(midStreamRevoke.retryableView)
        XCTAssertEqual(midStreamRevoke.receive(events[5], authorizationEpoch: 7), .ignored)
        XCTAssertEqual(midStreamRevoke.displayedText, "")
    }

    func testBudgetEnforcementFrameLimitAndDecodeFailures() throws {
        let events = try h2TrajectoryEvents()

        let rejected = startConsumer(budgets: SearchBudgets(maxModelDispatches: 0))
        let receipt = feed(events, into: rejected)
        XCTAssertEqual(receipt, .protocolViolation)
        XCTAssertEqual(rejected.terminalReason, "budgetRejected")
        XCTAssertEqual(rejected.endDetail, "budget.maxModelDispatches")
        XCTAssertEqual(rejected.displayedText, "")
        XCTAssertNil(rejected.retryableView)
        XCTAssertEqual(rejected.usage, sampleUsage)

        let narrow = SearchBudgets(
            maxVariants: 2,
            maxProvidersPerVariant: 1,
            maxSearches: 3,
            maxCandidates: 7,
            maxReadDispatches: 3,
            maxSuccessfulPages: 2,
            maxConcurrentReads: 1,
            maxModelDispatches: 2,
            dailySearchLimit: 3,
            maxToolOperations: 1
        )
        let accepted = startConsumer(budgets: narrow)
        _ = feed(events, into: accepted)
        XCTAssertEqual(accepted.terminalReason, "success")
        XCTAssertEqual(accepted.displayedText, Fixture.extra)

        let hugeText = String(repeating: Fixture.main, count: 400)
        let hugeView = try EvidenceView(
            revision: 1,
            spans: [EvidenceSpan(ref: "S1.1", sourceIndex: 1, text: hugeText)],
            sources: [Fixture.source1]
        )
        let hugeEvent = makeEvent(
            seq: 1,
            revision: 1,
            payload: .evidenceReplaced(EvidenceReplacedPayload(view: hugeView))
        )
        XCTAssertGreaterThan(try hugeEvent.encodedJSON().count, 16_384)
        let tooLarge = startConsumer()
        XCTAssertEqual(tooLarge.receive(hugeEvent, authorizationEpoch: 7), .protocolViolation)
        XCTAssertEqual(tooLarge.endDetail, "frame.tooLarge")
        XCTAssertEqual(tooLarge.displayedText, "")
        XCTAssertNil(tooLarge.retryableView)

        let unknownKind = Data(#"{"version":2,"runID":"run-fixture-001","seq":1,"revision":1,"kind":"evidenceAppended","payload":{}}"#.utf8)
        XCTAssertThrowsError(try SearchEvent.decodeStrict(from: unknownKind))
        let duplicateEnvelope = Data(#"{"version":2,"version":2,"runID":"run-fixture-001","seq":1,"revision":1,"kind":"stage","payload":{"stage":"checking"}}"#.utf8)
        XCTAssertThrowsError(try SearchEvent.decodeStrict(from: duplicateEnvelope))
        let mismatchedPayload = Data(#"{"version":2,"runID":"run-fixture-001","seq":1,"revision":0,"kind":"stage","payload":{"candidates":[]}}"#.utf8)
        XCTAssertThrowsError(try SearchEvent.decodeStrict(from: mismatchedPayload))
        let missingField = Data(#"{"version":2,"runID":"run-fixture-001","seq":1,"revision":0,"kind":"stage"}"#.utf8)
        XCTAssertThrowsError(try SearchEvent.decodeStrict(from: missingField))
    }
}

final class BookCatalogFixtureConsumerTests: XCTestCase {
    func testSecondConsumerUsesAICoreSearchWithoutNewsBarTypes() async throws {
        let bookSource = SourceReference(
            index: 1,
            id: "book-kestrel",
            title: "Kestrel Library weekend hours",
            url: "https://books.example/kestrel-library"
        )
        let view = try EvidenceView(
            revision: 1,
            spans: [EvidenceSpan(ref: "S1.1", sourceIndex: 1, text: Fixture.english)],
            sources: [bookSource]
        )
        let snapshot = EvidenceSnapshot(view: view)
        let model = ScriptedModel(replies: [Fixture.answer(Fixture.english, source: 1)])
        let request = makeRequest(
            runID: "book-run-001",
            query: "Why will Kestrel Library extend weekend hours?",
            mode: .answerOnly,
            capabilities: Fixture.caps(answerOnly: true),
            evidence: .snapshot(snapshot)
        )
        let result = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: model)
        )
        XCTAssertEqual(result.endReason, .success)
        XCTAssertEqual(result.units, [VerifiedUnit(ref: "S1.1", text: Fixture.english)])
        let turn = try XCTUnwrap(model.turns.first)
        XCTAssertFalse(turn.promptJSONString().contains("book-run-001"))
        XCTAssertFalse(turn.promptJSONString().contains("authorization"))
        XCTAssertFalse(turn.promptJSONString().contains("account"))
        XCTAssertTrue(turn.allowedOperations.isEmpty)
        let consumer = SearchDeliveryConsumer(protocolVersion: .h2)
        consumer.start(runID: "book-run-001", authorizationEpoch: 3)
        for event in result.events {
            _ = consumer.receive(event, authorizationEpoch: 3)
        }
        XCTAssertEqual(consumer.terminalReason, "success")
        XCTAssertEqual(consumer.displayedText, Fixture.english)
        XCTAssertEqual(consumer.retryableView?.revision, 1)
    }

    func testSecondConsumerQuoteToolAndWrongBookRejection() async throws {
        let bookSource = SourceReference(
            index: 1,
            id: "book-kestrel",
            title: "Kestrel Library weekend hours",
            url: "https://books.example/kestrel-library"
        )
        let visible = try EvidenceView(
            revision: 1,
            spans: [EvidenceSpan(ref: "S1.1", sourceIndex: 1, text: Fixture.english)],
            sources: [bookSource]
        )
        let reserved = EvidenceSpan(
            ref: "S1.2",
            sourceIndex: 1,
            text: Fixture.englishExtra
        )
        let snapshot = EvidenceSnapshot(view: visible, reservedSpans: [reserved])
        let model = ScriptedModel(replies: [
            Fixture.tools([(id: "q1", op: "quote", ref: "S1.2")]),
            Fixture.answer(Fixture.englishExtra, source: 1)
        ])
        let request = makeRequest(
            runID: "book-run-002",
            query: "Kestrel Library Sunday study room?",
            mode: .jsonBatch,
            capabilities: Fixture.caps(answerOnly: false, jsonBatch: true, canSealUnits: true),
            evidence: .snapshot(snapshot)
        )
        let result = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: model)
        )
        XCTAssertEqual(result.endReason, .success)
        XCTAssertEqual(result.usage.models, 2)
        XCTAssertEqual(result.usage.tools, 1)
        XCTAssertEqual(result.units.first?.text, Fixture.englishExtra)
        XCTAssertEqual(model.turns.count, 2)
        XCTAssertFalse(model.turns[0].promptJSONString().contains(Fixture.englishExtra))
        XCTAssertTrue(model.turns[1].promptJSONString().contains(Fixture.englishExtra))
        XCTAssertFalse(model.turns[1].promptJSONString().contains("\"ops\""))
        let consumer = SearchDeliveryConsumer(protocolVersion: .h2)
        consumer.start(runID: "book-run-002", authorizationEpoch: 4)
        for event in result.events {
            _ = consumer.receive(event, authorizationEpoch: 4)
        }
        XCTAssertEqual(consumer.terminalReason, "success")
        XCTAssertEqual(consumer.displayedText, Fixture.englishExtra)

        // Wrong-book answer is semantically vetoed by the host verifier and
        // never becomes a complete answer or a displayable prefix.
        let wrongModel = ScriptedModel(replies: [Fixture.answer(Fixture.english, source: 1)])
        let rejectingPolicy = ClosurePolicyPort(
            verify: { _, _, _ in .rejected(.unsupported, "wrong_book_subject") }
        )
        let rejected = try await AICoreSearch.collect(
            request: request,
            ports: makePorts(model: wrongModel, policy: rejectingPolicy)
        )
        XCTAssertEqual(rejected.endReason, .unsupported)
        XCTAssertNil(rejected.complete)
        let rejectedConsumer = SearchDeliveryConsumer(protocolVersion: .h2)
        rejectedConsumer.start(runID: "book-run-002", authorizationEpoch: 4)
        for event in rejected.events {
            _ = rejectedConsumer.receive(event, authorizationEpoch: 4)
        }
        XCTAssertNotEqual(rejectedConsumer.terminalReason, "success")
        XCTAssertEqual(rejectedConsumer.displayedText, "")
        XCTAssertNil(rejectedConsumer.retryableView)
    }

    func testBoundedModelTurnClosureEntryProducesEventsWithoutRetrieval() async throws {
        let source = SourceReference(
            index: 1,
            id: "catalog-entry",
            title: "虚构图书目录",
            url: "https://catalog.example/book-1"
        )
        let sentence = "星港图书馆将优先开放已预约读者的夜间自习室。"
        let view = try EvidenceView(
            revision: 1,
            spans: [EvidenceSpan(ref: "S1.1", sourceIndex: 1, text: sentence)],
            sources: [source]
        )
        let request = makeRequest(
            runID: "bounded-turn-001",
            query: "星港图书馆夜间安排",
            mode: .answerOnly,
            capabilities: Fixture.caps(answerOnly: true),
            evidence: .snapshot(EvidenceSnapshot(view: view))
        )
        let modelClosure: @Sendable (ModelTurn, DispatchPermit) async throws -> ModelReply = { turn, permit in
            try permit.redeem()
            XCTAssertTrue(turn.allowedOperations.isEmpty)
            return Fixture.answer(sentence, source: 1)
        }
        let verifyClosure: @Sendable (Answer, EvidenceView, RunID) async -> Verdict = { answer, frozen, _ in
            guard case .sentence(let index, let text) = answer.kind,
                  frozen.revision >= 1,
                  frozen.spans.contains(where: { $0.sourceIndex == index && $0.text == text }) else {
                return .rejected(.unsupported, "not_exact")
            }
            return .accepted(
                VerifiedAnswer(units: [VerifiedUnit(ref: "S1.1", text: text)])
            )
        }
        let execution = ModelTurnExecution(
            request: request,
            modelReply: modelClosure,
            verify: verifyClosure
        )
        let result = try await AICoreSearch.collectModelTurn(execution)
        XCTAssertEqual(result.endReason, .success)
        XCTAssertEqual(result.usage.models, 1)
        XCTAssertEqual(result.usage.searches, 0)
        XCTAssertEqual(result.usage.reads, 0)
        XCTAssertEqual(result.units.first?.text, sentence)
    }
}
