import Foundation

/// Turns an owner-entered goal and constraints into an explicitly read-only planning question.
public enum GoalPlanDraft {
    public static func question(goal: String, constraints: String) -> String? {
        let target = goal.trimmingCharacters(in: .whitespacesAndNewlines)
        let limits = constraints.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !target.isEmpty, target.unicodeScalars.count <= 400, limits.unicodeScalars.count <= 350,
              !target.utf8.contains(0), !limits.utf8.contains(0) else { return nil }
        return """
        Draft a plan only. Do not execute anything. List the next steps in order, identify dependencies and missing information, and distinguish research from anything that would need my approval.

        Goal: \(target)
        Constraints: \(limits.isEmpty ? "None supplied." : limits)
        """
    }
}
