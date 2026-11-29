@preconcurrency import AVFoundation
import Foundation
@preconcurrency import Speech
import Synchronization

/// The phone's ears for the interview with no connection: Apple's speech
/// recognition, **on the device only**. A request that would send sound over
/// the network is never made: with no model for the language on the device,
/// listening fails and says so.
///
/// It tells `heard` everything understood since listen() was called, again
/// each time it grows or changes. The recognizer ends a request by itself
/// (after a silence, or after about a minute): a new one is started, and what
/// was understood before stays in front.
///
/// No sound is kept: the microphone's buffers go to the recognizer and nowhere else.
nonisolated final class SpeechEars: FindEars, Sendable {
  private struct State {
    var engine: AVAudioEngine?
    var request: SFSpeechAudioBufferRecognitionRequest?
    var task: SFSpeechRecognitionTask?
    var generation = 0
    var before = ""  // understood in the requests of this listening that have ended
    var now = ""  // understood in the request that runs
    var restarts = 0
  }

  /// A recognizer that keeps ending at once is not listening: give up after this many new requests in one listening.
  private static let mostRestarts = 20

  let locale: Locale
  private let queue = DispatchQueue(label: "medbot.phone.ears", qos: .userInitiated)
  private let state = Mutex(State())

  init(locale: Locale = Locale(identifier: "en-US")) { self.locale = locale }

  /// Can this device listen in this language with no network, and may this app? One line says what is missing.
  static func ready(locale: Locale = Locale(identifier: "en-US")) -> (ok: Bool, words: String) {
    guard let recognizer = SFSpeechRecognizer(locale: locale) else { return (false, "no speech recognition for \(locale.identifier) on this device") }
    guard recognizer.supportsOnDeviceRecognition else {
      return (false, "speech recognition for \(locale.identifier) needs the network on this device: its model is not installed")
    }
    switch SFSpeechRecognizer.authorizationStatus() {
    case .authorized: break
    case .notDetermined: return (false, "speech recognition has not been allowed yet")
    default: return (false, "speech recognition is not allowed for this app (Settings)")
    }
    switch AVCaptureDevice.authorizationStatus(for: .audio) {
    case .authorized: break
    case .notDetermined: return (false, "the microphone has not been allowed yet")
    default: return (false, "the microphone is not allowed for this app (Settings)")
    }
    guard recognizer.isAvailable else { return (false, "speech recognition is not available right now") }
    return (true, "listens on this device, in \(locale.identifier)")
  }

  /// Ask for the microphone and for speech recognition. Do it while a person is at the phone, not when the link is lost.
  static func ask(_ done: @escaping @Sendable (Bool) -> Void) {
    SFSpeechRecognizer.requestAuthorization { speech in
      AVCaptureDevice.requestAccess(for: .audio) { microphone in done(speech == .authorized && microphone) }
    }
  }

  func listen(heard: @escaping @Sendable (String) -> Void, failed: @escaping @Sendable (String) -> Void) {
    queue.async { [self] in
      end()
      let generation = state.withLock { state -> Int in
        state.generation += 1
        state.before = ""
        state.now = ""
        state.restarts = 0
        return state.generation
      }
      let ready = Self.ready(locale: locale)
      guard ready.ok else {
        failed(ready.words)
        return
      }
      #if os(iOS)
        do {
          // Record and play, through the loudspeaker: the voice must not come out of the earpiece.
          let session = AVAudioSession.sharedInstance()
          try session.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker])
          try session.setActive(true)
        } catch {
          failed("the phone's sound could not be set up: \(error.localizedDescription)")
          return
        }
      #endif
      let engine = AVAudioEngine()
      let format = engine.inputNode.outputFormat(forBus: 0)
      guard format.sampleRate > 0, format.channelCount > 0 else {
        failed("this device has no microphone to listen with")
        return
      }
      // The tap runs on the sound's own thread: it hands each buffer to the request that runs now.
      engine.inputNode.installTap(onBus: 0, bufferSize: 2048, format: format) { [weak self] buffer, _ in
        self?.state.withLock { $0.request?.append(buffer) }
      }
      engine.prepare()
      do {
        try engine.start()
      } catch {
        engine.inputNode.removeTap(onBus: 0)
        failed("the microphone could not be started: \(error.localizedDescription)")
        return
      }
      state.withLock { $0.engine = engine }
      recognize(generation, heard: heard, failed: failed)
    }
  }

  /// One request to the recognizer. When it ends by itself, the next one.
  private func recognize(_ generation: Int, heard: @escaping @Sendable (String) -> Void, failed: @escaping @Sendable (String) -> Void) {
    guard let recognizer = SFSpeechRecognizer(locale: locale), recognizer.supportsOnDeviceRecognition else {
      failed("speech recognition for \(locale.identifier) is not on this device")
      return
    }
    let request = SFSpeechAudioBufferRecognitionRequest()
    request.requiresOnDeviceRecognition = true  // never over the network
    request.shouldReportPartialResults = true
    request.addsPunctuation = true
    let task = recognizer.recognitionTask(with: request) { [weak self] result, error in
      guard let self else { return }
      let text = result?.bestTranscription.formattedString
      let over = error != nil || result?.isFinal == true
      self.queue.async {
        let (all, again) = self.state.withLock { state -> (String?, Bool) in
          guard state.generation == generation else { return (nil, false) }
          if let text { state.now = text }
          let all = [state.before, state.now].filter { !$0.isEmpty }.joined(separator: " ")
          guard over else { return (text == nil ? nil : all, false) }
          state.before = all
          state.now = ""
          state.request = nil
          state.task = nil
          state.restarts += 1
          return (text == nil ? nil : all, state.restarts <= Self.mostRestarts)
        }
        if let all, !all.isEmpty { heard(all) }
        guard over, self.state.withLock({ $0.generation == generation }) else { return }
        if again {
          self.recognize(generation, heard: heard, failed: failed)
        } else {
          failed("speech recognition keeps stopping")
        }
      }
    }
    state.withLock { state in
      guard state.generation == generation else {
        task.cancel()
        return
      }
      state.request = request
      state.task = task
    }
  }

  func stop() {
    queue.async { [self] in
      state.withLock { $0.generation += 1 }
      end()
    }
  }

  private func end() {
    let (engine, request, task) = state.withLock { state -> (AVAudioEngine?, SFSpeechAudioBufferRecognitionRequest?, SFSpeechRecognitionTask?) in
      defer {
        state.engine = nil
        state.request = nil
        state.task = nil
      }
      return (state.engine, state.request, state.task)
    }
    engine?.inputNode.removeTap(onBus: 0)
    engine?.stop()
    request?.endAudio()
    task?.cancel()
  }
}
