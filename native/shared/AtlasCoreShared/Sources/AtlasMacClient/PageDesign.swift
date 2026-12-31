#if canImport(SwiftUI)
import MapKit
import SwiftUI

// The one design of Atlas's pages and chat, drawn by both the Mac and the iPhone app. Every figure and word comes from the Core;
// nothing here computes, guesses or adds one. The colours are the website's (core/tools/atlas_page_web.py).

/// The colours and picture of one page. Each page has its own, so no two look alike.
public struct PageTheme {
    public let colors: [Color]
    public let tint: Color
    public let symbol: String
    public let title: String

    public static func of(_ page: CorePage, dark: Bool = false) -> PageTheme {
        // Exact territory accents from core/tools/atlas_style.py, including the website's dark-theme values.
        switch page {
        case .today:
            return PageTheme(colors: dark ? [hex(0x1A3A34), hex(0x243D37), hex(0x8AD5C2)] : [hex(0x0F2B27), hex(0x14675C), hex(0x2F9A84)], tint: hex(dark ? 0x8AD5C2 : 0x14675C), symbol: "sun.max", title: "Today")
        case .money:
            return PageTheme(colors: dark ? [hex(0x22354D), hex(0x9CC4F7), hex(0xD4E4FF)] : [hex(0x173F70), hex(0x1F5FAE), hex(0x6A9BDA)], tint: hex(dark ? 0x9CC4F7 : 0x1F5FAE), symbol: "chart.bar", title: "Finance")
        case .health:
            return PageTheme(colors: dark ? [hex(0x472A2D), hex(0xFFA3A5), hex(0xFFD0D0)] : [hex(0x76212B), hex(0xB3313F), hex(0xD96A73)], tint: hex(dark ? 0xFFA3A5 : 0xB3313F), symbol: "heart", title: "Health")
        case .photos:
            return PageTheme(colors: dark ? [hex(0x43263A), hex(0xF3A3CB), hex(0xFFD0E5)] : [hex(0x6F1D4B), hex(0xA12D6D), hex(0xD16A9D)], tint: hex(dark ? 0xF3A3CB : 0xA12D6D), symbol: "photo", title: "Photos")
        case .energy:
            return PageTheme(colors: dark ? [hex(0x41351A), hex(0xECC66B), hex(0xF8DFA3)] : [hex(0x5A3A08), hex(0x85580A), hex(0xB98A2C)], tint: hex(dark ? 0xECC66B : 0x85580A), symbol: "bolt", title: "Home & Energy")
        case .travel:
            return PageTheme(colors: dark ? [hex(0x2C3B20), hex(0xB5DA8B), hex(0xD8EDB8)] : [hex(0x2B4B12), hex(0x3D6A17), hex(0x78A64A)], tint: hex(dark ? 0xB5DA8B : 0x3D6A17), symbol: "globe.europe.africa", title: "Travel")
        case .documents:
            return PageTheme(colors: dark ? [hex(0x302C50), hex(0xBEB5FF), hex(0xDCD6FF)] : [hex(0x342A83), hex(0x5546B8), hex(0x8A80D6)], tint: hex(dark ? 0xBEB5FF : 0x5546B8), symbol: "doc.text", title: "Documents")
        }
    }

    static func hex(_ value: UInt32) -> Color {
        Color(red: Double((value >> 16) & 0xFF) / 255, green: Double((value >> 8) & 0xFF) / 255, blue: Double(value & 0xFF) / 255)
    }

    /// The chart colours, in their fixed order. Checked for colour-blind separation on the website.
    static let series: [Color] = [hex(0x1C9A82), hex(0xD07F2A), hex(0x4B7ADB), hex(0xCB5586), hex(0x82A028), hex(0x8E68CF)]
}

/// The surface of a card, in both appearances.
private struct CardSurface: ViewModifier {
    @Environment(\.colorScheme) private var scheme
    func body(content: Content) -> some View {
        content
            .padding(22)
            .frame(maxWidth: .infinity, alignment: .topLeading)
            .background(RoundedRectangle(cornerRadius: 24, style: .continuous)
                .fill(scheme == .dark ? PageTheme.hex(0x1E2523) : Color.white))
            .overlay(RoundedRectangle(cornerRadius: 24, style: .continuous)
                .stroke(scheme == .dark ? PageTheme.hex(0x323C39) : PageTheme.hex(0xDBE0DB), lineWidth: 1))
            .shadow(color: Color.black.opacity(scheme == .dark ? 0 : 0.035), radius: 8, y: 3)
    }
}

extension View {
    func atlasCard() -> some View { modifier(CardSurface()) }
}

/// What a tap opens: a title and the Core's own values.
public struct PageDetail: Identifiable {
    public let id: String
    public let title: String
    public let rows: [(name: String, value: String)]

    static func of(_ row: PageRow) -> PageDetail {
        let more = row.details.map { (name: $0.name.replacingOccurrences(of: "_", with: " ").capitalized, value: PageFigures.plainDates($0.text)) }
        return PageDetail(id: "\(row.id)-\(row.label)", title: PageFigures.plainDates(row.label),
                          rows: [(name: "Value", value: PageFigures.plainDates(row.value))] + more)
    }
}

/// One page of the owner's life: a large picture of the page's main figure, then cards. Tapping anything opens its values.
@MainActor
public struct AtlasPageView: View {
    private let name: CorePage
    private let page: PageSurface?
    private let notice: String?
    private let lastUpdated: Date?
    private let connect: () -> Void
    @Environment(\.colorScheme) private var colorScheme
    @State private var open: PageDetail?

    public init(name: CorePage, page: PageSurface?, notice: String? = nil, lastUpdated: Date? = nil, connect: @escaping () -> Void) {
        self.name = name; self.page = page; self.notice = notice; self.lastUpdated = lastUpdated; self.connect = connect
    }

    private var theme: PageTheme { PageTheme.of(name, dark: colorScheme == .dark) }

    public var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                VStack(alignment: .leading, spacing: 2) {
                    if name == .today {
                        Text(Date().formatted(.dateTime.weekday(.wide).day().month(.wide))).font(.footnote.weight(.medium)).foregroundStyle(.secondary)
                    }
                    Text(theme.title).font(.system(size: 34, weight: .bold, design: .serif)).accessibilityAddTraits(.isHeader)
                    if let lastUpdated {
                        Text("Updated at \(lastUpdated.formatted(date: .omitted, time: .shortened))")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                    // The page on screen is kept when a later load fails; say so rather than let it look current.
                    if page != nil, let notice {
                        Text(notice).font(.footnote).foregroundStyle(.secondary)
                    }
                }
                content
            }
            .frame(maxWidth: 1080, alignment: .leading)
            .padding(.horizontal, 20).padding(.vertical, 24)
            .frame(maxWidth: .infinity)
        }
        .tint(theme.tint)
        .sheet(item: $open) { detail in PageDetailSheet(detail: detail) { open = nil } }
    }

    @ViewBuilder private var content: some View {
        if let page, page.status == "ok", drawable(page) {
            layout(page).transition(.opacity)
        } else if page != nil || notice != nil {
            EmptyPage(theme: theme, line: page == nil ? notice : nil, connect: connect)
        } else {
            LoadingHero(theme: theme)
        }
    }

    private func drawable(_ page: PageSurface) -> Bool {
        !page.insights.isEmpty || page.visuals.contains { !$0.rows.isEmpty || !$0.mapPins.isEmpty }
    }

    @ViewBuilder private func layout(_ page: PageSurface) -> some View {
        switch name {
        case .today: today(page)
        case .documents: documents(page)
        case .health: health(page)
        case .travel: travel(page)
        case .money, .photos, .energy: figures(page)
        }
    }

    private var columns: [GridItem] { [GridItem(.adaptive(minimum: 270), spacing: 14, alignment: .top)] }

    // MARK: Today

    private func today(_ page: PageSurface) -> some View {
        let day = page.visuals.filter { ["Weather", "What to wear", "Your day", "To do", "Coming up"].contains($0.title ?? "") && !$0.rows.isEmpty }
        return VStack(spacing: 14) {
            if !day.isEmpty {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 240), spacing: 14, alignment: .top)], spacing: 14) {
                    ForEach(Array(day.enumerated()), id: \.offset) { _, part in
                        if part.title == "Weather" {
                            WeatherCard(now: part.value ?? "", days: Array(part.rows.dropFirst()))
                        } else {
                            DayCard(title: part.title ?? "", rows: part.rows) { open = PageDetail.of($0) }
                        }
                    }
                }
            }
            if let first = page.insights.first {
                HeroCard(theme: PageTheme.forKind(first.kind) ?? theme, label: words(first.title), value: words(first.value), note: words(first.detail)) { EmptyView() }
            }
            LazyVGrid(columns: columns, spacing: 14) {
                ForEach(Array(page.insights.dropFirst().enumerated()), id: \.offset) { _, card in
                    InsightTile(card: card)
                }
            }
        }
    }

    // MARK: Finance, Photos, Home & Energy

    private func figures(_ page: PageSurface) -> some View {
        let lead = page.visuals.first { !$0.rows.isEmpty }
        let change = page.insights.first { ($0.title ?? "").hasPrefix("Change") }
        let rest = page.visuals.dropFirst().filter { !$0.rows.isEmpty && $0.kind != "ring" }
        return VStack(spacing: 14) {
            if let lead {
                HeroCard(theme: theme, label: words(lead.title), value: lead.value ?? "",
                         note: change.map { "\($0.value ?? "") \(words($0.detail))" } ?? "") {
                    Columns(rows: lead.kind == "split" ? lead.rows : Array(lead.rows.prefix(12).reversed()), ink: .white) { open = PageDetail.of($0) }
                }
            }
            LazyVGrid(columns: columns, spacing: 14) {
                ForEach(Array(rest.enumerated()), id: \.offset) { _, visual in
                    SharesCard(title: words(visual.title), rows: visual.rows) { open = PageDetail.of($0) }
                }
            }
        }
    }

    // MARK: Health

    private func health(_ page: PageSurface) -> some View {
        let grid = page.visuals.first { $0.kind == "grid" }
        let trend = page.visuals.first { $0.kind == "track" }
        let rows = grid?.rows ?? []
        return VStack(spacing: 14) {
            if let lead = rows.first {
                let measure = PageFigures.measure(lead.label), reading = PageFigures.reading(lead.value)
                HeroCard(theme: theme, label: measure.name, value: "\(reading.value) \(measure.unit)", note: reading.day) { EmptyView() }
            }
            LazyVGrid(columns: columns, spacing: 14) {
                ForEach(rows.dropFirst()) { row in
                    let measure = PageFigures.measure(row.label), reading = PageFigures.reading(row.value)
                    Button { open = PageDetail.of(row) } label: {
                        FigureTile(symbol: symbol(measure.name), tint: theme.tint, label: measure.name, value: reading.value, unit: measure.unit, note: reading.day)
                    }
                    .buttonStyle(.plain)
                }
                if let trend, !trend.rows.isEmpty {
                    VStack(alignment: .leading, spacing: 14) {
                        Text(words(trend.title)).font(.subheadline.weight(.medium)).foregroundStyle(.secondary)
                        Columns(rows: trend.rows, ink: theme.tint) { open = PageDetail.of($0) }.frame(height: 130)
                    }
                    .atlasCard()
                }
            }
        }
    }

    private func symbol(_ measure: String) -> String {
        let name = measure.lowercased()
        if name.contains("sleep") { return "bed.double" }
        if name.contains("step") { return "figure.walk" }
        if name.contains("weight") { return "scalemass" }
        return "heart"
    }

    // MARK: Documents

    private func documents(_ page: PageSurface) -> some View {
        let files = page.visuals.first?.rows ?? []
        let types = page.visuals.dropFirst().first?.rows ?? []
        return VStack(spacing: 18) {
            HeroCard(theme: theme, label: "", value: page.visuals.first?.value ?? "\(files.count)", note: "") {
                Split(rows: types)
            }
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 150), spacing: 14, alignment: .top)], spacing: 18) {
                ForEach(files) { row in
                    Button { open = PageDetail.of(row) } label: { Sheet(row: row) }.buttonStyle(.plain)
                }
            }
        }
    }

    // MARK: Travel

    private func travel(_ page: PageSurface) -> some View {
        let pins = page.visuals.flatMap { $0.mapPins }
        let rest = page.visuals.filter { $0.kind != "map" && !$0.rows.isEmpty }
        return VStack(spacing: 14) {
            if !pins.isEmpty {
                Map(initialPosition: .automatic) {
                    ForEach(pins) { pin in
                        Marker(pin.title, coordinate: CLLocationCoordinate2D(latitude: pin.latitude, longitude: pin.longitude)).tint(theme.tint)
                    }
                }
                .frame(height: pageStage)
                .clipShape(RoundedRectangle(cornerRadius: 30, style: .continuous))
            }
            LazyVGrid(columns: columns, spacing: 14) {
                ForEach(Array(rest.flatMap { $0.rows }.enumerated()), id: \.offset) { _, row in
                    Button { open = PageDetail.of(row) } label: { TripCard(row: row, theme: theme) }.buttonStyle(.plain)
                }
            }
        }
    }

    private func words(_ text: String?) -> String { PageFigures.plainDates(text ?? "") }
}

extension PageTheme {
    /// The page an insight belongs to, so its card carries that page's colour and picture.
    static func forKind(_ kind: String?) -> PageTheme? {
        switch kind {
        case "money": return .of(.money)
        case "wellbeing": return .of(.health)
        case "travel": return .of(.travel)
        case "papers", "inbox": return .of(.documents)
        default: return nil
        }
    }
}

// MARK: The pieces

/// How tall the picture at the top of every page is, so no page starts longer or shorter than another.
let pageStage: CGFloat = 340

/// The large picture at the top of a page: the figure on the page's own colours, with its chart beside or under it.
struct HeroCard<Chart: View>: View {
    let theme: PageTheme
    let label: String
    let value: String
    let note: String
    @ViewBuilder let chart: () -> Chart
    @State private var shown = false
    @Environment(\.accessibilityReduceMotion) private var still

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(alignment: .bottom, spacing: 40) {
                figure.frame(minWidth: 250, alignment: .leading)
                chart().frame(minWidth: 380, maxWidth: .infinity).frame(height: 220)
            }
            VStack(alignment: .leading, spacing: 24) {
                figure
                chart().frame(maxWidth: .infinity).frame(height: chartHeight)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(26)
        .frame(maxWidth: .infinity, minHeight: pageStage, alignment: .bottomLeading)
        .background(LinearGradient(colors: theme.colors, startPoint: .topLeading, endPoint: .bottomTrailing))
        .clipShape(RoundedRectangle(cornerRadius: 32, style: .continuous))
        .scaleEffect(shown || still ? 1 : 0.985).opacity(shown || still ? 1 : 0)
        .onAppear { withAnimation(.spring(duration: 0.5)) { shown = true } }
    }

    private var chartHeight: CGFloat { Chart.self == EmptyView.self ? 0 : (Chart.self == Split.self ? 54 : 170) }

    private var figure: some View {
        VStack(alignment: .leading, spacing: 10) {
            if !label.isEmpty { Text(label).font(.subheadline.weight(.medium)).foregroundStyle(.white.opacity(0.86)) }
            Text(value).font(.system(size: 50, weight: .bold)).monospacedDigit().foregroundStyle(.white).lineLimit(1).minimumScaleFactor(0.5)
                .contentTransition(.numericText())
            if !note.isEmpty {
                Text(note).font(.footnote.weight(.medium)).foregroundStyle(.white)
                    .padding(.horizontal, 12).padding(.vertical, 7).background(Capsule().fill(.white.opacity(0.18)))
            }
        }
        .accessibilityElement(children: .combine)
    }
}

/// Columns sized by the Core's figures, the newest one bright. A column with no figure is not drawn.
struct Columns: View {
    let rows: [PageRow]
    let ink: Color
    let onTap: (PageRow) -> Void
    @State private var grown = false
    @Environment(\.accessibilityReduceMotion) private var still

    var body: some View {
        let sized = rows.compactMap { row in PageFigures.number(row.value).map { (row: row, amount: $0) } }
        let top = sized.map { $0.amount }.max() ?? 0
        HStack(alignment: .bottom, spacing: 6) {
            ForEach(Array(sized.enumerated()), id: \.offset) { index, item in
                Button { onTap(item.row) } label: {
                    VStack(spacing: 8) {
                        GeometryReader { box in
                            VStack(spacing: 0) {
                                Spacer(minLength: 0)
                                RoundedRectangle(cornerRadius: 7, style: .continuous)
                                    .fill(ink.opacity(index == sized.count - 1 ? 1 : 0.36))
                                    .frame(height: top > 0 && (grown || still) ? max(4, box.size.height * CGFloat(item.amount / top)) : 4)
                            }
                        }
                        Text(PageFigures.shortDate(String(item.row.label.prefix(10)))).font(.system(size: 10, weight: .semibold)).lineLimit(1).minimumScaleFactor(0.7)
                            .foregroundStyle(ink)
                    }
                }
                .buttonStyle(.plain)
                .frame(maxWidth: .infinity)
                .accessibilityLabel("\(item.row.label), \(item.row.value)")
            }
        }
        .onAppear { withAnimation(.spring(duration: 0.7, bounce: 0.18)) { grown = true } }
    }
}

/// One bar in parts, with each part named under it. On the coloured hero.
struct Split: View {
    let rows: [PageRow]

    var body: some View {
        let sized = rows.map { (row: $0, amount: PageFigures.number($0.value) ?? 0) }
        let total = sized.reduce(0) { $0 + $1.amount }
        VStack(alignment: .leading, spacing: 12) {
            GeometryReader { box in
                HStack(spacing: 4) {
                    ForEach(Array(sized.enumerated()), id: \.offset) { index, item in
                        Capsule().fill(Color.white.opacity(Self.strength(index)))
                            .frame(width: Self.width(item.amount, of: total, parts: sized.count, in: box.size.width))
                    }
                }
            }
            .frame(height: 14)
            HStack(spacing: 18) {
                ForEach(rows) { row in
                    HStack(spacing: 5) {
                        Text(row.label)
                        Text(row.value.split(separator: " ").first.map { String($0) } ?? "").fontWeight(.bold)
                    }
                    .font(.footnote.weight(.medium)).foregroundStyle(.white)
                }
            }
        }
    }
}

extension Split {
    static func strength(_ index: Int) -> Double {
        index == 0 ? 1 : max(0.25, 0.7 - Double(index) * 0.15)
    }

    static func width(_ amount: Double, of total: Double, parts: Int, in space: CGFloat) -> CGFloat {
        guard total > 0 else { return 8 }
        let room: CGFloat = space - 4 * CGFloat(parts - 1)
        return max(8, room * CGFloat(amount / total))
    }
}

/// Where a total went: each part with its own colour, figure and share of the largest.
struct WeatherCard: View {
    let now: String
    let days: [PageRow]

    private static func symbol(_ text: String) -> String {
        let kinds = [("clear", "sun.max.fill"), ("rain", "cloud.rain.fill"), ("snow", "cloud.snow.fill"), ("fog", "cloud.fog.fill"), ("storm", "cloud.bolt.rain.fill")]
        return kinds.first { text.contains($0.0) }?.1 ?? "cloud.fill"
    }

    private var colors: [Color] {
        if now.contains("clear") { return [Color(red: 0.85, green: 0.51, blue: 0.17), Color(red: 0.94, green: 0.69, blue: 0.29)] }
        if now.contains("rain") || now.contains("storm") { return [Color(red: 0.13, green: 0.22, blue: 0.31), Color(red: 0.25, green: 0.42, blue: 0.53)] }
        return [Color(red: 0.17, green: 0.42, blue: 0.56), Color(red: 0.30, green: 0.60, blue: 0.65)]
    }

    var body: some View {
        let parts = now.split(separator: " ", maxSplits: 1).map(String.init)
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(parts.first ?? "").font(.system(size: 54, weight: .semibold))
                    Text((parts.count > 1 ? parts[1] : "").capitalized).font(.headline)
                }
                Spacer()
                Image(systemName: Self.symbol(now)).font(.system(size: 54)).accessibilityHidden(true)
            }
            Spacer(minLength: 0)
            ForEach(days) { day in
                let part = day.value.components(separatedBy: ", ")
                HStack(spacing: 10) {
                    Text(PageFigures.plainDates(day.label)).lineLimit(1)
                    Image(systemName: Self.symbol(day.value)).accessibilityHidden(true)
                    Spacer()
                    Text(part.first ?? "").fontWeight(.semibold).monospacedDigit()
                }
                .font(.subheadline)
            }
        }
        .foregroundStyle(.white)
        .padding(20)
        .frame(maxWidth: .infinity, minHeight: 280, alignment: .leading)
        .background(LinearGradient(colors: colors, startPoint: .topLeading, endPoint: .bottomTrailing), in: RoundedRectangle(cornerRadius: 26, style: .continuous))
        .accessibilityElement(children: .combine)
    }
}

/// One part of the day: what it is and when, one line each.
struct DayCard: View {
    let title: String
    let rows: [PageRow]
    let onTap: (PageRow) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(title).font(.subheadline.weight(.medium)).foregroundStyle(.secondary)
            ForEach(rows) { row in
                Button { onTap(row) } label: {
                    HStack(spacing: 10) {
                        Capsule().fill(Color.accentColor).frame(width: 4, height: 20)
                        Text(row.label).fontWeight(.medium).lineLimit(1)
                        Spacer(minLength: 8)
                        Text(row.value).foregroundStyle(.secondary).lineLimit(1)
                    }
                    .font(.subheadline)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
            Spacer(minLength: 0)
        }
        .frame(minHeight: 240, alignment: .top)
        .atlasCard()
    }
}

struct SharesCard: View {
    let title: String
    let rows: [PageRow]
    let onTap: (PageRow) -> Void

    var body: some View {
        let top = rows.compactMap { PageFigures.number($0.value) }.max() ?? 0
        VStack(alignment: .leading, spacing: 16) {
            Text(title).font(.subheadline.weight(.medium)).foregroundStyle(.secondary)
            ForEach(Array(rows.prefix(6).enumerated()), id: \.offset) { index, row in
                Button { onTap(row) } label: {
                    VStack(spacing: 7) {
                        HStack {
                            Text(PageFigures.plainDates(row.label)).lineLimit(1)
                            Spacer(minLength: 10)
                            Text(row.value).fontWeight(.semibold).monospacedDigit().lineLimit(1)
                        }
                        .font(.subheadline)
                        GeometryReader { box in
                            ZStack(alignment: .leading) {
                                Capsule().fill(Color.primary.opacity(0.07))
                                Capsule().fill(PageTheme.series[index % PageTheme.series.count])
                                    .frame(width: top > 0 ? box.size.width * CGFloat((PageFigures.number(row.value) ?? 0) / top) : 0)
                            }
                        }
                        .frame(height: 6)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
        }
        .atlasCard()
    }
}

/// One figure on a card, with a picture of what it is.
struct FigureTile: View {
    let symbol: String
    let tint: Color
    let label: String
    let value: String
    var unit: String = ""
    var note: String = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label(label, systemImage: symbol).font(.subheadline.weight(.medium)).foregroundStyle(tint)
            HStack(alignment: .firstTextBaseline, spacing: 5) {
                Text(value).font(.system(size: 30, weight: .bold)).monospacedDigit().lineLimit(1).minimumScaleFactor(0.6)
                if !unit.isEmpty { Text(unit).font(.callout.weight(.semibold)).foregroundStyle(.secondary) }
            }
            if !note.isEmpty { Text(note).font(.footnote).foregroundStyle(.secondary).lineLimit(2) }
        }
        .atlasCard()
        .accessibilityElement(children: .combine)
    }
}

struct InsightTile: View {
    let card: PageInsight

    var body: some View {
        let theme = PageTheme.forKind(card.kind) ?? .of(.today)
        FigureTile(symbol: theme.symbol, tint: theme.tint, label: PageFigures.plainDates(card.title ?? ""), value: PageFigures.plainDates(card.value ?? ""),
                   note: PageFigures.plainDates(card.detail ?? ""))
    }
}

/// A document as a sheet of paper with its name and date.
struct Sheet: View {
    let row: PageRow
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let type = PageFigures.fileType(row.label)
        VStack(alignment: .leading, spacing: 8) {
            ZStack(alignment: .bottomLeading) {
                UnevenRoundedRectangle(topLeadingRadius: 6, bottomLeadingRadius: 14, bottomTrailingRadius: 14, topTrailingRadius: 30, style: .continuous)
                    .fill(scheme == .dark ? PageTheme.hex(0x1F2725) : Color.white)
                    .shadow(color: .black.opacity(scheme == .dark ? 0 : 0.06), radius: 10, y: 5)
                VStack(alignment: .leading, spacing: 9) {
                    ForEach(0..<6, id: \.self) { line in
                        Capsule().fill(Color.primary.opacity(line == 0 ? 0.2 : 0.08)).frame(maxWidth: line == 0 ? 80 : (line % 3 == 2 ? 70 : .infinity)).frame(height: line == 0 ? 7 : 5)
                    }
                    Spacer(minLength: 0)
                }
                .padding(16)
                if !type.isEmpty {
                    Text(type).font(.caption2.weight(.bold)).foregroundStyle(.white).padding(.horizontal, 8).padding(.vertical, 4)
                        .background(RoundedRectangle(cornerRadius: 7).fill(tag(type))).padding(12)
                }
            }
            .frame(height: 170)
            Text(PageFigures.fileTitle(row.label)).font(.subheadline.weight(.semibold)).lineLimit(1)
            Text(PageFigures.shortDate(row.value)).font(.caption).foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .combine)
    }

    private func tag(_ type: String) -> Color {
        switch type {
        case "PDF": return PageTheme.series[3]
        case "DOCX", "DOC": return PageTheme.series[2]
        case "MD": return PageTheme.series[1]
        default: return PageTheme.series[0]
        }
    }
}

/// A trip as a ticket: where, when, and how long until it starts when the Core says so.
struct TripCard: View {
    let row: PageRow
    let theme: PageTheme

    var body: some View {
        HStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 6) {
                Text(row.label).font(.title3.weight(.bold)).lineLimit(1)
                Text(PageFigures.plainDates(row.value)).font(.footnote).foregroundStyle(.white.opacity(0.85)).lineLimit(1)
            }
            .foregroundStyle(.white).padding(20)
            .frame(maxWidth: .infinity, minHeight: 116, alignment: .bottomLeading)
            .background(LinearGradient(colors: theme.colors, startPoint: .topLeading, endPoint: .bottomTrailing))
            if let badge = row.text("badge") {
                Text(badge).font(.headline).multilineTextAlignment(.center).foregroundStyle(theme.tint)
                    .frame(width: 88).frame(maxHeight: .infinity).background(theme.tint.opacity(0.14))
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: 26, style: .continuous))
        .accessibilityElement(children: .combine)
    }
}

/// A page with nothing to show yet: its picture, and one tap to connect it.
struct EmptyPage: View {
    let theme: PageTheme
    let line: String?
    let connect: () -> Void

    var body: some View {
        Button(action: connect) {
            VStack(spacing: 18) {
                Image(systemName: theme.symbol).font(.system(size: 64, weight: .light))
                Text(line ?? "Connect \(theme.title)").font(.headline).multilineTextAlignment(.center)
            }
            .foregroundStyle(.white).frame(maxWidth: .infinity, minHeight: pageStage - 48).padding(24)
            .background(LinearGradient(colors: theme.colors, startPoint: .topLeading, endPoint: .bottomTrailing))
            .clipShape(RoundedRectangle(cornerRadius: 32, style: .continuous))
        }
        .buttonStyle(.plain)
    }
}

/// The page's own colours breathing while its first reply is on the way.
struct LoadingHero: View {
    let theme: PageTheme
    @State private var bright = false
    @Environment(\.accessibilityReduceMotion) private var still

    var body: some View {
        RoundedRectangle(cornerRadius: 32, style: .continuous)
            .fill(LinearGradient(colors: theme.colors, startPoint: .topLeading, endPoint: .bottomTrailing))
            .frame(height: pageStage).opacity(bright ? 0.9 : 0.55)
            .onAppear { if !still { withAnimation(.easeInOut(duration: 0.9).repeatForever(autoreverses: true)) { bright = true } } }
            .accessibilityLabel("Loading \(theme.title)")
    }
}

struct PageDetailSheet: View {
    let detail: PageDetail
    let close: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 22) {
            HStack(alignment: .top) {
                Text(detail.title).font(.title2.weight(.bold))
                Spacer()
                Button(action: close) { Image(systemName: "xmark.circle.fill").font(.title2).foregroundStyle(.secondary) }
                    .buttonStyle(.plain).accessibilityLabel("Close").keyboardShortcut(.cancelAction)
            }
            ForEach(Array(detail.rows.enumerated()), id: \.offset) { _, row in
                VStack(alignment: .leading, spacing: 3) {
                    Text(row.name).font(.footnote).foregroundStyle(.secondary)
                    Text(row.value).font(.title3.weight(.semibold)).textSelection(.enabled)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(28).frame(minWidth: 320, minHeight: 240, alignment: .topLeading)
        .presentationDetents([.medium])
    }
}

// MARK: Chat

/// The owner's words, as their side of the conversation.
public struct AskBubble: View {
    private let text: String
    public init(_ text: String) { self.text = text }

    public var body: some View {
        HStack {
            Spacer(minLength: 56)
            Text(text).font(.body).foregroundStyle(.white).textSelection(.enabled)
                .padding(.horizontal, 17).padding(.vertical, 12)
                .background(UnevenRoundedRectangle(topLeadingRadius: 22, bottomLeadingRadius: 22, bottomTrailingRadius: 7, topTrailingRadius: 22, style: .continuous)
                    .fill(PageTheme.hex(0x14675C)))
        }
        .accessibilityElement(children: .combine)
        .transition(.move(edge: .bottom).combined(with: .opacity))
    }
}

/// Atlas's side: one closed line saying exactly what it is doing or did, the answer as it is written, then its sources as chips.
@MainActor
public struct ReplyView: View {
    private let text: String
    private let work: TaskWork?
    private let working: Bool
    private let sources: [ReplySource]
    private let answeredBy: String?
    private let openSource: (Int) -> Void
    @State private var opened = false

    public init(text: String, work: TaskWork?, working: Bool, sources: [ReplySource] = [], answeredBy: String? = nil,
                openSource: @escaping (Int) -> Void = { _ in }) {
        self.text = text; self.work = work; self.working = working; self.sources = sources; self.answeredBy = answeredBy; self.openSource = openSource
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            if working || !(work?.steps.isEmpty ?? true) { trail }
            if !text.isEmpty {
                Text(text).font(.body).lineSpacing(5).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                    .animation(.easeOut(duration: 0.12), value: text)
            }
            if !sources.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(sources) { source in
                            Button { openSource(source.id) } label: {
                                Text(source.name).font(.footnote.weight(.medium)).padding(.horizontal, 12).padding(.vertical, 7)
                                    .background(Capsule().fill(Color.primary.opacity(0.07)))
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .contain)
    }

    private var trail: some View {
        VStack(alignment: .leading, spacing: 9) {
            Button { withAnimation(.easeOut(duration: 0.2)) { opened.toggle() } } label: {
                HStack(spacing: 7) {
                    if working { ProgressView().controlSize(.small) }
                    Text(working ? (work?.now ?? "Thinking") : (work?.summary ?? "")).lineLimit(1).contentTransition(.opacity)
                    Image(systemName: "chevron.right").font(.caption2.weight(.bold)).rotationEffect(.degrees(opened ? 90 : 0))
                }
                .font(.footnote.weight(.medium)).foregroundStyle(.secondary).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityHint("Shows each step")
            if opened {
                ForEach(Array((work?.steps ?? []).enumerated()), id: \.offset) { _, step in
                    Text(step.words).font(.footnote).foregroundStyle(.secondary)
                }
                .padding(.leading, 12)
                if let answeredBy, !working {
                    Text(answeredBy).font(.footnote).foregroundStyle(.secondary).padding(.leading, 12)
                }
            }
        }
    }
}

extension AnswerEnvelope {
    /// The model line of a reply's steps, or nil when no model was called.
    public var answeredBy: String? { (activity?.modelCalls ?? 0) > 0 ? model?.answeredBy(selection: activity?.modelSelection) : nil }
}

/// One source an answer used. `id` is the first citation of it.
public struct ReplySource: Identifiable, Equatable, Sendable {
    public let id: Int
    public let name: String

    /// One chip for each kind of source the answer cites, in the order they were first used.
    public static func of(_ answer: AnswerEnvelope) -> [ReplySource] {
        var seen: Set<String> = []
        return answer.citations.enumerated().compactMap { index, citation in
            guard seen.insert(citation.evidence.sourceId).inserted else { return nil }
            return ReplySource(id: index, name: citation.evidence.sourceType.replacingOccurrences(of: "_", with: " ").capitalized)
        }
    }
}

/// The rounded field at the bottom of a chat that holds the words, attach, voice and send.
public struct ComposerSurface: ViewModifier {
    @Environment(\.colorScheme) private var scheme
    public init() {}

    public func body(content: Content) -> some View {
        content
            .padding(.horizontal, 14).padding(.vertical, 10)
            .background(RoundedRectangle(cornerRadius: 28, style: .continuous).fill(scheme == .dark ? PageTheme.hex(0x1F2725) : Color.white))
            .overlay(RoundedRectangle(cornerRadius: 28, style: .continuous).strokeBorder(Color.primary.opacity(0.1)))
            .shadow(color: .black.opacity(scheme == .dark ? 0 : 0.08), radius: 20, y: 8)
    }
}

/// A picture that says nothing is waiting.
public struct AllClear: View {
    public init() {}
    public var body: some View {
        VStack(spacing: 22) {
            Image(systemName: "checkmark.circle").font(.system(size: 92, weight: .ultraLight)).foregroundStyle(PageTheme.series[0])
            Text("All clear").font(.title2.weight(.bold))
        }
        .frame(maxWidth: .infinity, minHeight: pageStage).atlasCard()
    }
}
#endif
