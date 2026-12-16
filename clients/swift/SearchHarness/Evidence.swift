import Foundation

/// Identifier used to correlate events for one execution. It is opaque to the
/// library and is never included in the provider-facing prompt payload.
public typealias RunID = String
public typealias CandidateID = String

public enum EvidenceValidationError: Error, Equatable, Sendable, LocalizedError {
    case invalidRevision(Int)
    case invalidSourceIndex(Int)
    case emptySourceID
    case duplicateSourceIndex(Int)
    case duplicateSourceID(String)
    case invalidSpanRef(String)
    case emptySpanText(String)
    case duplicateSpanRef(String)
    case unknownSourceIndex(Int)
    case invalidReservedSpanRef(String)
    case budgetExceeded(String)

    public var errorDescription: String? {
        switch self {
        case .invalidRevision(let value):
            return "Evidence revision must be >= 1 (got \(value))."
        case .invalidSourceIndex(let value):
            return "Source index must be >= 1 (got \(value))."
        case .emptySourceID:
            return "Source id must not be empty."
        case .duplicateSourceIndex(let value):
            return "Duplicate source index \(value)."
        case .duplicateSourceID(let value):
            return "Duplicate source id \(value)."
        case .invalidSpanRef(let ref):
            return "Invalid evidence span reference: \(ref)."
        case .emptySpanText(let ref):
            return "Evidence span \(ref) has no text."
        case .duplicateSpanRef(let ref):
            return "Duplicate evidence span reference: \(ref)."
        case .unknownSourceIndex(let value):
            return "Evidence span refers to an unknown source index \(value)."
        case .invalidReservedSpanRef(let ref):
            return "Invalid or duplicate reserved span reference: \(ref)."
        case .budgetExceeded(let reason):
            return "Evidence budget exceeded: \(reason)."
        }
    }
}

/// A source as displayed/cited by the host. `index` is the stable display
/// number used by prompts and answer payloads; it must not be rebound to a
/// different source during a run.
public struct SourceReference: Codable, Hashable, Sendable {
    public let index: Int
    public let id: String
    public let title: String
    public let url: String?

    public init(index: Int, id: String, title: String, url: String? = nil) {
        self.index = index
        self.id = id
        self.title = title
        self.url = url
    }
}

/// One immutable, admitted sentence/window. `ref` is the stable sentence ID
/// (for example `S1.2`) used by both the visible map and tool references.
/// Context is advisory for tools and is never silently merged into `text`.
public struct EvidenceSpan: Codable, Hashable, Sendable {
    public let ref: String
    public let sourceIndex: Int
    public let text: String
    public let contextBefore: String?
    public let contextAfter: String?

    public init(
        ref: String,
        sourceIndex: Int,
        text: String,
        contextBefore: String? = nil,
        contextAfter: String? = nil
    ) {
        self.ref = ref
        self.sourceIndex = sourceIndex
        self.text = text
        self.contextBefore = contextBefore
        self.contextAfter = contextAfter
    }
}

/// Evidence returned by a policy admission or by a host tool implementation.
/// `visibleSpans` may be displayed to the model and verified against; reserved
/// spans remain hidden until a quote/read operation reveals them.
public struct AdmittedEvidence: Codable, Hashable, Sendable {
    public let visibleSpans: [EvidenceSpan]
    public let reservedSpans: [EvidenceSpan]
    public let sources: [SourceReference]
    public let compareGroups: [CompareGroup]

    public init(
        visibleSpans: [EvidenceSpan] = [],
        reservedSpans: [EvidenceSpan] = [],
        sources: [SourceReference] = [],
        compareGroups: [CompareGroup] = []
    ) {
        self.visibleSpans = visibleSpans
        self.reservedSpans = reservedSpans
        self.sources = sources
        self.compareGroups = compareGroups
    }
}

/// Immutable model-visible evidence at one revision. The same value is used to
/// build the model prompt, execute tools, and verify the final answer.
public struct EvidenceView: Codable, Hashable, Sendable {
    public let revision: Int
    public let spans: [EvidenceSpan]
    public let sources: [SourceReference]

    public init(revision: Int, spans: [EvidenceSpan], sources: [SourceReference]) throws {
        guard revision >= 1 else {
            throw EvidenceValidationError.invalidRevision(revision)
        }
        var sourceIndices = Set<Int>()
        var sourceIDs = Set<String>()
        for source in sources {
            guard source.index >= 1 else {
                throw EvidenceValidationError.invalidSourceIndex(source.index)
            }
            guard !source.id.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                throw EvidenceValidationError.emptySourceID
            }
            guard sourceIndices.insert(source.index).inserted else {
                throw EvidenceValidationError.duplicateSourceIndex(source.index)
            }
            guard sourceIDs.insert(source.id).inserted else {
                throw EvidenceValidationError.duplicateSourceID(source.id)
            }
        }
        var refs = Set<String>()
        for span in spans {
            guard EvidenceView.isValidStableReference(span.ref) else {
                throw EvidenceValidationError.invalidSpanRef(span.ref)
            }
            guard refs.insert(span.ref).inserted else {
                throw EvidenceValidationError.duplicateSpanRef(span.ref)
            }
            guard !span.text.isEmpty else {
                throw EvidenceValidationError.emptySpanText(span.ref)
            }
            guard sourceIndices.contains(span.sourceIndex) else {
                throw EvidenceValidationError.unknownSourceIndex(span.sourceIndex)
            }
        }
        // The text of a span is the exact visible sentence. Context fields are
        // optional and never become part of the verified text.
        self.revision = revision
        self.spans = spans
        self.sources = sources
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        let revision = try container.decode(Int.self, forKey: .revision)
        let spans = try container.decode([EvidenceSpan].self, forKey: .spans)
        let sources = try container.decode([SourceReference].self, forKey: .sources)
        try self.init(revision: revision, spans: spans, sources: sources)
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(revision, forKey: .revision)
        try container.encode(spans, forKey: .spans)
        try container.encode(sources, forKey: .sources)
    }

    public enum CodingKeys: String, CodingKey {
        case revision
        case spans
        case sources
    }

    /// Ordered `ref -> exact text` map used by delivery consumers and validators.
    public var visible: [String: String] {
        var result: [String: String] = [:]
        for span in spans {
            result[span.ref] = span.text
        }
        return result
    }

    public func span(forRef ref: String) -> EvidenceSpan? {
        spans.first { $0.ref == ref }
    }

    public func source(index: Int) -> SourceReference? {
        sources.first { $0.index == index }
    }

    /// Provider-facing evidence object: `{ "1": ["sentence", ...], "2": [...] }`.
    /// Only visible spans are included; hidden reserved spans never leak here.
    public func promptEvidenceObject() -> JSONValue {
        var grouped: [Int: [JSONValue]] = [:]
        for span in spans {
            grouped[span.sourceIndex, default: []].append(.string(span.text))
        }
        var object: [String: JSONValue] = [:]
        for index in grouped.keys.sorted() {
            object[String(index)] = .array(grouped[index] ?? [])
        }
        return .object(object)
    }

    /// Validates the character budgets for the prompt-visible evidence. Limits
    /// are counted in Swift `Character`s, not UTF-8 bytes. Duplicate text is
    /// checked both as a distinct union and as repeated prompt content.
    public func validateBudget(_ budgets: SearchBudgets) throws {
        var perSource: [Int: Int] = [:]
        var distinctTexts = Set<String>()
        var totalCharacters = 0
        for span in spans {
            let count = span.text.count
            perSource[span.sourceIndex, default: 0] += count
            distinctTexts.insert(span.text)
            totalCharacters += count
        }
        for (sourceIndex, count) in perSource where count > budgets.maxVisibleCharactersPerPage {
            throw EvidenceValidationError.budgetExceeded(
                "source \(sourceIndex) has \(count) visible characters; limit \(budgets.maxVisibleCharactersPerPage)"
            )
        }
        let distinctCharacters = distinctTexts.reduce(0) { $0 + $1.count }
        if distinctCharacters > budgets.maxDistinctVisibleCharacters {
            throw EvidenceValidationError.budgetExceeded(
                "distinct visible characters \(distinctCharacters); limit \(budgets.maxDistinctVisibleCharacters)"
            )
        }
        if totalCharacters > budgets.maxDistinctVisibleCharacters {
            throw EvidenceValidationError.budgetExceeded(
                "prompt-visible characters \(totalCharacters); limit \(budgets.maxDistinctVisibleCharacters)"
            )
        }
    }

    /// Builds the next revision by appending previously unseen spans and new
    /// source references. Existing references can never be rebound or changed.
    func adding(
        visibleSpans newSpans: [EvidenceSpan],
        sources newSources: [SourceReference],
        revision nextRevision: Int
    ) throws -> EvidenceView {
        var mergedSources = sources
        var sourceByIndex: [Int: SourceReference] = [:]
        var sourceIndexByID: [String: Int] = [:]
        var spanByRef: [String: EvidenceSpan] = [:]
        for source in sources {
            sourceByIndex[source.index] = source
            sourceIndexByID[source.id] = source.index
        }
        for span in spans {
            spanByRef[span.ref] = span
        }
        for source in newSources {
            if let existing = sourceByIndex[source.index] {
                guard existing == source else {
                    throw EvidenceValidationError.duplicateSourceIndex(source.index)
                }
            } else if let existingIndex = sourceIndexByID[source.id] {
                guard existingIndex == source.index else {
                    throw EvidenceValidationError.duplicateSourceID(source.id)
                }
            } else {
                mergedSources.append(source)
                sourceByIndex[source.index] = source
                sourceIndexByID[source.id] = source.index
            }
        }
        var added: [EvidenceSpan] = []
        var seenNewRefs = Set<String>()
        for span in newSpans {
            if let existing = spanByRef[span.ref] {
                guard existing == span else {
                    throw EvidenceValidationError.duplicateSpanRef(span.ref)
                }
                continue // idempotent re-delivery of an existing span
            }
            guard seenNewRefs.insert(span.ref).inserted else {
                throw EvidenceValidationError.duplicateSpanRef(span.ref)
            }
            added.append(span)
            spanByRef[span.ref] = span
        }
        mergedSources.sort { $0.index < $1.index }
        let mergedSpans = spans + added
        return try EvidenceView(revision: nextRevision, spans: mergedSpans, sources: mergedSources)
    }

    static func isValidStableReference(_ ref: String) -> Bool {
        guard !ref.isEmpty, ref.count <= 64 else { return false }
        for scalar in ref.unicodeScalars {
            let value = scalar.value
            let isUpper = value >= 65 && value <= 90
            let isLower = value >= 97 && value <= 122
            let isDigit = value >= 48 && value <= 57
            let isMark = value == 46 || value == 95 || value == 45 // . _ -
            if !(isUpper || isLower || isDigit || isMark) {
                return false
            }
        }
        return true
    }
}

public struct EvidenceSnapshot: Codable, Hashable, Sendable {
    public let view: EvidenceView
    public let reservedSpans: [EvidenceSpan]
    public let compareGroups: [CompareGroup]
    public let candidates: [SearchCandidate]
    /// Candidate IDs that were already read by the host before this snapshot
    /// was handed to the executor; they are not offered to the `read` tool.
    public let readCandidateIDs: [String]
    public let searchSlots: [QuerySlot]

    public init(
        view: EvidenceView,
        reservedSpans: [EvidenceSpan] = [],
        compareGroups: [CompareGroup] = [],
        candidates: [SearchCandidate] = [],
        readCandidateIDs: [String] = [],
        searchSlots: [QuerySlot] = []
    ) {
        self.view = view
        self.reservedSpans = reservedSpans
        self.compareGroups = compareGroups
        self.candidates = candidates
        self.readCandidateIDs = readCandidateIDs
        self.searchSlots = searchSlots
    }
}

public struct SearchCandidate: Codable, Hashable, Sendable {
    public let id: String
    public let title: String
    public let snippet: String
    public let url: String?

    public init(id: String, title: String, snippet: String = "", url: String? = nil) {
        self.id = id
        self.title = title
        self.snippet = snippet
        self.url = url
    }
}

public struct CandidateBatch: Codable, Hashable, Sendable {
    public let candidates: [SearchCandidate]

    public init(candidates: [SearchCandidate]) {
        self.candidates = candidates
    }

    public init(_ candidates: [SearchCandidate]) {
        self.candidates = candidates
    }
}

/// A single comparable fact. Only facts with identical subject, metric,
/// period, unit and basis are comparable; the library never converts units or
/// swaps the basis automatically.
public struct ComparableFact: Codable, Hashable, Sendable {
    public let subject: String
    public let metric: String
    public let period: String
    public let unit: String
    public let basis: String
    public let value: Double

    public init(
        subject: String,
        metric: String,
        period: String,
        unit: String,
        basis: String,
        value: Double
    ) {
        self.subject = subject
        self.metric = metric
        self.period = period
        self.unit = unit
        self.basis = basis
        self.value = value
    }

    public func compare(to other: ComparableFact) -> ToolResultCode {
        guard subject == other.subject,
              metric == other.metric,
              period == other.period,
              unit == other.unit,
              basis == other.basis else {
            return .incomparable
        }
        return value == other.value ? .same : .conflict
    }

    public func jsonValue() -> JSONValue {
        .object([
            "subject": .string(subject),
            "metric": .string(metric),
            "period": .string(period),
            "unit": .string(unit),
            "basis": .string(basis),
            "value": .double(value)
        ])
    }
}

public struct CompareGroup: Codable, Hashable, Sendable {
    public let id: String
    public let left: ComparableFact
    public let right: ComparableFact

    public init(id: String, left: ComparableFact, right: ComparableFact) {
        self.id = id
        self.left = left
        self.right = right
    }
}
