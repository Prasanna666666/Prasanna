import AtlasKit
import XCTest

final class ModelPackOutcomeTests: XCTestCase {
    func testOnlySuccessfulTypedOutputCanSignalImport() {
        let line = "install-model-pack: ok 2\n"
        XCTAssertEqual(ModelPackOutcome.parse(status: 0, output: line), .installed)
        XCTAssertEqual(ModelPackOutcome.parse(status: 0, output: "install-model-pack ok 2\n"), .failed)
        XCTAssertEqual(ModelPackOutcome.parse(status: 1, output: line), .failed)
        XCTAssertEqual(ModelPackOutcome.parse(status: 0, output: "install-model-pack: ok 0\n"), .failed)
        XCTAssertEqual(ModelPackOutcome.parse(status: 0, output: line + "unrecognised output"), .failed)
        XCTAssertEqual(ModelPackOutcome.parse(status: 1, output: "install-model-pack: refused bad_signature\n"), .invalidPack)
        XCTAssertEqual(ModelPackOutcome.parse(status: 1, output: "install-model-pack: refused model_store_not_empty\n"), .existingStore)
        XCTAssertEqual(ModelPackOutcome.parse(status: 1, output: "install-model-pack: refused no_everyday_model\n"), .noEverydayModel)
        XCTAssertEqual(ModelPackOutcome.parse(status: 1, output: "install-model-pack: refused target_in_use\n"), .ownerUnavailable)
        XCTAssertEqual(ModelPackOutcome.parse(status: 1, output: "/private/source path"), .failed)
    }

    func testCopiedFilesAreNotTheSameAsCoreRecognisingTheModel() {
        XCTAssertEqual(ModelPackOutcome.installed.message(visibleAfterRestart: true), "Atlas recognises the imported local model.")
        XCTAssertTrue(ModelPackOutcome.installed.message(visibleAfterRestart: false).contains("couldn’t confirm"))
    }
}

extension ModelPackOutcomeTests {
    func testPreflightSuccessIsNotInstallation() {
        let check = "check-model-pack: ok 1\n"
        XCTAssertEqual(ModelPackOutcome.parse(status: 0, output: check, preflight: true), .eligible)
        XCTAssertEqual(ModelPackOutcome.parse(status: 0, output: check), .failed)
        XCTAssertEqual(ModelPackOutcome.parse(status: 1, output: "check-model-pack: refused insufficient_space\n", preflight: true), .insufficientSpace)
        XCTAssertEqual(ModelPackOutcome.parse(status: 0, output: "install-model-pack: ok 1\n", preflight: true), .failed)
    }
}
