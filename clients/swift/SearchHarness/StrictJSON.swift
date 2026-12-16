import Foundation

/// Minimal JSON value used for host-defined structured answers, tool outputs
/// and provider prompt payloads. It is intentionally independent of NewsBar.
public enum JSONValue: Hashable, Sendable {
    case null
    case bool(Bool)
    case int(Int)
    case double(Double)
    case string(String)
    case array([JSONValue])
    case object([String: JSONValue])

    public subscript(key: String) -> JSONValue? {
        guard case .object(let object) = self else { return nil }
        return object[key]
    }

    public var stringValue: String? {
        guard case .string(let value) = self else { return nil }
        return value
    }

    public var intValue: Int? {
        guard case .int(let value) = self else { return nil }
        return value
    }

    public var boolValue: Bool? {
        guard case .bool(let value) = self else { return nil }
        return value
    }

    public var arrayValue: [JSONValue]? {
        guard case .array(let value) = self else { return nil }
        return value
    }

    public var objectValue: [String: JSONValue]? {
        guard case .object(let value) = self else { return nil }
        return value
    }

    /// Deterministic compact JSON with sorted object keys. Used for provider
    /// prompts and fixture assertions.
    public func compactJSONString() -> String {
        switch self {
        case .null:
            return "null"
        case .bool(let value):
            return value ? "true" : "false"
        case .int(let value):
            return String(value)
        case .double(let value):
            guard value.isFinite else { return "null" }
            return String(value)
        case .string(let value):
            return JSONValue.quote(value)
        case .array(let values):
            return "[" + values.map { $0.compactJSONString() }.joined(separator: ",") + "]"
        case .object(let object):
            let keys = object.keys.sorted()
            let pairs = keys.map { key in
                JSONValue.quote(key) + ":" + (object[key] ?? .null).compactJSONString()
            }
            return "{" + pairs.joined(separator: ",") + "}"
        }
    }

    public func jsonString(pretty: Bool = false) -> String {
        // Compact deterministic output is sufficient for the library's prompt
        // projection; pretty mode still returns valid JSON with sorted keys.
        if !pretty {
            return compactJSONString()
        }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        if let data = try? encoder.encode(self), let text = String(data: data, encoding: .utf8) {
            return text
        }
        return compactJSONString()
    }

    private static func quote(_ value: String) -> String {
        var output = "\""
        for scalar in value.unicodeScalars {
            switch scalar.value {
            case 0x22:
                output += "\\\""
            case 0x5C:
                output += "\\\\"
            case 0x08:
                output += "\\b"
            case 0x0C:
                output += "\\f"
            case 0x0A:
                output += "\\n"
            case 0x0D:
                output += "\\r"
            case 0x09:
                output += "\\t"
            case 0x00...0x1F:
                output += String(format: "\\u%04x", scalar.value)
            default:
                output.unicodeScalars.append(scalar)
            }
        }
        output += "\""
        return output
    }
}

extension JSONValue: Codable {
    public init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if container.decodeNil() {
            self = .null
        } else if let value = try? container.decode(Bool.self) {
            self = .bool(value)
        } else if let value = try? container.decode(Int.self) {
            self = .int(value)
        } else if let value = try? container.decode(Double.self) {
            self = .double(value)
        } else if let value = try? container.decode(String.self) {
            self = .string(value)
        } else if let value = try? container.decode([JSONValue].self) {
            self = .array(value)
        } else if let value = try? container.decode([String: JSONValue].self) {
            self = .object(value)
        } else {
            throw DecodingError.dataCorruptedError(
                in: container,
                debugDescription: "Unsupported JSON value"
            )
        }
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .null:
            try container.encodeNil()
        case .bool(let value):
            try container.encode(value)
        case .int(let value):
            try container.encode(value)
        case .double(let value):
            try container.encode(value)
        case .string(let value):
            try container.encode(value)
        case .array(let value):
            try container.encode(value)
        case .object(let value):
            try container.encode(value)
        }
    }
}

public enum StrictJSONError: Error, Equatable, Sendable, LocalizedError {
    case invalidSyntax(String)
    case truncated(String)
    case duplicateKey(String)
    case depthExceeded(Int)
    case byteLimitExceeded(Int)
    case invalidNumber(String)
    case invalidEscape(String)

    public var errorDescription: String? {
        switch self {
        case .invalidSyntax(let detail):
            return "Invalid JSON syntax: \(detail)"
        case .truncated(let detail):
            return "Truncated JSON: \(detail)"
        case .duplicateKey(let key):
            return "Duplicate JSON key: \(key)"
        case .depthExceeded(let limit):
            return "JSON nesting depth exceeds \(limit)"
        case .byteLimitExceeded(let limit):
            return "JSON input exceeds \(limit) bytes"
        case .invalidNumber(let detail):
            return "Invalid JSON number: \(detail)"
        case .invalidEscape(let detail):
            return "Invalid JSON string escape: \(detail)"
        }
    }
}

/// Strict RFC 8259 parser: rejects duplicate keys at every object level,
/// accepts only standard whitespace, rejects trailing content, invalid UTF-8
/// escapes, unpaired surrogates, leading zeroes and non-finite numbers. Tools
/// and model replies use this parser; no JSON repair is attempted before
/// validation.
public enum StrictJSON {
    public static func parse(
        _ text: String,
        maxBytes: Int = 65536,
        maxDepth: Int = 32
    ) throws -> JSONValue {
        let bytes = Array(text.utf8)
        if bytes.count > maxBytes {
            throw StrictJSONError.byteLimitExceeded(maxBytes)
        }
        var parser = Parser(bytes: bytes, maxDepth: maxDepth)
        return try parser.parseDocument()
    }
}

private struct Parser {
    let bytes: [UInt8]
    let maxDepth: Int
    var index: Int = 0

    init(bytes: [UInt8], maxDepth: Int) {
        self.bytes = bytes
        self.maxDepth = maxDepth
    }

    mutating func parseDocument() throws -> JSONValue {
        skipWhitespace()
        let value = try parseValue(depth: 1)
        skipWhitespace()
        guard index == bytes.count else {
            throw StrictJSONError.invalidSyntax("trailing_data")
        }
        return value
    }

    mutating func skipWhitespace() {
        while index < bytes.count {
            switch bytes[index] {
            case 0x20, 0x09, 0x0A, 0x0D:
                index += 1
            default:
                return
            }
        }
    }

    mutating func parseValue(depth: Int) throws -> JSONValue {
        guard depth <= maxDepth else {
            throw StrictJSONError.depthExceeded(maxDepth)
        }
        skipWhitespace()
        guard index < bytes.count else {
            throw StrictJSONError.truncated("value")
        }
        switch bytes[index] {
        case 0x7B: // {
            return try parseObject(depth: depth)
        case 0x5B: // [
            return try parseArray(depth: depth)
        case 0x22: // "
            return .string(try parseString())
        case 0x74: // t
            try expectLiteral([0x74, 0x72, 0x75, 0x65])
            return .bool(true)
        case 0x66: // f
            try expectLiteral([0x66, 0x61, 0x6C, 0x73, 0x65])
            return .bool(false)
        case 0x6E: // n
            try expectLiteral([0x6E, 0x75, 0x6C, 0x6C])
            return .null
        case 0x2D, 0x30...0x39:
            return try parseNumber()
        default:
            throw StrictJSONError.invalidSyntax("unexpected_byte")
        }
    }

    mutating func parseObject(depth: Int) throws -> JSONValue {
        index += 1 // consume {
        skipWhitespace()
        guard index < bytes.count else {
            throw StrictJSONError.truncated("object")
        }
        if bytes[index] == 0x7D { // }
            index += 1
            return .object([:])
        }
        var object: [String: JSONValue] = [:]
        while true {
            skipWhitespace()
            guard index < bytes.count else {
                throw StrictJSONError.truncated("object_key")
            }
            guard bytes[index] == 0x22 else {
                throw StrictJSONError.invalidSyntax("expected_key")
            }
            let key = try parseString()
            guard !object.keys.contains(key) else {
                throw StrictJSONError.duplicateKey(key)
            }
            skipWhitespace()
            guard index < bytes.count else {
                throw StrictJSONError.truncated("colon")
            }
            guard bytes[index] == 0x3A else { // :
                throw StrictJSONError.invalidSyntax("expected_colon")
            }
            index += 1
            let value = try parseValue(depth: depth + 1)
            object[key] = value
            skipWhitespace()
            guard index < bytes.count else {
                throw StrictJSONError.truncated("object_end")
            }
            let byte = bytes[index]
            if byte == 0x7D { // }
                index += 1
                return .object(object)
            }
            if byte == 0x2C { // ,
                index += 1
                continue
            }
            throw StrictJSONError.invalidSyntax("expected_comma_or_brace")
        }
    }

    mutating func parseArray(depth: Int) throws -> JSONValue {
        index += 1 // consume [
        skipWhitespace()
        guard index < bytes.count else {
            throw StrictJSONError.truncated("array")
        }
        if bytes[index] == 0x5D { // ]
            index += 1
            return .array([])
        }
        var array: [JSONValue] = []
        while true {
            let value = try parseValue(depth: depth + 1)
            array.append(value)
            skipWhitespace()
            guard index < bytes.count else {
                throw StrictJSONError.truncated("array_end")
            }
            let byte = bytes[index]
            if byte == 0x5D { // ]
                index += 1
                return .array(array)
            }
            if byte == 0x2C { // ,
                index += 1
                continue
            }
            throw StrictJSONError.invalidSyntax("expected_comma_or_bracket")
        }
    }

    mutating func parseString() throws -> String {
        index += 1 // opening quote
        var output: [UInt8] = []
        while true {
            guard index < bytes.count else {
                throw StrictJSONError.truncated("string")
            }
            let byte = bytes[index]
            if byte == 0x22 { // closing quote
                index += 1
                return String(decoding: output, as: UTF8.self)
            }
            if byte == 0x5C { // backslash
                index += 1
                guard index < bytes.count else {
                    throw StrictJSONError.truncated("escape")
                }
                let escape = bytes[index]
                index += 1
                switch escape {
                case 0x22: output.append(0x22)
                case 0x5C: output.append(0x5C)
                case 0x2F: output.append(0x2F)
                case 0x62: output.append(0x08)
                case 0x66: output.append(0x0C)
                case 0x6E: output.append(0x0A)
                case 0x72: output.append(0x0D)
                case 0x74: output.append(0x09)
                case 0x75: // u
                    let scalar = try parseUnicodeScalar()
                    output.append(contentsOf: Array(String(scalar).utf8))
                default:
                    throw StrictJSONError.invalidEscape("byte_\(escape)")
                }
            } else if byte < 0x20 {
                throw StrictJSONError.invalidSyntax("control_character")
            } else {
                output.append(byte)
                index += 1
            }
        }
    }

    mutating func parseUnicodeScalar() throws -> UnicodeScalar {
        let first = try readHex4()
        if (0xD800...0xDBFF).contains(first) {
            guard index + 2 <= bytes.count,
                  bytes[index] == 0x5C,
                  bytes[index + 1] == 0x75 else {
                throw StrictJSONError.invalidEscape("unpaired_high_surrogate")
            }
            index += 2
            let second = try readHex4()
            guard (0xDC00...0xDFFF).contains(second) else {
                throw StrictJSONError.invalidEscape("invalid_low_surrogate")
            }
            let combined = 0x10000 + ((first - 0xD800) << 10) + (second - 0xDC00)
            guard let scalar = UnicodeScalar(combined) else {
                throw StrictJSONError.invalidEscape("scalar_range")
            }
            return scalar
        }
        if (0xDC00...0xDFFF).contains(first) {
            throw StrictJSONError.invalidEscape("unpaired_low_surrogate")
        }
        guard let scalar = UnicodeScalar(first) else {
            throw StrictJSONError.invalidEscape("scalar_range")
        }
        return scalar
    }

    mutating func readHex4() throws -> UInt32 {
        guard index + 4 <= bytes.count else {
            throw StrictJSONError.truncated("unicode_escape")
        }
        var value: UInt32 = 0
        for _ in 0..<4 {
            let byte = bytes[index]
            index += 1
            guard let digit = Parser.hexValue(byte) else {
                throw StrictJSONError.invalidEscape("hex_digit")
            }
            value = (value << 4) | UInt32(digit)
        }
        return value
    }

    mutating func parseNumber() throws -> JSONValue {
        let start = index
        if bytes[index] == 0x2D { // -
            index += 1
            guard index < bytes.count else {
                throw StrictJSONError.truncated("number")
            }
        }
        if bytes[index] == 0x30 { // 0
            index += 1
            if index < bytes.count, Parser.isDigit(bytes[index]) {
                throw StrictJSONError.invalidNumber("leading_zero")
            }
        } else if bytes[index] >= 0x31 && bytes[index] <= 0x39 {
            index += 1
            while index < bytes.count, Parser.isDigit(bytes[index]) {
                index += 1
            }
        } else {
            throw StrictJSONError.invalidNumber("integer_part")
        }
        var isFractional = false
        if index < bytes.count, bytes[index] == 0x2E { // .
            isFractional = true
            index += 1
            guard index < bytes.count else {
                throw StrictJSONError.truncated("fraction")
            }
            guard Parser.isDigit(bytes[index]) else {
                throw StrictJSONError.invalidNumber("fraction")
            }
            while index < bytes.count, Parser.isDigit(bytes[index]) {
                index += 1
            }
        }
        if index < bytes.count, bytes[index] == 0x65 || bytes[index] == 0x45 { // e/E
            isFractional = true
            index += 1
            if index < bytes.count, bytes[index] == 0x2B || bytes[index] == 0x2D {
                index += 1
            }
            guard index < bytes.count else {
                throw StrictJSONError.truncated("exponent")
            }
            guard Parser.isDigit(bytes[index]) else {
                throw StrictJSONError.invalidNumber("exponent")
            }
            while index < bytes.count, Parser.isDigit(bytes[index]) {
                index += 1
            }
        }
        let text = String(decoding: bytes[start..<index], as: UTF8.self)
        if !isFractional {
            guard let integer = Int(text) else {
                throw StrictJSONError.invalidNumber("overflow")
            }
            return .int(integer)
        }
        guard let double = Double(text), double.isFinite else {
            throw StrictJSONError.invalidNumber("overflow")
        }
        return .double(double)
    }

    mutating func expectLiteral(_ literal: [UInt8]) throws {
        for expected in literal {
            guard index < bytes.count else {
                throw StrictJSONError.truncated("literal")
            }
            guard bytes[index] == expected else {
                throw StrictJSONError.invalidSyntax("literal")
            }
            index += 1
        }
    }

    static func isDigit(_ byte: UInt8) -> Bool {
        byte >= 0x30 && byte <= 0x39
    }

    static func hexValue(_ byte: UInt8) -> UInt8? {
        switch byte {
        case 0x30...0x39: return byte - 0x30
        case 0x41...0x46: return byte - 0x41 + 10
        case 0x61...0x66: return byte - 0x61 + 10
        default: return nil
        }
    }
}
