import Foundation

/// Prompts for public research aren't derived from the owner's saved trips or identity.
public enum TravelResearchTopic: String, CaseIterable, Equatable, Identifiable, Sendable {
    case routes, stays, entry, prices, food, access

    public var id: Self { self }

    public var title: String {
        switch self {
        case .routes: return "Routes and schedules"
        case .stays: return "Places to stay"
        case .entry: return "Entry rules"
        case .prices: return "Prices and cancellation"
        case .food: return "Vegetarian options"
        case .access: return "Accessibility"
        }
    }

    public var prompt: String {
        switch self {
        case .routes: return "Route, cities or stations. Check the operator’s published timetable."
        case .stays: return "City or area and features. Confirm availability with the property."
        case .entry: return "Destination and public rule category. Check the official immigration authority and effective date."
        case .prices: return "Public route, property or ticket class. Check exactly which taxes, fares and refund terms apply."
        case .food: return "Area and vegetarian options. Check the restaurant’s own menu and how food is prepared."
        case .access: return "Venue, transport route or accommodation feature. Check the official accessibility information, not just a listing."
        }
    }
}
