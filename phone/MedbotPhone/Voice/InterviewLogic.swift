import Foundation

/// The interview without connection (issue #6): when the phone's link to the
/// laptop is lost, or the person presses "Talk to me", the phone asks the
/// fixed questions itself, with no network. This is its logic only: when to
/// speak, when to listen, when to give way, when to stop. The voice, the
/// microphone and the recogniser are outside (OfflineInterview); they tell this
/// what happened, and do what it answers. Foundation only, so the laptop tests
/// it with fakes (phone/Tests/InterviewSample).
///
/// The manner is a rescuer's: one short question at a time, no promise, no
/// diagnosis, no advice. The words are in questions.json, the one list the
/// laptop asks too (src/medbot/voice/questions.json).
nonisolated struct InterviewScript: Equatable, Sendable {
  var questions: [String]
  /// Said first, every time, and never cut short.
  var opening: String
  var closing: String
  /// Said when the link to the medic comes back.
  var back: String

  /// questions.json: {"questions": [...], "without_connection": {"opening", "closing", "back"}}.
  static func load(_ data: Data) -> InterviewScript? {
    guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
      let questions = object["questions"] as? [String], !questions.isEmpty,
      let lines = object["without_connection"] as? [String: Any],
      let opening = lines["opening"] as? String, let closing = lines["closing"] as? String, let back = lines["back"] as? String
    else { return nil }
    return InterviewScript(questions: questions, opening: opening, closing: closing, back: back)
  }
}

/// Every number of the logic. ASSUMED: none was measured with a person.
nonisolated struct InterviewRules: Sendable, Equatable {
  /// After its own voice ends, this long before it listens: it does not hear itself.
  var tailS = 0.6
  /// Listening, and no sound and no words for this long: no answer.
  var answerWaitS = 8.0
  /// The person spoke, then this long quiet: the answer is whole.
  var gapS = 1.5
  /// Sound came but no words yet: wait this much longer for the recogniser.
  var wordsLagS = 1.0
  /// An answer longer than this is taken as it is.
  var answerMaxS = 30.0
  /// Loud this long while it asks: the person speaks over it, and it stops its sentence.
  var bargeS = 0.3
  /// This many questions in a row with no answer: it stops.
  var misses = 3
  /// The whole interview at most.
  var totalS = 600.0
  /// A line not done in (characters / 12 a second + this): taken as said.
  var speakSlackS = 4.0
}

/// Why an interview ended. The robot link maps these to its own words (InterviewEnd.robotReason).
nonisolated enum InterviewEnd: String, Sendable, Equatable {
  /// Every question was asked.
  case done
  /// misses questions in a row with no answer.
  case noAnswer = "no_answer"
  /// totalS is over.
  case timeUp = "time_up"
  /// The link to the laptop came back: "The medic is back."
  case linkBack = "link_back"
  /// Stopped by hand on the phone, or the app stopped.
  case stopped

  /// The cable link's reason (docs/phone-robot-link.md): done, no_answer, operator, unknown.
  var robotReason: String {
    switch self {
    case .done, .timeUp: "done"
    case .noAnswer: "no_answer"
    case .linkBack, .stopped: "operator"
    }
  }
}

nonisolated enum InterviewAction: Equatable, Sendable {
  case say(String)
  case stopSpeaking
  /// Open the microphone to the recogniser (the sound is recorded all the time).
  case listen
  case stopListening
  case ended(InterviewEnd)
}

nonisolated struct InterviewTurn: Equatable, Sendable {
  /// "robot": what the phone's voice said (its text). "scene": the person, as the recogniser wrote it.
  var channel: String
  var started: Double
  var ended: Double
  var text: String
}

nonisolated struct InterviewLogic: Sendable {
  enum Line: Equatable, Sendable { case opening, question(Int), closing, back }

  enum Phase: Equatable, Sendable {
    case idle
    case speaking(Line, since: Double)
    case tail(question: Int, until: Double)
    case listening(question: Int, since: Double)
    case ended(InterviewEnd)
  }

  let script: InterviewScript
  let rules: InterviewRules
  /// false: no recogniser on the phone for the language: sound only, no words.
  let recognises: Bool

  private(set) var phase = Phase.idle
  private(set) var turns: [InterviewTurn] = []
  /// Each question asked, with its answer: nil when none came; "" when the person spoke and no words were written.
  private(set) var asked: [(question: String, answer: String?)] = []
  private(set) var startedAt: Double?
  private(set) var endedAt: Double?
  private var misses = 0
  private var why: InterviewEnd?
  private var loudSince: Double?
  // The answer being heard.
  private var heardAt: Double?
  private var lastSound: Double?
  private var lastWords: Double?
  private var words = ""

  init(script: InterviewScript, rules: InterviewRules = InterviewRules(), recognises: Bool) {
    self.script = script
    self.rules = rules
    self.recognises = recognises
  }

  var isRunning: Bool {
    switch phase {
    case .idle, .ended: false
    default: true
    }
  }

  var end: InterviewEnd? { if case .ended(let why) = phase { why } else { nil } }

  /// Answers with words in them.
  var answers: Int { asked.filter { !($0.answer ?? "").isEmpty }.count }

  // MARK: events

  mutating func start(now: Double) -> [InterviewAction] {
    guard phase == .idle else { return [] }
    startedAt = now
    return say(.opening, script.opening, now: now)
  }

  /// The voice finished its line (or was stopped).
  mutating func finishedSpeaking(now: Double) -> [InterviewAction] {
    guard case .speaking(let line, _) = phase else { return [] }
    closeRobotTurn(now)
    switch line {
    case .opening: return ask(0, now: now)
    case .question(let i):
      phase = .tail(question: i, until: now + rules.tailS)
      return []
    case .closing, .back:
      return finish(now: now)
    }
  }

  /// One level reading from the microphone: is someone speaking? (about 10 to 20 a second)
  mutating func sound(now: Double, loud: Bool) -> [InterviewAction] {
    switch phase {
    case .speaking(.question(let i), let lineSince):
      // The first tailS of a line is the echo of the line before it, not the person.
      guard loud, now - lineSince >= rules.tailS else {
        loudSince = nil
        return []
      }
      let since = loudSince ?? now
      loudSince = since
      guard now - since >= rules.bargeS else { return [] }
      // The person speaks over it: it stops its sentence and listens at once.
      closeRobotTurn(now)
      startListening(i, now: now)
      heardAt = since
      lastSound = now
      return [.stopSpeaking, .listen]
    case .listening:
      if loud {
        heardAt = heardAt ?? now
        lastSound = now
      }
      return []
    default:
      return []
    }
  }

  /// The recogniser's words so far for this answer (partial results are the whole text so far).
  mutating func heard(now: Double, text: String) -> [InterviewAction] {
    guard case .listening = phase else { return [] }
    let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !clean.isEmpty else { return [] }
    heardAt = heardAt ?? now
    lastWords = now
    words = clean
    return []
  }

  mutating func tick(now: Double) -> [InterviewAction] {
    if isRunning, let startedAt, now - startedAt >= rules.totalS, why == nil {
      return wrapUp(.timeUp, now: now)
    }
    switch phase {
    case .speaking(_, let since):
      // A voice that never says it is done must not hold the interview.
      if now - since > speakLimit() { return finishedSpeaking(now: now) }
      return []
    case .tail(let i, let until):
      guard now >= until else { return [] }
      startListening(i, now: now)
      return [.listen]
    case .listening(let i, let since):
      guard let heardAt else {
        guard now - since >= rules.answerWaitS else { return [] }
        asked[i].answer = nil
        misses += 1
        var out: [InterviewAction] = [.stopListening]
        out += misses >= rules.misses ? wrapUp(.noAnswer, now: now) : ask(i + 1, now: now)
        return out
      }
      let last = max(lastSound ?? heardAt, lastWords ?? heardAt)
      let need = rules.gapS + (recognises && words.isEmpty ? rules.wordsLagS : 0)
      guard now - last >= need || now - heardAt >= rules.answerMaxS else { return [] }
      // With a recogniser, sound and no words is noise (or another language: the sound file keeps it).
      if takeAnswer(i, now: now) || !recognises {
        misses = 0
      } else {
        misses += 1
        if misses >= rules.misses { return [.stopListening] + wrapUp(.noAnswer, now: now) }
      }
      return [.stopListening] + ask(i + 1, now: now)
    default:
      return []
    }
  }

  /// The laptop hears the phone again: "The medic is back.", then the end.
  mutating func linkBack(now: Double) -> [InterviewAction] {
    guard isRunning, why != .linkBack else { return [] }
    return wrapUp(.linkBack, now: now)
  }

  /// Stopped by hand: no more words.
  mutating func stop(now: Double) -> [InterviewAction] {
    guard isRunning else { return [] }
    var out = interrupt(now: now)
    why = .stopped
    out += finish(now: now)
    return out
  }

  // MARK: inside

  private func speakLimit() -> Double {
    guard case .speaking(let line, _) = phase else { return 0 }
    let text: String =
      switch line {
      case .opening: script.opening
      case .question(let i): script.questions[i]
      case .closing: script.closing
      case .back: script.back
      }
    return Double(text.count) / 12 + rules.speakSlackS
  }

  private mutating func say(_ line: Line, _ text: String, now: Double) -> [InterviewAction] {
    phase = .speaking(line, since: now)
    loudSince = nil
    turns.append(InterviewTurn(channel: "robot", started: now, ended: now, text: text))
    return [.say(text)]
  }

  private mutating func ask(_ i: Int, now: Double) -> [InterviewAction] {
    guard i < script.questions.count else { return wrapUp(.done, now: now) }
    asked.append((script.questions[i], nil))
    return say(.question(i), script.questions[i], now: now)
  }

  private mutating func startListening(_ i: Int, now: Double) {
    phase = .listening(question: i, since: now)
    heardAt = nil
    lastSound = nil
    lastWords = nil
    words = ""
  }

  private mutating func closeRobotTurn(_ now: Double) {
    if let last = turns.indices.last, turns[last].channel == "robot" { turns[last].ended = max(turns[last].started, now) }
  }

  /// What the person said so far becomes their turn, and the question's answer when it has words
  /// (or when there is no recogniser: then "" means the person spoke). true: it has words.
  @discardableResult
  private mutating func takeAnswer(_ i: Int, now: Double) -> Bool {
    guard let heardAt else { return false }
    let ended = max(lastSound ?? heardAt, lastWords ?? heardAt)
    turns.append(InterviewTurn(channel: "scene", started: heardAt, ended: max(ended, heardAt), text: words))
    if !words.isEmpty || !recognises { asked[i].answer = words }
    self.heardAt = nil
    return !words.isEmpty
  }

  /// Stop what it does now; an answer half heard is kept.
  private mutating func interrupt(now: Double) -> [InterviewAction] {
    switch phase {
    case .speaking:
      closeRobotTurn(now)
      return [.stopSpeaking]
    case .listening(let i, _):
      takeAnswer(i, now: now)
      return [.stopListening]
    default:
      return []
    }
  }

  /// The last line (the closing, or "the medic is back"), then the end.
  private mutating func wrapUp(_ reason: InterviewEnd, now: Double) -> [InterviewAction] {
    var out = interrupt(now: now)
    why = reason
    out += say(reason == .linkBack ? .back : .closing, reason == .linkBack ? script.back : script.closing, now: now)
    return out
  }

  private mutating func finish(now: Double) -> [InterviewAction] {
    let reason = why ?? .stopped
    phase = .ended(reason)
    endedAt = now
    return [.ended(reason)]
  }
}
