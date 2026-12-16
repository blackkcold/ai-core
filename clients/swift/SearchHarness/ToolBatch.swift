import Foundation

public enum ToolOperationKind: String, Codable, Hashable, Sendable, CaseIterable {
    case quote
    case compare
    case read
    case search

    public var isNetworkOperation: Bool {
        self == .read || self == .search
    }
}

public struct ToolOperation: Codable, Hashable, Sendable {
    public let id: String
    public let op: ToolOperationKind
    public let ref: String

    public init(id: String, op: ToolOperationKind, ref: String) {
        self.id = id
        self.op = op
        self.ref = ref
    }
}

/// A single, already validated `evidence_batch` call. The library validates
/// the entire batch before executing any operation and never executes a
/// partially valid batch.
public struct ToolBatch: Codable, Hashable, Sendable {
    public let ops: [ToolOperation]

    public init(ops: [ToolOperation]) {
        self.ops = ops
    }
}

public enum ToolResultCode: String, Codable, Hashable, Sendable {
    case ok
    case same
    case conflict
    case incomparable
    case noEvidence
    case failed
    case denied

    /// Whether the operation counts as a readable dispatch for the successful
    /// page ticket (even if downstream admission rejected the material).
    public var consumedReadablePage: Bool {
        self != .failed && self != .denied
    }
}

public struct ToolResult: Codable, Hashable, Sendable {
    public let id: String
    public let code: ToolResultCode
    public let output: JSONValue?
    public let admitted: AdmittedEvidence?

    public init(
        id: String,
        code: ToolResultCode,
        output: JSONValue? = nil,
        admitted: AdmittedEvidence? = nil
    ) {
        self.id = id
        self.code = code
        self.output = output
        self.admitted = admitted
    }

    public func modelResult() -> ModelToolResult {
        if case .string(let text)? = output {
            return ModelToolResult(id: id, code: code, output: nil, text: text)
        }
        return ModelToolResult(id: id, code: code, output: output, text: nil)
    }
}

public enum ToolBatchError: Error, Equatable, Sendable, LocalizedError {
    case byteLimitExceeded(Int)
    case depthExceeded(Int)
    case duplicateKey(String)
    case invalidJSON(String)
    case wrongShape(String)
    case toolsNotPermitted
    case unknownOperation(String)
    case invalidOperationID(String)
    case duplicateOperationID(String)
    case operationNotOffered(op: String, ref: String)
    case duplicateOperation(op: String, ref: String)
    case tooManyOperations(Int)
    case multipleNetworkOperations
    case missingNativeCallID
    case unexpectedNativeCallID

    public var errorDescription: String? {
        switch self {
        case .byteLimitExceeded(let limit):
            return "Tool batch exceeds \(limit) bytes."
        case .depthExceeded(let limit):
            return "Tool batch exceeds JSON depth \(limit)."
        case .duplicateKey(let key):
            return "Tool batch contains duplicate key \(key)."
        case .invalidJSON(let detail):
            return "Tool batch is not strict JSON: \(detail)."
        case .wrongShape(let detail):
            return "Tool batch has an invalid shape: \(detail)."
        case .toolsNotPermitted:
            return "Tools are not permitted for this mode/turn."
        case .unknownOperation(let op):
            return "Unknown tool operation: \(op)."
        case .invalidOperationID(let id):
            return "Invalid tool operation id: \(id)."
        case .duplicateOperationID(let id):
            return "Duplicate tool operation id: \(id)."
        case .operationNotOffered(let op, let ref):
            return "Operation \(op) is not offered for reference \(ref)."
        case .duplicateOperation(let op, let ref):
            return "Duplicate operation \(op):\(ref)."
        case .tooManyOperations(let limit):
            return "Tool batch exceeds \(limit) operations."
        case .multipleNetworkOperations:
            return "Tool batch contains more than one network operation."
        case .missingNativeCallID:
            return "Native batch requires exactly one non-empty outer call id."
        case .unexpectedNativeCallID:
            return "Non-native batch must not carry a native call id."
        }
    }
}

public extension ToolBatch {
    /// Strictly parses a text tool envelope and validates the entire batch.
    /// Any unknown key, duplicate JSON key/op id/pair, unoffered reference,
    /// arbitrary URL, fourth operation, multiple network operations or wrong
    /// call-id metadata rejects the whole batch without executing anything.
    static func parse(
        rawText: String,
        allowed: [ToolOperationKind: String],
        mode: SearchMode,
        nativeCallID: String?,
        budgets: SearchBudgets = .default
    ) throws -> ToolBatch {
        let byteCount = rawText.utf8.count
        guard byteCount <= budgets.maxToolBatchBytes else {
            throw ToolBatchError.byteLimitExceeded(budgets.maxToolBatchBytes)
        }
        guard mode == .jsonBatch || mode == .nativeBatch else {
            throw ToolBatchError.toolsNotPermitted
        }
        let root: JSONValue
        do {
            root = try StrictJSON.parse(
                rawText,
                maxBytes: budgets.maxModelReplyBytes,
                maxDepth: budgets.maxToolJSONDepth
            )
        } catch let error as StrictJSONError {
            switch error {
            case .duplicateKey(let key):
                throw ToolBatchError.duplicateKey(key)
            case .depthExceeded(let limit):
                throw ToolBatchError.depthExceeded(limit)
            case .byteLimitExceeded(let limit):
                throw ToolBatchError.byteLimitExceeded(limit)
            default:
                throw ToolBatchError.invalidJSON(String(describing: error))
            }
        } catch {
            throw ToolBatchError.invalidJSON(String(describing: error))
        }
        guard case .object(let object) = root else {
            throw ToolBatchError.wrongShape("root")
        }
        guard Set(object.keys) == Set<String>(["kind", "ops"]) else {
            throw ToolBatchError.wrongShape("root_keys")
        }
        guard case .string("tools")? = object["kind"] else {
            throw ToolBatchError.wrongShape("kind")
        }
        guard case .array(let rawOps)? = object["ops"] else {
            throw ToolBatchError.wrongShape("ops")
        }
        guard !rawOps.isEmpty else {
            throw ToolBatchError.wrongShape("empty_ops")
        }
        guard rawOps.count <= budgets.maxToolOperations else {
            throw ToolBatchError.tooManyOperations(budgets.maxToolOperations)
        }
        var ops: [ToolOperation] = []
        for rawOp in rawOps {
            guard case .object(let opObject) = rawOp else {
                throw ToolBatchError.wrongShape("operation")
            }
            guard Set(opObject.keys) == Set<String>(["id", "op", "ref"]) else {
                throw ToolBatchError.wrongShape("operation_keys")
            }
            guard case .string(let id)? = opObject["id"],
                  case .string(let opName)? = opObject["op"],
                  case .string(let ref)? = opObject["ref"] else {
                throw ToolBatchError.wrongShape("operation_types")
            }
            guard let kind = ToolOperationKind(rawValue: opName) else {
                throw ToolBatchError.unknownOperation(opName)
            }
            ops.append(ToolOperation(id: id, op: kind, ref: ref))
        }
        let batch = ToolBatch(ops: ops)
        try batch.validate(
            allowed: allowed,
            mode: mode,
            nativeCallID: nativeCallID,
            budgets: budgets
        )
        return batch
    }

    /// Validates an in-memory batch with the same rules as strict parsing
    /// (except raw byte counting, which is already enforced by `parse`).
    func validate(
        allowed: [ToolOperationKind: String],
        mode: SearchMode,
        nativeCallID: String?,
        budgets: SearchBudgets = .default
    ) throws {
        guard mode == .jsonBatch || mode == .nativeBatch else {
            throw ToolBatchError.toolsNotPermitted
        }
        if mode == .nativeBatch {
            guard let callID = nativeCallID,
                  !callID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                throw ToolBatchError.missingNativeCallID
            }
        } else if nativeCallID != nil {
            throw ToolBatchError.unexpectedNativeCallID
        }
        guard !ops.isEmpty else {
            throw ToolBatchError.wrongShape("empty_ops")
        }
        guard ops.count <= budgets.maxToolOperations else {
            throw ToolBatchError.tooManyOperations(budgets.maxToolOperations)
        }
        var seenIDs = Set<String>()
        var seenPairs = Set<String>()
        var networkCount = 0
        for operation in ops {
            guard ToolBatch.isValidOperationID(operation.id) else {
                throw ToolBatchError.invalidOperationID(operation.id)
            }
            guard seenIDs.insert(operation.id).inserted else {
                throw ToolBatchError.duplicateOperationID(operation.id)
            }
            let pairKey = operation.op.rawValue + "\u{1F}" + operation.ref
            guard seenPairs.insert(pairKey).inserted else {
                throw ToolBatchError.duplicateOperation(op: operation.op.rawValue, ref: operation.ref)
            }
            guard let offeredRef = allowed[operation.op], offeredRef == operation.ref else {
                throw ToolBatchError.operationNotOffered(op: operation.op.rawValue, ref: operation.ref)
            }
            if operation.op.isNetworkOperation {
                networkCount += 1
            }
        }
        guard networkCount <= 1 else {
            throw ToolBatchError.multipleNetworkOperations
        }
    }

    static func isValidOperationID(_ id: String) -> Bool {
        guard !id.isEmpty, id.utf8.count <= 32 else { return false }
        for byte in id.utf8 {
            let isUpper = byte >= 65 && byte <= 90
            let isLower = byte >= 97 && byte <= 122
            let isDigit = byte >= 48 && byte <= 57
            let isMark = byte == 45 || byte == 95 // - _
            if !(isUpper || isLower || isDigit || isMark) {
                return false
            }
        }
        return true
    }
}
