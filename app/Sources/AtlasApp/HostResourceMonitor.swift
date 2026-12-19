import Foundation
import Dispatch

/// OS-provided memory and thermal signals. No measurement or source data leaves this Mac.
@MainActor
final class HostResourceMonitor {
    enum Level: Int {
        case normal, warning, critical
        var wire: String {
            switch self {
            case .normal: return "normal"
            case .warning: return "warning"
            case .critical: return "critical"
            }
        }
    }

    private var memorySource: (any DispatchSourceMemoryPressure)?
    private var memory: Level = .normal
    private var thermalObserver: NSObjectProtocol?
    private var publish: ((Level) -> Void)?

    func start(_ changed: @escaping (Level) -> Void) {
        publish = changed
        if memorySource == nil {
            let source = DispatchSource.makeMemoryPressureSource(eventMask: [.normal, .warning, .critical], queue: .main)
            source.setEventHandler { [weak self] in
                Task { @MainActor in self?.readMemory() }
            }
            memorySource = source
            source.resume()
            thermalObserver = NotificationCenter.default.addObserver(
                forName: ProcessInfo.thermalStateDidChangeNotification, object: nil, queue: .main
            ) { [weak self] _ in
                Task { @MainActor in self?.report() }
            }
        }
        report()
    }

    private func readMemory() {
        guard let event = memorySource?.data else { return }
        if event.contains(.critical) { memory = .critical }
        else if event.contains(.warning) { memory = .warning }
        else if event.contains(.normal) { memory = .normal }
        report()
    }

    private func report() {
        let thermal: Level
        switch ProcessInfo.processInfo.thermalState {
        case .nominal: thermal = .normal
        case .fair: thermal = .warning
        case .serious, .critical: thermal = .critical
        @unknown default: thermal = .warning
        }
        publish?(memory.rawValue >= thermal.rawValue ? memory : thermal)
    }
}
