import Foundation

/// Generic, non-NewsBar default policy. It admits sentences from readable page
/// text and verifies only exact visible sentence quotes. Structured payloads
/// (for example points/conflicts) are deliberately rejected unless the host
/// injects its own verifier.
public struct ExactExtractionPolicy: SearchPolicyPort, Sendable {
    public let minQuoteCharacters: Int
    public let maxQuoteCharacters: Int
    private let allowsHandler: (@Sendable (SearchBoundary, RunID) async -> Bool)?

    public init(
        minQuoteCharacters: Int = 12,
        maxQuoteCharacters: Int = 300,
        allows: (@Sendable (SearchBoundary, RunID) async -> Bool)? = nil
    ) {
        self.minQuoteCharacters = max(1, minQuoteCharacters)
        self.maxQuoteCharacters = max(self.minQuoteCharacters, maxQuoteCharacters)
        self.allowsHandler = allows
    }

    public func allows(_ boundary: SearchBoundary, run: RunID) async -> Bool {
        if let allowsHandler {
            return await allowsHandler(boundary, run)
        }
        return true
    }

    public func admit(_ page: PageResult, in run: RunID) async -> AdmittedEvidence {
        guard page.succeeded else {
            return AdmittedEvidence()
        }
        let characters = Array(page.text)
        var spans: [EvidenceSpan] = []
        var index = 0
        var cursor = 0
        while cursor < characters.count {
            while cursor < characters.count, characters[cursor].isWhitespace {
                cursor += 1
            }
            guard cursor < characters.count else { break }
            let start = cursor
            while cursor < characters.count {
                let character = characters[cursor]
                cursor += 1
                if character == "\n" {
                    break
                }
                if "。！？!?".contains(character) {
                    while cursor < characters.count, "”’」』）)\"'".contains(characters[cursor]) {
                        cursor += 1
                    }
                    break
                }
                if character == "." {
                    let next = cursor < characters.count ? characters[cursor] : nil
                    if next == nil || next!.isWhitespace || "”’」』）)\"'".contains(next!) {
                        while cursor < characters.count, "”’」』）)\"'".contains(characters[cursor]) {
                            cursor += 1
                        }
                        break
                    }
                }
            }
            let raw = String(characters[start..<cursor])
                .trimmingCharacters(in: .whitespacesAndNewlines)
            guard !raw.isEmpty else { continue }
            index += 1
            spans.append(
                EvidenceSpan(
                    ref: "S\(page.source.index).\(index)",
                    sourceIndex: page.source.index,
                    text: raw
                )
            )
        }
        guard !spans.isEmpty else {
            return AdmittedEvidence()
        }
        return AdmittedEvidence(
            visibleSpans: spans,
            reservedSpans: [],
            sources: [page.source]
        )
    }

    public func verify(
        _ answer: Answer,
        against view: EvidenceView,
        in run: RunID
    ) async -> Verdict {
        switch answer.kind {
        case .structured:
            return .rejected(.unsupported, "host_policy_required_for_structured_answer")
        case .sentence(let sourceIndex, let text):
            let length = text.count
            guard length >= minQuoteCharacters, length <= maxQuoteCharacters else {
                return .rejected(.unsupported, "quote_length")
            }
            guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                return .rejected(.unsupported, "empty_quote")
            }
            guard text != answer.query else {
                return .rejected(.unsupported, "quote_equals_query")
            }
            guard !view.sources.contains(where: { $0.title == text }) else {
                return .rejected(.unsupported, "quote_equals_title")
            }
            guard let span = view.spans.first(where: {
                $0.sourceIndex == sourceIndex && $0.text == text
            }) else {
                return .rejected(.unsupported, "not_visible_exact_quote")
            }
            return .accepted(
                VerifiedAnswer(
                    units: [VerifiedUnit(ref: span.ref, text: span.text)]
                )
            )
        }
    }
}
