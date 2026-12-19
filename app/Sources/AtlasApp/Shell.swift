import AppKit
import AtlasKit
import SwiftUI

/// The app shell: launch states first, then Get Started once, then one sidebar and the selected destination (UI/UX specification sections 3 and 11).
struct RootView: View {
    @ObservedObject var model: AppModel
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast
    @State private var showsRecoveryCheck = false

    var body: some View {
        Group {
            if model.replacementSetupPending {
                ReplacementRestorePanel(model: model)
            } else if model.importingModelPack {
                VStack(spacing: Space.md) {
                    ProgressView(model.modelPackProgress ?? "Setting up the local model…")
                    Text("Keep Atlas open. This can take several minutes.")
                }.padding(Space.xl)
            } else if let message = model.launch.message {
                VStack(spacing: Space.md) {
                    LaunchView(message: message, showsRetry: model.launch != .startingCore) { Task { await model.retryLaunch() } }
                    if model.launch == .needsOwnerSignIn {
                        Text("Sign in and unlock this Mac locally. If it still says it needs sign-in, choose Try again. Your iPhone can’t start Atlas while the Mac is locked.")
                            .font(.caption).multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
                    }
                    if let outcome = model.modelPackMessage { Text(outcome).fixedSize(horizontal: false, vertical: true) }
                    if Launcher.canInspectBackup, model.launch != .startingCore {
                        Button("Check a backup for recovery…") { showsRecoveryCheck = true }
                            .sheet(isPresented: $showsRecoveryCheck) { BackupInspectionPanel().atlasForegroundPrivacy(always: true) }
                    }
                }
            } else if model.sourceWithdrawalPending {
                SourceWithdrawalReviewPanel(model: model)
                    .task { await model.monitorSourceAccess() }
            } else if model.appleAccountReviewPending {
                AppleAccountReviewPanel(model: model)
            } else if model.needsGetStarted {
                GetStartedView(model: model)
                    .safeAreaInset(edge: .top) {
                        if model.replacementSetupOutcome == .restored {
                            StateNotice(text: ReplacementRestoreOutcome.restored.message).padding(Space.md)
                        }
                    }
            } else {
                Shell(model: model)
                    .task { await model.monitorSourceAccess() }
                    .safeAreaInset(edge: .top, spacing: 0) {
                        if !model.permissionGuide.isEmpty {
                            HStack {
                                Text("macOS changed access to \(model.permissionGuide.joined(separator: ", ")). Atlas stopped reading those sources.")
                                Spacer()
                                Button("Review source access") { model.select(.settings); model.dismissPermissionGuide() }
                                Button("Dismiss") { model.dismissPermissionGuide() }
                            }.padding(Space.md).background(.regularMaterial)
                        }
                    }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Atlas")  // the audit found this outer container without a description
        .background(rootBackground)
        .atlasForegroundPrivacy()
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.willResignActiveNotification)) { _ in
            model.approvalForegroundEnded()
        }
        .onReceive(NSWorkspace.shared.notificationCenter.publisher(for: NSWorkspace.sessionDidBecomeActiveNotification)) { _ in
            Task { await model.resumeAfterLocalSessionUnlock() }
        }
        .task(id: model.notificationsOn && !model.needsGetStarted && !model.appleAccountReviewPending && !model.sourceWithdrawalPending) {
            guard !model.needsGetStarted else { return }
            guard !model.appleAccountReviewPending, !model.sourceWithdrawalPending else { return }
            await model.pollNotificationBanners()
        }
        .sheet(item: approvalBinding) { identity in
            if !model.needsGetStarted, let flow = model.approval, flow.summary.approvalID == identity.id {
                ApprovalSheet(
                    flow: flow,
                    approve: { Task { await model.approveCurrent(identity.id) } },
                    decline: { Task { await model.declineCurrent(identity.id) } },
                    close: model.dismissApproval
                )
                .atlasForegroundPrivacy(always: true)
            }
        }
    }

    /// Atlas's own background; in Debug builds only, the UI tests can ask for the system window background instead (ATLAS_UI_TEST_SYSTEM_BACKGROUND),
    /// to compare the audit's result on the real first-run screen with the background as the only change (architect review 6095905696, MAC-08 i).
    private var rootBackground: Color {
        #if DEBUG
        if ProcessInfo.processInfo.environment["ATLAS_UI_TEST_SYSTEM_BACKGROUND"] == "1" { return Color(nsColor: .windowBackgroundColor) }
        #endif
        return Theme(scheme, contrast: contrast).background
    }

    /// The sheet is bound to the approval's id so it appears and goes away with the approval.
    private var approvalBinding: Binding<ApprovalIdentity?> {
        Binding(get: { (model.needsGetStarted || model.appleAccountReviewPending || model.sourceWithdrawalPending) ? nil : model.approval.map { ApprovalIdentity(id: $0.summary.approvalID) } }, set: { if $0 == nil { model.dismissApproval() } })
    }
}

struct ApprovalIdentity: Identifiable { let id: String }

struct LaunchView: View {
    let message: String
    let showsRetry: Bool
    let retry: () -> Void

    var body: some View {
        VStack(spacing: Space.lg) {
            StateNotice(text: message, style: showsRetry ? .warning : .loading, actionTitle: showsRetry ? "Try again" : nil, action: showsRetry ? retry : nil)
        }
        .padding(Space.xxl)
        .frame(maxWidth: Metrics.readingWidth)
    }
}

/// SwiftUI labels the outline; the containing native split item is a separate
/// accessibility group on macOS and needs its own name.
private struct WorkspaceSidebarCaption: NSViewRepresentable {
    func makeNSView(context: Context) -> Marker { Marker(frame: .zero) }
    func updateNSView(_ view: Marker, context: Context) { view.labelSplitItem() }

    final class Marker: NSView {
        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            labelSplitItem()
        }

        func labelSplitItem() {
            var ancestor = superview
            while let view = ancestor {
                if let split = view as? NSSplitView {
                    // The native accessibility group can differ from the visual split item.
                    let groups = (split.accessibilityChildren() ?? [])
                        .compactMap { $0 as? any NSAccessibilityProtocol }
                        .filter { $0.accessibilityRole() == .group && Self.containsWorkspaceOutline($0, depth: 3) }
                    guard groups.count == 1, let group = groups.first,
                          group.accessibilityLabel()?.isEmpty != false else { return }
                    group.setAccessibilityLabel("Workspace sidebar")
                    return
                }
                ancestor = view.superview
            }
        }

        private static func containsWorkspaceOutline(_ element: any NSAccessibilityProtocol, depth: Int) -> Bool {
            if element.accessibilityIdentifier() == "atlas-workspace-navigation" { return true }
            guard depth > 0 else { return false }
            return (element.accessibilityChildren() ?? []).contains { child in
                guard let child = child as? any NSAccessibilityProtocol else { return false }
                return containsWorkspaceOutline(child, depth: depth - 1)
            }
        }
    }
}

struct Shell: View {
    @ObservedObject var model: AppModel
    @State private var columns = NavigationSplitViewVisibility.automatic
    @State private var opensPalette = false
    @State private var sheetEvidenceRequest: UUID?
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        GeometryReader { geometry in
            let layout = NavigationLayout.forWidth(Double(geometry.size.width))
            let request = model.evidenceRequest
            let narrowRequest = layout.inspectorIsTrailingColumn ? nil : request
            // Once presented as a sheet, keep this exact request in its native sheet.
            // Widening the parent must not dismiss the evidence or reset VoiceOver focus.
            let presentsEvidenceSheet = request != nil && (narrowRequest != nil || sheetEvidenceRequest == request)
            NavigationSplitView(columnVisibility: $columns) {
                VStack(spacing: 0) {
                    List(Sidebar.workspace(model.availability, selection: model.selection), id: \.self, selection: Binding(get: { Optional(model.selection) }, set: { if let value = $0, value != model.selection { model.navigateWorkspace(value) } })) { destination in
                        Label(destination.title, systemImage: destination.symbol).tag(destination)
                    }
                    .accessibilityLabel("Navigation")
                    .accessibilityIdentifier("atlas-workspace-navigation")
                    .accessibilityHint("Choose an area. All areas are also available from the Go menu.")
                }
                .accessibilityElement(children: .contain)
                .accessibilityLabel("Workspace sidebar")
                .background { WorkspaceSidebarCaption().accessibilityHidden(true) }
                .navigationSplitViewColumnWidth(min: 180, ideal: Metrics.sidebarWidth, max: 280)
            } detail: {
                HStack(spacing: 0) {
                    detail.frame(maxWidth: .infinity, maxHeight: .infinity)
                    if request != nil, !presentsEvidenceSheet {
                        Divider()
                        evidenceInspector.frame(width: Metrics.inspectorWidth)
                            .atlasForegroundPrivacy(always: true)
                    }
                }
                .sheet(isPresented: Binding(get: {
                    presentsEvidenceSheet && model.evidenceRequest == request
                }, set: { presented in
                    // A late dismissal callback must not close a replacement citation.
                    if !presented, let request, model.evidenceRequest == request { model.closeEvidence() }
                })) {
                    if model.evidenceRequest == request, request != nil {
                        evidenceInspector.frame(minWidth: 420, minHeight: 320)
                            .atlasForegroundPrivacy(always: true)
                    }
                }
            }
            .onChange(of: narrowRequest, initial: true) { _, value in
                if let value { sheetEvidenceRequest = value }
            }
            .onChange(of: layout, initial: true) { _, newLayout in columns = newLayout.sidebarIsCompact ? .detailOnly : .automatic }
        }
        .onChange(of: model.availability) { _, _ in model.reconcileWorkspaceNavigation() }
        .background(Theme(scheme, contrast: contrast).background)
        .safeAreaInset(edge: .bottom) {
            if let phase = model.runningPhase, model.selection != .ask {
                HStack {
                    Label("Ask Atlas: " + phase.label, systemImage: phase.symbol)
                    Spacer()
                    Button("Open question") { model.select(.ask) }
                    Button("Stop") { Task { await model.cancel() } }
                }.padding(Space.md).background(.regularMaterial)
            }
        }
        .toolbar {
            if model.canReturnToSpaceQuestion {
                ToolbarItem(placement: .automatic) {
                    Button("Back to question", action: model.returnToSpaceQuestion)
                }
            }
            ToolbarItemGroup(placement: .automatic) {
                Button { model.navigateWorkspace(.activity) } label: { Label("All activity", systemImage: Destination.activity.symbol) }
                    .help("Review questions, updates and decisions")
                Button { model.navigateWorkspace(.settings) } label: { Label("Settings", systemImage: Destination.settings.symbol) }
                    .help("Review privacy, sources and this Mac")
            }
            ToolbarItem(placement: .automatic) {
                Button { opensPalette = true } label: { Label("Find in Atlas", systemImage: "magnifyingglass") }
                    .keyboardShortcut("k", modifiers: .command)
                    .help("Find an area or prepare a search (Command-K)")
            }
        }
        .sheet(isPresented: $opensPalette) { CommandPalettePanel(model: model).atlasForegroundPrivacy() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.willResignActiveNotification)) { _ in
            model.closeEvidence()
        }
    }

    private var evidenceInspector: some View {
        let request = model.evidenceRequest
        return EvidenceInspector(citation: model.selectedCitation, state: model.evidence, revealNotice: model.evidenceRevealNotice,
                                 reveal: {
                                     guard let request else { return }
                                     Task { await model.revealEvidenceDocument(request: request) }
                                 }, close: {
                                     if let request, model.evidenceRequest == request { model.closeEvidence() }
                                 },
                                 saveMemory: { text in
                                     guard let request else { return false }
                                     return await model.saveCitedMemory(text, request: request)
                                 },
                                 loadContext: {
                                     guard let request else { return nil }
                                     return await model.loadCitationContext(request: request)
                                 },
                                 pinSpaceTitle: model.evidenceSpaceTitle,
                                 pinSpace: {
                                     guard let request else { return false }
                                     return await model.pinSpaceEvidence(request: request)
                                 }, selectedAttachments: model.selectedMailAttachmentControls(request: request))
            .id(request)
    }

    @ViewBuilder private var detail: some View {
        switch Sidebar.restored(model.selection.restorationKey, in: model.availability) {
        case .home: HomeView(model: model)
        case .ask: AskView(model: model)
        case .explore: ExploreView(model: model)
        case .activity: ActivityView(model: model)
        case .settings: SettingsView(model: model)
        case .library: LibraryView(model: model)
        case .lifeArea(let name):
            if let domain = OwnDomain(areaTitle: name) { RecordsView(model: model, domain: domain).id(domain) } else if name == SourceNames.title("finance") { FinanceAreaView(model: model) } else if name == SourceNames.title("health") { HealthAreaView(model: model) } else if name == SourceNames.title("photos"), let grant = model.photoGrantID { PhotoTimelinePanel(readPage: model.readPhotoPage, readPreview: model.readLocalPhotoPreview, describe: model.describeLocalPhoto, readVideo: model.readLocalVideo, readOriginal: model.prepareOriginalPhoto, checkExport: model.exportPhotoStillAllowed,
                                                                                                                                          checkRow: model.checkPhotoRow, scanArchive: model.scanWholePhotoArchive,
                                                                                                                                          clearIndex: model.clearPhotoTopicIndex).id(grant) } else if name == "Connections" { ConnectionsView(model: model) } else if name == "Web" { WebView(model: model) } else { StateNotice(text: UnavailableReason.notAvailableYet.message).padding(Space.xl) }
        }
    }
}
