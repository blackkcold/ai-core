import XCTest
import AICoreSearch

// Example host for a single run. Only evidence spans may contain body text.
// A real host must control the query, titles, repair and operation metadata too.
private actor DisclosurePort: SearchModelPort {
    enum Denied: Error { case policy, identity, limit }
    let run: RunID
    let limit: Int
    private var authorized = false
    private var bindings: [Int: SourceReference] = [:]
    private var disclosed = Set<Int>()
    private(set) var dispatches = 0

    init(run: RunID, limit: Int) {
        self.run = run
        self.limit = limit
    }

    func authorize(_ allowed: Bool) { authorized = allowed }

    func reply(to turn: ModelTurn, permit: DispatchPermit) async throws -> ModelReply {
        guard permit.kind == .model, permit.runID == run, authorized,
              (turn.toolResults ?? []).allSatisfy({ $0.output == nil && $0.text == nil })
        else { throw Denied.policy }

        var next = bindings
        for source in turn.evidence.sources {
            if let prior = next[source.index], prior != source { throw Denied.identity }
            next[source.index] = source
        }
        guard Set(next.values.map(\.id)).count == next.count else { throw Denied.identity }
        let proposed = disclosed.union(turn.evidence.spans.map(\.sourceIndex))
        guard proposed.count <= limit else { throw Denied.limit }

        // No suspension from authorization through the simulated handoff.
        _ = turn.promptJSONString()
        try Task.checkCancellation()
        try permit.redeem()
        bindings = next
        disclosed = proposed
        dispatches += 1  // synthetic send, never refund an uncertain dispatch
        return ModelReply(rawText: "fixture")
    }
}

final class DisclosurePortTests: XCTestCase {
    private func permit(_ id: String, run: String = "run") -> DispatchPermit {
        DispatchPermit(id: id, runID: run, kind: .model, deadline: 10, clock: SearchClock { 1 })
    }

    private func turn(_ indices: [Int], revision: Int = 1, replacement: String? = nil,
                      results: [ModelToolResult]? = nil) throws -> ModelTurn {
        let sources = indices.map { SourceReference(index: $0, id: replacement ?? "s\($0)", title: "Title") }
        let spans = indices.map { EvidenceSpan(ref: "s\($0).1", sourceIndex: $0, text: "Body \($0)") }
        let view = try EvidenceView(revision: revision, spans: spans, sources: sources)
        return ModelTurn(turnNumber: revision, purpose: revision == 1 ? .answer : .answerAfterTools,
                         query: "fixture", language: "en", answerFormat: .sentenceEnvelope,
                         evidence: view, toolResults: results)
    }

    private func blocked(_ port: DisclosurePort, _ turn: ModelTurn, _ ticket: DispatchPermit) async {
        do {
            _ = try await port.reply(to: turn, permit: ticket)
            XCTFail("Unexpected dispatch")
        } catch {
            XCTAssertFalse(ticket.isRedeemed)
        }
    }

    func testReadCapacityDoesNotAuthorizeDisclosure() async throws {
        let budgets = SearchBudgets(maxReadDispatches: 4, maxSuccessfulPages: 4)
        let initial = try turn([1])
        let supplement = try turn([1, 2], revision: 2)
        try supplement.evidence.validateBudget(budgets)
        XCTAssertTrue(supplement.promptJSONString().contains("Body 2"))
        let port = DisclosurePort(run: "run", limit: 1)
        await blocked(port, initial, permit("local-only"))
        await port.authorize(true)
        _ = try await port.reply(to: initial, permit: permit("initial"))
        await blocked(port, supplement, permit("over"))
        // Even a host passing only the incremental page cannot reset the count.
        await blocked(port, try turn([2], revision: 2), permit("increment"))
        await blocked(port, try turn([1], replacement: "other"), permit("rebind"))
        await blocked(port, try turn([2], replacement: "s1"), permit("reindex"))
        _ = try await port.reply(to: try turn([1], revision: 2), permit: permit("repeat"))
        let sent = await port.dispatches
        XCTAssertEqual(sent, 2)
    }

    func testLastBoundaryAndUnattributedToolBody() async throws {
        let port = DisclosurePort(run: "run", limit: 2)
        await port.authorize(true)
        _ = try await port.reply(to: try turn([1]), permit: permit("initial"))
        let next = try turn([1, 2], revision: 2)
        let ticket = permit("revoked")
        ticket.revoke()
        await blocked(port, next, ticket)
        await blocked(port, next, permit("foreign", run: "other"))
        let result = ModelToolResult(id: "x", code: .ok, text: "unattributed body")
        await blocked(port, try turn([1], revision: 2, results: [result]), permit("tool"))
        let cancelled = permit("cancelled")
        let task = Task {
            withUnsafeCurrentTask { $0?.cancel() }
            return try await port.reply(to: next, permit: cancelled)
        }
        do {
            _ = try await task.value
            XCTFail("Cancelled dispatch")
        } catch is CancellationError {
            XCTAssertFalse(cancelled.isRedeemed)
        }
        await port.authorize(false)
        await blocked(port, next, permit("policy"))
        let sent = await port.dispatches
        XCTAssertEqual(sent, 1)
    }
}
