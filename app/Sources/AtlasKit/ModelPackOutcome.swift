import Foundation

public enum ModelPackOutcome: Equatable, Sendable {
    case eligible, installed, reviewedPackChanged, storeChanged, invalidPack, noEverydayModel, existingStore, alternateExists, noAlternate, ownerUnavailable, insufficientSpace, offlineCheckFailed, failed

    public static func parse(status: Int32, output: String, preflight: Bool = false, command: String? = nil) -> Self {
        let parts = output.split(whereSeparator: \.isWhitespace)
        let expected = command ?? (preflight ? "check-model-pack" : "install-model-pack")
        guard parts.count == 3, parts[0] == expected + ":" else { return .failed }
        if status == 0, parts.count == 3, parts[1] == "ok", let count = Int(parts[2]), count > 0 { return preflight ? .eligible : .installed }
        guard status == 1, parts.count == 3, parts[1] == "refused" else { return .failed }
        switch parts[2] {
        case "bad_model_pack", "bad_signature", "bad_manifest", "bad_format", "digest_mismatch", "lineage_excluded": return .invalidPack
        case "reviewed_pack_changed": return .reviewedPackChanged
        case "model_generation_changed": return .storeChanged
        case "no_everyday_model": return .noEverydayModel
        case "offline_inference_unavailable": return .offlineCheckFailed
        case "insufficient_space": return .insufficientSpace
        case "model_store_not_empty": return .existingStore
        case "model_alternate_exists": return .alternateExists
        case "no_alternate_model": return .noAlternate
        case "not_owner", "target_in_use", "model_key_unavailable": return .ownerUnavailable
        default: return .failed
        }
    }

    public func message(visibleAfterRestart: Bool) -> String {
        switch self {
        case .eligible:
            return "The stored files passed the integrity check. Atlas hasn’t imported or loaded the model yet."
        case .installed:
            return visibleAfterRestart ? "Atlas recognises the imported local model." : "The files were imported, but Atlas couldn’t confirm the model after restarting."
        case .reviewedPackChanged:
            return "The selected model pack changed after review. Atlas didn’t enable it. Choose the signed pack again."
        case .storeChanged:
            return "The installed model store changed during verification. Atlas didn’t switch models. Refresh the installed model list before trying again."
        case .invalidPack:
            return "Atlas couldn’t verify this model pack. Choose the signed pack supplied for this version of Atlas."
        case .noEverydayModel:
            return "This pack has only research models. Choose a pack with a model for everyday questions."
        case .existingStore:
            return "Atlas didn’t replace the existing model files."
        case .alternateExists:
            return "Atlas kept both model generations. To avoid discarding the rollback copy, it didn’t install a third generation."
        case .noAlternate:
            return "No alternate model was found. Atlas didn’t change the active model."
        case .ownerUnavailable:
            return "Atlas couldn’t open this Mac’s model store. Close any other copy of Atlas and try again."
        case .insufficientSpace:
            return "There isn’t enough free space to set up the local model. Free up space on the disk that holds Atlas’s data, then try again."
        case .offlineCheckFailed:
            return "The signed model couldn’t complete the local answer check. Atlas didn’t activate it."
        case .failed:
            return "Atlas couldn’t import the model pack. Check that this Mac has enough free space and that you can open the selected folder."
        }
    }
}
