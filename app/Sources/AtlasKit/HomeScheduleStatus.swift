import Foundation

public struct HomeScheduleStatus: Decodable, Sendable {
    public let state: String
    public let device: String?
    public let programID: String?
    public let expires: String?
    public let lastResult: String?

    private enum CodingKeys: String, CodingKey {
        case state, device, programID = "program_id", expires, lastResult = "last_result"
    }
}

public extension HeatingPlan {
    func scheduleBody(device: String, version: String) -> [String: Any]? {
        let slots = intervals.map {
            ["weekday": $0.weekday, "minute": $0.startMinute, "target": NSDecimalNumber(decimal: $0.celsius * 10).intValue]
        }
        guard slots.allSatisfy({ (120...260).contains($0["target"] ?? 0) }) else { return nil }
        return ["zone": zone, "device": device, "version": version, "slots": slots]
    }
}
