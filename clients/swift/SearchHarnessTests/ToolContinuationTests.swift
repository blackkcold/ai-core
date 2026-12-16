import XCTest
@testable import AICoreSearch

final class ToolContinuationTests: XCTestCase {
    private let batchArguments = #"{"kind":"tools","ops":[{"id":"x1","op":"quote","ref":"S1.2"},{"id":"x2","op":"compare","ref":"P1"}]}"#

    private func nativeCaps(
        canResumeTools: Bool = true,
        canStreamToolArgs: Bool = true
    ) -> ModelCapabilities {
        Fixture.caps(
            answerOnly: false,
            jsonBatch: false,
            nativeBatch: true,
            canResumeTools: canResumeTools,
            canStreamToolArgs: canStreamToolArgs
        )
    }

    private func validContinuation() throws -> (ToolContinuation, ToolBatch, [ToolResult]) {
        let batch = try ToolBatch.parse(
            rawText: batchArguments,
            allowed: [.quote: "S1.2", .compare: "P1"],
            mode: .nativeBatch,
            nativeCallID: "c1"
        )
        let results = [
            ToolResult(id: "x1", code: .ok, output: .string(Fixture.extra)),
            ToolResult(id: "x2", code: .incomparable)
        ]
        let continuation = try ToolContinuationValidator.validate(
            runID: Fixture.runID,
            batch: batch,
            callID: "c1",
            results: results,
            offered: [.quote: "S1.2", .compare: "P1"],
            capabilities: nativeCaps(),
            consumedCallIDs: []
        )
        return (continuation, batch, results)
    }

    func testFragmentedToolArgumentsAssembleOnlyAfterExplicitToolFinish() throws {
        var accumulator = ToolArgumentAccumulator(
            capabilities: nativeCaps(),
            maxBatchBytes: 2048,
            maxOperations: 3
        )
        let characters = Array(batchArguments)
        let splitA = characters.count / 3
        let splitB = characters.count * 2 / 3
        let part1 = String(characters[0..<splitA])
        let part2 = String(characters[splitA..<splitB])
        let part3 = String(characters[splitB...])
        try accumulator.append(
            ToolArgumentFragment(
                index: 0,
                callID: "c1",
                name: "evidence_batch",
                argumentsFragment: part1
            )
        )
        XCTAssertFalse(accumulator.isClosed)
        XCTAssertEqual(accumulator.activeCallID, "c1")
        try accumulator.append(ToolArgumentFragment(index: 0, argumentsFragment: part2))
        try accumulator.append(ToolArgumentFragment(index: 0, argumentsFragment: part3))
        XCTAssertFalse(accumulator.isClosed)
        let assembled = try accumulator.close(finishReason: "toolCalls")
        XCTAssertTrue(accumulator.isClosed)
        XCTAssertEqual(assembled.callID, "c1")
        XCTAssertEqual(assembled.name, "evidence_batch")
        XCTAssertEqual(assembled.argumentsText, batchArguments)
        XCTAssertEqual(assembled.argumentsJSON, try StrictJSON.parse(batchArguments))

        let batch = try ToolBatch.parse(
            rawText: assembled.argumentsText,
            allowed: [.quote: "S1.2", .compare: "P1"],
            mode: .nativeBatch,
            nativeCallID: assembled.callID
        )
        XCTAssertEqual(batch.ops.map(\.id), ["x1", "x2"])
        XCTAssertEqual(batch.ops.map(\.op), [.quote, .compare])

        XCTAssertThrowsError(try accumulator.append(ToolArgumentFragment(index: 0, argumentsFragment: " "))) { error in
            XCTAssertEqual(error as? ToolContinuationError, .alreadyClosed)
        }
        XCTAssertThrowsError(try accumulator.close(finishReason: "toolCalls")) { error in
            XCTAssertEqual(error as? ToolContinuationError, .alreadyClosed)
        }
    }

    func testAccumulatorRejectsUnprovenCapabilitiesAndBadFragments() throws {
        var noArgsCap = ToolArgumentAccumulator(
            capabilities: nativeCaps(canStreamToolArgs: false)
        )
        XCTAssertThrowsError(
            try noArgsCap.append(ToolArgumentFragment(index: 0, callID: "c1", name: "evidence_batch", argumentsFragment: "{"))
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .capabilityDisabled("canStreamToolArgs"))
        }
        var noNativeCap = ToolArgumentAccumulator(
            capabilities: Fixture.caps(answerOnly: true, nativeBatch: false)
        )
        XCTAssertThrowsError(
            try noNativeCap.append(ToolArgumentFragment(index: 0, callID: "c1", name: "evidence_batch", argumentsFragment: "{"))
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .capabilityDisabled("nativeBatch"))
        }

        func fresh() -> ToolArgumentAccumulator {
            ToolArgumentAccumulator(capabilities: nativeCaps())
        }
        var missingCallIDAccumulator = fresh()
        XCTAssertThrowsError(try missingCallIDAccumulator.append(ToolArgumentFragment(index: 0, argumentsFragment: "{"))) { error in
            XCTAssertEqual(error as? ToolContinuationError, .missingCallID)
        }
        var missingNameAccumulator = fresh()
        XCTAssertThrowsError(
            try missingNameAccumulator.append(ToolArgumentFragment(index: 0, callID: "c1", argumentsFragment: "{"))
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .missingToolName)
        }
        var unknownToolAccumulator = fresh()
        XCTAssertThrowsError(
            try unknownToolAccumulator.append(ToolArgumentFragment(index: 0, callID: "c1", name: "other_tool", argumentsFragment: "{"))
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .unknownTool("other_tool"))
        }
        var invalidIndexAccumulator = fresh()
        XCTAssertThrowsError(
            try invalidIndexAccumulator.append(ToolArgumentFragment(index: -1, callID: "c1", name: "evidence_batch", argumentsFragment: "{"))
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .invalidFragmentIndex(-1))
        }

        var indexConflict = fresh()
        try indexConflict.append(
            ToolArgumentFragment(index: 0, callID: "c1", name: "evidence_batch", argumentsFragment: "{")
        )
        XCTAssertThrowsError(
            try indexConflict.append(ToolArgumentFragment(index: 1, argumentsFragment: "}"))
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .multipleOuterCalls)
        }

        var callIDDrift = fresh()
        try callIDDrift.append(
            ToolArgumentFragment(index: 0, callID: "c1", name: "evidence_batch", argumentsFragment: "{")
        )
        XCTAssertThrowsError(
            try callIDDrift.append(ToolArgumentFragment(index: 0, callID: "c2", argumentsFragment: "}"))
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .mismatchedCallMetadata("call_id"))
        }

        var tooLarge = fresh()
        XCTAssertThrowsError(
            try tooLarge.append(
                ToolArgumentFragment(
                    index: 0,
                    callID: "c1",
                    name: "evidence_batch",
                    argumentsFragment: String(repeating: " ", count: 2049)
                )
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .argumentsTooLarge(2048))
        }

        var empty = fresh()
        XCTAssertThrowsError(try empty.close(finishReason: "toolCalls")) { error in
            XCTAssertEqual(error as? ToolContinuationError, .noFragments)
        }

        func accumulator(with arguments: String) throws -> ToolArgumentAccumulator {
            var accumulator = fresh()
            try accumulator.append(
                ToolArgumentFragment(
                    index: 0,
                    callID: "c1",
                    name: "evidence_batch",
                    argumentsFragment: arguments
                )
            )
            return accumulator
        }
        var stopEarly = try accumulator(with: batchArguments)
        XCTAssertThrowsError(try stopEarly.close(finishReason: "stop")) { error in
            XCTAssertEqual(error as? ToolContinuationError, .wrongFinishReason("stop"))
        }
        var truncated = try accumulator(with: #"{"kind":"tools","ops":["#)
        XCTAssertThrowsError(try truncated.close(finishReason: "toolCalls")) { error in
            guard case .some(.invalidArgumentsJSON(_)) = error as? ToolContinuationError else {
                return XCTFail("expected invalidArgumentsJSON, got \(error)")
            }
        }
        var duplicate = try accumulator(with: #"{"kind":"tools","ops":[],"ops":[]}"#)
        XCTAssertThrowsError(try duplicate.close(finishReason: "toolCalls")) { error in
            XCTAssertEqual(error as? ToolContinuationError, .duplicateKey("ops"))
        }
        var wrongShape = try accumulator(with: #"{"kind":"answer","ops":[]}"#)
        XCTAssertThrowsError(try wrongShape.close(finishReason: "toolCalls")) { error in
            guard case .some(.invalidArgumentsJSON(_)) = error as? ToolContinuationError else {
                return XCTFail("expected invalidArgumentsJSON, got \(error)")
            }
        }
    }

    func testContinuationRoundtripPreservesEveryResultIncludingFailures() throws {
        let (continuation, _, results) = try validContinuation()
        XCTAssertEqual(continuation.turnPayload["tool_call_id"], .string("c1"))
        XCTAssertEqual(continuation.turnPayload["results"]?.arrayValue?.count, 2)
        XCTAssertTrue(continuation.turnPayload.compactJSONString().contains("\"x1\""))
        XCTAssertTrue(continuation.turnPayload.compactJSONString().contains("\"x2\""))

        let modelResults = results.map { $0.modelResult() }
        XCTAssertEqual(modelResults.map(\.id), ["x1", "x2"])
        XCTAssertEqual(modelResults.map(\.code), [.ok, .incomparable])
        XCTAssertNoThrow(
            try ToolContinuationValidator.validateNextTurn(
                continuation: continuation,
                expectedRunID: Fixture.runID,
                allowedOperations: [:],
                nativeToolCallID: "c1",
                toolResults: modelResults,
                capabilities: nativeCaps()
            )
        )

        let encoded = try JSONEncoder().encode(continuation)
        let decoded = try JSONDecoder().decode(ToolContinuation.self, from: encoded)
        XCTAssertEqual(decoded, continuation)
        XCTAssertEqual(
            try ToolContinuationValidator.validateResume(
                continuation: decoded,
                expectedRunID: Fixture.runID,
                capabilities: nativeCaps(canResumeTools: true)
            ),
            continuation
        )
        XCTAssertThrowsError(
            try ToolContinuationValidator.validateResume(
                continuation: decoded,
                expectedRunID: Fixture.runID,
                capabilities: nativeCaps(canResumeTools: false)
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .capabilityDisabled("canResumeTools"))
        }
        XCTAssertThrowsError(
            try ToolContinuationValidator.validateResume(
                continuation: decoded,
                expectedRunID: "other-run",
                capabilities: nativeCaps()
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .mismatchedRun(Fixture.runID))
        }

        let failedResults = [
            ToolResult(id: "x1", code: .incomparable),
            ToolResult(id: "x2", code: .failed)
        ]
        let failedBatch = try ToolBatch.parse(
            rawText: batchArguments,
            allowed: [.quote: "S1.2", .compare: "P1"],
            mode: .nativeBatch,
            nativeCallID: "c2"
        )
        let failedContinuation = try ToolContinuationValidator.validate(
            runID: Fixture.runID,
            batch: failedBatch,
            callID: "c2",
            results: failedResults,
            offered: [.quote: "S1.2", .compare: "P1"],
            capabilities: nativeCaps()
        )
        let failedModelResults = failedContinuation.results.map { $0.modelResult() }
        XCTAssertEqual(failedModelResults.map(\.id), ["x1", "x2"])
        XCTAssertEqual(failedModelResults.last?.code, .failed)
        XCTAssertNoThrow(
            try ToolContinuationValidator.validateNextTurn(
                continuation: failedContinuation,
                expectedRunID: Fixture.runID,
                allowedOperations: [:],
                nativeToolCallID: "c2",
                toolResults: failedModelResults,
                capabilities: nativeCaps()
            )
        )
    }

    func testContinuationRejectsMissingDuplicateReorderedAndTamperedResults() throws {
        let (continuation, batch, results) = try validContinuation()
        let offered: [ToolOperationKind: String] = [.quote: "S1.2", .compare: "P1"]

        XCTAssertThrowsError(
            try ToolContinuationValidator.validate(
                runID: Fixture.runID,
                batch: batch,
                callID: "c1",
                results: [results[0]],
                offered: offered,
                capabilities: nativeCaps()
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .missingResult("x2"))
        }
        XCTAssertThrowsError(
            try ToolContinuationValidator.validate(
                runID: Fixture.runID,
                batch: batch,
                callID: "c1",
                results: [results[0], results[0]],
                offered: offered,
                capabilities: nativeCaps()
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .duplicateResult("x1"))
        }
        XCTAssertThrowsError(
            try ToolContinuationValidator.validate(
                runID: Fixture.runID,
                batch: batch,
                callID: "c1",
                results: [results[0], ToolResult(id: "zz", code: .failed)],
                offered: offered,
                capabilities: nativeCaps()
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .unexpectedResult("zz"))
        }
        XCTAssertThrowsError(
            try ToolContinuationValidator.validate(
                runID: Fixture.runID,
                batch: batch,
                callID: "c1",
                results: [results[1], results[0]],
                offered: offered,
                capabilities: nativeCaps()
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .resultOrderMismatch)
        }
        XCTAssertThrowsError(
            try ToolContinuationValidator.validate(
                runID: Fixture.runID,
                batch: batch,
                callID: "c1",
                results: results,
                offered: offered,
                capabilities: nativeCaps(),
                consumedCallIDs: ["c1"]
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .replayedCallID("c1"))
        }
        XCTAssertThrowsError(
            try ToolContinuationValidator.validate(
                runID: Fixture.runID,
                batch: batch,
                callID: "c1",
                results: results,
                offered: offered,
                capabilities: Fixture.caps(
                    answerOnly: true,
                    jsonBatch: true,
                    nativeBatch: false,
                    canResumeTools: true,
                    canStreamToolArgs: true
                ),
                consumedCallIDs: []
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .capabilityDisabled("nativeBatch"))
        }
        XCTAssertThrowsError(
            try ToolContinuationValidator.validate(
                runID: Fixture.runID,
                batch: batch,
                callID: "c1",
                results: results,
                offered: [.quote: "S1.2"],
                capabilities: nativeCaps()
            )
        ) { error in
            guard case .some(.batchError(_)) = error as? ToolContinuationError else {
                return XCTFail("expected batchError, got \(error)")
            }
        }

        let modelResults = results.map { $0.modelResult() }
        XCTAssertThrowsError(
            try ToolContinuationValidator.validateNextTurn(
                continuation: continuation,
                expectedRunID: Fixture.runID,
                allowedOperations: [.quote: "S1.2"],
                nativeToolCallID: "c1",
                toolResults: modelResults,
                capabilities: nativeCaps()
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .toolsNotAllowedOnContinuation)
        }
        XCTAssertThrowsError(
            try ToolContinuationValidator.validateNextTurn(
                continuation: continuation,
                expectedRunID: Fixture.runID,
                allowedOperations: [:],
                nativeToolCallID: nil,
                toolResults: modelResults,
                capabilities: nativeCaps()
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .missingNativeCallID)
        }
        XCTAssertThrowsError(
            try ToolContinuationValidator.validateNextTurn(
                continuation: continuation,
                expectedRunID: Fixture.runID,
                allowedOperations: [:],
                nativeToolCallID: "other",
                toolResults: modelResults,
                capabilities: nativeCaps()
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .continuationMetadataMismatch("tool_call_id"))
        }
        XCTAssertThrowsError(
            try ToolContinuationValidator.validateNextTurn(
                continuation: continuation,
                expectedRunID: Fixture.runID,
                allowedOperations: [:],
                nativeToolCallID: "c1",
                toolResults: [modelResults[0], ModelToolResult(id: "x2", code: .ok)],
                capabilities: nativeCaps()
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .continuationResultsMismatch)
        }

        let tampered = ToolContinuation(
            runID: continuation.runID,
            callID: continuation.callID,
            batch: continuation.batch,
            results: continuation.results,
            turnPayload: .object([
                "tool_call_id": .string("tampered"),
                "results": continuation.turnPayload["results"] ?? .array([])
            ])
        )
        XCTAssertThrowsError(
            try ToolContinuationValidator.validateResume(
                continuation: tampered,
                expectedRunID: Fixture.runID,
                capabilities: nativeCaps()
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .continuationMetadataMismatch("turn_payload"))
        }
    }

    func testContinuationRejectsEqualLengthTamperedTurnPayloadOnNextTurnAndResume() throws {
        let (continuation, _, results) = try validContinuation()
        let modelResults = results.map { $0.modelResult() }
        let originalArray = try XCTUnwrap(continuation.turnPayload["results"]?.arrayValue)
        XCTAssertEqual(originalArray.count, 2)

        func tampered(_ payload: JSONValue) -> ToolContinuation {
            ToolContinuation(
                runID: continuation.runID,
                callID: continuation.callID,
                batch: continuation.batch,
                results: continuation.results,
                turnPayload: payload
            )
        }

        let reordered = tampered(.object([
            "tool_call_id": .string(continuation.callID),
            "results": .array([originalArray[1], originalArray[0]])
        ]))
        let contentChanged = tampered(.object([
            "tool_call_id": .string(continuation.callID),
            "results": .array([
                .object([
                    "id": .string("x1"),
                    "code": .string(ToolResultCode.failed.rawValue)
                ]),
                originalArray[1]
            ])
        ]))
        let extraToolField = tampered(.object([
            "tool_call_id": .string(continuation.callID),
            "results": .array(originalArray),
            "tools": .array([])
        ]))

        for candidate in [reordered, contentChanged] {
            XCTAssertThrowsError(
                try ToolContinuationValidator.validateNextTurn(
                    continuation: candidate,
                    expectedRunID: Fixture.runID,
                    allowedOperations: [:],
                    nativeToolCallID: continuation.callID,
                    toolResults: modelResults,
                    capabilities: nativeCaps()
                )
            ) { error in
                XCTAssertEqual(error as? ToolContinuationError, .continuationResultsMismatch)
            }
            XCTAssertThrowsError(
                try ToolContinuationValidator.validateResume(
                    continuation: candidate,
                    expectedRunID: Fixture.runID,
                    capabilities: nativeCaps(canResumeTools: true)
                )
            ) { error in
                XCTAssertEqual(error as? ToolContinuationError, .continuationResultsMismatch)
            }
        }
        XCTAssertThrowsError(
            try ToolContinuationValidator.validateNextTurn(
                continuation: extraToolField,
                expectedRunID: Fixture.runID,
                allowedOperations: [:],
                nativeToolCallID: continuation.callID,
                toolResults: modelResults,
                capabilities: nativeCaps()
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .continuationMetadataMismatch("turn_payload"))
        }
        XCTAssertThrowsError(
            try ToolContinuationValidator.validateResume(
                continuation: extraToolField,
                expectedRunID: Fixture.runID,
                capabilities: nativeCaps(canResumeTools: true)
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .continuationMetadataMismatch("turn_payload"))
        }
    }

    func testNonStreamingNativeBatchWorksWithoutStreamingArguments() throws {
        let (continuation, batch, results) = try validContinuation()
        let nonStreaming = nativeCaps(canStreamToolArgs: false)
        let validated = try ToolContinuationValidator.validate(
            runID: Fixture.runID,
            batch: batch,
            callID: "c1",
            results: results,
            offered: [.quote: "S1.2", .compare: "P1"],
            capabilities: nonStreaming
        )
        XCTAssertEqual(validated, continuation)
        let modelResults = results.map { $0.modelResult() }
        XCTAssertNoThrow(
            try ToolContinuationValidator.validateNextTurn(
                continuation: validated,
                expectedRunID: Fixture.runID,
                allowedOperations: [:],
                nativeToolCallID: "c1",
                toolResults: modelResults,
                capabilities: nonStreaming
            )
        )
        XCTAssertNoThrow(
            try ToolContinuationValidator.validateResume(
                continuation: validated,
                expectedRunID: Fixture.runID,
                capabilities: nonStreaming
            )
        )
        var accumulator = ToolArgumentAccumulator(capabilities: nonStreaming)
        XCTAssertThrowsError(
            try accumulator.append(
                ToolArgumentFragment(
                    index: 0,
                    callID: "c1",
                    name: "evidence_batch",
                    argumentsFragment: "{"
                )
            )
        ) { error in
            XCTAssertEqual(error as? ToolContinuationError, .capabilityDisabled("canStreamToolArgs"))
        }
    }

    func testToolBatchStrictParsingNegativeCases() throws {
        let allowed: [ToolOperationKind: String] = [.quote: "S1.2", .read: "C7", .search: "Q2"]
        XCTAssertThrowsError(
            try ToolBatch.parse(
                rawText: #"{"kind":"tools","ops":[{"id":"x1","op":"exec","ref":"Q2"}]}"#,
                allowed: allowed,
                mode: .jsonBatch,
                nativeCallID: nil
            )
        ) { error in
            XCTAssertEqual(error as? ToolBatchError, .unknownOperation("exec"))
        }
        XCTAssertThrowsError(
            try ToolBatch.parse(
                rawText: #"{"kind":"tools","ops":[{"id":"x1","op":"quote","ref":"S1.2"},{"id":"x1","op":"read","ref":"C7"}]}"#,
                allowed: allowed,
                mode: .jsonBatch,
                nativeCallID: nil
            )
        ) { error in
            XCTAssertEqual(error as? ToolBatchError, .duplicateOperationID("x1"))
        }
        XCTAssertThrowsError(
            try ToolBatch.parse(
                rawText: #"{"kind":"tools","ops":[{"id":"x1","op":"quote","ref":"S1.3"}]}"#,
                allowed: allowed,
                mode: .jsonBatch,
                nativeCallID: nil
            )
        ) { error in
            XCTAssertEqual(
                error as? ToolBatchError,
                .operationNotOffered(op: "quote", ref: "S1.3")
            )
        }
        XCTAssertThrowsError(
            try ToolBatch.parse(
                rawText: #"{"kind":"tools","ops":[{"id":"x1","op":"read","ref":"C7"},{"id":"x2","op":"search","ref":"Q2"}]}"#,
                allowed: allowed,
                mode: .jsonBatch,
                nativeCallID: nil
            )
        ) { error in
            XCTAssertEqual(error as? ToolBatchError, .multipleNetworkOperations)
        }
        XCTAssertThrowsError(
            try ToolBatch.parse(
                rawText: #"{"kind":"tools","ops":[{"id":"x1","op":"quote","ref":"S1.2"}]}"#,
                allowed: allowed,
                mode: .nativeBatch,
                nativeCallID: nil
            )
        ) { error in
            XCTAssertEqual(error as? ToolBatchError, .missingNativeCallID)
        }
        XCTAssertThrowsError(
            try ToolBatch.parse(
                rawText: #"{"kind":"tools","ops":[{"id":"x1","op":"quote","ref":"S1.2"}]}"#,
                allowed: allowed,
                mode: .jsonBatch,
                nativeCallID: "c1"
            )
        ) { error in
            XCTAssertEqual(error as? ToolBatchError, .unexpectedNativeCallID)
        }
        XCTAssertThrowsError(
            try ToolBatch.parse(
                rawText: #"{"kind":"tools","ops":[{"id":"x1","op":"quote","ref":"S1.2"}]}"#,
                allowed: allowed,
                mode: .answerOnly,
                nativeCallID: nil
            )
        ) { error in
            XCTAssertEqual(error as? ToolBatchError, .toolsNotPermitted)
        }
    }

    func testStrictJSONRejectsDuplicatesDepthAndBadNumbers() throws {
        XCTAssertEqual(try StrictJSON.parse(#"{"a":1,"b":[true,null,"x"]}"#)["a"], .int(1))
        XCTAssertThrowsError(try StrictJSON.parse(#"{"a":1,"a":2}"#)) { error in
            XCTAssertEqual(error as? StrictJSONError, .duplicateKey("a"))
        }
        XCTAssertThrowsError(try StrictJSON.parse("{")) { error in
            guard case .some(.truncated(_)) = error as? StrictJSONError else {
                return XCTFail("expected truncated, got \(error)")
            }
        }
        XCTAssertThrowsError(try StrictJSON.parse("{\"a\":01}")) { error in
            XCTAssertEqual(error as? StrictJSONError, .invalidNumber("leading_zero"))
        }
        XCTAssertThrowsError(try StrictJSON.parse(#"{"a":"\uD800"}"#)) { error in
            guard case .some(.invalidEscape(_)) = error as? StrictJSONError else {
                return XCTFail("expected invalidEscape, got \(error)")
            }
        }
        XCTAssertThrowsError(try StrictJSON.parse(#"{"a":{"b":{"c":1}}}"#, maxBytes: 100, maxDepth: 2)) { error in
            XCTAssertEqual(error as? StrictJSONError, .depthExceeded(2))
        }
        XCTAssertThrowsError(try StrictJSON.parse(#"{"a":1}"#, maxBytes: 3)) { error in
            XCTAssertEqual(error as? StrictJSONError, .byteLimitExceeded(3))
        }
        XCTAssertEqual(JSONValue.string("星港\n\"图书馆\"").compactJSONString(), #""星港\n\"图书馆\"""#)
    }
}
