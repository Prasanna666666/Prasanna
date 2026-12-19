import Foundation

/// Plain names and explanations for source types (the policy's names never reach the screen).
public enum SourceNames {
    public static func title(_ type: String) -> String {
        switch type {
        case "documents": return "Documents"
        case "mail": return "Mail"
        case "finance": return "Finance"
        case "health": return "Health"
        case "calendar": return "Calendar"
        case "contacts": return "Contacts"
        case "notes": return "Notes"
        case "photos": return "Photos"
        default: return type.prefix(1).uppercased() + type.dropFirst()
        }
    }

    /// Finance and Health are sensitive domains: turning them on says so plainly.
    public static func isSensitive(_ type: String) -> Bool { type == "finance" || type == "health" }

    public static func explanation(_ type: String) -> String {
        switch type {
        case "documents": return "Read supported files in your configured local Documents folders."
        case "mail": return "Read message text from your local Mail. Attachments are not read."
        case "calendar": return "Read events and their dates from enabled local calendars."
        case "contacts": return "Read local contact details. Atlas does not contact anyone."
        case "notes": return "Read the notes available from this Mac’s Notes source."
        case "photos": return "Read photo details such as dates and favourites. Atlas opens visual content only when you request a local preview, search or export."
        case "finance": return "Sensitive. Read your locally stored Finance records. This does not connect a bank or move money."
        case "health": return "Sensitive. Read your locally stored Health records. This does not connect a health account."
        default: return "Read this source on this Mac while its permission is on."
        }
    }
}

/// The Finance area (UI/UX specification 4.6): spending computed by the Core from the owner's own transactions. It shows only what is computed, says so, and never presents a rounded figure
/// as exact or an estimate as a verified balance.
public struct FinanceView: Equatable {
    public struct Line: Equatable { public let label: String; public let amount: String }

    public let monthTitle: String
    public let total: String
    public let categories: [Line]
    public let changeLine: String?
    public let months: [Line]
    public let basis: String
    /// Plain sentences about expenses the Core found far above the usual for their category, and look-alikes that may be recorded twice. The
    /// figures are the Core's, exactly as sent; nothing is hidden, and every one of them is still counted.
    public var notices: [String] = []
    public var otherCurrencies: [Line] = []
    public var moreCurrencies = false
    public var budgets: [Line] = []
    public struct StatementLine: Equatable {
        public let label: String
        public let statedClosing: String
        public let explanation: String
        public let statementID: String?
        public let contributorCount: Int
        public let transactionIDs: [String]
    }
    public var statements: [StatementLine] = []
    public var cashFlow: [Line] = []
    public var moreCashFlow = false
    public struct RecurringCharge: Equatable {
        public let label: String
        public let amount: String
        public let months: Int
        public let references: [String]
    }
    public var recurringCharges: [RecurringCharge] = []
    public var moreRecurringCharges = false
    public struct BillLine: Equatable {
        public let planID: String?
        public let label: String
        public let amount: String
        public var matchingExpenseID: String? = nil
        public var ambiguousExpenseMatch = false
        public var matchingExpenseMerchant: String? = nil
        public var matchingExpenseCategory: String? = nil
        public enum PaymentState: String, Equatable { case unconfirmed = "not_confirmed", confirmed, needsReview = "needs_review" }
        public var paymentState: PaymentState? = nil
        public var paymentReview: String? = nil
    }
    public var plannedBills: [BillLine] = []
    public var morePlannedBills = false
    public var hasSpending = true
    public var omittedCounts: [String: Int] = [:]
    public var historicalHoldings: [Line] = []
    public var historicalDocuments: [Line] = []
    public var moreHistoricalDocuments = false
    public var historicalDocumentsCount: Int? = nil
    public var historicalDocumentsConflict = false
    public var evidenceMonth: String? = nil
    public var evidenceCurrency: String? = nil
    public var moreHistoricalHoldings = false
    public var historicalHoldingsCount: Int? = nil
    public var historicalHoldingsConflict = false
}

public enum FinanceOutcome {
    private static let monthNames = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]

    /// "2026-10" becomes "October 2026"; anything else is shown as it came (never guessed).
    public static func monthTitle(_ month: String) -> String {
        let parts = month.split(separator: "-")
        guard parts.count == 2, let year = Int(parts[0]), let number = Int(parts[1]), (1...12).contains(number) else { return month }
        return "\(monthNames[number - 1]) \(year)"
    }

    /// Money exactly as the Core sent it, with the currency symbol in front. No arithmetic and no rounding happens here.
    public static func money(_ amount: String, currency: String) -> String {
        let symbol = currency == "EUR" ? "€" : currency + " "
        return amount.hasPrefix("-") ? "-" + symbol + amount.dropFirst() : symbol + amount
    }

    /// S6-X09 / UC-L23: what the Core found by code that the owner may want to look at. Amounts are shown exactly as the Core computed them.
    public static func notices(_ response: [String: Any]) -> [String] {
        var out: [String] = []
        for entry in response["unusual"] as? [[String: Any]] ?? [] {
            guard let day = entry["day"] as? String, let category = entry["category"] as? String, let amount = entry["amount"] as? String,
                  let typical = entry["typical"] as? String else { continue }
            let currency = entry["currency"] as? String ?? "EUR"
            out.append("\(money(amount, currency: currency)) for \(category) on \(day) is much more than usual (usually \(money(typical, currency: currency))). It is counted in your totals.")
        }
        let twice = (response["possible_duplicates"] as? [[String]] ?? []).count
        if twice > 0 { out.append(twice == 1 ? "One payment may be recorded twice. Both are counted until you check it." : "\(twice) payments may be recorded twice. All are counted until you check them.") }
        return out
    }

    private static func budgetLines(_ response: [String: Any]) -> [FinanceView.Line] {
        let labels = ["under": "under budget", "over": "over budget", "on": "on budget"]
        return (response["budgets"] as? [[String: String]] ?? []).compactMap { row in
            guard let category = row["category"], let currency = row["currency"], let amount = row["budget"],
                  let spent = row["spent"], let label = row["state"].flatMap({ labels[$0] }) else { return nil }
            return .init(label: category, amount: money(spent, currency: currency) + " of " + money(amount, currency: currency) + " · " + label)
        }
    }

    private static func statementLines(_ response: [String: Any]) -> [FinanceView.StatementLine] {
        let referencePattern = #"\A[A-Za-z0-9._-]{1,128}\z"#
        return (response["statements"] as? [[String: Any]] ?? []).compactMap { row in
            guard let start = row["period_start"] as? String, let end = row["period_end"] as? String,
                  let currency = row["currency"] as? String, let closing = row["closing"] as? String,
                  let state = row["state"] as? String,
                  ["matched", "differs", "recorded_only", "archive_scope_incomplete"].contains(state),
                  let count = row["transaction_count"] as? Int, count >= 0,
                  let refs = row["transaction_ids"] as? [String], refs.count == min(count, 200),
                  refs.allSatisfy({ $0.range(of: referencePattern, options: .regularExpression) != nil }) else { return nil }
            let computed = row["computed_closing"] as? String
            guard state == "archive_scope_incomplete" ? (computed == nil && count == 0) : computed != nil else { return nil }
            let reference = (row["statement_id"] as? String).flatMap { $0.range(of: referencePattern, options: .regularExpression) == nil ? nil : $0 }
            let stated = money(closing, currency: currency), calculation = computed.map { money($0, currency: currency) } ?? ""
            let archived = reference?.hasPrefix("legacy-stmt-") == true
            let matches = archived ? "Matches the exact archived statement entries." : "Matches the recorded transactions for this period."
            let differs = archived ? "The exact archived statement entries give a closing amount of " + calculation + "."
                : "Recorded transactions imply a closing amount of " + calculation + "."
            let comparison = count == 0 ? "No recorded transactions to compare with this statement." : (state == "matched" ? matches : differs)
            let explanation = state == "archive_scope_incomplete"
                ? "Balance as stated in the archive. Atlas could not verify which imported transactions belonged to this statement." : comparison
            return .init(label: start + " to " + end + " · " + currency, statedClosing: stated, explanation: explanation,
                         statementID: reference, contributorCount: count, transactionIDs: refs)
        }
    }

    private static func cashLines(_ response: [String: Any]) -> [FinanceView.Line] {
        (response["cash_flow"] as? [[String: String]] ?? []).compactMap { row in
            guard let currency = row["currency"], let month = row["month"], let income = row["income"],
                  let expense = row["expense"], let net = row["net"] else { return nil }
            let refunds = row["refunds"].map { " · Refunds " + money($0, currency: currency) } ?? ""
            let values = "Income " + money(income, currency: currency) + " · Out " + money(expense, currency: currency) + refunds + " · Net " + money(net, currency: currency)
            return .init(label: FinanceOutcome.monthTitle(month) + " · " + currency, amount: values)
        }
    }

    private static func recurringLines(_ response: [String: Any]) -> [FinanceView.RecurringCharge] {
        (response["recurring_charges"] as? [[String: Any]] ?? []).compactMap { row in
            guard let merchant = row["merchant"] as? String, let currency = row["currency"] as? String,
                  let amount = row["amount"] as? String, let months = row["months"] as? Int, months >= 3,
                  let first = row["first_day"] as? String, let last = row["last_day"] as? String else { return nil }
            let ids = (row["record_ids"] as? [String] ?? []).filter {
                $0.range(of: #"\A[A-Za-z0-9._-]{1,128}\z"#, options: .regularExpression) != nil
            }
            return .init(label: merchant, amount: money(amount, currency: currency)
                         + " · \(months) consecutive months · \(first) to \(last)", months: months, references: ids)
        }
    }

    private static func billLines(_ response: [String: Any]) -> [FinanceView.BillLine] {
        (response["planned_bills"] as? [[String: String]] ?? []).compactMap { row in
            guard let name = row["description"], let day = row["due_date"],
                  let amount = row["amount"], let currency = row["currency"] else { return nil }
            let candidate = row["plan_id"]
            let planID = candidate.flatMap { $0.range(of: #"^manual-fin-[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"#, options: .regularExpression) == nil ? nil : $0 }
            let reference = row["matching_expense_id"]
            let match = row["expense_match"] == "unique" ? reference.flatMap {
                $0.range(of: #"^[A-Za-z0-9_-]{8,64}$"#, options: .regularExpression) == nil ? nil : $0
            } : nil
            let review = row["payment_review"].flatMap {
                $0.range(of: #"\A[0-9a-f]{64}\z"#, options: .regularExpression) == nil ? nil : $0
            }
            let state = row["payment_state"].flatMap(FinanceView.BillLine.PaymentState.init(rawValue:))
            return .init(planID: planID, label: name + " · due " + day, amount: money(amount, currency: currency),
                         matchingExpenseID: match, ambiguousExpenseMatch: row["expense_match"] == "ambiguous",
                         matchingExpenseMerchant: expenseDetail(row["matching_expense_merchant"], match: match),
                         matchingExpenseCategory: expenseDetail(row["matching_expense_category"], match: match), paymentState: state,
                         paymentReview: planID != nil && state != nil ? review : nil)
        }
    }

    private static func expenseDetail(_ value: String?, match: String?) -> String? {
        guard match != nil, let value, !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              value.unicodeScalars.count <= 120 else { return nil }
        return value
    }

    private static func applyArchivedDocuments(_ raw: [String: Any], to view: inout FinanceView) {
        view.moreHistoricalDocuments = raw["more_historical_documents"] as? Bool ?? false
        view.historicalDocumentsConflict = raw["historical_documents_conflict"] as? Bool ?? false
        guard !view.historicalDocumentsConflict else { return }
        let rows = raw["historical_documents"] as? [[String: String]] ?? []
        view.historicalDocuments = rows.prefix(30).compactMap { row in
            guard let label = row["label"] else { return nil }
            let display = { (value: String) in row["currency"].map { money(value, currency: $0) } ?? value + " (currency not recorded)" }
            let vat = row["vat"].map { " · VAT " + display($0) } ?? ""
            let due = row["due_date"].map { " · Recorded due date " + $0 } ?? ""
            return .init(label: label + " · " + (row["date"] ?? "Date not recorded") + due,
                         amount: (row["amount"].map(display) ?? "Amount not recorded") + vat)
        }
        view.historicalDocumentsCount = archiveCount(raw["historical_documents_count"], expected: rows.count, more: view.moreHistoricalDocuments)
        view.moreHistoricalDocuments = view.moreHistoricalDocuments || view.historicalDocuments.count < rows.count
    }

    private static func archiveCount(_ wire: Any?, expected: Int, more: Bool) -> Int? {
        guard let total = wire as? Int, total > 0, expected == min(total, 30), more == (total > 30) else { return nil }
        return total
    }

    private static func applyHistorical(_ raw: [String: Any], to view: inout FinanceView) {
        let rows = raw["historical_holdings"] as? [[String: String]] ?? []
        view.moreHistoricalHoldings = raw["more_historical_holdings"] as? Bool ?? false
        view.historicalHoldingsConflict = raw["historical_holdings_conflict"] as? Bool ?? false
        let valid = rows.prefix(30).compactMap { row -> FinanceView.Line? in
            guard let label = row["label"], let date = row["date"], let category = row["kind"], let value = row["amount"],
                  let currency = row["currency"], ["investment", "asset", "debt"].contains(category),
                  currency.range(of: #"^[A-Z]{3}$"#, options: .regularExpression) != nil else { return nil }
            return FinanceView.Line(label: "\(label) · \(category.capitalized) · \(date)", amount: money(value, currency: currency))
        }
        if !view.historicalHoldingsConflict {
            view.historicalHoldings = valid
            view.historicalHoldingsCount = archiveCount(raw["historical_holdings_count"], expected: rows.count, more: view.moreHistoricalHoldings)
            view.moreHistoricalHoldings = view.moreHistoricalHoldings || valid.count < rows.count
        }
    }

    private static func omittedCounts(_ response: [String: Any]) -> [String: Int] {
        let names = Set(["statements", "budgets", "unusual", "months"])
        return (response["omitted_counts"] as? [String: Int] ?? [:]).filter { names.contains($0.key) && $0.value > 0 }
    }

    public static func from(_ response: [String: Any]) -> LoadState<FinanceView> {
        let currency = response["currency"] as? String ?? "EUR"
        switch response["state"] as? String ?? "" {
        case "denied": return .denied("Finance is off. Turn it on in Settings and Atlas will show your spending, computed on this Mac.")
        case "failed" where response["code"] as? String == "conflicting_transaction_versions":
            return .failed("Two versions of one transaction disagree. Atlas kept both records and withheld the totals until they can be checked.")
        case "empty":
            let flow = cashLines(response)
            let bills = billLines(response)
            let hasHistory = !(response["historical_holdings"] as? [[String: Any]] ?? []).isEmpty || response["historical_holdings_conflict"] as? Bool == true
            let archived = !(response["historical_documents"] as? [[String: Any]] ?? []).isEmpty || response["historical_documents_conflict"] as? Bool == true
            let statementRows = statementLines(response)
            guard !flow.isEmpty || !bills.isEmpty || !statementRows.isEmpty || hasHistory || archived else { return .empty }
            let basis = flow.isEmpty && archived ? "Archived figures are not account balances."
                : "Cash flow uses local records and is not an account balance."
            var view = FinanceView(monthTitle: "", total: "", categories: [], changeLine: nil, months: [], basis: basis)
            view.hasSpending = false
            view.omittedCounts = omittedCounts(response)
            view.cashFlow = flow
            view.statements = statementRows
            if let first = (response["cash_flow"] as? [[String: String]])?.first {
                view.evidenceMonth = first["month"]
                view.evidenceCurrency = first["currency"]
            }
            view.plannedBills = billLines(response)
            view.morePlannedBills = response["more_planned_bills"] as? Bool ?? false
            view.moreCashFlow = response["more_cash_flow"] as? Bool ?? false
            applyHistorical(response, to: &view)
            applyArchivedDocuments(response, to: &view)
            return .loaded(view)
        case "ready":
            guard let latest = response["latest"] as? [String: Any], let month = latest["month"] as? String, let total = latest["total"] as? String else { return .unavailable(.unknownState) }
            let categories = (latest["categories"] as? [[String: Any]] ?? []).compactMap { entry -> FinanceView.Line? in
                guard let name = entry["category"] as? String, let amount = entry["total"] as? String else { return nil }
                return FinanceView.Line(label: name, amount: money(amount, currency: currency))
            }
            let months = (response["months"] as? [[String: Any]] ?? []).compactMap { entry -> FinanceView.Line? in
                guard let m = entry["month"] as? String, let amount = entry["total"] as? String else { return nil }
                return FinanceView.Line(label: monthTitle(m), amount: money(amount, currency: currency))
            }
            var change: String?
            if let previous = latest["previous_total"] as? String, let delta = latest["delta"] as? String {
                let direction = delta.hasPrefix("-") ? "less" : "more"
                let size = money(delta.hasPrefix("-") ? String(delta.dropFirst()) : delta, currency: currency)
                var line = "\(size) \(direction) than the month before (\(money(previous, currency: currency)))."
                if let percent = latest["percent"] as? String { line += " About \(percent.hasPrefix("-") ? String(percent.dropFirst()) : percent)% (rounded)." }
                change = line
            }
            let count = response["transaction_count"] as? Int ?? 0
            let basis = "Spending on this Mac in \(currency). Atlas holds \(count) transactions across all currencies. These are not account balances."
            var view = FinanceView(monthTitle: monthTitle(month), total: money(total, currency: currency), categories: categories, changeLine: change, months: months, basis: basis)
            view.evidenceMonth = month
            view.omittedCounts = omittedCounts(response)
            view.evidenceCurrency = currency
            view.notices = notices(response)
            view.otherCurrencies = (response["other_currencies"] as? [[String: String]] ?? []).compactMap { row in
                guard let code = row["currency"], let period = row["month"], let total = row["total"] else { return nil }
                return .init(label: code + " · " + monthTitle(period), amount: money(total, currency: code))
            }
            view.moreCurrencies = response["more_currencies"] as? Bool ?? false
            view.budgets = budgetLines(response)
            view.statements = statementLines(response)
            view.recurringCharges = recurringLines(response)
            view.moreRecurringCharges = response["more_recurring_charges"] as? Bool ?? false
            view.cashFlow = cashLines(response)
            view.plannedBills = billLines(response)
            view.morePlannedBills = response["more_planned_bills"] as? Bool ?? false
            view.moreCashFlow = response["more_cash_flow"] as? Bool ?? false
            applyHistorical(response, to: &view)
            applyArchivedDocuments(response, to: &view)
            return .loaded(view)
        default: return .unavailable(.unknownState)
        }
    }
}
