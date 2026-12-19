import AtlasKit
import AVFoundation
import Foundation

/// The Mac's own speech synthesizer: voices installed on this Mac, no network.
final class SystemSpeaker: NSObject, Speaker, AVSpeechSynthesizerDelegate {
    private let synthesizer = AVSpeechSynthesizer()
    private var done: ((Bool) -> Void)?
    private var activeUtterance: AVSpeechUtterance?

    override init() { super.init(); synthesizer.delegate = self }

    var isSpeaking: Bool { synthesizer.isSpeaking }

    func speak(_ text: String, finished: @escaping (Bool) -> Void) {
        done = finished
        let utterance = AVSpeechUtterance(string: text)
        utterance.voice = AVSpeechSynthesisVoice(language: Locale.current.identifier.replacingOccurrences(of: "_", with: "-"))
        activeUtterance = utterance
        synthesizer.speak(utterance)
    }

    func stop() {
        activeUtterance = nil
        done = nil
        synthesizer.stopSpeaking(at: .immediate)
    }

    private func settle(_ utterance: AVSpeechUtterance, completed: Bool) {
        DispatchQueue.main.async {
            guard self.activeUtterance === utterance else { return }
            self.activeUtterance = nil
            let completion = self.done
            self.done = nil
            completion?(completed)
        }
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) { settle(utterance, completed: true) }
    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didCancel utterance: AVSpeechUtterance) { settle(utterance, completed: false) }
}
