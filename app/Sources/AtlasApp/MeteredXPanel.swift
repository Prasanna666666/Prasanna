import AtlasKit
import SwiftUI

struct MeteredXPanel: View {
    @ObservedObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @AppStorage("atlas.allow-metered-x-reads") private var enabled = false
    @State private var account = ""
    @State private var bearer = ""
    @State private var preview: XLivePreview?
    @State private var result: XLiveResult?
    @State private var asksToSpend = false
    @State private var notice: String?
    @State private var job: UUID?

    var body: some View {
        VStack(alignment: .leading, spacing: Space.md) {
            PageHeader(title: "Read X posts manually",
                       subtitle: "Optional paid-provider access. Atlas never reads a timeline in the background.")
            Toggle("Enable manual, metered X API reads", isOn: $enabled)
                .onChange(of: enabled) { _, _ in clear() }
                .disabled(job != nil)
            Text("Quit and reopen Atlas after changing this setting. Set your credit limit in X’s Developer Console before using this feature. X sets the price and may charge for posts. No request runs until you confirm it.")
                .font(.caption)
            if enabled { controls }
            if let result {
                ScrollView {
                    VStack(alignment: .leading, spacing: Space.sm) {
                        if result.posts.isEmpty { Text("X returned no posts for that account.") }
                        ForEach(result.posts) { item in
                            Text(verbatim: item.published).font(.caption)
                            Text(verbatim: item.text).textSelection(.enabled)
                            if item.shortened { Text("Excerpt").font(.caption) }
                            Divider()
                        }
                        if result.more { Text("A later page may exist. Atlas didn’t request it.").font(.caption) }
                    }
                }.frame(maxHeight: 240)
            }
            if let notice { StateNotice(text: notice) }
            if job != nil { ProgressView("Checking the requested scope…") }
            Button("Done") { dismiss() }
        }
        .padding(Space.xl).frame(minWidth: 475, maxWidth: 630)
        .onChange(of: phase) { _, value in if value != .active { clear() } }
        .onDisappear(perform: clear)
    }

    private var controls: some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            TextField("Numeric X account ID", text: $account)
                .disabled(job != nil)
                .onChange(of: account) { _, _ in clear() }
            Button("Review one X API read", action: prepare)
                .disabled(phase != .active || job != nil || !XLivePreview.acceptsAccount(account))
            if let preview {
                Text("Account \(preview.account). At most \(preview.limit) posts in one request. No search terms or Atlas records are sent.").font(.caption)
                SecureField("X API access token (not saved)", text: $bearer)
                Button("Review credit use…") { asksToSpend = true }
                    .disabled(job != nil || !XLivePreview.acceptsBearer(bearer))
                    .confirmationDialog("Allow one metered X read?", isPresented: $asksToSpend) {
                        Button("Allow up to five post reads") { read(preview) }
                        Button("Cancel", role: .cancel) { bearer = "" }
                    } message: {
                        Text("Use your X account’s credits for up to five posts from account \(preview.account). Only continue within your provider spending limit.")
                    }
            }
        }
    }

    private func prepare() {
        guard enabled, phase == .active, job == nil, XLivePreview.acceptsAccount(account) else { return }
        clear()
        let ticket = UUID(), requested = account
        job = ticket
        Task {
            let value = await model.previewMeteredXRead(account: requested)
            guard job == ticket, account == requested, phase == .active, enabled else { return }
            job = nil
            preview = value
            if value == nil { notice = "Atlas couldn’t prepare the read. If you just enabled it, quit and reopen Atlas. X was not contacted." }
        }
    }

    private func read(_ approved: XLivePreview) {
        guard enabled, phase == .active, job == nil, approved == preview, approved.account == account,
              XLivePreview.acceptsBearer(bearer) else { return }
        let submitted = bearer, ticket = UUID()
        bearer = ""
        preview = nil
        notice = nil
        result = nil
        job = ticket
        Task {
            let fetched = await model.readMeteredXPage(approved, bearer: submitted)
            guard job == ticket, account == approved.account, phase == .active, enabled else { return }
            job = nil
            result = fetched
            if fetched == nil { notice = "Atlas couldn’t confirm the result. It did not retry. Check the provider before approving another read." }
        }
    }

    private func clear() {
        job = nil
        bearer = ""
        preview = nil
        result = nil
        asksToSpend = false
        notice = nil
    }
}
