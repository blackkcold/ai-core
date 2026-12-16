import XCTest
@testable import AICoreSearch

final class FramesTests: XCTestCase {
    private let first = Data(": ping\r\ndata: {\"delta\":\r\ndata: \"星港\"}\r\n\r\n".utf8)
    private let second = Data("data: {\"delta\":\"图书馆\"}\n\n".utf8)
    private let stop = Data("data: {\"finish\":\"stop\"}\n\n".utf8)
    private let done = Data("data: [DONE]\n\n".utf8)

    private func concatenated(_ parts: [Data]) -> Data {
        var result = Data()
        for part in parts {
            result.append(part)
        }
        return result
    }

    private func assertStreamThrows(
        _ chunks: [Data],
        dialect: StreamDialect = .sse,
        maxBytes: Int = 16384,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        XCTAssertThrowsError(
            try StrictTextStreamDecoder.decodeAll(chunks, dialect: dialect, maxBytes: maxBytes),
            file: file,
            line: line
        ) { error in
            XCTAssertTrue(error is StreamFrameError, "expected StreamFrameError, got \(error)", file: file, line: line)
        }
    }

    func testEverySplitIncludingUTF8AndCRLFAssemblesFullText() throws {
        let stream = concatenated([first, second, stop, done])
        for split in 0...stream.count {
            let prefix = Data(stream.prefix(split))
            let suffix = Data(stream.suffix(from: split))
            let decoded = try StrictTextStreamDecoder.decodeAll([prefix, suffix])
            XCTAssertEqual(decoded, "星港图书馆", "split \(split)")
        }
        let byteChunks = stream.map { Data([$0]) }
        XCTAssertEqual(try StrictTextStreamDecoder.decodeAll(byteChunks), "星港图书馆")
        XCTAssertEqual(
            try StrictTextStreamDecoder.decodeAll([first, second, stop, done, Data()]),
            "星港图书馆"
        )
    }

    func testEOFAndTerminatorsAreDistinct() {
        assertStreamThrows([first])
        assertStreamThrows([first, stop])
        assertStreamThrows([first, done])
        assertStreamThrows([first, stop, Data(done.dropLast())])
        assertStreamThrows([first, stop, second, done])
        assertStreamThrows([first, stop, stop, done])
        assertStreamThrows([first, Data("data: {\"finish\":\"length\"}\n\n".utf8), done])
        assertStreamThrows([first]
            + [Data("data: {\"finish\":\"tool_calls\"}\n\n".utf8), done])
        // EOF itself is never a successful end, even with a complete delta.
        assertStreamThrows([Data("data: {\"delta\":\"星港\"}\n\n".utf8)])
    }

    func testBadFramesNeverExposePrefix() {
        let invalidUTF8: Data = {
            var data = Data("data: {\"delta\":\"".utf8)
            data.append(0xFF)
            data.append(contentsOf: Data("\"}\n\n".utf8))
            return data
        }()
        let badFrames: [Data] = [
            Data("data: {\"error\":\"limit\"}\n\n".utf8),
            Data("data: broken\n\n".utf8),
            invalidUTF8,
            Data("data: {\"tool\":\"q\"}\n\n".utf8),
            Data("data: {\"delta\":\"a\",\"delta\":\"b\"}\n\n".utf8),
            Data("data: {\"choices\":[]}\n\n".utf8),
            Data(String(repeating: "x", count: 16385).utf8),
            Data("event: message\ndata: {\"delta\":\"a\"}\n\n".utf8),
            Data("data: {\"delta\":\"a\"}\rdata: {\"delta\":\"b\"}\n\n".utf8)
        ]
        for (index, frame) in badFrames.enumerated() {
            assertStreamThrows([first, frame, stop, done])
            XCTAssertThrowsError(try StrictTextStreamDecoder.decodeAll([Data("data: {\"delta\":\"星港\"}\n\n".utf8), frame])) { _ in }
            _ = index
        }
        // Incomplete multi-byte UTF-8 at EOF is rejected too.
        assertStreamThrows([Data([0xE6, 0x98])])
    }

    func testOutOfOrderAndLateBytesAreRejected() {
        assertStreamThrows([first, done, stop])
        assertStreamThrows([first, stop, second, done])
        assertStreamThrows([first, stop, stop, done])
        assertStreamThrows([first, stop, done, Data("data: {\"delta\":\"x\"}\n\n".utf8)])
        assertStreamThrows([first, stop, done, Data(" ".utf8)])
        // An unclosed SSE event at EOF is incomplete.
        assertStreamThrows([first, Data("data: {\"delta\":\"晚\"}".utf8)])
        assertStreamThrows([first, Data("data: {\"finish\":\"stop\"}\n".utf8)])
    }

    func testByteLimitAndFailedDecoderStayFailed() throws {
        let limited = StrictTextStreamDecoder(maxBytes: 10)
        XCTAssertThrowsError(try limited.feed(Data("data: {\"delta\":\"a\"}\n\n".utf8))) { error in
            XCTAssertEqual(error as? StreamFrameError, .byteLimitExceeded(10))
        }
        XCTAssertThrowsError(try limited.finish()) { error in
            XCTAssertEqual(error as? StreamFrameError, .incomplete("decoder_failed"))
        }
    }

    func testNDJSONDialectIsSeparateAndStrict() throws {
        let ndjson = Data(
            "{\"delta\":\"星港\"}\n{\"delta\":\"图书馆\"}\r\n{\"finish\":\"stop\"}\n[DONE]\n".utf8
        )
        XCTAssertEqual(try StrictTextStreamDecoder.decodeAll([ndjson], dialect: .ndjson), "星港图书馆")
        let byteChunks = ndjson.map { Data([$0]) }
        XCTAssertEqual(try StrictTextStreamDecoder.decodeAll(byteChunks, dialect: .ndjson), "星港图书馆")
        assertStreamThrows([Data("{\"delta\":\"星港\"}\n{\"finish\":\"stop\"}\n".utf8)], dialect: .ndjson)
        assertStreamThrows([Data("{\"kind\":\"tools\"}\n".utf8)], dialect: .ndjson)
        assertStreamThrows([Data("data: {\"delta\":\"x\"}\n".utf8)], dialect: .ndjson)
        assertStreamThrows([Data("{\"delta\":\"a\",\"delta\":\"b\"}\n".utf8)], dialect: .ndjson)
        assertStreamThrows([Data("{\"finish\":\"length\"}\n[DONE]\n".utf8)], dialect: .ndjson)
    }
}
