#if canImport(SwiftUI)
import SwiftUI
#if canImport(AppKit)
import AppKit
#elseif canImport(UIKit)
import UIKit
#endif

// The one design of Settings, drawn by both the Mac and the iPhone app with the measures and colours of the website's Settings
// (core/tools/atlas_setup_web.py). A line is a name, its value and one control. Nothing is typed.

/// The website's colours, each with its dark value.
public enum AtlasPalette {
    public static let canvas = adaptive(0xF4F6F3, 0x121716)
    public static let surface = adaptive(0xFFFFFF, 0x1E2523)
    public static let tone = adaptive(0xECEEE9, 0x252E2B)
    public static let ink = adaptive(0x172322, 0xF3F4EF)
    public static let muted = adaptive(0x52605D, 0xAAB6B2)
    public static let line = adaptive(0xDBE0DB, 0x323C39)
    public static let accent = adaptive(0x14675C, 0x8AD5C2)
    public static let accentSoft = adaptive(0xE2EEEA, 0x243D37)
    public static let warn = adaptive(0xA85408, 0xFFB35C)
    /// The website's brand sign: the Atlas mark in mint on the rail green.
    public static let rail = PageTheme.hex(0x0F2B27)
    public static let mint = PageTheme.hex(0xA2D8C8)
    static let card = [PageTheme.hex(0x0C2F29), PageTheme.hex(0x14695C)]

    static func adaptive(_ light: UInt32, _ dark: UInt32) -> Color {
        #if canImport(AppKit)
        return Color(nsColor: NSColor(name: nil, dynamicProvider: { $0.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? NSColor(PageTheme.hex(dark)) : NSColor(PageTheme.hex(light)) }))
        #else
        return Color(uiColor: UIColor { $0.userInterfaceStyle == .dark ? UIColor(PageTheme.hex(dark)) : UIColor(PageTheme.hex(light)) })
        #endif
    }
}

/// The dark rounded square with the letter A: Atlas's own sign.
public struct AtlasBadge: View {
    private let size: CGFloat
    public init(size: CGFloat = 34) { self.size = size }
    public var body: some View {
        RoundedRectangle(cornerRadius: size * 0.32, style: .continuous)
            .fill(LinearGradient(colors: AtlasPalette.card, startPoint: .topLeading, endPoint: .bottomTrailing))
            .frame(width: size, height: size)
            .overlay(Text("A").font(.system(size: size * 0.52, weight: .bold)).foregroundStyle(.white))
            .accessibilityHidden(true)
    }
}

/// The top of Settings: whether Atlas runs, and how full the disk is.
public struct StatusCard: View {
    private let running: Bool
    private let title: String
    private let storage: StorageStatus?
    public init(title: String, running: Bool, storage: StorageStatus?) { self.title = title; self.running = running; self.storage = storage }

    public var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack(spacing: 14) {
                Circle().fill(dot).frame(width: 11, height: 11).padding(5).background(Circle().fill(dot.opacity(0.22)))
                Text(title).font(.system(size: 20, weight: .bold))
                Spacer(minLength: 8)
                if let storage {
                    Text("\(ByteCountFormatter.string(fromByteCount: storage.freeBytes, countStyle: .file)) free").font(.system(size: 15, weight: .semibold))
                }
            }
            if let storage {
                GeometryReader { space in
                    ZStack(alignment: .leading) {
                        Capsule().fill(Color.white.opacity(0.22))
                        Capsule().fill(storage.pressure == "ok" ? Color.white : PageTheme.hex(0xFFB35C)).frame(width: space.size.width * storage.usedShare)
                    }
                }
                .frame(height: 8)
                .accessibilityElement().accessibilityLabel("Disk used").accessibilityValue("\(Int(storage.usedShare * 100)) percent")
            }
        }
        .foregroundStyle(.white)
        .padding(.horizontal, 28).padding(.vertical, 26)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 30, style: .continuous)
            .fill(LinearGradient(colors: AtlasPalette.card, startPoint: .topLeading, endPoint: .bottomTrailing)))
    }

    private var dot: Color { running ? PageTheme.hex(0x6FE3B4) : PageTheme.hex(0xFFB35C) }
}

/// The four parts of Settings.
public enum SettingsTab: String, CaseIterable, Identifiable, Sendable {
    case general = "General", data = "Your data", notifications = "Notifications", backup = "Backup"
    public var id: String { rawValue }
}

/// A row of rounded choices with the chosen one raised.
public struct PillPicker<Value: Hashable>: View {
    @Binding private var selection: Value
    private let options: [(value: Value, name: String)]
    private let fills: Bool
    @Environment(\.colorScheme) private var scheme
    public init(selection: Binding<Value>, options: [(value: Value, name: String)], fills: Bool = false) {
        _selection = selection; self.options = options; self.fills = fills
    }

    public var body: some View {
        HStack(spacing: 4) {
            ForEach(options, id: \.value) { option in
                let on = option.value == selection
                Button { withAnimation(.easeOut(duration: 0.2)) { selection = option.value } } label: {
                    Text(option.name).font(.system(size: 14, weight: .semibold)).lineLimit(1).minimumScaleFactor(0.75)
                        .foregroundStyle(on ? AtlasPalette.ink : AtlasPalette.muted)
                        .padding(.horizontal, fills ? 6 : 14).frame(maxWidth: fills ? .infinity : nil, minHeight: fills ? 44 : 34)
                        .background(Capsule().fill(on ? AtlasPalette.surface : Color.clear)
                            .shadow(color: .black.opacity(on && scheme == .light ? 0.08 : 0), radius: 6, y: 2))
                        .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(on ? .isSelected : [])
            }
        }
        .padding(fills ? 5 : 4)
        .background(Capsule().fill(AtlasPalette.tone))
    }
}

/// One card of lines, as the website's `.card`: surface, a hairline border and 24 point corners. Each line draws a hairline above
/// itself; the one above the first line is covered.
public struct SettingsCard<Content: View>: View {
    private let title: String?
    private let content: Content
    @Environment(\.colorScheme) private var scheme
    public init(_ title: String? = nil, @ViewBuilder content: () -> Content) { self.title = title; self.content = content() }

    public var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let title { Text(title).font(.system(size: 14, weight: .semibold)).foregroundStyle(AtlasPalette.muted).padding(.leading, 22) }
            VStack(alignment: .leading, spacing: 0) { content }
                .frame(maxWidth: .infinity, alignment: .leading)
                .overlay(alignment: .top) { Rectangle().fill(AtlasPalette.surface).frame(height: 1).accessibilityHidden(true) }
                .padding(.horizontal, 22).padding(.vertical, 8)
                .background(RoundedRectangle(cornerRadius: 24, style: .continuous).fill(AtlasPalette.surface)
                    .shadow(color: .black.opacity(scheme == .dark ? 0 : 0.05), radius: 14, y: 6))
                .overlay(RoundedRectangle(cornerRadius: 24, style: .continuous).strokeBorder(AtlasPalette.line, lineWidth: 1))
        }
    }
}

/// One line: a sign, a name with a small detail, and one control. `first` leaves out the hairline above it.
public struct SettingsLine<Control: View>: View {
    private let icon: String?
    private let title: String
    private let detail: String?
    private let first: Bool
    private let control: Control
    public init(_ title: String, icon: String? = nil, detail: String? = nil, first: Bool = false, @ViewBuilder control: () -> Control) {
        self.title = title; self.icon = icon; self.detail = detail; self.first = first; self.control = control()
    }

    public var body: some View {
        VStack(spacing: 0) {
            if !first { Rectangle().fill(AtlasPalette.line).frame(height: 1) }
            HStack(spacing: 18) {
                if let icon {
                    Image(systemName: icon).font(.system(size: 17, weight: .medium)).foregroundStyle(AtlasPalette.accent)
                        .frame(width: 40, height: 40)
                        .background(RoundedRectangle(cornerRadius: 13, style: .continuous).fill(AtlasPalette.accentSoft))
                        .accessibilityHidden(true)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).font(.system(size: 16, weight: .semibold)).foregroundStyle(AtlasPalette.ink)
                    if let detail, !detail.isEmpty {
                        Text(detail).font(.system(size: 13)).foregroundStyle(AtlasPalette.muted).lineLimit(2)
                    }
                }
                Spacer(minLength: 8)
                control
            }
            .padding(.vertical, 10).frame(minHeight: 64)
        }
    }
}

/// The smaller line below a source, for example its morning update.
public struct SettingsSubline<Control: View>: View {
    private let title: String
    private let control: Control
    public init(_ title: String, @ViewBuilder control: () -> Control) { self.title = title; self.control = control() }
    public var body: some View {
        HStack(spacing: 18) {
            Text(title).font(.system(size: 14)).foregroundStyle(AtlasPalette.muted)
            Spacer(minLength: 8)
            control
        }
        .padding(.leading, 58).padding(.bottom, 14)
    }
}

/// A switch with the name read aloud.
public struct SettingsSwitch: View {
    private let name: String
    @Binding private var isOn: Bool
    public init(_ name: String, isOn: Binding<Bool>) { self.name = name; _isOn = isOn }
    public var body: some View {
        Toggle(name, isOn: $isOn).labelsHidden().toggleStyle(.switch).tint(PageTheme.hex(0x1C8373)).controlSize(.large)
    }
}

/// The website's two buttons: solid accent for the one main action, soft accent for one that sits beside others or repeats on a row.
public struct AtlasButtonStyle: ButtonStyle {
    private let solid: Bool
    @Environment(\.isEnabled) private var enabled
    @Environment(\.colorScheme) private var scheme
    public init(solid: Bool = false) { self.solid = solid }
    public func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 14, weight: .semibold))
            .foregroundStyle(solid ? (scheme == .dark ? AtlasPalette.canvas : Color.white) : AtlasPalette.ink)
            .padding(.horizontal, 16).padding(.vertical, 9)
            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(solid ? AtlasPalette.accent : AtlasPalette.accentSoft))
            .opacity(enabled ? (configuration.isPressed ? 0.8 : 1) : 0.45)
            .contentShape(Rectangle())
    }
}

/// One word of state with its dot.
public struct StateWord: View {
    private let word: String
    private let good: Bool
    public init(_ word: String, good: Bool = true) { self.word = word; self.good = good }
    public var body: some View {
        HStack(spacing: 8) {
            Circle().fill(good ? PageTheme.hex(0x2E9E5C) : AtlasPalette.warn).frame(width: 9, height: 9)
            Text(word).font(.system(size: 14, weight: .semibold)).foregroundStyle(AtlasPalette.ink)
        }
        .accessibilityElement(children: .combine)
    }
}

/// How much of each source Atlas has read: one number each, with a line only where something is still missing.
public struct ReadTiles: View {
    private let rows: [IndexOverview.Row]
    public init(_ rows: [IndexOverview.Row]) { self.rows = rows.filter { ($0.total ?? 0) > 0 } }
    public var body: some View {
        if !rows.isEmpty {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 104), spacing: 10, alignment: .top)], spacing: 10) {
                ForEach(rows) { row in
                    VStack(alignment: .leading, spacing: 2) {
                        Text((row.indexed ?? 0).formatted()).font(.system(size: 25, weight: .bold)).foregroundStyle(AtlasPalette.ink)
                        Text(row.sourceType.prefix(1).uppercased() + row.sourceType.dropFirst()).font(.system(size: 14)).foregroundStyle(AtlasPalette.muted).lineLimit(1)
                        if row.unread > 0 { Text("\(row.unread) not read").font(.system(size: 12)).foregroundStyle(AtlasPalette.warn) }
                    }
                    .padding(16).frame(maxWidth: .infinity, minHeight: 92, alignment: .topLeading)
                    .background(RoundedRectangle(cornerRadius: 22, style: .continuous).fill(AtlasPalette.surface))
                }
            }
        }
    }
}

/// The page itself: the title, the status card, the four parts, then what the chosen part shows.
public struct SettingsPage<Content: View>: View {
    @Binding private var tab: SettingsTab
    private let status: StatusCard
    private let content: Content
    public init(tab: Binding<SettingsTab>, status: StatusCard, @ViewBuilder content: () -> Content) { _tab = tab; self.status = status; self.content = content() }

    public var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Text("Settings").font(.system(size: 34, weight: .bold)).foregroundStyle(AtlasPalette.ink).accessibilityAddTraits(.isHeader)
                status
                PillPicker(selection: $tab, options: SettingsTab.allCases.map { (value: $0, name: $0.rawValue) }, fills: true)
                VStack(alignment: .leading, spacing: 16) { content }.id(tab).transition(.opacity)
            }
            .frame(maxWidth: 1080, alignment: .leading).padding(.horizontal, 20).padding(.vertical, 24).frame(maxWidth: .infinity)
        }
        .background(AtlasPalette.canvas.ignoresSafeArea())
    }
}

/// "Updated today at 07:12", from the Core's time.
public func updatedWords(_ update: SourceUpdate) -> String {
    if update.updating == true { return "Updating now" }
    guard let text = update.lastPollAt, let date = timestamp(text) else { return "Not updated yet" }
    let day = Calendar.current.isDateInToday(date) ? "today" : date.formatted(.dateTime.day().month(.wide))
    return "Updated \(day) at \(date.formatted(date: .omitted, time: .shortened))"
}
#endif
