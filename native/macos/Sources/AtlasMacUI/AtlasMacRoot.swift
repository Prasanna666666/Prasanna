import AtlasMacClient
import SwiftUI

/// Root of the Atlas window: a deep ink sidebar beside a warm canvas. Each sidebar item shows one screen.
@MainActor
public struct AtlasMacRoot: View {
    @StateObject private var model: WorkspaceModel
    // Settings (AtlasPreferences): appearance applies to the whole window; a text size change rebuilds the tree so the tokens re-read it.
    @AppStorage(AtlasPreferences.appearanceKey) private var appearance = AtlasPreferences.Appearance.system
    @AppStorage(AtlasPreferences.textSizeKey) private var textSize = AtlasPreferences.TextSize.standard
    public init(connection: (any SignedOwnerCoreConnection)?) {
        _model = StateObject(wrappedValue: WorkspaceModel(connection: connection))
    }

    public var body: some View {
        rootContent
            .preferredColorScheme(appearance == .system ? nil : (appearance == .dark ? .dark : .light))
    }

    private var rootContent: some View {
        HStack(spacing: 0) {
            sidebar.frame(width: 232)
            VStack(spacing: 0) {
                if let message = model.message {
                    HStack(spacing: 14) {
                        Text(message).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
                        Spacer()
                        Button("Dismiss") { model.message = nil }.buttonStyle(.plain)
                            .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.accent)
                    }
                    .padding(.horizontal, 56).padding(.vertical, 14)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    // NA-51: no filled band behind the message; a hairline rule only.
                    .overlay(alignment: .bottom) { HairlineRule() }
                }
                if model.hasConnection {
                    screen.id(textSize)
                } else {
                    CanvasPage {
                        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                            ScreenHeader(title: "Atlas")
                            QuietLine(text: "No owner connection is supplied to this build.")
                        }
                    }
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(AtlasStyle.canvas)
        }
        .frame(minWidth: 900, minHeight: 620)
        .task {
            await model.refreshConnection()
            await model.monitorConnection()
        }
        .sheet(item: $model.passage) { passage in
            VStack(alignment: .leading, spacing: 16) {
                HStack {
                    Text("Original passage").font(AtlasStyle.display()).foregroundStyle(AtlasStyle.text)
                    Spacer()
                    Button("Done") { model.passage = nil }.keyboardShortcut(.cancelAction)
                }
                ScrollView {
                    Text(passage.text).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                        .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                }
                Text("\(display(passage.source)) · version \(passage.version)")
                    .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted).textSelection(.enabled)
            }
            .padding(32).frame(minWidth: 520, minHeight: 380).background(AtlasStyle.canvas)
        }
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 10) {
                Wayfinder().fill(AtlasStyle.accent).frame(width: 22, height: 22)
                Text("Atlas").font(.system(size: 22, weight: .semibold, design: .serif))
                    .foregroundStyle(AtlasStyle.inkText)
            }
            .padding(.horizontal, 12).padding(.bottom, 28)
            ForEach(model.railDestinations) { destination in
                navigationRow(destination)
            }
            Spacer()
            VStack(alignment: .leading, spacing: 8) {
                Text(model.connected ? "Private Core connected" : (model.refreshing ? "Reconnecting" : "Core unavailable"))
                    .font(.system(size: 12)).foregroundStyle(AtlasStyle.inkMuted)
                Button("Try again") { Task { await model.refreshConnection() } }
                    .buttonStyle(.plain).font(.system(size: 13, weight: .medium))
                    .foregroundStyle(AtlasStyle.accent)
                    .disabled(!model.hasConnection || model.refreshing)
            }
            .padding(.horizontal, 12)
        }
        .padding(.vertical, 28).padding(.horizontal, 12)
        .frame(maxHeight: .infinity, alignment: .topLeading)
        .background(AtlasStyle.ink)
    }

    private func navigationRow(_ destination: WorkspaceModel.Destination) -> some View {
        let selected = model.destination == destination
        return Button { model.destination = destination } label: {
            HStack(spacing: 12) {
                Image(systemName: destination.icon).frame(width: 20)
                    .foregroundStyle(selected ? AtlasStyle.railAccent : AtlasStyle.inkMuted)
                Text(destination.sidebarTitle).font(.system(size: 15, weight: selected ? .semibold : .regular))
                    .foregroundStyle(selected ? AtlasStyle.inkText : AtlasStyle.inkMuted)
                Spacer()
            }
            .padding(.horizontal, 12).padding(.vertical, 9)
            .background(selected ? Color.white.opacity(0.08) : Color.clear, in: RoundedRectangle(cornerRadius: 10))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    @ViewBuilder private var screen: some View {
        switch model.destination {
        case .home: HomeScreen(model: model)
        case .today: TodayScreen(model: model)
        case .finance: FinanceScreen(model: model)
        case .travel: TravelScreen(model: model)
        case .photos: PhotosScreen(model: model)
        case .documents: DocumentsScreen(model: model)
        case .mail: MailScreen(model: model)
        case .health: HealthScreen(model: model)
        case .energy: EnergyScreen(model: model)
        case .investments: InvestmentsScreen(model: model)
        case .activity: ActivityScreen(model: model)
        case .settings: SettingsScreen(model: model)
        }
    }
}

private struct Wayfinder: Shape {
    func path(in rect: CGRect) -> Path {
        let scale = min(rect.width, rect.height) / 100
        let dx = rect.midX - 50 * scale, dy = rect.midY - 50 * scale
        func point(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: dx + x * scale, y: dy + y * scale) }
        var p = Path()
        p.move(to: point(12,82)); p.addLine(to: point(43,16)); p.addLine(to: point(56,16)); p.addLine(to: point(27,82)); p.closeSubpath()
        p.move(to: point(59,24)); p.addLine(to: point(88,82)); p.addLine(to: point(73,82)); p.addLine(to: point(64,64))
        p.addLine(to: point(39,64)); p.addLine(to: point(46,52)); p.addLine(to: point(58,52)); p.addLine(to: point(51,37)); p.closeSubpath()
        return p
    }
}
