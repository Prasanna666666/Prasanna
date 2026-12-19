import Foundation

/// Discovery is separate from the private inventory, exact quotes and approval.
public enum ShoppingResearchTopic: String, CaseIterable, Identifiable, Sendable {
    case total, condition, warranty, repair, resale

    public var id: Self { self }

    public var title: String {
        switch self {
        case .total: return "Current price and fees"
        case .condition: return "Quality and condition"
        case .warranty: return "Warranty and returns"
        case .repair: return "Repair and parts"
        case .resale: return "Resale and trade-in"
        }
    }

    public var check: String {
        switch self {
        case .total: return "Look for the exact model and tax, delivery and setup costs."
        case .condition: return "Compare the same model and condition. Distinguish retailer claims from independent testing."
        case .warranty: return "Check the retailer’s current terms and any manufacturer or regional coverage."
        case .repair: return "Check official service information, current part availability and separate labour costs."
        case .resale: return "Check whether an amount is an asking price, a sold price or a guaranteed trade-in credit."
        }
    }
}
