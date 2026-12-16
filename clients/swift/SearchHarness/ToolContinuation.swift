import Foundation

public struct ToolArgumentFragment: Codable, Hashable, Sendable {
    public let index: Int
    public let callID: String?
    public let name: String?
    public let argumentsFragment: String

    public init(index: Int, callID: String? = nil, name: String? = nil, argumentsFragment: String) {
        self.index = index
        self.callID = callID
        self.name = name
        self.argumentsFragment = argumentsFragment
    }
}

public struct AssembledToolCall: Codable, Hashable, Sendable {
    public let callID: String
    public let name: String
    public let argumentsText: String
    public let argumentsJSON: JSONValue

    public init(callID: String, name: String, argumentsText: String, argumentsJSON: JSONValue) {
        self.callID = callID
        self.name = name
        self.argumentsText = argumentsText
        self.argumentsJSON = argumentsJSON
    }
}

public enum ToolContinuationError: Error, Equatable, Sendable, LocalizedError {
    case capabilityDisabled(String)
    case multipleOuterCalls
    case missingCallID
    case missingToolName
    case unknownTool(String)
    case invalidFragmentIndex(Int)
    case mismatchedCallMetadata(String)
    case argumentsTooLarge(Int)
    case alreadyClosed
    case noFragments
    case wrongFinishReason(String)
    case invalidArgumentsJSON(String)
    case duplicateKey(String)
    case batchError(ToolBatchError)
    case duplicateResult(String)
    case missingResult(String)
    case unexpectedResult(String)
    case resultOrderMismatch
    case mismatchedRun(String)
    case replayedCallID(String)
    case toolsNotAllowedOnContinuation
    case missingNativeCallID
    case continuationMetadataMismatch(String)
    case continuationResultsMismatch

    public var errorDescription: String? {
        switch self {
        case .capabilityDisabled(let name):
            return "Capability \(name) is not enabled for this route."
        case .multipleOuterCalls:
            return "Only one outer evidence_batch call may be assembled/continued."
        case .missingCallID:
            return "The first tool-argument fragment must carry a non-empty call id."
        case .missingToolName:
            return "The first tool-argument fragment must carry the tool name."
        case .unknownTool(let name):
            return "Unknown or disallowed tool name: \(name)."
        case .invalidFragmentIndex(let index):
            return "Invalid tool argument fragment index \(index)."
        case .mismatchedCallMetadata(let detail):
            return "Tool argument continuation metadata mismatch: \(detail)."
        case .argumentsTooLarge(let limit):
            return "Tool arguments exceed \(limit) UTF-8 bytes."
        case .alreadyClosed:
            return "The tool call is already closed."
        case .noFragments:
            return "No tool argument fragments were received."
        case .wrongFinishReason(let reason):
            return "Tool arguments may only close on finish reason toolCalls (got \(reason))."
        case .invalidArgumentsJSON(let detail):
            return "Assembled tool arguments are not strict JSON: \(detail)."
        case .duplicateKey(let key):
            return "Tool arguments contain duplicate JSON key \(key)."
        case .batchError(let error):
            return "Assembled tool batch failed validation: \(error.localizedDescription)"
        case .duplicateResult(let id):
            return "Duplicate tool result id: \(id)."
        case .missingResult(let id):
            return "Missing tool result id: \(id)."
        case .unexpectedResult(let id):
            return "Unexpected tool result id: \(id)."
        case .resultOrderMismatch:
            return "Tool results must preserve request order."
        case .mismatchedRun(let runID):
            return "Continuation belongs to a different run \(runID)."
        case .replayedCallID(let callID):
            return "Tool call id was already consumed: \(callID)."
        case .toolsNotAllowedOnContinuation:
            return "Continuation turn must not offer or define tools."
        case .missingNativeCallID:
            return "Continuation turn is missing its native tool_call_id."
        case .continuationMetadataMismatch(let detail):
            return "Continuation metadata mismatch: \(detail)."
        case .continuationResultsMismatch:
            return "Continuation results differ from the recorded tool results."
        }
    }
}

/// Accumulates provider tool-argument fragments in memory. Nothing is executed
/// or parsed as a batch until an explicit `finishReason == toolCalls` closes the
/// single outer call. It rejects parallel outer calls, interleaved indices,
/// metadata drift, oversized arguments and non-tool finish reasons.
public struct ToolArgumentAccumulator: Sendable {
    private let capabilities: ModelCapabilities
    private let maxBatchBytes: Int
    private let maxOperations: Int
    private var activeIndex: Int?
    private var callID: String?
    private var toolName: String?
    private var argumentsBuffer = ""
    private var closed = false

    public init(
        capabilities: ModelCapabilities,
        maxBatchBytes: Int = 2048,
        maxOperations: Int = 3
    ) {
        self.capabilities = capabilities
        self.maxBatchBytes = min(max(maxBatchBytes, 0), 2048)
        self.maxOperations = min(max(maxOperations, 0), 3)
    }

    public var isClosed: Bool {
        closed
    }

    public var activeCallID: String? {
        callID
    }

    public mutating func append(_ fragment: ToolArgumentFragment) throws {
        guard capabilities.permits(.nativeBatch) else {
            throw ToolContinuationError.capabilityDisabled("nativeBatch")
        }
        guard capabilities.effective(for: capabilities.route).canStreamToolArgs else {
            throw ToolContinuationError.capabilityDisabled("canStreamToolArgs")
        }
        guard !closed else {
            throw ToolContinuationError.alreadyClosed
        }
        guard fragment.index >= 0 else {
            throw ToolContinuationError.invalidFragmentIndex(fragment.index)
        }
        if let activeIndex {
            guard fragment.index == activeIndex else {
                throw ToolContinuationError.multipleOuterCalls
            }
        } else {
            guard let firstCallID = fragment.callID,
                  !firstCallID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                throw ToolContinuationError.missingCallID
            }
            guard let firstToolName = fragment.name, !firstToolName.isEmpty else {
                throw ToolContinuationError.missingToolName
            }
            guard firstToolName == "evidence_batch" else {
                throw ToolContinuationError.unknownTool(firstToolName)
            }
            activeIndex = fragment.index
            callID = firstCallID
            toolName = firstToolName
        }
        if let incomingCallID = fragment.callID, incomingCallID != callID {
            throw ToolContinuationError.mismatchedCallMetadata("call_id")
        }
        if let incomingName = fragment.name, incomingName != toolName {
            throw ToolContinuationError.mismatchedCallMetadata("name")
        }
        argumentsBuffer += fragment.argumentsFragment
        guard argumentsBuffer.utf8.count <= maxBatchBytes else {
            throw ToolContinuationError.argumentsTooLarge(maxBatchBytes)
        }
    }

    /// Closes the call only on the protocol's tool-call finish reason, then
    /// strictly parses and shape-checks the complete arguments object.
    public mutating func close(finishReason: String) throws -> AssembledToolCall {
        guard capabilities.permits(.nativeBatch) else {
            throw ToolContinuationError.capabilityDisabled("nativeBatch")
        }
        guard capabilities.effective(for: capabilities.route).canStreamToolArgs else {
            throw ToolContinuationError.capabilityDisabled("canStreamToolArgs")
        }
        guard !closed else {
            throw ToolContinuationError.alreadyClosed
        }
        guard let callID, let toolName, activeIndex != nil else {
            throw ToolContinuationError.noFragments
        }
        guard finishReason == "toolCalls" || finishReason == "tool_calls" else {
            throw ToolContinuationError.wrongFinishReason(finishReason)
        }
        guard argumentsBuffer.utf8.count <= maxBatchBytes else {
            throw ToolContinuationError.argumentsTooLarge(maxBatchBytes)
        }
        let json: JSONValue
        do {
            json = try StrictJSON.parse(
                argumentsBuffer,
                maxBytes: maxBatchBytes,
                maxDepth: 5
            )
        } catch let error as StrictJSONError {
            if case .duplicateKey(let key) = error {
                throw ToolContinuationError.duplicateKey(key)
            }
            throw ToolContinuationError.invalidArgumentsJSON(String(describing: error))
        } catch {
            throw ToolContinuationError.invalidArgumentsJSON(String(describing: error))
        }
        guard case .object(let object) = json,
              Set(object.keys) == Set<String>(["kind", "ops"]),
              case .string("tools")? = object["kind"],
              case .array(let ops)? = object["ops"],
              !ops.isEmpty,
              ops.count <= maxOperations else {
            throw ToolContinuationError.invalidArgumentsJSON("evidence_batch_shape")
        }
        guard let batch = try? ToolBatch.parse(
            rawText: argumentsBuffer,
            allowed: ToolContinuationValidator.allOperationReferences(in: ops, maxOperations: maxOperations),
            mode: .nativeBatch,
            nativeCallID: callID,
            budgets: SearchBudgets(maxToolOperations: maxOperations, maxToolBatchBytes: maxBatchBytes)
        ) else {
            // The structural parse above already succeeded; this second pass
            // only validates ids/pairs via a permissive offered map built from
            // the batch itself. A failure here is still a strict shape error.
            throw ToolContinuationError.invalidArgumentsJSON("evidence_batch_validation")
        }
        _ = batch
        closed = true
        return AssembledToolCall(
            callID: callID,
            name: toolName,
            argumentsText: argumentsBuffer,
            argumentsJSON: json
        )
    }
}

public struct ToolContinuation: Codable, Hashable, Sendable {
    public let runID: String
    public let callID: String
    public let batch: ToolBatch
    public let results: [ToolResult]
    public let turnPayload: JSONValue

    public init(
        runID: String,
        callID: String,
        batch: ToolBatch,
        results: [ToolResult],
        turnPayload: JSONValue
    ) {
        self.runID = runID
        self.callID = callID
        self.batch = batch
        self.results = results
        self.turnPayload = turnPayload
    }
}

/// Native tool continuation validator for C2. A valid continuation has exactly
/// one outer call id, an offered batch, one result for every op ID in request
/// order (including failures), and a next turn that carries the same call id
/// and results with no tool definitions.
public enum ToolContinuationValidator {
    public static func validate(
        runID: String,
        batch: ToolBatch,
        callID: String,
        results: [ToolResult],
        offered: [ToolOperationKind: String],
        capabilities: ModelCapabilities,
        budgets: SearchBudgets = .default,
        consumedCallIDs: Set<String> = []
    ) throws -> ToolContinuation {
        guard capabilities.permits(.nativeBatch) else {
            throw ToolContinuationError.capabilityDisabled("nativeBatch")
        }
        guard !runID.isEmpty else {
            throw ToolContinuationError.mismatchedRun("")
        }
        guard !callID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw ToolContinuationError.missingCallID
        }
        guard !consumedCallIDs.contains(callID) else {
            throw ToolContinuationError.replayedCallID(callID)
        }
        do {
            try batch.validate(
                allowed: offered,
                mode: .nativeBatch,
                nativeCallID: callID,
                budgets: budgets
            )
        } catch let error as ToolBatchError {
            throw ToolContinuationError.batchError(error)
        }
        try validateResults(batch: batch, results: results)
        let payload: JSONValue = .object([
            "results": .array(results.map { $0.modelResult().jsonValue() }),
            "tool_call_id": .string(callID)
        ])
        return ToolContinuation(
            runID: runID,
            callID: callID,
            batch: batch,
            results: results,
            turnPayload: payload
        )
    }

    public static func validateNextTurn(
        continuation: ToolContinuation,
        expectedRunID: String,
        allowedOperations: [ToolOperationKind: String],
        nativeToolCallID: String?,
        toolResults: [ModelToolResult]?,
        capabilities: ModelCapabilities
    ) throws {
        guard capabilities.permits(.nativeBatch) else {
            throw ToolContinuationError.capabilityDisabled("nativeBatch")
        }
        guard continuation.runID == expectedRunID else {
            throw ToolContinuationError.mismatchedRun(continuation.runID)
        }
        guard allowedOperations.isEmpty else {
            throw ToolContinuationError.toolsNotAllowedOnContinuation
        }
        guard let nativeToolCallID, !nativeToolCallID.isEmpty else {
            throw ToolContinuationError.missingNativeCallID
        }
        guard nativeToolCallID == continuation.callID else {
            throw ToolContinuationError.continuationMetadataMismatch("tool_call_id")
        }
        guard let toolResults else {
            throw ToolContinuationError.continuationResultsMismatch
        }
        let expected = continuation.results.map { $0.modelResult() }
        guard toolResults == expected else {
            throw ToolContinuationError.continuationResultsMismatch
        }
        try validateTurnPayload(
            continuation.turnPayload,
            callID: continuation.callID,
            expected: expected
        )
    }

    /// Validates a stored/checkpointed continuation before resuming it. This is
    /// separately gated by `canResumeTools`, which defaults to false.
    public static func validateResume(
        continuation: ToolContinuation,
        expectedRunID: String,
        capabilities: ModelCapabilities
    ) throws -> ToolContinuation {
        guard capabilities.permits(.nativeBatch) else {
            throw ToolContinuationError.capabilityDisabled("nativeBatch")
        }
        guard capabilities.effective(for: capabilities.route).canResumeTools else {
            throw ToolContinuationError.capabilityDisabled("canResumeTools")
        }
        guard continuation.runID == expectedRunID else {
            throw ToolContinuationError.mismatchedRun(continuation.runID)
        }
        guard !continuation.callID.isEmpty else {
            throw ToolContinuationError.missingCallID
        }
        try validateResults(batch: continuation.batch, results: continuation.results)
        try validateTurnPayload(
            continuation.turnPayload,
            callID: continuation.callID,
            expected: continuation.results.map { $0.modelResult() }
        )
        return continuation
    }

    private static func validateTurnPayload(
        _ value: JSONValue,
        callID: String,
        expected: [ModelToolResult]
    ) throws {
        guard case .object(let payload) = value,
              Set(payload.keys) == Set(["tool_call_id", "results"]),
              payload["tool_call_id"] == .string(callID),
              case .array(let resultArray)? = payload["results"],
              resultArray.count == expected.count else {
            throw ToolContinuationError.continuationMetadataMismatch("turn_payload")
        }
        guard resultArray == expected.map({ $0.jsonValue() }) else {
            throw ToolContinuationError.continuationResultsMismatch
        }
    }

    private static func validateResults(batch: ToolBatch, results: [ToolResult]) throws {
        guard !batch.ops.isEmpty else {
            throw ToolContinuationError.batchError(.wrongShape("empty_ops"))
        }
        var seenResultIDs = Set<String>()
        for result in results {
            guard seenResultIDs.insert(result.id).inserted else {
                throw ToolContinuationError.duplicateResult(result.id)
            }
        }
        let batchIDs = Set(batch.ops.map(\.id))
        for result in results where !batchIDs.contains(result.id) {
            throw ToolContinuationError.unexpectedResult(result.id)
        }
        for operation in batch.ops where !seenResultIDs.contains(operation.id) {
            throw ToolContinuationError.missingResult(operation.id)
        }
        guard results.count == batch.ops.count else {
            throw ToolContinuationError.resultOrderMismatch
        }
        for (index, operation) in batch.ops.enumerated() where results[index].id != operation.id {
            throw ToolContinuationError.resultOrderMismatch
        }
    }

    /// Used only by `ToolArgumentAccumulator.close` to check strict batch shape
    /// before a host's concrete offered-reference map is applied.
    static func allOperationReferences(
        in ops: [JSONValue],
        maxOperations: Int
    ) -> [ToolOperationKind: String] {
        var offered: [ToolOperationKind: String] = [:]
        for raw in ops.prefix(maxOperations) {
            guard case .object(let object) = raw,
                  case .string(let opName)? = object["op"],
                  let kind = ToolOperationKind(rawValue: opName),
                  case .string(let ref)? = object["ref"] else {
                continue
            }
            if offered[kind] == nil {
                offered[kind] = ref
            }
        }
        return offered
    }
}
