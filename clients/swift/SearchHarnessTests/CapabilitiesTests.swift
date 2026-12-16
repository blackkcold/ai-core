import XCTest
@testable import AICoreSearch

final class CapabilitiesTests: XCTestCase {
    private let route = Fixture.route

    func testUnknownProfileIsClosedAndSwitchesAreIndependent() {
        let unknown = ModelCapabilities.unknown
        XCTAssertFalse(unknown.permits(.answerOnly))
        XCTAssertFalse(unknown.permits(.jsonBatch))
        XCTAssertFalse(unknown.permits(.nativeBatch))
        XCTAssertFalse(unknown.canStreamText)
        XCTAssertFalse(unknown.canResumeTools)
        XCTAssertFalse(unknown.canStreamToolArgs)
        XCTAssertFalse(unknown.canSealUnits)
        XCTAssertEqual(unknown.effective(for: route), .unknown)
        XCTAssertFalse(unknown.permitsTextStreaming(for: route))
        XCTAssertFalse(unknown.permitsUnitSealing(for: route))

        let onlyAnswer = ModelCapabilities(route: route, answerOnly: true)
        XCTAssertTrue(onlyAnswer.permits(.answerOnly))
        XCTAssertFalse(onlyAnswer.permits(.jsonBatch))
        XCTAssertFalse(onlyAnswer.permits(.nativeBatch))
        XCTAssertFalse(onlyAnswer.canStreamText)
        XCTAssertFalse(onlyAnswer.canSealUnits)
        XCTAssertFalse(onlyAnswer.canResumeTools)
        XCTAssertFalse(onlyAnswer.canStreamToolArgs)

        let onlyJson = ModelCapabilities(route: route, jsonBatch: true)
        XCTAssertTrue(onlyJson.permits(.jsonBatch))
        XCTAssertFalse(onlyJson.permits(.answerOnly))
        XCTAssertFalse(onlyJson.permits(.nativeBatch))
        XCTAssertFalse(onlyJson.canSealUnits)

        let onlyNative = ModelCapabilities(route: route, nativeBatch: true)
        XCTAssertTrue(onlyNative.permits(.nativeBatch))
        XCTAssertFalse(onlyNative.permits(.jsonBatch))
        XCTAssertFalse(onlyNative.permits(.answerOnly))
        XCTAssertFalse(onlyNative.canStreamToolArgs)
        XCTAssertFalse(onlyNative.canResumeTools)

        let sealed = ModelCapabilities(route: route, canSealUnits: true)
        XCTAssertTrue(sealed.canSealUnits)
        XCTAssertFalse(sealed.permits(.answerOnly))
        XCTAssertFalse(sealed.permits(.jsonBatch))
        XCTAssertFalse(sealed.permits(.nativeBatch))
        XCTAssertFalse(sealed.canStreamText)
        XCTAssertFalse(sealed.canResumeTools)
        XCTAssertFalse(sealed.canStreamToolArgs)

        let streamed = ModelCapabilities(route: route, canStreamText: true)
        XCTAssertTrue(streamed.canStreamText)
        XCTAssertFalse(streamed.canStreamToolArgs)
        XCTAssertFalse(streamed.canSealUnits)
        XCTAssertFalse(streamed.permits(.answerOnly))
    }

    func testExactRouteBindingAndConfigurationRevisionInvalidateCapabilities() {
        let profile = ModelCapabilities(
            route: route,
            answerOnly: true,
            jsonBatch: true,
            canSealUnits: true
        )
        XCTAssertEqual(profile.effective(for: nil), profile)
        XCTAssertEqual(profile.effective(for: route), profile)

        let changedRevision = ModelRoute(
            protocolVersion: route.protocolVersion,
            providerID: route.providerID,
            modelID: route.modelID,
            region: route.region,
            adapterVersion: route.adapterVersion,
            configurationRevision: "cfg-2"
        )
        XCTAssertEqual(profile.effective(for: changedRevision), .unknown)
        XCTAssertFalse(profile.effective(for: changedRevision).permits(.answerOnly))
        XCTAssertFalse(profile.permitsTextStreaming(for: changedRevision))
        XCTAssertFalse(profile.permitsUnitSealing(for: changedRevision))

        let changedRegion = ModelRoute(
            protocolVersion: route.protocolVersion,
            providerID: route.providerID,
            modelID: route.modelID,
            region: "eu",
            adapterVersion: route.adapterVersion,
            configurationRevision: route.configurationRevision
        )
        XCTAssertEqual(profile.effective(for: changedRegion), .unknown)

        let incomplete = ModelRoute(
            protocolVersion: "",
            providerID: route.providerID,
            modelID: route.modelID,
            region: route.region,
            adapterVersion: route.adapterVersion,
            configurationRevision: route.configurationRevision
        )
        XCTAssertFalse(incomplete.isComplete)
        let unbound = ModelCapabilities(route: incomplete, answerOnly: true)
        XCTAssertFalse(unbound.permits(.answerOnly))
        XCTAssertEqual(unbound.effective(for: nil), .unknown)

        // Flags are not inferred from model name or provider.
        let spoofedName = ModelRoute(
            protocolVersion: route.protocolVersion,
            providerID: "openai",
            modelID: "gpt-best",
            region: "",
            adapterVersion: route.adapterVersion,
            configurationRevision: route.configurationRevision
        )
        XCTAssertEqual(profile.effective(for: spoofedName), .unknown)
    }

    func testRegistryIsAllowListOnlyAndExactMatch() throws {
        let registry = CapabilityRegistry()
        XCTAssertEqual(registry.lookup(for: route), .unknown)
        XCTAssertNil(registry.proofID(for: route))

        let profile = Fixture.caps(answerOnly: true, jsonBatch: true, canSealUnits: true)
        try registry.register(profile, proofID: "fixture-suite-2026-12-15")
        XCTAssertEqual(registry.lookup(for: route), profile)
        XCTAssertEqual(registry.proofID(for: route), "fixture-suite-2026-12-15")
        XCTAssertEqual(
            registry.lookup(for: Fixture.caps(answerOnly: true).route!),
            profile
        )

        let otherRoute = ModelRoute(
            protocolVersion: route.protocolVersion,
            providerID: route.providerID,
            modelID: "fake-model-other",
            region: route.region,
            adapterVersion: route.adapterVersion,
            configurationRevision: route.configurationRevision
        )
        XCTAssertEqual(registry.lookup(for: otherRoute), .unknown)
        XCTAssertNil(registry.proofID(for: otherRoute))

        XCTAssertThrowsError(try registry.register(profile, proofID: "another-proof")) { error in
            XCTAssertEqual(error as? CapabilityRegistrationError, .alreadyRegistered)
        }

        registry.revoke(route)
        XCTAssertEqual(registry.lookup(for: route), .unknown)
        XCTAssertNil(registry.proofID(for: route))

        // Re-registration is possible only after revocation and needs a proof.
        XCTAssertThrowsError(try registry.register(profile, proofID: "  ")) { error in
            XCTAssertEqual(error as? CapabilityRegistrationError, .emptyProofID)
        }
        XCTAssertThrowsError(try registry.register(ModelCapabilities(route: nil, answerOnly: true), proofID: "proof")) { error in
            XCTAssertEqual(error as? CapabilityRegistrationError, .invalidRoute)
        }
        try registry.register(profile, proofID: "new-proof")
        XCTAssertEqual(registry.proofID(for: route), "new-proof")
        registry.reset()
        XCTAssertEqual(registry.lookup(for: route), .unknown)
    }
}
