import Foundation

extension HomeEnergyReport {
    public struct DatedRate: Equatable, Sendable {
        public let startDay: String
        public let eurPerKWh: Decimal

        public init(startDay: String, eurPerKWh: Decimal) {
            self.startDay = startDay
            self.eurPerKWh = eurPerKWh
        }
    }

    public struct DatedTariffCost: Equatable, Sendable {
        public let pricedDays: Int
        public let unpricedDays: Int
        public let firstPricedDay: String
        public let lastPricedDay: String
        public let totalEUR: Decimal
    }

    /// Assign the latest effective UTC rate to each complete meter day. Dates without a rate are never interpolated.
    public static func datedTariffCost(_ days: [MeasuredDay], rates: [DatedRate]) -> DatedTariffCost? {
        guard (1...93).contains(days.count), (2...8).contains(rates.count) else { return nil }
        let format = ISO8601DateFormatter()
        func validDay(_ day: String) -> Bool {
            let stamp = day + "T00:00:00Z"
            guard day.count == 10, let date = format.date(from: stamp) else { return false }
            return format.string(from: date) == stamp
        }
        guard days.allSatisfy({ $0.energyWh >= 0 && validDay($0.id) }),
              Set(days.map(\.id)).count == days.count,
              rates.allSatisfy({ validDay($0.startDay) && (0..<1000).contains($0.eurPerKWh) }),
              Set(rates.map(\.startDay)).count == rates.count else { return nil }

        let ordered = rates.sorted { $0.startDay < $1.startDay }
        var cost = Decimal.zero
        var priced: [String] = []
        var rateIndex = 0
        for day in days.sorted(by: { $0.id < $1.id }) {
            guard day.id >= ordered[0].startDay else { continue }
            while rateIndex + 1 < ordered.count, ordered[rateIndex + 1].startDay <= day.id { rateIndex += 1 }
            cost += Decimal(day.energyWh) * ordered[rateIndex].eurPerKWh / 1000
            priced.append(day.id)
        }
        guard let first = priced.first, let last = priced.last else { return nil }
        var rounded = Decimal()
        NSDecimalRound(&rounded, &cost, 2, .plain)
        return .init(pricedDays: priced.count, unpricedDays: days.count - priced.count,
                     firstPricedDay: first, lastPricedDay: last, totalEUR: rounded)
    }
}
