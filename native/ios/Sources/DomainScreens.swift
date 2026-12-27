import SwiftUI
import AtlasMacClient

/// One block of plain lines from a Core reply. The phone computes no domain figures; it only lays out what the Core returned.
struct DomainBlock: Sendable, Identifiable {
    let title: String
    let lines: [String]
    /// Index-aligned with `lines`: a line with a detail opens it in place when tapped. Empty or nil means no drill-in.
    var details: [DomainDetail?] = []
    var id: String { title }
}

/// The detail opened by tapping a bar or a row: a title and the Core's values for it, one line each.
struct DomainDetail: Sendable, Identifiable {
    let id: String
    let title: String
    let lines: [String]
}

/// One switchable measure of a chart (for example Net, Income or Expense), chosen with a segmented control.
struct DomainMetric: Sendable, Identifiable {
    let id: String
    let title: String
    let bars: [DomainBar]
}

struct DomainPanel: Sendable {
    var note: String?
    var blocks: [DomainBlock]
    /// Bars the Core's figures produce (for example monthly net). Empty when the Core gave none.
    var bars: [DomainBar] = []
    var barsTitle: String = ""
    /// Optional measures; when present the chart shows the selected one instead of `bars`.
    var metrics: [DomainMetric] = []
    /// The page's one useful action, shown under the visual once data is present.
    var action: NextStep? = nil
    /// The hero visual for the page (ring, range track, split bar or one number), when the page has one.
    var hero: DomainHero? = nil
    /// Insight cards, swiped horizontally. Each comes from Core values only.
    var insights: [DomainInsight] = []
    /// Tiles, timeline rows or section cards, drawn in `entryStyle`.
    var entries: [DomainEntry] = []
    var entryStyle: DomainEntryStyle = .list
}

/// How a page's entries are drawn: a grid of tiles, a timeline, section cards, or plain rows.
enum DomainEntryStyle: Sendable { case list, grid, timeline, cards }

/// The hero figure of a page: one large number, drawn as a ring, a range track, a split bar, or as the number alone.
struct DomainHero: Sendable {
    enum Kind: Sendable {
        case number
        case ring(fraction: Double)
        case range(low: Double?, high: Double?, latest: Double?)
        case split([DomainBar])
    }
    let title: String
    let value: String
    var kind: Kind = .number
    var detail: DomainDetail? = nil
}

/// One insight card: a short title, one value the Core supports, and a status colour (good, watch or neutral).
struct DomainInsight: Sendable, Identifiable {
    enum Status: Sendable { case good, watch, neutral }
    let id: String
    let title: String
    let value: String
    let note: String
    var status: Status = .neutral
    var detail: DomainDetail? = nil
}

/// One tile, timeline row or section card. `due` marks an item due soon with a pulsing marker.
struct DomainEntry: Sendable, Identifiable {
    let id: String
    let title: String
    let subtitle: String
    var badge: String? = nil
    var due: Bool = false
    var detail: DomainDetail? = nil
}

/// One bar: a label, the Core's value as a number for its height, the text the Core wrote, and its drill-in detail.
struct DomainBar: Sendable, Identifiable {
    let label: String
    let value: Double
    let text: String
    var detail: DomainDetail? = nil
    var id: String { label }
}

/// Whole days from today to a Core date (ISO-8601, or yyyy-MM-dd). Nil when the Core's text does not parse.
func daysFromToday(_ value: String) -> Int? {
    var parsed = timestamp(value)
    if parsed == nil {
        let f = DateFormatter()
        f.calendar = Calendar(identifier: .gregorian)
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd"
        parsed = f.date(from: String(value.prefix(10)))
    }
    guard let date = parsed else { return nil }
    let cal = Calendar.current
    return cal.dateComponents([.day], from: cal.startOfDay(for: Date()), to: cal.startOfDay(for: date)).day
}

/// A Core number as text. Nil when the text is not a plain number.
func coreNumber(_ text: String?) -> Double? {
    guard let text else { return nil }
    return Double(text.trimmingCharacters(in: .whitespaces))
}

/// Hero visual: a ring that fills to the Core-derived fraction with a short calm animation, or a range track with the latest marked.
struct DomainHeroView: View {
    let hero: DomainHero
    @State private var shown: Double = 0

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            switch hero.kind {
            case .number:
                heading
            case .ring(let fraction):
                ZStack {
                    Circle().stroke(AtlasStyle.tone, lineWidth: 16)
                    Circle().trim(from: 0, to: CGFloat(min(1, max(0, shown))))
                        .stroke(AtlasStyle.accent, style: StrokeStyle(lineWidth: 16, lineCap: .round))
                        .rotationEffect(.degrees(-90))
                    VStack(spacing: 4) {
                        Text(hero.title).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                        Text(hero.value).font(AtlasStyle.display(24)).monospacedDigit().foregroundStyle(AtlasStyle.text)
                    }
                }
                .frame(width: 176, height: 176)
                .frame(maxWidth: .infinity)
                .onAppear { withAnimation(.easeOut(duration: 0.6)) { shown = fraction } }
            case .range(let low, let high, let latest):
                heading
                RangeTrackView(low: low, high: high, latest: latest)
            case .split(let bars):
                heading
                SplitBarView(bars: bars)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(hero.kind.isNumberOrRing ? 0 : 20)
        .background(RoundedRectangle(cornerRadius: 16).fill(hero.kind.isNumberOrRing ? Color.clear : AtlasStyle.tone))
    }

    private var heading: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(hero.title).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            Text(hero.value).font(AtlasStyle.display(40)).monospacedDigit().foregroundStyle(AtlasStyle.text)
        }
    }
}

private extension DomainHero.Kind {
    var isNumberOrRing: Bool {
        switch self {
        case .number, .ring: return true
        default: return false
        }
    }
}

/// Range track from the Core's lowest to highest value, with the latest reading as a marker. Draws nothing it lacks.
struct RangeTrackView: View {
    let low: Double?
    let high: Double?
    let latest: Double?
    var body: some View {
        GeometryReader { geo in
            ZStack(alignment: .leading) {
                Capsule().fill(AtlasStyle.tone).frame(height: 8)
                if let lo = low, let hi = high, hi > lo, let value = latest {
                    let fraction = min(1, max(0, (value - lo) / (hi - lo)))
                    Circle().fill(AtlasStyle.accent).frame(width: 18, height: 18)
                        .offset(x: CGFloat(fraction) * (geo.size.width - 18))
                }
            }
            .frame(height: 18)
        }
        .frame(height: 18)
    }
}

/// One bar split by Core values; each part is tappable and its figure sits beneath.
struct SplitBarView: View {
    let bars: [DomainBar]
    var body: some View {
        let total = bars.reduce(0.0) { $0 + max(0, $1.value) }
        VStack(alignment: .leading, spacing: 16) {
            GeometryReader { geo in
                HStack(spacing: 3) {
                    ForEach(Array(bars.enumerated()), id: \.offset) { index, bar in
                        Rectangle().fill(index == 0 ? AtlasStyle.accent : AtlasStyle.muted.opacity(0.55))
                            .frame(width: total > 0 ? max(0, (geo.size.width - 3 * CGFloat(bars.count - 1)) * CGFloat(max(0, bar.value) / total)) : 0)
                    }
                }
                .clipShape(RoundedRectangle(cornerRadius: 6))
            }
            .frame(height: 28)
            HStack(alignment: .top, spacing: 28) {
                ForEach(bars) { bar in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(bar.label).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                        Text(bar.text).font(AtlasStyle.display(18)).monospacedDigit().foregroundStyle(AtlasStyle.text)
                    }
                }
            }
        }
    }
}

/// Insight cards swiped horizontally. Each card is a short title, one value and a status dot.
struct InsightCarouselView: View {
    let insights: [DomainInsight]
    var onOpen: ((DomainDetail) -> Void)? = nil

    private func tint(_ status: DomainInsight.Status) -> Color {
        switch status {
        case .good: return AtlasStyle.accent
        case .watch: return AtlasStyle.muted
        case .neutral: return AtlasStyle.rule
        }
    }

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 14) {
                ForEach(insights) { insight in
                    Button { if let d = insight.detail { onOpen?(d) } } label: {
                        VStack(alignment: .leading, spacing: 8) {
                            HStack(spacing: 8) {
                                Circle().fill(tint(insight.status)).frame(width: 8, height: 8)
                                Text(insight.title).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted).lineLimit(1)
                            }
                            Text(insight.value).font(AtlasStyle.display(22)).monospacedDigit().foregroundStyle(AtlasStyle.text)
                                .lineLimit(1).minimumScaleFactor(0.6)
                            Text(insight.note).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted).lineLimit(2)
                        }
                        .padding(16)
                        .frame(width: 200, alignment: .leading)
                        .background(RoundedRectangle(cornerRadius: 14).fill(AtlasStyle.tone))
                    }
                    .buttonStyle(.plain)
                    .disabled(insight.detail == nil)
                }
            }
        }
    }
}

/// A pulsing marker for an item due soon. Short and calm; only while the item is due.
struct DueDotView: View {
    @State private var pulse = false
    var body: some View {
        Circle().fill(AtlasStyle.accent).frame(width: 10, height: 10)
            .scaleEffect(pulse ? 1.35 : 1).opacity(pulse ? 0.55 : 1)
            .onAppear { withAnimation(.easeInOut(duration: 1.2).repeatForever(autoreverses: true)) { pulse = true } }
    }
}

/// The page's entries in its style: a two-column grid of tiles, a vertical timeline, section cards, or plain rows.
struct DomainEntriesView: View {
    let entries: [DomainEntry]
    let style: DomainEntryStyle
    var onOpen: ((DomainDetail) -> Void)? = nil

    var body: some View {
        switch style {
        case .grid:
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 120), spacing: 12)], alignment: .leading, spacing: 12) {
                ForEach(entries) { entry in
                    Button { if let d = entry.detail { onOpen?(d) } } label: {
                        VStack(alignment: .leading, spacing: 8) {
                            Image(systemName: entry.subtitle == "Video" ? "video.fill" : "photo.fill")
                                .font(.system(size: 20)).foregroundStyle(AtlasStyle.accent)
                            Spacer(minLength: 0)
                            Text(entry.title).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.text)
                        }
                        .padding(12)
                        .frame(maxWidth: .infinity, minHeight: 100, alignment: .topLeading)
                        .background(RoundedRectangle(cornerRadius: 14).fill(AtlasStyle.tone))
                    }
                    .buttonStyle(.plain)
                }
            }
        case .timeline:
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(entries.enumerated()), id: \.offset) { index, entry in
                    Button { if let d = entry.detail { onOpen?(d) } } label: {
                        HStack(alignment: .top, spacing: 14) {
                            VStack(spacing: 0) {
                                if entry.due { DueDotView().padding(.top, 5) } else {
                                    Circle().fill(AtlasStyle.muted.opacity(0.6)).frame(width: 10, height: 10).padding(.top, 5)
                                }
                                if index < entries.count - 1 {
                                    Rectangle().fill(AtlasStyle.rule).frame(width: 2).frame(maxHeight: .infinity)
                                }
                            }
                            .frame(width: 12)
                            VStack(alignment: .leading, spacing: 4) {
                                Text(entry.title).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                                Text(entry.subtitle).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                            }
                            Spacer(minLength: 8)
                            if let badge = entry.badge {
                                Text(badge).font(AtlasStyle.body).monospacedDigit().foregroundStyle(AtlasStyle.accent)
                            }
                        }
                        .padding(.bottom, 18)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
        case .cards:
            VStack(spacing: 12) {
                ForEach(entries) { entry in
                    Button { if let d = entry.detail { onOpen?(d) } } label: {
                        HStack(spacing: 16) {
                            Text(entry.badge ?? "").font(AtlasStyle.display(28)).monospacedDigit()
                                .foregroundStyle(AtlasStyle.accent).frame(minWidth: 44, alignment: .leading)
                            VStack(alignment: .leading, spacing: 4) {
                                Text(entry.title).font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
                                Text(entry.subtitle).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted).lineLimit(1)
                            }
                            Spacer(minLength: 0)
                        }
                        .padding(16)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(RoundedRectangle(cornerRadius: 14).fill(AtlasStyle.tone))
                    }
                    .buttonStyle(.plain)
                }
            }
        case .list:
            VStack(alignment: .leading, spacing: 0) {
                ForEach(entries) { entry in
                    Button { if let d = entry.detail { onOpen?(d) } } label: {
                        PlainRow(text: entry.badge.map { "\(entry.title) · \($0)" } ?? entry.title)
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }
}

/// A page's one next step, shown when the page has nothing to show: a single button that opens where it is done.
struct NextStep: Sendable {
    let title: String
    let destination: MobileDestination
    var draft: String? = nil
}

/// Bars drawn with native shapes, scaled to the largest value. Heights come from Core values; nothing is estimated here.
struct DomainBarChart: View {
    let bars: [DomainBar]
    var onTap: ((DomainBar) -> Void)? = nil

    var body: some View {
        let largest = bars.map { abs($0.value) }.max() ?? 0
        HStack(alignment: .bottom, spacing: 12) {
            ForEach(bars) { bar in
                Button { onTap?(bar) } label: {
                    VStack(spacing: 6) {
                        Text(bar.text).font(AtlasStyle.caption).monospacedDigit().foregroundStyle(AtlasStyle.muted)
                            .lineLimit(1).minimumScaleFactor(0.6)
                        RoundedRectangle(cornerRadius: 4)
                            .fill(bar.value < 0 ? AtlasStyle.muted : AtlasStyle.accent)
                            .frame(height: largest > 0 ? CGFloat(max(4, 110 * abs(bar.value) / largest)) : 4)
                        Text(bar.label).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted).lineLimit(1)
                    }
                    .frame(maxWidth: .infinity, alignment: .bottom)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(onTap == nil)
            }
        }
        .frame(height: 170, alignment: .bottom)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// The detail opened in place by a tap: a back control, the title and the Core's values. Nothing else.
struct DomainDetailView: View {
    let detail: DomainDetail
    let onBack: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 28) {
            Button(action: onBack) {
                Label("Back", systemImage: "chevron.left")
                    .font(AtlasStyle.lead).foregroundStyle(AtlasStyle.accent)
            }
            .buttonStyle(.plain)
            Text(detail.title).font(AtlasStyle.display(20)).foregroundStyle(AtlasStyle.text)
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(detail.lines.enumerated()), id: \.offset) { _, line in
                    PlainRow(text: line)
                }
                HairlineRule()
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// Runs one call on the shared paired-device client. A refusal from the Core is shown as the Core's own message.
@MainActor
enum DomainCall {
    static func run(_ state: MobileState, _ work: @Sendable (NativeCoreClient) async throws -> DomainPanel) async -> (DomainPanel?, String?) {
        guard let client = state.nativeClient else { return (nil, "Pair with your Mac first.") }
        do { return (try await work(client), nil) }
        catch { return (nil, (error as? NativeCoreError)?.errorDescription ?? "The paired Core did not confirm this request.") }
    }
}

/// The Mac screens' data, read through the shared NativeCoreClient. Each loader is one existing route.
/// Ordering, windows and insight arithmetic over the Core's fields. Each function returns nil or false where the Core gave no input.
enum DomainOrder {
    static func days(_ text: String?) -> Int? { text.flatMap { daysFromToday($0) } }

    /// True when the Core's date falls in the next fourteen days, today included.
    static func dueSoon(_ text: String?) -> Bool {
        guard let d = days(text) else { return false }
        return d >= 0 && d <= 14
    }

    static func daysLeftText(_ text: String?) -> String? {
        guard let d = days(text), d >= 0 else { return nil }
        return d == 0 ? "today" : "\(d) d"
    }

    static func usable(_ b: Briefing, areas: [String]?) -> [Briefing.Section] {
        (b.latest?.sections ?? []).filter { s in
            s.state != "not_permitted" && s.state != "unavailable" && (areas?.contains(s.area) ?? true)
        }
    }

    /// Items with a date, soonest first; undated items follow in the Core's order.
    static func timeline(_ sections: [Briefing.Section]) -> [Briefing.Item] {
        sections.flatMap { $0.items }.enumerated().sorted { a, b in
            let da = days(a.element.at)
            let db = days(b.element.at)
            switch (da, db) {
            case let (x?, y?): return x == y ? a.offset < b.offset : x < y
            case (_?, nil): return true
            case (nil, _?): return false
            default: return a.offset < b.offset
            }
        }.map { $0.element }
    }

    /// The soonest dated item not in the past; else the first new item; else the first item.
    static func featured(_ sections: [Briefing.Section]) -> Briefing.Item? {
        let items = sections.flatMap { $0.items }
        let dated = items.compactMap { item -> (Int, Briefing.Item)? in
            guard let d = days(item.at), d >= 0 else { return nil }
            return (d, item)
        }
        if let soonest = dated.min(by: { $0.0 < $1.0 }) { return soonest.1 }
        return items.first { $0.new } ?? items.first
    }

    /// The Core's date, and cost against typical when both amounts are Core numbers.
    static func travelLine(_ item: Briefing.Item) -> String {
        var parts: [String] = []
        if let at = item.at { parts.append(String(at.prefix(10))) }
        if let amount = item.amount {
            parts.append([amount, item.currency ?? ""].filter { !$0.isEmpty }.joined(separator: " "))
            if let spent = coreNumber(item.amount), let typical = coreNumber(item.typical), typical > 0 {
                let delta = Int(((spent - typical) / typical * 100).rounded())
                parts.append(delta == 0 ? "on typical" : "\(delta > 0 ? "+" : "")\(delta) % vs typical")
            }
        }
        return parts.joined(separator: " · ")
    }

    /// The latest month in the first currency the Core reported.
    static func latestMonth(_ flow: [FinanceSummary.CashFlow]) -> FinanceSummary.CashFlow? {
        guard let currency = flow.first?.currency else { return nil }
        return flow.filter { $0.currency == currency }.max { $0.month < $1.month }
    }

    /// Income minus expense as a share of income. Nil unless both Core values are present and income is positive.
    static func savingsRatio(_ row: FinanceSummary.CashFlow) -> Double? {
        guard let income = coreNumber(row.income), income > 0, let expense = coreNumber(row.expense) else { return nil }
        return (income - expense) / income
    }

    /// Expense change against the month before, in percent. Nil when either month lacks an expense value.
    static func expenseChange(_ flow: [FinanceSummary.CashFlow], _ latest: FinanceSummary.CashFlow) -> (percent: Int, previous: String)? {
        guard let now = coreNumber(latest.expense) else { return nil }
        let earlier = flow.filter { $0.currency == latest.currency && $0.month < latest.month && coreNumber($0.expense) != nil }
        guard let prior = earlier.max(by: { $0.month < $1.month }), let before = coreNumber(prior.expense), before > 0 else { return nil }
        return (Int(((now - before) / before * 100).rounded()), prior.month)
    }
}

enum DomainLoaders {
    static func home(_ client: NativeCoreClient) async throws -> DomainPanel {
        let b = try await client.briefing()
        return todayPanel(b, areas: nil)
    }

    static func travel(_ client: NativeCoreClient) async throws -> DomainPanel {
        let b = try await client.briefing()
        let sections = DomainOrder.usable(b, areas: ["travel", "travel_updates", "connected_travel_updates"])
        var panel = DomainPanel(note: nil, blocks: [])
        panel.entries = DomainOrder.timeline(sections).map { item in
            DomainEntry(id: item.id, title: item.title, subtitle: DomainOrder.travelLine(item),
                        badge: DomainOrder.daysLeftText(item.at), due: DomainOrder.dueSoon(item.at), detail: itemDetail(item))
        }
        panel.entryStyle = .timeline
        return panel
    }

    static func finance(_ client: NativeCoreClient) async throws -> DomainPanel {
        let f = try await client.financeSummary()
        let flow = f.cashFlow ?? []
        let bills = f.plannedBills ?? []
        var panel = DomainPanel(note: nil, blocks: [
            DomainBlock(title: "Unusual", lines: (f.unusual ?? []).map { unusualLine($0) }),
            DomainBlock(title: "Planned bills", lines: bills.map { billLine($0) }, details: bills.map { billDetail($0) }),
        ])
        if let latest = DomainOrder.latestMonth(flow) {
            let ratio = DomainOrder.savingsRatio(latest)
            panel.hero = DomainHero(title: "Savings rate · \(latest.month)",
                                    value: ratio.map { "\(Int(($0 * 100).rounded())) %" } ?? "–",
                                    kind: .ring(fraction: min(1, max(0, ratio ?? 0))), detail: moneyMonthDetail(latest))
            var insights: [DomainInsight] = []
            if let change = DomainOrder.expenseChange(flow, latest) {
                let up = change.percent > 0
                insights.append(DomainInsight(id: "change", title: "Expense vs \(change.previous)",
                                              value: "\(up ? "+" : "")\(change.percent) %",
                                              note: up ? "Higher than the month before" : "Lower than the month before",
                                              status: up ? .watch : .good))
            }
            let soon = bills.filter { DomainOrder.dueSoon($0.dueDate) }
            if !soon.isEmpty {
                insights.append(DomainInsight(id: "bills", title: "Bills due in 14 days", value: "\(soon.count)",
                                              note: soon.map { $0.description }.joined(separator: ", "), status: .good,
                                              detail: DomainDetail(id: "bills", title: "Bills due in 14 days", lines: soon.map { billLine($0) })))
            }
            if latest.net != nil {
                insights.append(DomainInsight(id: "net", title: "Net · \(latest.month)", value: "\(latest.net ?? "") \(latest.currency)",
                                              note: "Income less expense for the month", status: .neutral, detail: moneyMonthDetail(latest)))
            }
            panel.insights = insights
        }
        return panel
    }

    /// The month's Core values: income, expense and net, as far as the Core returned them.
    static func moneyMonthDetail(_ c: FinanceSummary.CashFlow) -> DomainDetail {
        let lines: [String?] = [
            c.income.map { "Income: \($0) \(c.currency)" },
            c.expense.map { "Expense: \($0) \(c.currency)" },
            c.net.map { "Net: \($0) \(c.currency)" },
            DomainOrder.savingsRatio(c).map { "Savings rate: \(Int(($0 * 100).rounded())) %" },
        ]
        return DomainDetail(id: c.month, title: c.month, lines: lines.compactMap { $0 })
    }

    static func billDetail(_ b: FinanceSummary.PlannedBill) -> DomainDetail {
        DomainDetail(id: b.description, title: b.description, lines: ["Due: \(b.dueDate)", "Amount: \(b.currency) \(b.amount)"])
    }

    static func health(_ client: NativeCoreClient) async throws -> DomainPanel {
        let h = try await client.healthSummary()
        let measures = h.measures ?? []
        var panel = DomainPanel(note: nil, blocks: [])
        if let first = measures.first {
            panel.hero = DomainHero(title: words(first.measure), value: first.latest.map { "\($0.value) \(first.unit)" } ?? "–",
                                    kind: .range(low: coreNumber(first.minimum), high: coreNumber(first.maximum), latest: coreNumber(first.latest?.value)),
                                    detail: measureDetail(first))
            var insights: [DomainInsight] = []
            if let latest = coreNumber(first.latest?.value), let average = coreNumber(first.average) {
                let delta = latest - average
                insights.append(DomainInsight(id: "direction", title: "Against average",
                                              value: abs(delta) < 0.0001 ? "At average" : (delta > 0 ? "Above average" : "Below average"),
                                              note: "Average \(first.average ?? "") \(first.unit)",
                                              status: abs(delta) < 0.0001 ? .neutral : .watch))
            }
            if let lo = first.minimum, let hi = first.maximum {
                insights.append(DomainInsight(id: "range", title: "Range", value: "\(lo) – \(hi)",
                                              note: "\(first.unit) · lowest to highest", status: .neutral, detail: measureDetail(first)))
            }
            insights.append(DomainInsight(id: "count", title: "Readings", value: "\(first.count)", note: "In the Core's record", status: .neutral))
            panel.insights = insights
        }
        panel.entries = measures.map { m in
            DomainEntry(id: m.measure, title: words(m.measure),
                        subtitle: m.latest.map { String($0.date.prefix(10)) } ?? "No reading",
                        badge: m.latest.map { "\($0.value) \(m.unit)" }, detail: measureDetail(m))
        }
        panel.entryStyle = .list
        return panel
    }

    static func photos(_ client: NativeCoreClient) async throws -> DomainPanel {
        let p = try await client.photoTimeline()
        let months = p.months ?? []
        var panel = DomainPanel(note: nil, blocks: [])
        let total = p.totalInSnapshot ?? months.reduce(0) { $0 + $1.photos + $1.videos }
        if total > 0 { panel.hero = DomainHero(title: "In your library snapshot", value: "\(total)") }
        var insights: [DomainInsight] = []
        if let busiest = months.max(by: { ($0.photos + $0.videos) < ($1.photos + $1.videos) }), busiest.photos + busiest.videos > 0 {
            insights.append(DomainInsight(id: "busiest", title: "Busiest month", value: busiest.month,
                                          note: "\(busiest.photos + busiest.videos) items", status: .good, detail: photoMonthDetail(busiest)))
        }
        if let newest = months.max(by: { $0.month < $1.month }) {
            insights.append(DomainInsight(id: "newest", title: "Latest month", value: "\(newest.photos + newest.videos)",
                                          note: "\(newest.photos) photos, \(newest.videos) videos · \(newest.month)", status: .neutral,
                                          detail: photoMonthDetail(newest)))
        }
        panel.insights = insights
        panel.entries = (p.latest ?? []).map { item in
            DomainEntry(id: item.id, title: String(item.takenAt.prefix(10)), subtitle: words(item.kind),
                        detail: DomainDetail(id: item.id, title: item.takenAt, lines: [
                            "Type: \(words(item.kind))",
                            item.favourite == true ? "Favourite" : nil,
                        ].compactMap { $0 }))
        }
        panel.entryStyle = .grid
        return panel
    }

    static func photoMonthDetail(_ m: PhotoTimeline.Month) -> DomainDetail {
        DomainDetail(id: m.month, title: m.month, lines: ["Photos: \(m.photos)", "Videos: \(m.videos)"])
    }

    static func energy(_ client: NativeCoreClient) async throws -> DomainPanel {
        let e = try await client.homeEnergy()
        var panel = DomainPanel(note: nil, blocks: [])
        if let s = e.summary {
            let total = s.measuredWh + s.estimatedWh
            let missing = "Missing data: \(s.missingSeconds) s"
            let bars = [
                DomainBar(label: "Measured", value: Double(s.measuredWh), text: kWh(s.measuredWh),
                          detail: DomainDetail(id: "measured", title: "Measured", lines: ["Measured: \(kWh(s.measuredWh))", missing])),
                DomainBar(label: "Estimated", value: Double(s.estimatedWh), text: kWh(s.estimatedWh),
                          detail: DomainDetail(id: "estimated", title: "Estimated", lines: ["Estimated: \(kWh(s.estimatedWh))", missing])),
            ]
            panel.hero = DomainHero(title: "Measured share",
                                    value: total > 0 ? "\(Int((Double(s.measuredWh) / Double(total) * 100).rounded())) %" : "–",
                                    kind: .split(bars))
            if s.missingSeconds > 0 {
                panel.insights = [DomainInsight(id: "missing", title: "Missing data", value: "\(s.missingSeconds / 60) min",
                                                note: "Time without a reading", status: .watch)]
            }
        }
        return panel
    }

    static func measureDetail(_ m: HealthSummary.Measure) -> DomainDetail {
        let lines: [String?] = [
            m.latest.map { "Latest: \($0.value) \(m.unit) on \($0.date)" },
            m.minimum.map { "Lowest: \($0) \(m.unit)" },
            m.average.map { "Average: \($0) \(m.unit)" },
            m.maximum.map { "Highest: \($0) \(m.unit)" },
            "Readings: \(m.count)",
        ].compactMap { $0 }
        return DomainDetail(id: m.measure, title: words(m.measure), lines: lines)
    }

    /// A Core briefing item as its drill-in: date, amount, typical amount and priority, only where the Core gave them.
    static func itemDetail(_ i: Briefing.Item) -> DomainDetail {
        let amount = i.amount.map { ($0 + " " + (i.currency ?? "")).trimmingCharacters(in: .whitespaces) }
        let lines: [String?] = [
            i.at.map { "Date: \($0)" },
            amount.map { "Amount: \($0)" },
            i.typical.map { "Typical: \($0)" },
            i.priority.isEmpty ? nil : "Priority: \(words(i.priority))",
            i.new ? "New since the last briefing" : nil,
        ].compactMap { $0 }
        return DomainDetail(id: i.id, title: i.title, lines: lines)
    }

    /// NA-93: the Core's list of the owner's document names, newest first. No query. The empty line is shown by the screen.
    static func documents(_ client: NativeCoreClient) async throws -> DomainPanel {
        let r = try await client.documentList()
        return DomainPanel(note: nil, blocks: [
            DomainBlock(title: "Newest first", lines: r.documents.map { $0.title }),
        ])
    }

    static func documents(_ client: NativeCoreClient, query: String) async throws -> DomainPanel {
        let r = try await client.librarySearch(query, scope: ["documents"])
        return DomainPanel(note: "State: \(words(r.state))", blocks: [
            DomainBlock(title: "Results", lines: r.results.map { "\($0.title) · \($0.excerpt)" }),
        ])
    }

    /// Today's panel: the most useful item as the hero, one card per briefing area with its count.
    static func todayPanel(_ b: Briefing, areas: [String]?) -> DomainPanel {
        let sections = DomainOrder.usable(b, areas: areas).filter { !$0.items.isEmpty }
        var panel = DomainPanel(note: b.nextAt.map { "Next: \($0)" }, blocks: [])
        if let first = DomainOrder.featured(sections) {
            panel.hero = DomainHero(title: "Most useful now", value: first.title, detail: itemDetail(first))
        }
        panel.entries = sections.map { s in
            DomainEntry(id: s.area, title: words(s.area), subtitle: "\(s.items.count) items", badge: "\(s.items.count)",
                        due: s.items.contains { DomainOrder.dueSoon($0.at) },
                        detail: DomainDetail(id: s.area, title: words(s.area), lines: s.items.map { itemLine($0) }))
        }
        panel.entryStyle = .cards
        return panel
    }

    static func itemLine(_ i: Briefing.Item) -> String {
        let amount = i.amount.map { ($0 + " " + (i.currency ?? "")).trimmingCharacters(in: .whitespaces) }
        return [i.title, amount, i.at].compactMap { $0 }.joined(separator: " · ")
    }

    static func cashFlowLine(_ c: FinanceSummary.CashFlow) -> String {
        "\(c.month): in \(c.income ?? "–"), out \(c.expense ?? "–"), net \(c.net ?? "–") \(c.currency)"
    }

    static func unusualLine(_ u: FinanceSummary.Unusual) -> String {
        "\(u.day) \(words(u.category)): \(u.amount) \(u.currency)"
    }

    static func billLine(_ b: FinanceSummary.PlannedBill) -> String {
        "\(b.dueDate) \(b.description): \(b.amount) \(b.currency)"
    }

    static func measureLine(_ m: HealthSummary.Measure) -> String {
        let latest = m.latest.map { "\($0.value) \(m.unit) on \($0.date)" } ?? "no reading"
        return "\(words(m.measure)): \(latest) (\(m.count))"
    }

    static func kWh(_ wh: Int) -> String { String(format: "%.1f kWh", Double(wh) / 1000) }

    /// "unusual_expenses" becomes "Unusual expenses".
    static func words(_ value: String) -> String {
        value.replacingOccurrences(of: "_", with: " ").capitalized
    }
}

/// Shows a loaded panel as hairline groups, or the one calm line the Core's refusal or an empty result allows (NA-43).
struct DomainSections: View {
    let panel: DomainPanel?
    let notice: String?
    let emptyLine: String
    var nextStep: NextStep? = nil
    var onNextStep: ((NextStep) -> Void)? = nil
    var onOpen: ((DomainDetail) -> Void)? = nil
    @State var metric = 0

    private var filled: [DomainBlock] { (panel?.blocks ?? []).filter { !$0.lines.isEmpty } }

    /// The bars to draw: the selected measure when the Core gave measures, otherwise the single bar set.
    private var bars: [DomainBar] {
        guard let panel else { return [] }
        if panel.metrics.isEmpty { return panel.bars }
        return panel.metrics[min(metric, panel.metrics.count - 1)].bars
    }

    /// True when the page has a hero, insight cards or entries to draw. Such pages draw their own visual, not bars.
    private var hasVisual: Bool {
        guard let panel else { return false }
        return panel.hero != nil || !panel.insights.isEmpty || !panel.entries.isEmpty
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 28) {
            if let notice {
                QuietLine(text: notice)
            }
            if let panel, hasVisual {
                if let hero = panel.hero {
                    Button { if let d = hero.detail { onOpen?(d) } } label: { DomainHeroView(hero: hero) }
                        .buttonStyle(.plain)
                        .disabled(hero.detail == nil)
                }
                if !panel.insights.isEmpty {
                    InsightCarouselView(insights: panel.insights, onOpen: onOpen)
                }
                if !panel.entries.isEmpty {
                    DomainEntriesView(entries: panel.entries, style: panel.entryStyle, onOpen: onOpen)
                }
            }
            if !bars.isEmpty {
                // One large visual leads the page. Tapping a bar opens its month or day in place.
                VStack(alignment: .leading, spacing: 14) {
                    if let panel, panel.metrics.count > 1 {
                        Picker("Measure", selection: $metric) {
                            ForEach(Array(panel.metrics.enumerated()), id: \.offset) { index, item in
                                Text(item.title).tag(index)
                            }
                        }
                        .pickerStyle(.segmented)
                        .labelsHidden()
                    }
                    DomainBarChart(bars: bars, onTap: { bar in
                        if let detail = bar.detail { onOpen?(detail) }
                    })
                }
            }
            if filled.isEmpty && bars.isEmpty && !hasVisual {
                if let nextStep, let onNextStep {
                    Button(nextStep.title) { onNextStep(nextStep) }
                        .buttonStyle(.plain).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.accent)
                } else if notice == nil {
                    QuietLine(text: emptyLine)
                }
            }
            ForEach(filled) { block in
                MobileGroup(block.title) {
                    ForEach(Array(block.lines.enumerated()), id: \.offset) { index, line in
                        if index < block.details.count, let detail = block.details[index] {
                            Button { onOpen?(detail) } label: { PlainRow(text: line) }
                                .buttonStyle(.plain)
                        } else {
                            PlainRow(text: line)
                        }
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// A read-only Mac screen on the phone: loads its one route when shown and on pull to refresh.
@MainActor
struct MobileDomainView: View {
    @ObservedObject var state: MobileState
    let title: String
    let load: @Sendable (NativeCoreClient) async throws -> DomainPanel
    let emptyLine: String
    var nextStep: NextStep? = nil
    @State var panel: DomainPanel?
    @State var notice: String?
    @State var open: DomainDetail?

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: title)
                DomainSections(panel: panel, notice: notice, emptyLine: emptyLine,
                               nextStep: nextStep, onNextStep: { state.openNextStep($0.destination, draft: $0.draft) },
                               onOpen: { self.open = $0 })
                if notice == nil, let action = panel?.action {
                    Button(action.title) { state.openNextStep(action.destination, draft: action.draft) }
                        .buttonStyle(.plain).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.accent)
                }
            }
        }
        // Tap to reveal: a tapped tile, row, hero or insight opens its Core values in a sheet.
        .sheet(item: $open) { detail in
            DomainDetailView(detail: detail) { self.open = nil }
                .padding(24)
                .presentationDetents([.medium, .large])
        }
        .refreshable { await reload() }
        .task { await reload() }
    }

    private func reload() async {
        let result = await DomainCall.run(state, load)
        panel = result.0
        notice = result.1
    }
}

/// Documents: the Core's list of the owner's document names, loaded on open and on pull to refresh (NA-93), plus the restored search (NA-42).
@MainActor
struct MobileDocumentsView: View {
    @ObservedObject var state: MobileState
    @State var query = ""
    @State var panel: DomainPanel?
    @State var notice: String?
    @State var busy = false
    @State var searched = false

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Documents")
                VStack(alignment: .leading, spacing: 0) {
                    TextField("Search your documents", text: $query)
                        .textInputAutocapitalization(.never)
                        .submitLabel(.search)
                        .onSubmit { Task { await search() } }
                        .font(AtlasStyle.lead)
                        .foregroundStyle(AtlasStyle.text)
                        .accessibilityLabel("Search your documents")
                        .padding(.vertical, 12)
                    HairlineRule()
                    Button("Search") { Task { await search() } }
                        .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
                        .padding(.vertical, 12)
                        .disabled(busy || query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
                DomainSections(
                    panel: panel,
                    notice: notice,
                    emptyLine: searched ? "No documents match that search." : "Nothing in Documents yet.",
                    nextStep: searched ? nil : NextStep(title: "Add documents in Settings", destination: .settings),
                    onNextStep: { state.openNextStep($0.destination, draft: $0.draft) }
                )
            }
        }
        .refreshable { await reload() }
        .task { await reload() }
    }

    /// NA-93: the list of the owner's document names, loaded on open and on pull to refresh.
    private func reload() async {
        searched = false
        let result = await DomainCall.run(state) { try await DomainLoaders.documents($0) }
        panel = result.0
        notice = result.1
    }

    private func search() async {
        let text = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        busy = true
        defer { busy = false }
        let result = await DomainCall.run(state) { try await DomainLoaders.documents($0, query: text) }
        searched = true
        panel = result.0
        notice = result.1
    }
}

/// Settings on the phone, as a personal app: six rows (Assistant, Your data, Insights, Appearance, Notifications, More).
/// Each row opens one page of toggles and choices. Choices stay on this phone (AtlasPreferences). Source grants are made on the Mac.
@MainActor
struct MobileSettingsView: View {
    @ObservedObject var state: MobileState
    @State var confirmRemove = false
    @State private var page: MobileSettingsPage?
    @State private var modelChoice: ModelChoice?
    @State private var modelNotice: String?
    @State private var insightsOff: Set<String> = AtlasPreferences.insightSourcesOff
    @AppStorage(AtlasPreferences.appearanceKey) private var appearance = AtlasPreferences.Appearance.system
    @AppStorage(AtlasPreferences.textSizeKey) private var textSize = AtlasPreferences.TextSize.standard
    @AppStorage(AtlasPreferences.startScreenKey) private var startScreen = AtlasPreferences.StartScreen.home
    @AppStorage(AtlasPreferences.weatherLineKey) private var weatherLine = true
    @AppStorage(AtlasPreferences.showModelKey) private var showModel = false
    @AppStorage(AtlasPreferences.routeQuickKey) private var routeQuick = "auto"
    @AppStorage(AtlasPreferences.routeResearchKey) private var routeResearch = "auto"
    @AppStorage(AtlasPreferences.routeLongKey) private var routeLong = "auto"
    @AppStorage(AtlasPreferences.showInsightsKey) private var showInsights = true
    @AppStorage(AtlasPreferences.insightRefreshKey) private var insightRefresh = AtlasPreferences.Refresh.daily
    @AppStorage(AtlasPreferences.densityKey) private var density = AtlasPreferences.Density.comfortable
    @AppStorage(AtlasPreferences.reduceMotionKey) private var reduceMotion = false
    @AppStorage(AtlasPreferences.notifyApprovalsKey) private var notifyApprovals = true
    @AppStorage(AtlasPreferences.notifyBillsKey) private var notifyBills = true
    @AppStorage(AtlasPreferences.notifyTripsKey) private var notifyTrips = true
    @AppStorage(AtlasPreferences.notifyHealthKey) private var notifyHealth = true

    enum MobileSettingsPage: String, CaseIterable, Identifiable {
        case assistant, data, insights, appearance, notifications, more
        var id: String { rawValue }
        var title: String {
            switch self {
            case .assistant: return "Assistant"
            case .data: return "Your data"
            case .insights: return "Insights"
            case .appearance: return "Appearance"
            case .notifications: return "Notifications"
            case .more: return "More"
            }
        }
    }

    var body: some View {
        Group {
            if let page {
                MobileSettingsSubpage(title: page.title, onBack: { self.page = nil }) {
                    detail(page)
                }
            } else {
                CanvasPage {
                    VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                        ScreenHeader(title: "Settings")
                        VStack(alignment: .leading, spacing: 0) {
                            ForEach(MobileSettingsPage.allCases) { item in
                                Button { page = item } label: {
                                    MobileSettingsRow(title: item.title, detail: summary(item))
                                }
                                .buttonStyle(.plain)
                            }
                            HairlineRule()
                        }
                    }
                }
            }
        }
        .confirmationDialog("Remove this phone's pairing?", isPresented: $confirmRemove, titleVisibility: .visible) {
            Button("Remove pairing", role: .destructive) { state.forgetPairing() }
        }
        .task { await loadModel() }
    }

    /// One plain line under each top-level row.
    private func summary(_ item: MobileSettingsPage) -> String {
        switch item {
        case .assistant: return modelChoice?.choice ?? "Auto"
        case .data: return "\(state.allowedSources.count) allowed"
        case .insights: return showInsights ? "Shown on Today" : "Hidden on Today"
        case .appearance: return appearance.rawValue.capitalized
        case .notifications: return "Approvals, bills, trips and health"
        case .more: return state.linkState.text
        }
    }

    @ViewBuilder
    private func detail(_ page: MobileSettingsPage) -> some View {
        switch page {
        case .assistant: assistantPage
        case .data: dataPage
        case .insights: insightsPage
        case .appearance: appearancePage
        case .notifications: notificationsPage
        case .more: morePage
        }
    }

    // MARK: Assistant

    private var assistantPage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            MobileGroup("Model") {
                ValueRow(label: "Answering now", value: modelChoice.map { $0.choice == "auto" ? "Auto" : $0.choice } ?? (modelNotice ?? "Not reported"))
                if modelChoice != nil {
                    choiceRow("Default model", modelSelection, modelOptions)
                }
                toggleRow("Show the model in answers", $showModel)
            }
            MobileGroup("Which model answers") {
                choiceRow("Quick questions", $routeQuick, modelOptions)
                choiceRow("Research questions", $routeResearch, modelOptions)
                choiceRow("Long answers", $routeLong, modelOptions)
            }
            MobileGroup("Installed models") {
                if let eligible = modelChoice?.eligible, !eligible.isEmpty {
                    ForEach(eligible) { descriptor in
                        ValueRow(label: descriptor.modelId, value: descriptor.role)
                    }
                } else {
                    ValueRow(label: "Installed models", value: "None yet")
                }
            }
        }
    }

    private var modelOptions: [(String, String)] {
        [("auto", "Auto")] + (modelChoice?.eligible ?? []).map { ($0.modelId, $0.modelId) }
    }

    private var modelSelection: Binding<String> {
        Binding(
            get: { modelChoice?.choice ?? "auto" },
            set: { id in Task { await chooseModel(id) } }
        )
    }

    // MARK: Your data

    private var dataPage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            MobileGroup("Sources Atlas can use on this phone") {
                if state.allowedSources.isEmpty {
                    ValueRow(label: "No source allowed", value: "Allow on your Mac")
                }
                ForEach(state.allowedSources, id: \.self) { source in
                    toggleRow(DomainLoaders.words(source), Binding(
                        get: { state.selectedSources.contains(source) },
                        set: { state.changeSource(source, include: $0) }
                    ))
                }
            }
            MobileGroup("Allowing and turning off") {
                ValueRow(label: "Allow or turn off sources", value: "On your Mac, in Settings")
            }
        }
    }

    // MARK: Insights

    private var insightsPage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            MobileGroup("Today") {
                toggleRow("Show insights on Today", $showInsights)
                choiceRow("How often they refresh", $insightRefresh, [(.manual, "Manual"), (.hourly, "Hourly"), (.daily, "Daily")])
            }
            MobileGroup("Sources for insights") {
                if state.allowedSources.isEmpty {
                    ValueRow(label: "No source allowed", value: "Allow a source on your Mac")
                } else {
                    ForEach(state.allowedSources, id: \.self) { source in
                        toggleRow(DomainLoaders.words(source), Binding(
                            get: { !insightsOff.contains(source) },
                            set: { on in
                                AtlasPreferences.setInsightSource(source, used: on)
                                insightsOff = AtlasPreferences.insightSourcesOff
                            }
                        ))
                    }
                }
            }
        }
    }

    // MARK: Appearance

    private var appearancePage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            MobileGroup("Look") {
                choiceRow("Colour scheme", $appearance, [(.system, "System"), (.light, "Light"), (.dark, "Dark")])
                ValueRow(label: "Accent", value: "Atlas green")
                choiceRow("Text size", $textSize, [(.standard, "Standard"), (.large, "Large")])
                choiceRow("Spacing", $density, [(.comfortable, "Comfortable"), (.compact, "Compact")])
                toggleRow("Reduce motion", $reduceMotion)
            }
            MobileGroup("Opening") {
                choiceRow("Open on", $startScreen, [(.home, "Home"), (.today, "Today"), (.chat, "Chat")])
                toggleRow("Weather line on Home", $weatherLine)
            }
        }
    }

    // MARK: Notifications

    private var notificationsPage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            MobileGroup("Tell me about") {
                toggleRow("Approvals waiting for me", $notifyApprovals)
                toggleRow("Bills due", $notifyBills)
                toggleRow("Trips", $notifyTrips)
                toggleRow("Health reminders", $notifyHealth)
            }
        }
    }

    // MARK: More

    private var morePage: some View {
        VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
            MobileGroup("This iPhone") {
                ValueRow(label: "Connection", value: state.linkState.text)
                Button("Check connection") { Task { await state.refreshConnection() } }
                    .buttonStyle(.plain).font(AtlasStyle.body).foregroundStyle(AtlasStyle.accent)
                    .padding(.vertical, 14)
                    .disabled(!state.hasConnectionInput)
                Button("Remove pairing", role: .destructive) { confirmRemove = true }
                    .buttonStyle(.plain).font(AtlasStyle.body)
                    .padding(.bottom, 14)
                    .disabled(!state.hasConnectionInput)
            }
            MobileGroup("Privacy") {
                ValueRow(label: "Core connection", value: "Your paired Mac only")
                ValueRow(label: "Internet", value: "Only when you ask")
            }
            MobileGroup("About") {
                ValueRow(label: "Version", value: Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "Not reported")
            }
            Text("Removing the pairing removes this phone's key and everything it shows. Pair again with a new code from the Mac.")
                .font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
        }
    }

    // MARK: Model calls (the paired Core decides what it returns)

    private func loadModel() async {
        guard let client = state.nativeClient else {
            modelChoice = nil
            modelNotice = "Pair with your Mac first."
            return
        }
        do {
            modelChoice = try await client.modelChoice()
            modelNotice = nil
        } catch {
            modelChoice = nil
            modelNotice = "Model state is not available on this phone."
        }
    }

    private func chooseModel(_ id: String) async {
        guard let client = state.nativeClient else { return }
        do {
            modelChoice = try await client.chooseModel(id)
            modelNotice = nil
        } catch {
            modelNotice = (error as? NativeCoreError)?.errorDescription ?? "The paired Core did not confirm this request."
            modelChoice = try? await client.modelChoice()
        }
    }

    // MARK: Shared rows

    /// A label with an on/off switch on the right.
    private func toggleRow(_ label: String, _ isOn: Binding<Bool>) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 12) {
                Text(label).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Spacer(minLength: 8)
                Toggle(label, isOn: isOn).labelsHidden()
            }
            .padding(.vertical, 14)
        }
    }

    /// A label above a segmented choice.
    private func choiceRow<T: Hashable>(_ label: String, _ selection: Binding<T>, _ options: [(T, String)]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            VStack(alignment: .leading, spacing: 10) {
                Text(label).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                Picker(label, selection: selection) {
                    ForEach(options, id: \.0) { option in
                        Text(option.1).tag(option.0)
                    }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
            }
            .padding(.vertical, 14)
        }
    }
}

/// One top-level Settings row on the phone: a title, a plain summary and a chevron.
private struct MobileSettingsRow: View {
    let title: String
    let detail: String
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HairlineRule()
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                    Text(detail).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
                }
                Spacer(minLength: 8)
                Image(systemName: "chevron.right").font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            }
            .padding(.vertical, 16)
            .contentShape(Rectangle())
        }
    }
}

/// A Settings page on the phone: a back control, the title and the page content.
private struct MobileSettingsSubpage<Content: View>: View {
    let title: String
    let onBack: () -> Void
    let content: Content

    init(title: String, onBack: @escaping () -> Void, @ViewBuilder content: () -> Content) {
        self.title = title
        self.onBack = onBack
        self.content = content()
    }

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                Button(action: onBack) {
                    Label("Settings", systemImage: "chevron.left")
                        .font(AtlasStyle.lead).foregroundStyle(AtlasStyle.accent)
                }
                .buttonStyle(.plain)
                ScreenHeader(title: title)
                content
            }
        }
    }
}

/// The screen for one destination on the Mac rail (NA-10). Home, Today, Activity and Settings keep their own views.
@MainActor
@ViewBuilder
func mobileScreen(_ item: MobileDestination, state: MobileState) -> some View {
    switch item {
    case .home: MobileHomeView(state: state)
    case .today: MobileTodayView(state: state)
    case .photos: MobileDomainView(state: state, title: "Photos", load: DomainLoaders.photos, emptyLine: "No photos yet.",
                                   nextStep: NextStep(title: "Allow Photos in Settings", destination: .settings))
    case .documents: MobileDocumentsView(state: state)
    case .mail: MobileMailView(state: state)
    case .health: MobileDomainView(state: state, title: "Health", load: DomainLoaders.health, emptyLine: "No health readings yet.",
                                   nextStep: NextStep(title: "Add a health reading to see progress", destination: .home, draft: "Add a health reading: "))
    case .travel: MobileDomainView(state: state, title: "Travel", load: DomainLoaders.travel, emptyLine: "Connect a travel source in Settings.",
                                   nextStep: NextStep(title: "Connect a travel source in Settings", destination: .settings))
    case .finance: MobileDomainView(state: state, title: "Money", load: DomainLoaders.finance, emptyLine: "No finance records yet.",
                                    nextStep: NextStep(title: "Import your bank transactions to see spending", destination: .settings))
    case .energy: MobileDomainView(state: state, title: "Home & Energy", load: DomainLoaders.energy, emptyLine: "No energy records yet.",
                                   nextStep: NextStep(title: "Connect a home energy source in Settings", destination: .settings))
    case .activity: MobileActivityView(state: state)
    case .settings: MobileSettingsView(state: state)
    }
}

/// Mail: owner-actionable items as tiles on a day strip, loaded on open and on pull to refresh. No search, no forms.
@MainActor
struct MobileMailView: View {
    @ObservedObject var state: MobileState
    @State var mail: MailUseful?
    @State var notice: String?

    var body: some View {
        CanvasPage {
            VStack(alignment: .leading, spacing: AtlasStyle.spacing) {
                ScreenHeader(title: "Mail")
                content
            }
        }
        .refreshable { await reload() }
        .task { await reload() }
    }

    @ViewBuilder private var content: some View {
        if let mail, mail.state == "available" {
            if mail.items.isEmpty {
                QuietLine(text: "Nothing to act on right now.")
            } else {
                ForEach(MailTileFacts.byDay(mail.items)) { day in
                    VStack(alignment: .leading, spacing: 12) {
                        Text(MailTileFacts.shortDate(day.day)).font(AtlasStyle.body).foregroundStyle(AtlasStyle.muted)
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(alignment: .top, spacing: 12) {
                                ForEach(day.items) { item in MobileMailTile(item: item) }
                            }
                        }
                    }
                }
            }
        } else {
            QuietLine(text: notice ?? "Mail is not connected yet.")
        }
    }

    private func reload() async {
        guard let client = state.nativeClient else { mail = nil; notice = "Pair with your Mac first."; return }
        do { mail = try await client.usefulMail(); notice = nil }
        catch { mail = nil; notice = (error as? NativeCoreError)?.errorDescription ?? "The paired Core did not confirm this request." }
    }
}

/// One Mail item as a tile: its icon, a word, and the figure or date that matters.
struct MobileMailTile: View {
    let item: MailUseful.Item

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Image(systemName: MailTileFacts.symbol(item.kind)).foregroundStyle(AtlasStyle.accent)
                Spacer()
                Text(MailTileFacts.label(item.kind)).font(AtlasStyle.caption).foregroundStyle(AtlasStyle.muted)
            }
            Spacer(minLength: 0)
            switch item.kind {
            case "bill":
                HStack {
                    Text(item.amount ?? "").font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                    Spacer()
                    Circle().trim(from: 0, to: MailTileFacts.dueFraction(item.due) ?? 0)
                        .stroke(AtlasStyle.accent, style: StrokeStyle(lineWidth: 4, lineCap: .round))
                        .rotationEffect(.degrees(-90)).frame(width: 26, height: 26)
                }
            case "reply_owed":
                Text(MailTileFacts.initial(item.sender)).font(AtlasStyle.lead).foregroundStyle(AtlasStyle.text)
                    .frame(width: 36, height: 36).background(Circle().fill(AtlasStyle.canvas))
            case "delivery":
                ProgressView(value: 0).tint(AtlasStyle.accent)
            default:
                Text(item.due.map { MailTileFacts.shortDate(String($0.prefix(10))) } ?? "").font(AtlasStyle.body).foregroundStyle(AtlasStyle.text)
            }
        }
        .padding(14)
        .frame(width: 150, height: 120, alignment: .topLeading)
        .background(RoundedRectangle(cornerRadius: 14).fill(AtlasStyle.tone))
    }
}
