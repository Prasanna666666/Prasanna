import Foundation

/// Updates (UI/UX specification: updates are explained in plain words, never silent, and never touch the owner's data). The owner picks a folder that holds a signed release; the Core checks the signature
/// and the hash before anything is unpacked, installs atomically, and keeps the previous version so the owner can go back.
public struct UpdateView: Equatable {
    public let installedLine: String
    public let canRollBack: Bool
    public var selectedVersion: String? = nil
}

public enum UpdateOutcome {
    public static let unknownOutcome = "Atlas couldn't confirm the result. Check the installed version before trying again."

    public static func status(_ response: [String: Any]) -> LoadState<UpdateView> {
        guard let canRollBack = response["can_roll_back"] as? Bool else { return .unavailable(.unknownState) }
        let installed = response["installed"] as? String
        let line = installed.map { "Version selected by the updater: Atlas \($0). This doesn’t identify the copy currently open." } ?? "This copy of Atlas is not installed through the updater."
        return .loaded(UpdateView(installedLine: line, canRollBack: canRollBack, selectedVersion: installed.flatMap { acceptsVersion($0) ? $0 : nil }))
    }

    public static func acceptsVersion(_ version: String) -> Bool {
        version.range(of: #"\A[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,6}\z"#, options: .regularExpression) != nil
    }

    /// Explain refusal without claiming a rolled-back update when the commit could not be confirmed.
    public static func refusal(_ code: String) -> String {
        switch code {
        case "bad_signature": return "That update is not signed by Atlas, so it was not installed."
        case "bad_manifest", "bad_version": return "That update's description is damaged, so it was not installed."
        case "bad_artefact", "unsafe_artefact": return "That update's files are damaged or unsafe, so it was not installed."
        case "artefact_does_not_match_manifest": return "That update does not match what was signed, so it was not installed."
        case "not_newer": return "That update is not newer than the version you have."
        case "version_already_on_disk": return "That version is already on this Mac."
        case "unhealthy_rolled_back": return "The new version did not pass its pre-install checks. Atlas kept the current version."
        case "unhealthy_first_install": return "This version did not pass its pre-install checks. No version was activated."
        case "nothing_to_roll_back_to": return "There is no earlier version to go back to."
        case "bad_release_folder": return "That folder does not hold a complete update (manifest.json, manifest.sig and artefact.zip)."
        case "backup_not_set_up": return "Atlas makes a backup before every update. Choose a backup folder first; nothing was installed."
        case "backup_failed": return "The backup made before the update did not succeed, so the update was not installed."
        case "schema_newer_than_target": return "Your data is newer than the requested version understands, so Atlas stayed on this version."
        case "rollback_integrity_unknown": return "Atlas can’t verify the earlier installed version. It stayed on the current version."
        case "update_outcome_unconfirmed": return unknownOutcome
        case "update_authority_lost": return "Your access changed before Atlas could select the new version. The current version was kept."
        case "selected_app_unverified": return "Atlas couldn’t verify the selected copy’s signature and files. It wasn’t shown in Finder."
        case "selected_version_changed": return "The selected version changed. Refresh Updates and check the version before trying again."
        case "rollback_preflight_failed": return "The earlier Atlas app did not pass its signature and bundle checks. The current version was kept."
        case "rollback_content_changed": return "The earlier version no longer matches what Atlas installed. It stayed on the current version."
        case "schema_unknown": return "Atlas cannot be sure the requested version understands your data, so it stayed on this version."
        default: return unknownOutcome
        }
    }

    /// What the owner is told after an install or a rollback: the refusal's reason, or that a restart finishes it.
    public static func result(_ response: [String: Any]) -> (message: String, succeeded: Bool) {
        if let refused = response["refused"] as? String { return (refusal(refused), false) }
        guard let version = response["installed"] as? String,
              acceptsVersion(version),
              let restart = response["restart_needed"] as? Bool else { return (unknownOutcome, false) }
        let staged = "The updater selected Atlas \(version). The new copy hasn’t been opened or tested here."
        return (restart ? staged : "Atlas \(version) is installed.", true)
    }
}
