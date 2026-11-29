import AVFoundation
import Observation
import Speech

/// The interview without connection on the phone (issue #6): the voice, the
/// microphone, the speech recogniser and the recording around InterviewLogic,
/// which decides. No network: AVSpeechSynthesizer speaks, SFSpeechRecognizer
/// writes down with requiresOnDeviceRecognition, and the sound is recorded
/// all the time as AAC mono in an .m4a. With no speech model on the phone for
/// the language, or no permission for it, it records the sound only and says
/// so in the file. The interview and its sound are saved in
/// Documents/Interviews (InterviewStore) and stay there until deleted.
@Observable
final class OfflineInterview {
  struct Status: Equatable {
    var running = false
    /// What the voice says now, or said last.
    var line = ""
    var asked = 0
    var questions = 0
    var answers = 0
    var recognises = false
    var listening = false
    /// Why it could not start, or what went wrong with the recording.
    var problem: String?
  }

  private(set) var status = Status()
  let script: InterviewScript
  let store: InterviewStore
  /// The questions' language.
  static let language = "en-US"
  /// Louder than this (dBFS, the loudest 0.1 s) while it listens: someone speaks. ASSUMED, not measured.
  static let loudDB: Float = -38
  /// While its own voice speaks, the person must be louder than this to speak over it: the voice's
  /// own sound comes back in the microphone even with the echo canceller. ASSUMED, not measured.
  static let bargeDB: Float = -24

  private var logic: InterviewLogic?
  private var id = ""
  private let engine = AVAudioEngine()
  private let synth = AVSpeechSynthesizer()
  private let voice = VoiceDone()
  private var current: AVSpeechUtterance?
  private let tap = InterviewTap()
  private var recognizer: SFSpeechRecognizer?
  private var request: SFSpeechAudioBufferRecognitionRequest?
  private var task: SFSpeechRecognitionTask?
  /// Goes up at each listen and stop: words of an answer already taken are not used.
  private var generation = 0
  private var ticker: Task<Void, Never>?
  private var audioStart: Double?
  private var onEnd: ((InterviewStore.Info?, InterviewEnd) -> Void)?
  private var interruption: NSObjectProtocol?

  init(script: InterviewScript, store: InterviewStore) {
    self.script = script
    self.store = store
    synth.delegate = voice
    voice.done = { [weak self] utterance in
      Task { @MainActor in self?.spoke(utterance) }
    }
    status.questions = script.questions.count
  }

  /// Asks for the microphone and the recogniser, ahead of need: when the switch is turned on, and at Talk to me.
  nonisolated static func askPermissions() async -> (microphone: Bool, speech: Bool) {
    let microphone = await AVAudioApplication.requestRecordPermission()
    let speech = await withCheckedContinuation { (done: CheckedContinuation<Bool, Never>) in
      SFSpeechRecognizer.requestAuthorization { done.resume(returning: $0 == .authorized) }
    }
    return (microphone, speech)
  }

  /// Can it write the words down on this phone, with no network?
  static var recognisesOnDevice: Bool {
    guard SFSpeechRecognizer.authorizationStatus() == .authorized,
      let recognizer = SFSpeechRecognizer(locale: Locale(identifier: language))
    else { return false }
    return recognizer.supportsOnDeviceRecognition && recognizer.isAvailable
  }

  /// Starts the interview, unless one runs. onEnd: when it is over and saved (nil: not saved).
  func start(onEnd: @escaping (InterviewStore.Info?, InterviewEnd) -> Void) {
    guard logic == nil else { return }
    status.problem = nil
    guard AVAudioApplication.shared.recordPermission == .granted else {
      status.problem = "The app may not use the microphone. Allow it in Settings > Apps > Medbot Phone > Microphone."
      return
    }
    let session = AVAudioSession.sharedInstance()
    do {
      // voiceChat: the echo canceller, so the microphone hears the person more than the phone's own voice.
      try session.setCategory(.playAndRecord, mode: .voiceChat, options: [.defaultToSpeaker, .duckOthers])
      try session.setActive(true)
    } catch {
      status.problem = "The phone's sound could not start: \(error.localizedDescription)"
      return
    }
    let recognises = Self.recognisesOnDevice
    recognizer = recognises ? SFSpeechRecognizer(locale: Locale(identifier: Self.language)) : nil
    id = InterviewStore.newID(at: Date())
    audioStart = nil
    do {
      try store.prepare()
      let input = engine.inputNode
      let format = input.outputFormat(forBus: 0)
      guard format.sampleRate > 0, format.channelCount > 0,
        let mono = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: format.sampleRate, channels: 1, interleaved: false)
      else { throw Problem.noInput }
      let settings: [String: Any] = [
        AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: format.sampleRate, AVNumberOfChannelsKey: 1, AVEncoderBitRateKey: 32_000,
      ]
      let file = try AVAudioFile(forWriting: store.audio(id), settings: settings, commonFormat: .pcmFormatFloat32, interleaved: false)
      tap.begin(file: file, mono: mono)
      Self.install(tap, on: input, format: format)
      engine.prepare()
      try engine.start()
      audioStart = Date().timeIntervalSince1970
    } catch {
      engine.inputNode.removeTap(onBus: 0)
      _ = tap.end()
      try? FileManager.default.removeItem(at: store.audio(id))
      try? session.setActive(false, options: .notifyOthersOnDeactivation)
      status.problem = "The microphone could not start: \(error.localizedDescription)"
      return
    }
    self.onEnd = onEnd
    interruption = NotificationCenter.default.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: .main) {
      [weak self] note in
      // A phone call takes the sound: the interview stops and is saved as it is.
      guard (note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt) == AVAudioSession.InterruptionType.began.rawValue else { return }
      Task { @MainActor in self?.stop() }
    }
    logic = InterviewLogic(script: script, recognises: recognises)
    status = Status(running: true, questions: script.questions.count, recognises: recognises)
    step { $0.start(now: $1) }
    ticker = Task { [weak self] in
      while !Task.isCancelled {
        try? await Task.sleep(for: .milliseconds(100))
        guard let self else { return }
        self.tick()
      }
    }
  }

  /// Stopped by hand: no more words; saved as it is.
  func stop() { step { $0.stop(now: $1) } }

  /// The laptop hears the phone again: "The medic is back.", then the end.
  func linkBack() { step { $0.linkBack(now: $1) } }

  // MARK: inside

  private enum Problem: LocalizedError {
    case noInput
    var errorDescription: String? { "no microphone input" }
  }

  private func step(_ change: (inout InterviewLogic, Double) -> [InterviewAction]) {
    guard var logic else { return }
    let actions = change(&logic, Date().timeIntervalSince1970)
    self.logic = logic
    apply(actions)
  }

  private func tick() {
    let peak = tap.takePeak()
    let speaking = current != nil
    step { logic, now in
      logic.sound(now: now, loud: peak > (speaking ? Self.bargeDB : Self.loudDB)) + logic.tick(now: now)
    }
  }

  private func apply(_ actions: [InterviewAction]) {
    for action in actions {
      switch action {
      case .say(let text):
        let utterance = AVSpeechUtterance(string: text)
        utterance.voice = AVSpeechSynthesisVoice(language: Self.language)
        utterance.rate = AVSpeechUtteranceDefaultSpeechRate * 0.9  // slow and clear: about 12 characters a second
        current = utterance
        synth.speak(utterance)
        status.line = text
      case .stopSpeaking:
        current = nil
        synth.stopSpeaking(at: .immediate)
      case .listen:
        listen()
      case .stopListening:
        stopListening()
      case .ended(let why):
        finish(why)
      }
    }
    if let logic {
      status.asked = logic.asked.count
      status.answers = logic.answers
    }
  }

  /// The voice finished a line. Only the line it says now counts: a line stopped before is late news.
  private func spoke(_ utterance: ObjectIdentifier) {
    guard let current, ObjectIdentifier(current) == utterance else { return }
    self.current = nil
    step { $0.finishedSpeaking(now: $1) }
  }

  private func listen() {
    generation += 1
    status.listening = true
    guard let recognizer else { return }
    let request = SFSpeechAudioBufferRecognitionRequest()
    request.requiresOnDeviceRecognition = true  // no network, ever
    request.shouldReportPartialResults = true
    request.addsPunctuation = true
    let generation = generation
    task = Self.recognise(recognizer, request) { [weak self] words in
      Task { @MainActor in
        guard let self, self.generation == generation else { return }
        self.step { $0.heard(now: $1, text: words) }
      }
    }
    self.request = request
    tap.listen(request)
  }

  private func stopListening() {
    generation += 1
    status.listening = false
    tap.listen(nil)
    request?.endAudio()
    task?.cancel()
    task = nil
    request = nil
  }

  private func finish(_ why: InterviewEnd) {
    ticker?.cancel()
    ticker = nil
    stopListening()
    current = nil
    synth.stopSpeaking(at: .immediate)
    engine.inputNode.removeTap(onBus: 0)
    engine.stop()
    let writeProblem = tap.end()
    if let interruption { NotificationCenter.default.removeObserver(interruption) }
    interruption = nil
    try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    var info: InterviewStore.Info?
    if let logic {
      let sound = FileManager.default.fileExists(atPath: store.audio(id).path) ? audioStart : nil
      if sound != nil {
        try? FileManager.default.setAttributes([.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication], ofItemAtPath: store.audio(id).path)
      }
      let data = InterviewFile.make(
        id: id, logic: logic, language: Self.language, recognisedOnDevice: recognizer != nil, audioStart: sound)
      do {
        try store.save(data, id: id)
        info = store.list().first { $0.id == id }
      } catch {
        status.problem = "The interview could not be saved: \(error.localizedDescription)"
      }
    }
    if let writeProblem { status.problem = "The recording stopped early: \(writeProblem)" }
    logic = nil
    status.running = false
    status.listening = false
    let done = onEnd
    onEnd = nil
    done?(info, why)
  }

  /// The tap's block runs on the audio thread: made here, outside the main actor.
  nonisolated private static func install(_ tap: InterviewTap, on input: AVAudioInputNode, format: AVAudioFormat) {
    input.installTap(onBus: 0, bufferSize: 2048, format: format) { buffer, _ in tap.take(buffer) }
  }

  nonisolated private static func recognise(
    _ recognizer: SFSpeechRecognizer, _ request: SFSpeechAudioBufferRecognitionRequest, words: @escaping @Sendable (String) -> Void
  ) -> SFSpeechRecognitionTask {
    recognizer.recognitionTask(with: request) { result, _ in
      if let result { words(result.bestTranscription.formattedString) }
    }
  }
}

extension InterviewScript {
  /// questions.json in the app (phone/project.yml takes it from src/medbot/voice/).
  static var bundled: InterviewScript? {
    Bundle.main.url(forResource: "questions", withExtension: "json").flatMap { try? Data(contentsOf: $0) }.flatMap(load)
  }
}

/// The synthesizer's delegate: says which line ended (finished or stopped).
nonisolated private final class VoiceDone: NSObject, AVSpeechSynthesizerDelegate, @unchecked Sendable {
  var done: (@Sendable (ObjectIdentifier) -> Void)?

  func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
    done?(ObjectIdentifier(utterance))
  }

  func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didCancel utterance: AVSpeechUtterance) {
    done?(ObjectIdentifier(utterance))
  }
}

/// What the microphone's tap does on the audio thread: the loudest level, the
/// recording (channel 0, as AAC mono), and the recogniser's feed while it listens.
nonisolated final class InterviewTap: @unchecked Sendable {
  private let lock = NSLock()
  private var file: AVAudioFile?
  private var mono: AVAudioFormat?
  private var request: SFSpeechAudioBufferRecognitionRequest?
  private var peak: Float = -160
  private var problem: String?

  func begin(file: AVAudioFile, mono: AVAudioFormat) {
    lock.withLock {
      self.file = file
      self.mono = mono
      peak = -160
      problem = nil
    }
  }

  func listen(_ request: SFSpeechAudioBufferRecognitionRequest?) {
    lock.withLock { self.request = request }
  }

  /// The loudest 0.1 s since the last call, in dBFS.
  func takePeak() -> Float {
    lock.withLock {
      defer { peak = -160 }
      return peak
    }
  }

  /// Closes the recording. Returns what went wrong with it, if anything.
  func end() -> String? {
    lock.withLock {
      file = nil  // AVAudioFile writes its end when it goes
      request = nil
      return problem
    }
  }

  func take(_ buffer: AVAudioPCMBuffer) {
    guard let channels = buffer.floatChannelData, buffer.frameLength > 0 else { return }
    let n = Int(buffer.frameLength)
    let samples = channels[0]
    // The level of each 0.1 s piece; the loudest counts.
    let piece = max(1, Int(buffer.format.sampleRate / 10))
    var loudest: Float = -160
    var start = 0
    while start < n {
      let end = min(n, start + piece)
      var sum: Float = 0
      for i in start..<end { sum += samples[i] * samples[i] }
      loudest = max(loudest, 10 * log10(max(sum / Float(end - start), 1e-16)))
      start = end
    }
    lock.withLock {
      peak = max(peak, loudest)
      if let file, let mono, let copy = AVAudioPCMBuffer(pcmFormat: mono, frameCapacity: buffer.frameLength), let out = copy.floatChannelData {
        copy.frameLength = buffer.frameLength
        out[0].update(from: samples, count: n)
        do {
          try file.write(from: copy)
        } catch {
          problem = error.localizedDescription
          self.file = nil
        }
      }
      request?.append(buffer)
    }
  }
}
