import Foundation

/// Exact route identity for a capability proof. The configuration revision
/// must change on credential rotation, endpoint change or any adapter/model
/// change; a stale or unknown key never inherits capabilities from a similar
/// model/provider name.
public struct ModelRoute: Codable, Hashable, Sendable {
    public let protocolVersion: String
    public let providerID: String
    public let modelID: String
    public let region: String
    public let adapterVersion: String
    public let configurationRevision: String

    public init(
        protocolVersion: String,
        providerID: String,
        modelID: String,
        region: String = "",
        adapterVersion: String,
        configurationRevision: String
    ) {
        self.protocolVersion = protocolVersion
        self.providerID = providerID
        self.modelID = modelID
        self.region = region
        self.adapterVersion = adapterVersion
        self.configurationRevision = configurationRevision
    }

    public var isComplete: Bool {
        let fields = [protocolVersion, providerID, modelID, adapterVersion, configurationRevision]
        return fields.allSatisfy { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
    }
}

/// Independent capability switches. Every switch defaults to false and no
/// switch is derived from another. Native tool use must be proven by a full
/// request/call-id/arguments/results/continuation/termination fixture before a
/// host explicitly enables it for an exact `ModelRoute`.
public struct ModelCapabilities: Codable, Hashable, Sendable {
    public let route: ModelRoute?
    public let listOnly: Bool
    public let answerOnly: Bool
    public let jsonBatch: Bool
    public let nativeBatch: Bool
    public let canStreamText: Bool
    public let canResumeTools: Bool
    public let canStreamToolArgs: Bool
    public let canSealUnits: Bool

    public init(
        route: ModelRoute? = nil,
        listOnly: Bool = false,
        answerOnly: Bool = false,
        jsonBatch: Bool = false,
        nativeBatch: Bool = false,
        canStreamText: Bool = false,
        canResumeTools: Bool = false,
        canStreamToolArgs: Bool = false,
        canSealUnits: Bool = false
    ) {
        self.route = route
        self.listOnly = listOnly
        self.answerOnly = answerOnly
        self.jsonBatch = jsonBatch
        self.nativeBatch = nativeBatch
        self.canStreamText = canStreamText
        self.canResumeTools = canResumeTools
        self.canStreamToolArgs = canStreamToolArgs
        self.canSealUnits = canSealUnits
    }

    /// The only safe default: no route proof and every optional capability off.
    public static let unknown = ModelCapabilities()

    /// Returns a copy bound to an explicit verified route. Flags are preserved
    /// exactly; nothing is enabled automatically.
    public func bound(to route: ModelRoute) -> ModelCapabilities {
        ModelCapabilities(
            route: route,
            listOnly: listOnly,
            answerOnly: answerOnly,
            jsonBatch: jsonBatch,
            nativeBatch: nativeBatch,
            canStreamText: canStreamText,
            canResumeTools: canResumeTools,
            canStreamToolArgs: canStreamToolArgs,
            canSealUnits: canSealUnits
        )
    }

    /// A capability profile is valid only when it carries a complete route and,
    /// if the request also names a route, both identities are exactly equal.
    public func effective(for requestedRoute: ModelRoute?) -> ModelCapabilities {
        guard let ownRoute = route, ownRoute.isComplete else {
            return .unknown
        }
        if let requestedRoute {
            guard requestedRoute.isComplete, requestedRoute == ownRoute else {
                return .unknown
            }
        }
        return self
    }

    /// Whether this exact profile explicitly permits the requested mode.
    /// Unknown/mismatched routes never permit an answer/tool mode.
    public func permits(_ mode: SearchMode) -> Bool {
        guard let route, route.isComplete else { return false }
        switch mode {
        case .listOnly:
            return listOnly
        case .answerOnly:
            return answerOnly
        case .jsonBatch:
            return jsonBatch
        case .nativeBatch:
            return nativeBatch
        }
    }

    public func permitsTextStreaming(for requestedRoute: ModelRoute?) -> Bool {
        effective(for: requestedRoute).canStreamText
    }

    public func permitsUnitSealing(for requestedRoute: ModelRoute?) -> Bool {
        effective(for: requestedRoute).canSealUnits
    }
}

public enum CapabilityRegistrationError: Error, Equatable, Sendable, LocalizedError {
    case invalidRoute
    case emptyProofID
    case alreadyRegistered

    public var errorDescription: String? {
        switch self {
        case .invalidRoute:
            return "A capability profile needs a complete route identity."
        case .emptyProofID:
            return "A non-empty proof/fixture ID is required before registering capabilities."
        case .alreadyRegistered:
            return "Capabilities for this exact route are already registered; revoke before replacing."
        }
    }
}

/// Host-owned allow-list of routes that passed the protocol fixtures. It starts
/// empty; there are no built-in providers/models and no model-name inference.
public final class CapabilityRegistry: @unchecked Sendable {
    private let lock = NSLock()
    private var profiles: [ModelRoute: ModelCapabilities] = [:]
    private var proofs: [ModelRoute: String] = [:]

    public init() {}

    public func register(_ capabilities: ModelCapabilities, proofID: String) throws {
        guard let route = capabilities.route, route.isComplete else {
            throw CapabilityRegistrationError.invalidRoute
        }
        guard !proofID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw CapabilityRegistrationError.emptyProofID
        }
        lock.lock()
        defer { lock.unlock() }
        if profiles[route] != nil {
            throw CapabilityRegistrationError.alreadyRegistered
        }
        profiles[route] = capabilities.bound(to: route)
        proofs[route] = proofID
    }

    public func revoke(_ route: ModelRoute) {
        lock.lock()
        defer { lock.unlock() }
        profiles.removeValue(forKey: route)
        proofs.removeValue(forKey: route)
    }

    public func lookup(for route: ModelRoute) -> ModelCapabilities {
        lock.lock()
        defer { lock.unlock() }
        guard route.isComplete, let profile = profiles[route] else {
            return .unknown
        }
        return profile
    }

    public func proofID(for route: ModelRoute) -> String? {
        lock.lock()
        defer { lock.unlock() }
        return proofs[route]
    }

    public func reset() {
        lock.lock()
        defer { lock.unlock() }
        profiles.removeAll()
        proofs.removeAll()
    }
}
