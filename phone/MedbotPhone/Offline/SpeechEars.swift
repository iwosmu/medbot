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
/// (after a silence, or after about a minute): a new one is started a moment
/// later, what was understood before stays in front, and the sound that came
/// in between goes to the new request.
///
/// It tells `failed` in two ways (EarsFailure): it cannot listen at all, or
/// it listened and the recognizer then kept ending its requests for
/// `giveUpS`. The second is not the interview's end (OfflineRoutine).
///
/// No sound is kept: the microphone's buffers go to the recognizer and nowhere else.
///
/// **Not run on a phone**, and on this Mac only as far as `ready()`: how the
/// recognizer ends its requests there, and so every number below, is a guess.
nonisolated final class SpeechEars: FindEars, Sendable {
  private struct State {
    var engine: AVAudioEngine?
    /// One recognizer for a whole listening, held here: its tasks are not known to keep it.
    var recognizer: SFSpeechRecognizer?
    var request: SFSpeechAudioBufferRecognitionRequest?
    var task: SFSpeechRecognitionTask?
    var generation = 0
    var before = ""  // understood in the requests of this listening that have ended
    var now = ""  // understood in the request that runs
    var requestAt = 0.0  // when the request that runs was made (systemUptime)
    var requestHeard = false  // it has understood something
    var failingSince: Double?  // the start of the first of the requests that have ended at once, one after another
    /// The sound that came while no request ran (between two of them), oldest first, for the next one.
    var waiting: [AVAudioPCMBuffer] = []
    var waitingFrames = 0
  }

  /// The pause before a new request, in seconds. With none, a recognizer that ends at once is asked again
  /// as fast as the phone can.
  private static let restartS = 0.3
  /// A request that lived this long, or understood anything, worked.
  private static let workedS = 1.0
  /// Requests that end at once, one after another, for this long: the recognizer is not listening. Under the
  /// interview's wait for an answer (15 s), so the routine knows before it asks whether the person hears.
  private static let giveUpS = 10.0
  /// The most sound kept between two requests, in seconds.
  private static let waitingS = 3.0

  let locale: Locale
  private let queue = DispatchQueue(label: "medbot.phone.ears", qos: .userInitiated)
  private let state = Mutex(State())

  init(locale: Locale = Locale(identifier: "en-US")) { self.locale = locale }

  /// Can this device listen in this language with no network, and may this app? One line says what is missing.
  static func ready(locale: Locale = Locale(identifier: "en-US")) -> (ok: Bool, words: String) {
    guard let recognizer = SFSpeechRecognizer(locale: locale) else { return (false, "no speech recognition for \(locale.identifier) on this device") }
    return ready(recognizer, locale: locale)
  }

  private static func ready(_ recognizer: SFSpeechRecognizer, locale: Locale) -> (ok: Bool, words: String) {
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

  func listen(heard: @escaping @Sendable (String) -> Void, failed: @escaping @Sendable (EarsFailure) -> Void) {
    queue.async { [self] in
      end()
      let generation = state.withLock { state -> Int in
        state.generation += 1
        state.before = ""
        state.now = ""
        state.failingSince = nil
        return state.generation
      }
      guard let recognizer = SFSpeechRecognizer(locale: locale) else {
        failed(.cannotStart("no speech recognition for \(locale.identifier) on this device"))
        return
      }
      let ready = Self.ready(recognizer, locale: locale)
      guard ready.ok else {
        failed(.cannotStart(ready.words))
        return
      }
      do {
        try PhoneSound.setUp()  // the same call the voice makes before it speaks; here for ears used without it
      } catch {
        failed(.cannotStart("the phone's sound could not be set up: \(error.localizedDescription)"))
        return
      }
      let engine = AVAudioEngine()
      let format = engine.inputNode.outputFormat(forBus: 0)
      guard format.sampleRate > 0, format.channelCount > 0 else {
        failed(.cannotStart("this device has no microphone to listen with"))
        return
      }
      let most = Int(format.sampleRate * Self.waitingS)
      // The tap runs on the sound's own thread: it hands each buffer to the request that runs now. Between two
      // requests there is none: the sound is kept, a few seconds of it at most, and the next request gets it
      // first. The first words of an answer may come just then.
      engine.inputNode.installTap(onBus: 0, bufferSize: 2048, format: format) { [weak self] buffer, _ in
        self?.state.withLock { state in
          guard state.generation == generation else { return }
          if let request = state.request {
            request.append(buffer)
          } else if let copy = buffer.copy() as? AVAudioPCMBuffer {  // a copy: the engine may fill this one again
            state.waiting.append(copy)
            state.waitingFrames += Int(copy.frameLength)
            while state.waitingFrames > most, let oldest = state.waiting.first {
              state.waitingFrames -= Int(oldest.frameLength)
              state.waiting.removeFirst()
            }
          }
        }
      }
      engine.prepare()
      do {
        try engine.start()
      } catch {
        engine.inputNode.removeTap(onBus: 0)
        failed(.cannotStart("the microphone could not be started: \(error.localizedDescription)"))
        return
      }
      state.withLock {
        $0.engine = engine
        $0.recognizer = recognizer
      }
      recognize(generation, heard: heard, failed: failed)
    }
  }

  /// One request to the recognizer. When it ends by itself, the next one, after a pause. On the queue.
  private func recognize(_ generation: Int, heard: @escaping @Sendable (String) -> Void, failed: @escaping @Sendable (EarsFailure) -> Void) {
    guard let recognizer = state.withLock({ $0.generation == generation ? $0.recognizer : nil }) else { return }
    let request = SFSpeechAudioBufferRecognitionRequest()
    request.requiresOnDeviceRecognition = true  // never over the network
    request.shouldReportPartialResults = true
    request.addsPunctuation = true
    // The request takes the sound from here on: first what waited for it, in order, then what the tap brings.
    state.withLock { state in
      guard state.generation == generation else { return }
      for buffer in state.waiting { request.append(buffer) }
      state.waiting = []
      state.waitingFrames = 0
      state.request = request
      state.requestAt = ProcessInfo.processInfo.systemUptime
      state.requestHeard = false
    }
    let task = recognizer.recognitionTask(with: request) { [weak self] result, error in
      guard let self else { return }
      let text = result?.bestTranscription.formattedString
      let over = error != nil || result?.isFinal == true
      self.queue.async {
        enum Next { case more, again, giveUp }
        let (all, next) = self.state.withLock { state -> (String?, Next) in
          guard state.generation == generation else { return (nil, .more) }
          if let text {
            state.now = text
            if !text.isEmpty { state.requestHeard = true }
          }
          let all = [state.before, state.now].filter { !$0.isEmpty }.joined(separator: " ")
          guard over else { return (text == nil ? nil : all, .more) }
          state.before = all
          state.now = ""
          state.request = nil
          state.task = nil
          // By time, not by count: a recognizer that ends a request after every sentence is a working one,
          // however often it does that. One whose requests end at once, again and again, is not.
          let ended = ProcessInfo.processInfo.systemUptime
          if state.requestHeard || ended - state.requestAt >= Self.workedS {
            state.failingSince = nil
          } else if state.failingSince == nil {
            state.failingSince = state.requestAt
          }
          let lost = state.failingSince.map { ended - $0 >= Self.giveUpS } ?? false
          return (text == nil ? nil : all, lost ? .giveUp : .again)
        }
        if let all, !all.isEmpty { heard(all) }
        switch next {
        case .more: break
        case .again:
          self.queue.asyncAfter(deadline: .now() + Self.restartS) { self.recognize(generation, heard: heard, failed: failed) }
        case .giveUp:
          self.state.withLock { $0.generation += 1 }
          self.end()
          failed(.stopped("speech recognition keeps stopping"))
        }
      }
    }
    let late = state.withLock { state -> Bool in
      guard state.generation == generation else { return true }
      state.task = task
      return false
    }
    if late { task.cancel() }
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
        state.recognizer = nil
        state.request = nil
        state.task = nil
        state.waiting = []
        state.waitingFrames = 0
      }
      return (state.engine, state.request, state.task)
    }
    engine?.inputNode.removeTap(onBus: 0)
    engine?.stop()
    request?.endAudio()
    task?.cancel()
  }
}
