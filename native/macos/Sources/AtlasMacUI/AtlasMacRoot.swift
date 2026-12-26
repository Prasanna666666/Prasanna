import AtlasMacClient
import SwiftUI

@MainActor
public struct AtlasMacRoot: View {
    @StateObject private var model: WorkspaceModel
    public init(connection: (any SignedOwnerCoreConnection)?) {
        _model = StateObject(wrappedValue: WorkspaceModel(connection: connection))
    }
    public var body: some View {
        NavigationSplitView {
            List(selection: Binding<WorkspaceModel.Destination?>(
                get: { model.destination }, set: { if let value = $0 { model.destination = value } }
            )) {
                Section {
                    ForEach(WorkspaceModel.Destination.allCases) { destination in
                        Label(destination.rawValue, systemImage: destination.icon).tag(destination)
                    }
                } header: {
                    HStack(spacing: 8) {
                        Wayfinder().fill(Color.accentColor).frame(width: 23, height: 23)
                        Text("Atlas").font(.title2.weight(.semibold))
                    }.padding(.vertical, 8)
                }
            }.listStyle(.sidebar).navigationSplitViewColumnWidth(min: 170, ideal: 205, max: 250)
                .safeAreaInset(edge: .bottom) {
                    VStack(alignment: .leading, spacing: 5) {
                        Label(model.connected ? "Private Core connected" : "Core unavailable", systemImage: "lock.shield")
                        Text("No separate library").font(.caption).foregroundStyle(.secondary)
                    }.font(.callout).frame(maxWidth: .infinity, alignment: .leading).padding()
                }
        } detail: {
            VStack(spacing: 0) {
                if let message = model.message {
                    HStack(alignment: .top, spacing: 9) {
                        Image(systemName: "info.circle")
                        Text(message).frame(maxWidth: .infinity, alignment: .leading)
                        Button { model.message = nil } label: { Image(systemName: "xmark.circle") }
                            .buttonStyle(.plain).accessibilityLabel("Dismiss message")
                    }.padding(12).background(.regularMaterial)
                }
                if !model.hasConnection {
                    ContentUnavailableView("Connect your private Core", systemImage: "lock.shield",
                        description: Text("No verified owner connection is supplied to this build. Your data, credentials and model remain untouched."))
                } else {
                    switch model.destination {
                    case .home: ChatScreen(model: model)
                    case .today: TodayScreen(model: model)
                    case .history: HistoryScreen(model: model)
                    case .review: ReviewScreen(model: model)
                    case .updates: UpdatesScreen(model: model)
                    }
                }
            }.frame(minWidth: 570, minHeight: 450)
        }.navigationTitle("Atlas").toolbar {
            ToolbarItem(placement: .primaryAction) {
                Button { Task { await model.refreshConnection() } } label: {
                    Label("Refresh connection", systemImage: "arrow.clockwise")
                }.disabled(!model.hasConnection || model.refreshing)
            }
        }.task { await model.refreshConnection() }
            .sheet(item: $model.passage) { passage in
                VStack(alignment: .leading, spacing: 12) {
                    HStack {
                        Text("Original passage").font(.title2.weight(.semibold)); Spacer()
                        Button("Done") { model.passage = nil }.keyboardShortcut(.cancelAction)
                    }
                    Text("\(display(passage.source)) · version \(passage.version)")
                        .font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
                    ScrollView { Text(passage.text).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }
                }.padding(24).frame(minWidth: 500, minHeight: 360)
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
func display(_ value: String) -> String { value.replacingOccurrences(of: "_", with: " ").capitalized }

struct NativeCard<Content: View>: View {
    let content: Content
    init(@ViewBuilder content: () -> Content) { self.content = content() }
    var body: some View {
        VStack(alignment: .leading, spacing: 10) { content }
            .padding(17).frame(maxWidth: .infinity, alignment: .leading)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 16))
    }
}
