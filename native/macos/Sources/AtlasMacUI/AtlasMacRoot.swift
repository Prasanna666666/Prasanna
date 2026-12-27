import AtlasMacClient
import SwiftUI

/// Root of the Atlas window: a deep ink sidebar beside a warm canvas. Each sidebar item shows one screen.
@MainActor
public struct AtlasMacRoot: View {
    @StateObject private var model: WorkspaceModel
    public init(connection: (any SignedOwnerCoreConnection)?) {
        _model = StateObject(wrappedValue: WorkspaceModel(connection: connection))
    }

    public var body: some View {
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
                    .background(AtlasStyle.tone)
                }
                if model.hasConnection {
                    screen
                } else {
                    CanvasPage {
                        ScreenHeader(title: "Connect your private Core",
                                     context: "No verified owner connection is supplied to this build.")
                    }
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(AtlasStyle.canvas)
        }
        .frame(minWidth: 900, minHeight: 620)
        .task { await model.refreshConnection() }
        .sheet(item: $model.passage) { passage in
            VStack(alignment: .leading, spacing: 16) {
                HStack {
                    Text("Original passage").font(AtlasStyle.display(26)).foregroundStyle(AtlasStyle.text)
                    Spacer()
                    Button("Done") { model.passage = nil }.keyboardShortcut(.cancelAction)
                }
                Text("\(display(passage.source)) · version \(passage.version)")
                    .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted).textSelection(.enabled)
                ScrollView {
                    Text(passage.text).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                        .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                }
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
            ForEach(WorkspaceModel.Destination.allCases) { destination in
                navigationRow(destination)
            }
            Spacer()
            VStack(alignment: .leading, spacing: 8) {
                Text(model.connected ? "Private Core connected" : "Core unavailable")
                    .font(.system(size: 12)).foregroundStyle(AtlasStyle.inkMuted)
                Button("Refresh") { Task { await model.refreshConnection() } }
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
                    .foregroundStyle(selected ? AtlasStyle.accent : AtlasStyle.inkMuted)
                Text(destination.rawValue).font(.system(size: 15, weight: selected ? .semibold : .regular))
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

    /// Every briefing area the Core can return; Today shows all of them.
    private var briefingAreas: [String] {
        ["attention", "deadlines", "travel", "unusual_expenses", "changes", "weather", "travel_updates",
         "planned_bills", "priority_mail", "connected_weather", "connected_travel_updates"]
    }

    @ViewBuilder private var screen: some View {
        switch model.destination {
        case .home: HomeScreen(model: model)
        case .today: DomainScreen(model: model, title: "Today", context: "Your latest briefing from the Core.",
                                  areas: briefingAreas, begin: "Atlas prepares this briefing from sources you connect in Settings.")
        case .finance: DomainScreen(model: model, title: "Finance", context: "Balances, transactions and bills from your sources.",
                                    areas: ["unusual_expenses", "planned_bills"],
                                    begin: "Connect a finance source in Settings to see your money here.")
        case .travel: DomainScreen(model: model, title: "Travel", context: "Trips, bookings and travel updates from your sources.",
                                   areas: ["travel", "travel_updates", "connected_travel_updates"],
                                   begin: "Connect a travel source in Settings to see your trips here.")
        case .photos: DomainScreen(model: model, title: "Photos", context: "Your photo library, once a photo source is connected.",
                                   areas: [], begin: "Connect a photo source in Settings to begin.")
        case .documents: DomainScreen(model: model, title: "Documents", context: "Your indexed documents and mail.",
                                      areas: [], begin: "Connect a document source in Settings to begin.")
        case .health: DomainScreen(model: model, title: "Health", context: "Your health records, shared only with your permission.",
                                   areas: [], begin: "Health stays off until you allow it in Settings.")
        case .energy: DomainScreen(model: model, title: "Home & Energy", context: "Your home and energy use.",
                                   areas: [], begin: "Connect a home or energy source in Settings to begin.")
        case .activity: DomainScreen(model: model, title: "Activity", context: "Tasks, decisions and outcomes.",
                                     areas: [], begin: "Activity appears here once you ask Atlas something.")
        case .settings: DomainScreen(model: model, title: "Settings", context: "Sources, models and devices.",
                                     areas: [], begin: "Settings appear here once the Core is connected.")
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
