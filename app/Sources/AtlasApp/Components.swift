import AtlasKit
import SwiftUI

/// The reusable components of UI/UX specification section 5. Each has an accessibility label; status always carries a symbol and a word, never colour alone.

struct PageHeader: View {
    let title: String
    var subtitle: String?
    var subtitleAccessibilityID: String? = nil
    var emphasizesSubtitle = false
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        VStack(alignment: .leading, spacing: Space.xs) {
            Text(title).font(TextStyle.title).foregroundStyle(theme.textPrimary).accessibilityAddTraits(.isHeader)
            if let subtitle {
                if let subtitleAccessibilityID {
                    subtitleText(subtitle, theme: theme)
                        .accessibilityLabel(Text(subtitle))
                        .accessibilityIdentifier(subtitleAccessibilityID)
                } else {
                    subtitleText(subtitle, theme: theme)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func subtitleText(_ value: String, theme: Theme) -> some View {
        Text(value)
            .font(emphasizesSubtitle ? .title3.weight(.medium) : TextStyle.secondary)
            .foregroundStyle(emphasizesSubtitle ? theme.textPrimary : theme.textSecondary)
    }
}

/// Empty, loading, unavailable, denied, partial and error states: one component, so no screen shows a blank panel.
struct StateNotice: View {
    enum Style { case info, loading, warning, problem }
    let text: String
    var style: Style = .info
    var actionTitle: String?
    var action: (() -> Void)?
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    private var symbol: String {
        switch style {
        case .info: return "info.circle"
        case .loading: return "hourglass"
        case .warning: return "exclamationmark.triangle"
        case .problem: return "xmark.octagon"
        }
    }

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        let tint: Color = style == .problem ? theme.destructive : (style == .warning ? theme.warning : theme.textSecondary)
        HStack(alignment: .top, spacing: Space.md) {
            if style == .loading { ProgressView().controlSize(.small).accessibilityHidden(true) } else { Image(systemName: symbol).foregroundStyle(tint).accessibilityHidden(true) }
            VStack(alignment: .leading, spacing: Space.sm) {
                Text(text).font(TextStyle.body).foregroundStyle(theme.textPrimary).fixedSize(horizontal: false, vertical: true)
                if let actionTitle, let action {
                    Button(action: action) {
                        Text(actionTitle).frame(minWidth: Metrics.minimumHit, minHeight: Metrics.minimumHit, alignment: .leading)
                            .contentShape(Rectangle())
                    }
                }
            }
            Spacer(minLength: 0)
        }
        .padding(Space.md)
        .background(theme.surface, in: RoundedRectangle(cornerRadius: Radius.medium))
        .accessibilityElement(children: action != nil ? .contain : .combine)
    }
}

/// The task's status: symbol and words together.
struct PhaseLabel: View {
    let phase: TaskPhase
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        Label(phase.label, systemImage: phase.symbol)
            .font(TextStyle.secondary)
            .foregroundStyle(phase == .failed || phase == .expired ? theme.destructive : (phase == .completedWithLimitations ? theme.warning : theme.textSecondary))
            .accessibilityLabel("Status: \(phase.label)")
    }
}

struct CitationChip: View {
    let label: String
    let action: () -> Void
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        Button(action: action) {
            Label(label, systemImage: "text.quote").font(TextStyle.caption)
                .fixedSize(horizontal: false, vertical: true)
                .frame(minWidth: Metrics.minimumHit, minHeight: Metrics.minimumHit, alignment: .leading)
                .contentShape(Rectangle())
        }
            .buttonStyle(.bordered)
            .tint(theme.accent)
            .accessibilityLabel("Show evidence: \(label)")
            .help("Show the passage this answer relies on")
    }
}

/// The evidence inspector displays the passage, source version and the Core's explanation.
struct EvidenceInspector: View {
    let citation: CitationView?
    let state: LoadState<CitationInspection>
    let revealNotice: String?
    let reveal: () -> Void
    let close: () -> Void
    let saveMemory: (String) async -> Bool
    let loadContext: () async -> CitationContext?
    let pinSpaceTitle: String?
    let pinSpace: () async -> Bool
    var selectedAttachments: SelectedMailAttachmentControls? = nil
    @Environment(\.scenePhase) private var scenePhase
    @State private var pinning = false
    @State private var pinNotice: String?
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast
    @AccessibilityFocusState private var readsHeading: Bool

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        VStack(alignment: .leading, spacing: Space.md) {
            HStack {
                Text("Evidence").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                    .accessibilityFocused($readsHeading)
                Spacer()
                Button(action: close) {
                    Text("Close").frame(minWidth: Metrics.minimumHit, minHeight: Metrics.minimumHit)
                        .contentShape(Rectangle())
                }
                .keyboardShortcut(.cancelAction)
                .accessibilityHint("Returns to the answer without changing it.")
            }
            switch state {
            case .loaded(let inspection):
                ScrollView {
                    VStack(alignment: .leading, spacing: Space.sm) {
                        Text("\(inspection.source) · \(inspection.place)").font(TextStyle.headline)
                        Text(inspection.version).font(TextStyle.secondary).foregroundStyle(theme.textSecondary)
                        Text(inspection.fingerprint).font(TextStyle.caption).foregroundStyle(theme.textSecondary)
                        Text(inspection.text).font(TextStyle.body).textSelection(.enabled)
                        if inspection.documentVersion != nil { Button("Reveal original in Finder", action: reveal) }
                        if let selectedAttachments, inspection.selectedMailAttachment != nil {
                            SelectedMailAttachmentPanel(controls: selectedAttachments).atlasForegroundPrivacy(always: true)
                        }
                        if let revealNotice { StateNotice(text: revealNotice) }
                        CitedSourceContext(passage: inspection.text, load: loadContext)
                        if let pinSpaceTitle {
                            Button("Save cited source in " + pinSpaceTitle) { Task { await saveSpaceLink() } }
                                .disabled(pinning || scenePhase != .active)
                            if let pinNotice { StateNotice(text: pinNotice) }
                        }
                        CitedMemoryEditor(save: saveMemory)
                        Divider()
                        Text("Why Atlas cited this").font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                        Text(inspection.summary).font(TextStyle.secondary)
                        ForEach(inspection.checks, id: \.self) { check in
                            Text(check).font(TextStyle.secondary)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .padding(Space.md).background(theme.surface, in: RoundedRectangle(cornerRadius: Radius.small))
            case .loading:
                if let citation { Text(citation.label).font(TextStyle.secondary).foregroundStyle(theme.textSecondary) }
                StateNotice(text: "Loading the passage.", style: .loading)
            default:
                StateNotice(text: state.notice ?? UnavailableReason.unknownState.message, style: .warning)
            }
            Spacer(minLength: 0)
        }
        .padding(Space.lg)
        .frame(minWidth: 280)
        .task { await Task.yield(); if !Task.isCancelled { readsHeading = true } }
    }

    private func saveSpaceLink() async {
        guard !pinning, scenePhase == .active else { return }
        pinning = true
        pinNotice = nil
        let saved = await pinSpace()
        pinning = false
        guard scenePhase == .active, !Task.isCancelled else { return }
        pinNotice = saved ? "Saved a private link to this source." : "Atlas couldn’t save this link under your current access."
    }
}

private struct CitedSourceContext: View {
    let passage: String
    let load: () async -> CitationContext?
    @Environment(\.scenePhase) private var scenePhase
    @State private var context: CitationContext?
    @State private var pending: UUID?
    @State private var failed = false

    var body: some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            if scenePhase == .active {
                if let context {
                    Button("Hide source preview", action: clear)
                    if context.before.isEmpty && context.after.isEmpty {
                        Text("No more text is available at this source location.").font(TextStyle.caption)
                    } else {
                        if context.earlierOmitted || context.laterOmitted {
                            Text("Only the text nearest this passage is shown.").font(TextStyle.caption)
                        }
                        Text(verbatim: context.before + passage + context.after).textSelection(.enabled)
                    }
                } else {
                    Button(pending == nil ? "Open source preview" : "Checking source…", action: open).disabled(pending != nil)
                    if failed { StateNotice(text: "The original source or this version is no longer available to preview.") }
                }
            }
        }
        .onChange(of: scenePhase) { _, phase in if phase != .active { clear() } }
        .onDisappear(perform: clear)
        .task(id: context) {
            guard context != nil else { return }
            do { try await Task.sleep(for: .seconds(60)) } catch { return }
            clear()
        }
    }

    private func clear() {
        pending = nil
        context = nil
        failed = false
    }

    private func open() {
        let request = UUID()
        pending = request
        failed = false
        Task {
            let result = await load()
            guard pending == request, scenePhase == .active else { return }
            pending = nil
            context = result
            failed = result == nil
        }
    }
}

private struct CitedMemoryEditor: View {
    let save: (String) async -> Bool
    @Environment(\.scenePhase) private var scenePhase
    @State private var expanded = false
    @State private var draft = ""
    @State private var message: String?
    @State private var saving = false
    @State private var generation = UUID()

    var body: some View {
        DisclosureGroup("Save a fact with this passage", isExpanded: $expanded) {
            if scenePhase == .active {
                Text("Write the fact in your own words. Atlas keeps the exact source reference, not a second copy of this passage.")
                    .font(TextStyle.caption)
                TextField("Fact to save", text: $draft).disabled(saving)
                Button("Save private fact", action: commit)
                    .disabled(saving || draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || draft.unicodeScalars.count > 2_000)
                if let message { StateNotice(text: message) }
            }
        }
        .onChange(of: scenePhase) { _, phase in if phase != .active { clear() } }
        .onDisappear(perform: clear)
    }

    private func clear() {
        expanded = false
        draft = ""
        message = nil
        saving = false
        generation = UUID()
    }

    private func commit() {
        let text = draft, request = generation
        saving = true
        message = nil
        Task {
            let saved = await save(text)
            guard request == generation, scenePhase == .active else { return }
            saving = false
            if saved { draft = "" }
            message = saved ? "Private fact saved." : "Atlas couldn’t confirm the save. Check saved memories before trying again."
        }
    }
}

struct ActivityRow: View {
    let item: ActivityItem
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        HStack(alignment: .top, spacing: Space.md) {
            Image(systemName: item.symbol).foregroundStyle(item.needsAttention ? theme.warning : theme.textSecondary).frame(width: 24).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: Space.xs) {
                Text(item.title).font(TextStyle.body).foregroundStyle(theme.textPrimary)
                if !item.detail.isEmpty { Text(item.detail).font(TextStyle.secondary).foregroundStyle(theme.textSecondary) }
                Text(item.date, style: .relative).font(TextStyle.caption).foregroundStyle(theme.textMuted)
            }
            Spacer(minLength: 0)
            if item.needsAttention { Label("Needs your attention", systemImage: "exclamationmark.circle").font(TextStyle.caption).foregroundStyle(theme.warning) }
        }
        .padding(.vertical, Space.sm)
        .accessibilityElement(children: .combine)
    }
}

/// The exact action, destination and payload, with Approve and Decline. Approve is never the default button, and nothing is approved by Return alone.
struct ApprovalSheet: View {
    let flow: ApprovalFlow
    let approve: () -> Void
    let decline: () -> Void
    let close: () -> Void
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast
    @Environment(\.dynamicTypeSize) private var typeSize
    @AccessibilityFocusState private var readsReviewHeading: Bool

    var body: some View {
        let theme = Theme(scheme, contrast: contrast)
        VStack(alignment: .leading, spacing: Space.lg) {
            Text("Approve this action?")
                .font(TextStyle.title)
                .accessibilityAddTraits(.isHeader)
                .accessibilityFocused($readsReviewHeading)
            ScrollView {
                VStack(alignment: .leading, spacing: Space.md) {
                    Text(flow.summary.title).font(TextStyle.headline).accessibilityAddTraits(.isHeader)
                    Label(flow.summary.consequence, systemImage: "exclamationmark.triangle")
                        .foregroundStyle(theme.warning).font(TextStyle.body)
                    approvalRows(theme)
                    if flow.state == .pending {
                        Text("Approval expires at " + flow.expiresAt.formatted(date: .omitted, time: .shortened)
                             + ". You can still read this preview after it expires.")
                            .font(TextStyle.caption)
                    }
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(minHeight: 76, idealHeight: 230, maxHeight: 300)
            .accessibilityLabel("Exact details and destination for this action")
            .padding(Space.md).background(theme.surface, in: RoundedRectangle(cornerRadius: Radius.small))
            switch flow.state {
            case .pending:
                TimelineView(.periodic(from: .now, by: 1)) { context in
                    if flow.canApprove(now: context.date) {
                        decisionLayout {
                            Button("Close preview", action: close)
                                .keyboardShortcut(.cancelAction)
                                .accessibilityHint("Leaves this decision pending")
                            Button("Decline", action: decline)
                                .accessibilityHint("Withdraws this exact proposal")
                            Button("Approve", action: approve)
                                .accessibilityHint("Executes only the action and details shown here")
                        }
                    } else {
                        StateNotice(text: "This approval expired. You can finish reading; nothing will run. Ask again when you’re ready.", style: .warning)
                        Button("Close", action: close).keyboardShortcut(.cancelAction)
                    }
                }
            case .invalidated: StateNotice(text: "The details changed, so this approval no longer applies. Atlas will ask again.", style: .warning)
                Button("Close", action: close).keyboardShortcut(.cancelAction)
            case .expired: StateNotice(text: "This approval ran out of time. Atlas will ask again if you still want it.", style: .warning)
                Button("Close", action: close).keyboardShortcut(.cancelAction)
            case .approved: StateNotice(text: "Approved. Doing it now.", style: .loading)
            case .declining: StateNotice(text: "Confirming the decline…", style: .loading)
            case .declined: StateNotice(text: "Declined. Atlas won’t use this approval.")
                Button("Close", action: close).keyboardShortcut(.cancelAction)
            case .completed:
                Text(flow.completionDetail ?? "Done.").textSelection(.enabled)
                receiptLabel
                Button("Close", action: close).keyboardShortcut(.cancelAction)
            case .failed(let message):
                StateNotice(text: message, style: .problem)
                receiptLabel
                Button("Close", action: close).keyboardShortcut(.cancelAction)
            }
        }
        .padding(Space.xl)
        .frame(idealWidth: 460, maxWidth: 560)
        .onAppear { readsReviewHeading = true }
        .interactiveDismissDisabled(flow.state == .approved || flow.state == .declining)
    }

    private var decisionLayout: AnyLayout {
        typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: Space.sm))
            : AnyLayout(HStackLayout(spacing: Space.md))
    }

    private func approvalRows(_ theme: Theme) -> some View {
        VStack(alignment: .leading, spacing: Space.sm) {
            ForEach(Array(flow.summary.rows.enumerated()), id: \.offset) { index, row in
                VStack(alignment: .leading, spacing: Space.xs) {
                    Text(verbatim: row.label).font(TextStyle.headline).foregroundStyle(theme.textSecondary)
                    Text(verbatim: row.value).font(TextStyle.body).textSelection(.enabled)
                }
                .accessibilityElement(children: .combine)
                .accessibilityLabel(row.label + ": " + row.value)
                .accessibilityIdentifier("atlas-approval-detail-\(index)")
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder private var receiptLabel: some View {
        if let reference = flow.receiptReference {
            Text("Attempt reference: " + reference).font(.caption.monospaced()).textSelection(.enabled)
        }
    }
}
