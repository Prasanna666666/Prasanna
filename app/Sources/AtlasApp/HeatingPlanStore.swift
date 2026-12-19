import AtlasKit
import Foundation
import Security

/// One non-syncing local plan. It never writes to the Core, integrations, or a thermostat.
enum HeatingPlanStore {
    private static let key: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: "app.atlas.heating-plan",
        kSecAttrAccount as String: "owner",
        kSecAttrSynchronizable as String: false,
        kSecUseAuthenticationUI as String: kSecUseAuthenticationUIFail,
    ]

    static func read() throws -> HeatingPlan? {
        let query = key.merging([kSecReturnData as String: true]) { _, new in new }
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = result as? Data, let plan = HeatingPlan.decode(data) else {
            throw AtlasError.local("heating_plan_unavailable")
        }
        return plan
    }

    static func save(_ plan: HeatingPlan) throws {
        let attributes: [String: Any] = [kSecValueData as String: try plan.encode()]
        let status = SecItemUpdate(key as CFDictionary, attributes as CFDictionary)
        if status == errSecSuccess { return }
        guard status == errSecItemNotFound else { throw AtlasError.local("heating_plan_unavailable") }
        var item = key.merging(attributes) { _, new in new }
        item[kSecUseAuthenticationUI as String] = nil
        item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        guard SecItemAdd(item as CFDictionary, nil) == errSecSuccess else {
            throw AtlasError.local("heating_plan_unavailable")
        }
    }

    static func remove() throws {
        let status = SecItemDelete(key as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw AtlasError.local("heating_plan_unavailable")
        }
    }
}
