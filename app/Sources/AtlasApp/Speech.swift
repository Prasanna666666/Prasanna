import AppKit
import AtlasKit
import AVFoundation
import Foundation
import Speech

/// The real voice input: the system's speech recognizer in its ON-DEVICE mode only (`requiresOnDeviceRecognition`), fed by the microphone. If the system has no on-device model for the owner's language,
/// `availability` says so and the app shows no microphone button; this class never falls back to server recognition.
final class SystemSpeech: VoiceInput {
    private let recognizer = SFSpeechRecognizer(locale: Locale.current)
    private let engine = AVAudioEngine()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var permissionTicket: UUID?
    private var timeout: DispatchWorkItem?
    private var ending = false
    private var completion: ((Result<VoiceTranscript, VoiceFailure>) -> Void)?

    var availability: VoiceAvailability {
        guard let recognizer, recognizer.isAvailable, recognizer.supportsOnDeviceRecognition else { return .unavailable(VoiceMessages.unavailableOnDevice) }
        return .available
    }

    func requestAccess(_ done: @escaping (VoiceAccess) -> Void) {
        let ticket = UUID()
        permissionTicket = ticket
        SFSpeechRecognizer.requestAuthorization { [weak self] speech in
            DispatchQueue.main.async {
                guard let self, self.permissionTicket == ticket else { return }
                guard speech == .authorized else {
                    self.permissionTicket = nil
                    done(speech == .restricted ? .restricted : .denied)
                    return
                }
                AVCaptureDevice.requestAccess(for: .audio) { [weak self] allowed in
                    DispatchQueue.main.async {
                        guard let self, self.permissionTicket == ticket else { return }
                        self.permissionTicket = nil
                        done(allowed ? .granted : .denied)
                    }
                }
            }
        }
    }

    func start(partial: @escaping (String) -> Void, finished: @escaping (Result<VoiceTranscript, VoiceFailure>) -> Void) {
        guard NSApp.isActive, request == nil, let recognizer, recognizer.isAvailable, recognizer.supportsOnDeviceRecognition else { finished(.failure(.unavailable)); return }
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.requiresOnDeviceRecognition = true  // never a server
        request.shouldReportPartialResults = true
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.channelCount > 0, format.sampleRate.isFinite, format.sampleRate > 0 else {
            finished(.failure(.unavailable))
            return
        }
        self.request = request
        completion = finished
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in request.append(buffer) }
        do { engine.prepare(); try engine.start() } catch { teardown(); finished(.failure(.interrupted)); return }
        task = recognizer.recognitionTask(with: request) { [weak self] result, error in
            DispatchQueue.main.async {
                guard let self, self.request === request else { return }
                if let result {
                    let text = result.bestTranscription.formattedString
                    if result.isFinal {
                        self.teardown()
                        let review = VoiceTranscript.needsReview(result.bestTranscription.segments.map { ($0.substring, $0.confidence) })
                        finished(text.isEmpty ? .failure(.noSpeech) : .success(VoiceTranscript(text, needsReview: review)))
                    } else { partial(text) }
                } else if error != nil {
                    self.teardown()
                    finished(.failure(.interrupted))
                }
            }
        }
        scheduleBoundary(for: request, in: 60) { [weak self] in self?.stop() }
    }

    func stop() {
        guard !ending, let request, let finished = completion else { return }
        ending = true
        engine.stop()
        request.endAudio()  // the recognizer then delivers its final transcript
        scheduleBoundary(for: request, in: 5) { [weak self] in
            self?.cancel()
            finished(.failure(.interrupted))
        }
    }

    private func scheduleBoundary(for pending: SFSpeechAudioBufferRecognitionRequest, in seconds: Int, run: @escaping () -> Void) {
        timeout?.cancel()
        let work = DispatchWorkItem { [weak self] in
            guard let self, self.request === pending else { return }
            run()
        }
        timeout = work
        DispatchQueue.main.asyncAfter(deadline: .now() + .seconds(seconds), execute: work)
    }

    func cancel() {
        permissionTicket = nil
        let current = task
        teardown()
        current?.cancel()
    }

    private func teardown() {
        guard request != nil else { return }
        request = nil
        ending = false
        completion = nil
        timeout?.cancel()
        timeout = nil
        engine.stop()
        engine.inputNode.removeTap(onBus: 0)
        task = nil
    }
}
