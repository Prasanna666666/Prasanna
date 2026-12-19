import AtlasKit
import SwiftUI

struct PublicResearchSettingsPanel: View {
    let read: () async throws -> PublicResearchSettings
    let save: (String?) async throws -> PublicResearchSettings
    @State private var current: PublicResearchSettings?
    @State private var draft = ""
    @State private var busy = false
    @State private var note: String?

    private var endpoint: String { draft.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            Text("Public search").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
            Text("Optional. Atlas only sends a public search you explicitly request. It keeps your local answer separate.")
                .font(TextStyle.caption)
            if let current {
                Text(current.enabled ? "Public search is on." : "Public search is off.")
                HStack {
                    TextField("Credential-free HTTPS search template", text: $draft)
                    Button("Enable public search") { update(endpoint) }
                        .disabled(busy || !endpoint.lowercased().hasPrefix("https:") || !endpoint.contains("{query}"))
                    if current.enabled {
                        Button("Turn off") { update(nil) }.disabled(busy)
                    }
                }
                Text("Use an HTTPS search URL with {query} as the only query value. Don’t put a password or API key in the URL.")
                    .font(TextStyle.caption)
            }
            if let note { StateNotice(text: note) }
        }
        .task {
            do {
                let state = try await read()
                guard !Task.isCancelled else { return }
                current = state
                draft = state.template ?? ""
            } catch {
                guard !Task.isCancelled else { return }
                note = "Atlas couldn’t read the public search setting."
            }
        }
    }

    private func update(_ template: String?) {
        guard !busy else { return }
        busy = true
        note = nil
        Task { @MainActor in
            defer { busy = false }
            do {
                let saved = try await save(template)
                current = saved
                draft = saved.template ?? ""
                note = saved.enabled ? "Provider saved. Atlas hasn’t sent a search." : "Public search is off."
            } catch AtlasError.core(let code) where code == "invalid_request" {
                note = "Use an HTTPS provider template with one {query} value and no credentials."
            } catch {
                note = "Atlas couldn’t confirm this preference. Open Settings again before using public search."
            }
        }
    }
}
