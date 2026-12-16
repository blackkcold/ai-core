import XCTest
import Foundation
@testable import AICoreSearch

private enum ContractFixtureError: Error, Equatable {
    case missingFile(String)
    case malformedCase(String)
    case unsupportedRequestVersion(Int)
    case unknownRequestField(String)
    case missingRequestField(String)
}

private struct ContractFixtureCase {
    let id: String
    let request: JSONValue
    let events: [JSONValue]
    let expect: JSONValue
    let revokeAfterSeq: Int?
}

private func fixtureRepositoryRoot(file: String = #filePath) -> URL {
    var url = URL(fileURLWithPath: file).deletingLastPathComponent()
    let fm = FileManager.default
    for _ in 0..<6 {
        if fm.fileExists(atPath: url.appendingPathComponent("Package.swift").path) {
            return url
        }
        url.deleteLastPathComponent()
    }
    return url
}

private func loadContractFixtureCases(version: Int) throws -> [ContractFixtureCase] {
    let file = fixtureRepositoryRoot()
        .appendingPathComponent("contracts")
        .appendingPathComponent("search")
        .appendingPathComponent("v\(version)")
        .appendingPathComponent("cases.jsonl")
    guard FileManager.default.fileExists(atPath: file.path) else {
        throw ContractFixtureError.missingFile(file.path)
    }
    let text = try String(contentsOf: file, encoding: .utf8)
    var cases: [ContractFixtureCase] = []
    for (lineNumber, line) in text.split(separator: "\n", omittingEmptySubsequences: true).enumerated() {
        let trimmed = String(line).trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty { continue }
        let parsed = try StrictJSON.parse(trimmed, maxBytes: 2_000_000, maxDepth: 64)
        guard case .object(let object) = parsed,
              let id = object["id"]?.stringValue,
              let request = object["request"],
              case .array(let events)? = object["events"],
              let expect = object["expect"] else {
            throw ContractFixtureError.malformedCase("line \(lineNumber + 1)")
        }
        let revokeAfterSeq: Int?
        if case .int(let value)? = object["revokeAfterSeq"] {
            revokeAfterSeq = value
        } else {
            revokeAfterSeq = nil
        }
        cases.append(
            ContractFixtureCase(
                id: id,
                request: request,
                events: events,
                expect: expect,
                revokeAfterSeq: revokeAfterSeq
            )
        )
    }
    return cases
}

private func requestObject(_ value: JSONValue) throws -> [String: JSONValue] {
    guard case .object(let object) = value else {
        throw ContractFixtureError.missingRequestField("request")
    }
    return object
}

private func boolField(_ object: [String: JSONValue], _ key: String) throws -> Bool {
    guard case .bool(let value)? = object[key] else {
        throw ContractFixtureError.missingRequestField(key)
    }
    return value
}

private func intField(_ object: [String: JSONValue], _ key: String) throws -> Int {
    guard case .int(let value)? = object[key] else {
        throw ContractFixtureError.missingRequestField(key)
    }
    return value
}

private func stringField(_ object: [String: JSONValue], _ key: String) throws -> String {
    guard case .string(let value)? = object[key] else {
        throw ContractFixtureError.missingRequestField(key)
    }
    return value
}

private func objectField(_ object: [String: JSONValue], _ key: String) throws -> [String: JSONValue] {
    guard case .object(let value)? = object[key] else {
        throw ContractFixtureError.missingRequestField(key)
    }
    return value
}

/// Maps the policy-bound contract request into the host-only in-memory Swift
/// request type. `request.version` is a contract negotiation field and becomes
/// `SearchRequest.protocolVersion`; it is not a field of the event wire type.
private func makeSearchRequest(fromContractRequest value: JSONValue) throws -> SearchRequest {
    let object = try requestObject(value)
    let allowedRequestFields: Set<String> = [
        "version", "runID", "query", "language", "mode", "operation",
        "answerFormat", "capabilities", "allowsTools", "allowsOnlineTools",
        "transportPreference", "budgets"
    ]
    for key in object.keys where !allowedRequestFields.contains(key) {
        throw ContractFixtureError.unknownRequestField(key)
    }
    let version = try intField(object, "version")
    guard let protocolVersion = EventProtocolVersion(rawValue: version) else {
        throw ContractFixtureError.unsupportedRequestVersion(version)
    }
    let modeRaw = try stringField(object, "mode")
    guard let mode = SearchMode(rawValue: modeRaw) else {
        throw ContractFixtureError.missingRequestField("mode")
    }
    let operationRaw = try stringField(object, "operation")
    guard let operation = SearchOperation(rawValue: operationRaw) else {
        throw ContractFixtureError.missingRequestField("operation")
    }
    let answerFormatRaw = try stringField(object, "answerFormat")
    guard let answerFormat = AnswerFormat(rawValue: answerFormatRaw) else {
        throw ContractFixtureError.missingRequestField("answerFormat")
    }
    let transportRaw = try stringField(object, "transportPreference")
    guard let transport = ModelTransportPreference(rawValue: transportRaw) else {
        throw ContractFixtureError.missingRequestField("transportPreference")
    }
    let capabilities = try objectField(object, "capabilities")
    let modelCapabilities = ModelCapabilities(
        route: nil,
        listOnly: try boolField(capabilities, "listOnly"),
        answerOnly: try boolField(capabilities, "answerOnly"),
        jsonBatch: try boolField(capabilities, "jsonBatch"),
        nativeBatch: try boolField(capabilities, "nativeBatch"),
        canStreamText: try boolField(capabilities, "canStreamText"),
        canResumeTools: try boolField(capabilities, "canResumeTools"),
        canStreamToolArgs: try boolField(capabilities, "canStreamToolArgs"),
        canSealUnits: try boolField(capabilities, "canSealUnits")
    )
    let budgets = try objectField(object, "budgets")
    let searchBudgets = SearchBudgets(
        maxVariants: try intField(budgets, "maxVariants"),
        maxProvidersPerVariant: try intField(budgets, "maxProvidersPerVariant"),
        maxSearches: try intField(budgets, "maxSearches"),
        maxCandidates: try intField(budgets, "maxCandidates"),
        maxReadDispatches: try intField(budgets, "maxReadDispatches"),
        maxSuccessfulPages: try intField(budgets, "maxSuccessfulPages"),
        maxConcurrentReads: try intField(budgets, "maxConcurrentReads"),
        maxModelDispatches: try intField(budgets, "maxModelDispatches"),
        dailySearchLimit: try intField(budgets, "dailySearchLimit"),
        maxVisibleCharactersPerPage: try intField(budgets, "maxVisibleCharactersPerPage"),
        maxDistinctVisibleCharacters: try intField(budgets, "maxDistinctVisibleCharacters"),
        maxReadCharactersPerPage: try intField(budgets, "maxReadCharactersPerPage"),
        maxToolOperations: try intField(budgets, "maxToolOperations"),
        maxToolBatchBytes: try intField(budgets, "maxToolBatchBytes"),
        maxToolJSONDepth: try intField(budgets, "maxToolJSONDepth"),
        maxModelReplyBytes: try intField(budgets, "maxModelReplyBytes"),
        maxVerifiedUnits: try intField(budgets, "maxVerifiedUnits"),
        maxEvents: try intField(budgets, "maxEvents"),
        timeLimitSeconds: Double(try intField(budgets, "timeLimitSeconds")),
        finalReserveSeconds: Double(try intField(budgets, "finalReserveSeconds"))
    )
    return SearchRequest(
        runID: try stringField(object, "runID"),
        query: try stringField(object, "query"),
        language: try stringField(object, "language"),
        mode: mode,
        protocolVersion: protocolVersion,
        operation: operation,
        answerFormat: answerFormat,
        evidence: .none,
        budgets: searchBudgets,
        capabilities: modelCapabilities,
        route: nil,
        initialUsage: .zero,
        allowsTools: try boolField(object, "allowsTools"),
        allowsOnlineTools: try boolField(object, "allowsOnlineTools"),
        transportPreference: transport
    )
}

private func usageFromFixture(_ value: JSONValue) throws -> RunUsage {
    guard case .object(let object) = value else {
        throw ContractFixtureError.malformedCase("usage")
    }
    return RunUsage(
        searches: try intField(object, "searches"),
        reads: try intField(object, "reads"),
        successfulPages: try intField(object, "successfulPages"),
        models: try intField(object, "models"),
        tools: try intField(object, "tools"),
        variants: try intField(object, "variants"),
        candidates: try intField(object, "candidates"),
        dailyDispatches: try intField(object, "dailyDispatches")
    )
}

final class ContractFixtureTests: XCTestCase {
    private let requiredEnvelopeKeys: Set<String> = [
        "version", "runID", "seq", "revision", "kind", "payload"
    ]

    func testContractCasesLoadAndNormalTrajectoriesReplayThroughRealConsumer() throws {
        var normalSuccessOrNoEvidence = 0
        var totalNormal = 0
        for version in [1, 2] {
            let cases = try loadContractFixtureCases(version: version)
            XCTAssertFalse(cases.isEmpty)
            for fixtureCase in cases {
                guard case .object(let expectObject) = fixtureCase.expect else {
                    XCTFail("\(fixtureCase.id): expect must be object")
                    continue
                }
                // Normal trajectories are those whose expectation has error null.
                if let errorValue = expectObject["error"], case .string(_) = errorValue {
                    continue
                }
                totalNormal += 1
                let request = try makeSearchRequest(fromContractRequest: fixtureCase.request)
                XCTAssertEqual(request.protocolVersion.rawValue, version, fixtureCase.id)
                let terminal = try stringField(expectObject, "terminal")
                if terminal == "success" || terminal == "noEvidence" {
                    normalSuccessOrNoEvidence += 1
                }
                let consumer = SearchDeliveryConsumer(protocolVersion: request.protocolVersion)
                let epoch = 7
                consumer.start(
                    runID: request.runID,
                    authorizationEpoch: epoch,
                    budgets: request.budgets
                )
                var decodedEvents: [SearchEvent] = []
                for (index, rawEvent) in fixtureCase.events.enumerated() {
                    guard case .object(let eventObject) = rawEvent else {
                        XCTFail("\(fixtureCase.id): event \(index) not object")
                        continue
                    }
                    XCTAssertEqual(
                        Set(eventObject.keys),
                        requiredEnvelopeKeys,
                        "\(fixtureCase.id) event \(index) envelope keys"
                    )
                    let eventData = Data(rawEvent.compactJSONString().utf8)
                    let event = try SearchEvent.decodeStrict(from: eventData)
                    decodedEvents.append(event)
                    // ended.reason must be a bare JSON string, never an object
                    // such as {"rawValue":"success"}.
                    if case .ended(let payload) = event.payload {
                        guard case .object(let payloadObject) = eventObject["payload"],
                              case .string(let reason)? = payloadObject["reason"] else {
                            XCTFail("\(fixtureCase.id): ended.reason must be a bare string")
                            continue
                        }
                        XCTAssertEqual(payload.reason.rawValue, reason)
                        XCTAssertFalse(reason.isEmpty)
                    }
                    let encoded = try event.encodedJSON()
                    let roundTripped = try SearchEvent.decodeStrict(from: encoded)
                    XCTAssertEqual(roundTripped, event, "\(fixtureCase.id) seq \(event.seq)")
                    if event.kind == .ended {
                        let encodedTree = try StrictJSON.parse(
                            String(decoding: encoded, as: UTF8.self)
                        )
                        if case .object(let payloadTree)? = encodedTree["payload"] {
                            XCTAssertEqual(payloadTree["reason"], JSONValue.string(event.endedReasonForTest))
                            XCTAssertNil(payloadTree["reason"]?["rawValue"])
                        } else {
                            XCTFail("ended payload must encode as an object")
                        }
                    }
                    let receipt = consumer.receive(event, authorizationEpoch: epoch)
                    XCTAssertNotEqual(
                        receipt,
                        .protocolViolation,
                        "\(fixtureCase.id) seq \(event.seq) detail \(consumer.endDetail ?? "nil")"
                    )
                    if let revokeAfterSeq = fixtureCase.revokeAfterSeq,
                       event.seq == revokeAfterSeq {
                        consumer.revoke()
                    }
                }
                XCTAssertEqual(consumer.terminalReason, terminal, fixtureCase.id)
                let expectedDisplay = expectObject["display"]?.arrayValue ?? []
                let expectedText = expectedDisplay.compactMap { $0["text"]?.stringValue }.joined()
                XCTAssertEqual(consumer.displayedText, expectedText, "\(fixtureCase.id) display")
                for entry in expectedDisplay {
                    if let ref = entry["ref"]?.stringValue, let text = entry["text"]?.stringValue {
                        XCTAssertEqual(consumer.visible[ref], text, "\(fixtureCase.id) visible \(ref)")
                    }
                }
                let expectedRetry: String?
                if case .string(let name)? = expectObject["retryableView"] {
                    expectedRetry = name
                } else {
                    expectedRetry = nil
                }
                let actualRetry = consumer.retryableView.map { "V\($0.revision)" }
                XCTAssertEqual(actualRetry, expectedRetry, "\(fixtureCase.id) retryableView")
                let expectedUsage = try usageFromFixture(expectObject["tickets"] ?? .null)
                XCTAssertEqual(consumer.usage ?? .zero, expectedUsage, "\(fixtureCase.id) tickets")
                let expectedDropped = try intField(expectObject, "dropped")
                XCTAssertEqual(consumer.droppedEventCount, expectedDropped, "\(fixtureCase.id) dropped")
            }
        }
        XCTAssertGreaterThanOrEqual(totalNormal, 10)
        XCTAssertGreaterThanOrEqual(normalSuccessOrNoEvidence, 6)
    }

    func testRequestVersionMapsToHostProtocolVersionOnly() throws {
        let validStage = SearchEvent(
            version: 2,
            runID: Fixture.runID,
            seq: 1,
            revision: 0,
            payload: .stage(StagePayload(stage: .checking))
        )
        let encodedData = try validStage.encodedJSON()
        let encodedText = String(decoding: encodedData, as: UTF8.self)
        let encodedTree = try StrictJSON.parse(encodedText)
        guard case .object(let envelope) = encodedTree else {
            return XCTFail("encoded event must be object")
        }
        XCTAssertEqual(Set(envelope.keys), requiredEnvelopeKeys)
        for hostOnly in [
            "request", "protocolVersion", "operation", "answerFormat",
            "allowsTools", "allowsOnlineTools", "transportPreference",
            "capabilities", "budgets", "initialUsage", "route", "evidence"
        ] {
            XCTAssertNil(envelope[hostOnly], "host-only field leaked: \(hostOnly)")
            XCTAssertFalse(encodedText.contains("\"\(hostOnly)\""), hostOnly)
        }

        for version in [1, 2] {
            let cases = try loadContractFixtureCases(version: version)
            for fixtureCase in cases {
                guard case .object(let expectObject) = fixtureCase.expect else { continue }
                if let errorValue = expectObject["error"], case .string(_) = errorValue {
                    continue
                }
                let request = try makeSearchRequest(fromContractRequest: fixtureCase.request)
                XCTAssertEqual(request.protocolVersion, version == 1 ? .h1 : .h2)
                XCTAssertEqual(request.protocolVersion.rawValue, version)
            }
        }
        XCTAssertNil(EventProtocolVersion(rawValue: 3))
        var unknownRequest = JSONValue.object([
            "version": .int(3),
            "runID": .string(Fixture.runID),
            "query": .string("q"),
            "language": .string("zh"),
            "mode": .string("answerOnly"),
            "operation": .string("initial"),
            "answerFormat": .string("sentenceEnvelope"),
            "capabilities": .object([
                "listOnly": .bool(true), "answerOnly": .bool(true),
                "jsonBatch": .bool(false), "nativeBatch": .bool(false),
                "canStreamText": .bool(false), "canResumeTools": .bool(false),
                "canStreamToolArgs": .bool(false), "canSealUnits": .bool(false)
            ]),
            "allowsTools": .bool(true),
            "allowsOnlineTools": .bool(false),
            "transportPreference": .string("buffered"),
            "budgets": .object([
                "maxVariants": .int(3), "maxProvidersPerVariant": .int(2),
                "maxSearches": .int(6), "maxCandidates": .int(24),
                "maxReadDispatches": .int(5), "maxSuccessfulPages": .int(3),
                "maxConcurrentReads": .int(2), "maxModelDispatches": .int(2),
                "dailySearchLimit": .int(20), "maxVisibleCharactersPerPage": .int(3000),
                "maxDistinctVisibleCharacters": .int(9000),
                "maxReadCharactersPerPage": .int(6000), "maxToolOperations": .int(3),
                "maxToolBatchBytes": .int(2048), "maxToolJSONDepth": .int(5),
                "maxModelReplyBytes": .int(16384), "maxVerifiedUnits": .int(2),
                "maxEvents": .int(64), "timeLimitSeconds": .int(15),
                "finalReserveSeconds": .int(6)
            ])
        ])
        XCTAssertThrowsError(try makeSearchRequest(fromContractRequest: unknownRequest)) { error in
            XCTAssertEqual(error as? ContractFixtureError, ContractFixtureError.unsupportedRequestVersion(3))
        }
        guard case .object(var extraRequest) = unknownRequest else {
            return XCTFail("expected object")
        }
        extraRequest["version"] = .int(2)
        extraRequest["apiKey"] = .string("not-allowed-host-only-field")
        unknownRequest = .object(extraRequest)
        XCTAssertThrowsError(try makeSearchRequest(fromContractRequest: unknownRequest)) { error in
            XCTAssertEqual(error as? ContractFixtureError, ContractFixtureError.unknownRequestField("apiKey"))
        }
    }

    func testUnknownMajorH1H2MixingExtraKeysAndTerminalSequenceRetention() throws {
        // Unknown event major is rejected fail-closed by both consumers.
        let unknownMajorObject: JSONValue = .object([
            "version": .int(3),
            "runID": .string(Fixture.runID),
            "seq": .int(1),
            "revision": .int(0),
            "kind": .string("stage"),
            "payload": .object(["stage": .string("checking")])
        ])
        let unknownMajorEvent = try SearchEvent.decodeStrict(
            from: Data(unknownMajorObject.compactJSONString().utf8)
        )
        for version in [EventProtocolVersion.h1, .h2] {
            let consumer = SearchDeliveryConsumer(protocolVersion: version)
            consumer.start(runID: Fixture.runID, authorizationEpoch: 1)
            XCTAssertEqual(consumer.receive(unknownMajorEvent, authorizationEpoch: 1), .protocolViolation)
            XCTAssertEqual(consumer.terminalReason, "protocol")
            XCTAssertEqual(consumer.endDetail, "event.version.unsupported")
        }

        // H1 never accepts H2 event envelopes, and H2 never accepts H1.
        let stageDataV2 = Data(#"{"version":2,"runID":"run-fixture-001","seq":1,"revision":0,"kind":"stage","payload":{"stage":"checking"}}"#.utf8)
        let stageDataV1 = Data(#"{"version":1,"runID":"run-fixture-001","seq":1,"revision":0,"kind":"stage","payload":{"stage":"checking"}}"#.utf8)
        let h1Consumer = SearchDeliveryConsumer(protocolVersion: .h1)
        h1Consumer.start(runID: Fixture.runID, authorizationEpoch: 1)
        XCTAssertEqual(
            h1Consumer.receive(try SearchEvent.decodeStrict(from: stageDataV2), authorizationEpoch: 1),
            .protocolViolation
        )
        XCTAssertEqual(h1Consumer.endDetail, "event.version.unsupported")
        let h2Consumer = SearchDeliveryConsumer(protocolVersion: .h2)
        h2Consumer.start(runID: Fixture.runID, authorizationEpoch: 1)
        XCTAssertEqual(
            h2Consumer.receive(try SearchEvent.decodeStrict(from: stageDataV1), authorizationEpoch: 1),
            .protocolViolation
        )
        XCTAssertEqual(h2Consumer.endDetail, "event.version.unsupported")

        // Extra outer envelope keys and extra payload keys fail strict decode.
        let extraOuter = Data(#"{"version":2,"runID":"run-fixture-001","seq":1,"revision":0,"kind":"stage","payload":{"stage":"checking"},"extra":true}"#.utf8)
        XCTAssertThrowsError(try SearchEvent.decodeStrict(from: extraOuter))
        let extraPayload = Data(#"{"version":2,"runID":"run-fixture-001","seq":1,"revision":0,"kind":"stage","payload":{"stage":"checking","extra":true}}"#.utf8)
        XCTAssertThrowsError(try SearchEvent.decodeStrict(from: extraPayload))
        let extraEndedKey = Data(#"{"version":2,"runID":"run-fixture-001","seq":1,"revision":0,"kind":"ended","payload":{"reason":"noEvidence","usage":{"searches":0,"reads":0,"successfulPages":0,"models":0,"tools":0,"variants":0,"candidates":0,"dailyDispatches":0},"extra":1}}"#.utf8)
        XCTAssertThrowsError(try SearchEvent.decodeStrict(from: extraEndedKey))

        // Terminal sequence/state is retained: later frames, including one
        // conflicting with the old terminal seq number, are dropped without
        // changing display, retry view, usage or terminal state.
        let events = try loadContractFixtureCases(version: 2)
            .first { $0.id == "v2.h2-seven-frame-trajectory" }
        let seven = try XCTUnwrap(events)
        let request = try makeSearchRequest(fromContractRequest: seven.request)
        let consumer = SearchDeliveryConsumer(protocolVersion: .h2)
        consumer.start(runID: request.runID, authorizationEpoch: 9, budgets: request.budgets)
        for raw in seven.events {
            let event = try SearchEvent.decodeStrict(from: Data(raw.compactJSONString().utf8))
            _ = consumer.receive(event, authorizationEpoch: 9)
        }
        XCTAssertEqual(consumer.terminalReason, "success")
        XCTAssertEqual(consumer.displayedText, Fixture.extra)
        XCTAssertEqual(consumer.retryableView?.revision, 2)
        XCTAssertEqual(consumer.usage, RunUsage(
            searches: 3, reads: 3, successfulPages: 2, models: 2,
            tools: 1, variants: 2, candidates: 7, dailyDispatches: 3
        ))
        let lateConflictingSameSeq = SearchEvent(
            version: 2,
            runID: request.runID,
            seq: 7,
            revision: 2,
            payload: .complete(CompletePayload(units: [VerifiedUnit(ref: "S1.1", text: Fixture.main)]))
        )
        let lateNextSeq = SearchEvent(
            version: 2,
            runID: request.runID,
            seq: 8,
            revision: 2,
            payload: .complete(CompletePayload(units: [VerifiedUnit(ref: "S1.1", text: Fixture.main)]))
        )
        XCTAssertEqual(consumer.receive(lateConflictingSameSeq, authorizationEpoch: 9), .ignored)
        XCTAssertEqual(consumer.receive(lateNextSeq, authorizationEpoch: 9), .ignored)
        XCTAssertEqual(consumer.terminalReason, "success")
        XCTAssertEqual(consumer.displayedText, Fixture.extra)
        XCTAssertEqual(consumer.retryableView?.revision, 2)
        XCTAssertEqual(consumer.droppedEventCount, 2)
    }
}

private extension SearchEvent {
    /// Test helper: extracts the bare reason code from an ended event.
    var endedReasonForTest: String {
        if case .ended(let payload) = payload {
            return payload.reason.rawValue
        }
        return ""
    }
}
