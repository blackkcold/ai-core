import Foundation

public enum StreamDialect: String, Codable, Hashable, Sendable {
    case sse
    case ndjson
}

public enum StreamFrameError: Error, Equatable, Sendable, LocalizedError {
    case byteLimitExceeded(Int)
    case lateData
    case invalidUTF8
    case duplicateKey(String)
    case invalidFrame(String)
    case unexpectedField(String)
    case outOfOrder(String)
    case unsupportedFinish(String)
    case incomplete(String)

    public var errorDescription: String? {
        switch self {
        case .byteLimitExceeded(let limit):
            return "Stream exceeds \(limit) bytes."
        case .lateData:
            return "Bytes arrived after the terminal stream frame."
        case .invalidUTF8:
            return "Stream contains invalid or incomplete UTF-8."
        case .duplicateKey(let key):
            return "Stream frame contains duplicate JSON key \(key)."
        case .invalidFrame(let detail):
            return "Invalid stream frame: \(detail)."
        case .unexpectedField(let field):
            return "Unexpected stream field: \(field)."
        case .outOfOrder(let detail):
            return "Out-of-order stream frame: \(detail)."
        case .unsupportedFinish(let reason):
            return "Unsupported stream finish reason: \(reason)."
        case .incomplete(let detail):
            return "Incomplete stream: \(detail)."
        }
    }
}

/// Strict incremental UTF-8 decoder. Invalid bytes, overlong encodings,
/// surrogate halves and incomplete final sequences are rejected; no replacement
/// characters are ever substituted.
private struct StrictUTF8Incremental {
    private var pending: [UInt8] = []

    mutating func decode(_ data: Data, final: Bool) throws -> String {
        pending.append(contentsOf: data)
        var output = ""
        var index = 0
        while index < pending.count {
            let first = pending[index]
            if first <= 0x7F {
                guard let scalar = UnicodeScalar(UInt32(first)) else {
                    throw StreamFrameError.invalidUTF8
                }
                output.unicodeScalars.append(scalar)
                index += 1
                continue
            }
            var length = 0
            var secondLow: UInt8 = 0x80
            var secondHigh: UInt8 = 0xBF
            switch first {
            case 0xC2...0xDF:
                length = 2
            case 0xE0:
                length = 3
                secondLow = 0xA0
            case 0xE1...0xEC:
                length = 3
            case 0xED:
                length = 3
                secondHigh = 0x9F
            case 0xEE...0xEF:
                length = 3
            case 0xF0:
                length = 4
                secondLow = 0x90
            case 0xF1...0xF3:
                length = 4
            case 0xF4:
                length = 4
                secondHigh = 0x8F
            default:
                throw StreamFrameError.invalidUTF8
            }
            guard index + length <= pending.count else {
                if final {
                    throw StreamFrameError.invalidUTF8
                }
                break
            }
            let second = pending[index + 1]
            guard second >= secondLow, second <= secondHigh else {
                throw StreamFrameError.invalidUTF8
            }
            var codePoint: UInt32 = 0
            if length == 2 {
                codePoint = (UInt32(first & 0x1F) << 6) | UInt32(second & 0x3F)
            } else {
                let third = pending[index + 2]
                guard third >= 0x80, third <= 0xBF else {
                    throw StreamFrameError.invalidUTF8
                }
                if length == 3 {
                    codePoint = (UInt32(first & 0x0F) << 12)
                        | (UInt32(second & 0x3F) << 6)
                        | UInt32(third & 0x3F)
                } else {
                    let fourth = pending[index + 3]
                    guard fourth >= 0x80, fourth <= 0xBF else {
                        throw StreamFrameError.invalidUTF8
                    }
                    codePoint = (UInt32(first & 0x07) << 18)
                        | (UInt32(second & 0x3F) << 12)
                        | (UInt32(third & 0x3F) << 6)
                        | UInt32(fourth & 0x3F)
                }
            }
            guard let scalar = UnicodeScalar(codePoint) else {
                throw StreamFrameError.invalidUTF8
            }
            output.unicodeScalars.append(scalar)
            index += length
        }
        if index > 0 {
            pending.removeFirst(index)
        }
        if final && !pending.isEmpty {
            throw StreamFrameError.invalidUTF8
        }
        return output
    }
}

/// Strict synthetic frame decoder used by the C2 text-stream path. It never
/// exposes a partial prefix for display: callers may only consume `finish()`
/// after a valid finish-stop marker followed by `[DONE]`, both complete events,
/// valid UTF-8, and no trailing bytes. `feed` only appends to a private buffer.
public final class StrictTextStreamDecoder {
    public let dialect: StreamDialect
    public let maxBytes: Int

    private var utf8 = StrictUTF8Incremental()
    private var pendingText = ""
    private var dataLines: [String] = []
    private var accumulated = ""
    private var totalBytes = 0
    private var finished = false
    private var done = false
    private var failed = false

    public init(dialect: StreamDialect = .sse, maxBytes: Int = 16384) {
        self.dialect = dialect
        self.maxBytes = maxBytes
    }

    /// Feed one transport chunk. Chunk boundaries may split UTF-8 scalars,
    /// CRLF pairs, data lines and frames arbitrarily.
    public func feed(_ data: Data) throws {
        guard !failed else {
            throw StreamFrameError.incomplete("decoder_failed")
        }
        do {
            if done && !data.isEmpty {
                throw StreamFrameError.lateData
            }
            totalBytes += data.count
            guard totalBytes <= maxBytes else {
                throw StreamFrameError.byteLimitExceeded(maxBytes)
            }
            let decoded = try utf8.decode(data, final: false)
            pendingText += decoded
            try drainCompleteLines()
        } catch {
            failed = true
            throw error
        }
    }

    /// Completes decoding and returns the full assembled text. Any error
    /// discards the private buffer; there is no partial result API.
    public func finish() throws -> String {
        guard !failed else {
            throw StreamFrameError.incomplete("decoder_failed")
        }
        do {
            let tail = try utf8.decode(Data(), final: true)
            pendingText += tail
            try drainCompleteLines()
            guard pendingText.isEmpty else {
                throw StreamFrameError.incomplete("unterminated_line")
            }
            guard dataLines.isEmpty else {
                throw StreamFrameError.incomplete("unterminated_frame")
            }
            guard finished, done else {
                throw StreamFrameError.incomplete("missing_terminator")
            }
            guard !accumulated.isEmpty else {
                throw StreamFrameError.incomplete("empty_text")
            }
            return accumulated
        } catch {
            failed = true
            throw error
        }
    }

    public static func decodeAll(
        _ chunks: [Data],
        dialect: StreamDialect = .sse,
        maxBytes: Int = 16384
    ) throws -> String {
        let decoder = StrictTextStreamDecoder(dialect: dialect, maxBytes: maxBytes)
        for chunk in chunks {
            try decoder.feed(chunk)
        }
        return try decoder.finish()
    }

    private func drainCompleteLines() throws {
        // Swift treats CRLF as one grapheme cluster, so search Unicode
        // scalars rather than Characters for the LF terminator.
        let scalars = Array(pendingText.unicodeScalars)
        var consumed = 0
        while let newlineOffset = scalars[consumed...].firstIndex(of: "\n") {
            var lineScalars = Array(scalars[consumed..<newlineOffset])
            consumed = newlineOffset + 1
            if lineScalars.last?.value == 0x0D {
                lineScalars.removeLast()
            }
            guard !lineScalars.contains(where: { $0.value == 0x0D }) else {
                throw StreamFrameError.invalidFrame("bare_carriage_return")
            }
            var line = ""
            line.unicodeScalars.append(contentsOf: lineScalars)
            try processLine(line)
        }
        if consumed > 0 {
            var remaining = ""
            remaining.unicodeScalars.append(contentsOf: scalars[consumed...])
            pendingText = remaining
        }
    }

    private func processLine(_ line: String) throws {
        guard !done else {
            throw StreamFrameError.outOfOrder("line_after_done")
        }
        switch dialect {
        case .sse:
            if line.hasPrefix(":") {
                return
            }
            if line.hasPrefix("data:") {
                var value = String(line.dropFirst(5))
                if value.hasPrefix(" ") {
                    value.removeFirst()
                }
                dataLines.append(value)
                return
            }
            if line.isEmpty {
                guard !dataLines.isEmpty else { return }
                let raw = dataLines.joined(separator: "\n")
                dataLines.removeAll(keepingCapacity: true)
                try processFrame(raw)
                return
            }
            throw StreamFrameError.unexpectedField(line)
        case .ndjson:
            if line.isEmpty {
                return
            }
            if line.hasPrefix("data:") {
                throw StreamFrameError.unexpectedField("data_prefix")
            }
            try processFrame(line)
        }
    }

    private func processFrame(_ raw: String) throws {
        if raw == "[DONE]" {
            guard finished else {
                throw StreamFrameError.outOfOrder("done_before_finish")
            }
            guard !done else {
                throw StreamFrameError.outOfOrder("duplicate_done")
            }
            done = true
            return
        }
        guard !done else {
            throw StreamFrameError.outOfOrder("frame_after_done")
        }
        guard !finished else {
            throw StreamFrameError.outOfOrder("frame_after_finish")
        }
        let value: JSONValue
        do {
            value = try StrictJSON.parse(raw, maxBytes: maxBytes, maxDepth: 8)
        } catch let error as StrictJSONError {
            if case .duplicateKey(let key) = error {
                throw StreamFrameError.duplicateKey(key)
            }
            throw StreamFrameError.invalidFrame("json")
        } catch {
            throw StreamFrameError.invalidFrame("json")
        }
        guard case .object(let object) = value, object.count == 1 else {
            throw StreamFrameError.invalidFrame("frame_shape")
        }
        if let delta = object["delta"] {
            guard case .string(let text) = delta else {
                throw StreamFrameError.invalidFrame("delta_type")
            }
            accumulated += text
            return
        }
        if let finish = object["finish"] {
            guard case .string(let reason) = finish else {
                throw StreamFrameError.invalidFrame("finish_type")
            }
            guard reason == "stop" else {
                throw StreamFrameError.unsupportedFinish(reason)
            }
            finished = true
            return
        }
        throw StreamFrameError.invalidFrame("unexpected_field")
    }
}
