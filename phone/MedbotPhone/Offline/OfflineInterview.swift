import Foundation

// The interview the phone runs by itself when the link to the laptop is lost
// and the robot has found a person (issue #6, the case with no connection).
//
// With no connection there is no Gradium and no Gemini: the phone hears with
// its own speech recognition, speaks with its own voice, and asks a fixed list
// of questions. This file is the interview's rules only: what is said next,
// when an answer is over, when to give up. It hears and says nothing itself;
// it is told what happened (a line was spoken, this was heard, time passed)
// and answers with what to do. So it uses Foundation only, and the laptop can
// compile it and run it (tests/test_phone_find.py).
//
// The manner is the one the laptop's side has (src/medbot/voice/dialogue.py):
// a rescuer's, short and factual. And only what is true: the robot does not
// know when help comes. It does know that what it wrote down goes out as soon
// as it has a connection again, and it says so. (What the robot does after
// the interview is the watchdog's, onboard/README.md: it waits where it is.)

nonisolated enum OfflineWords {
  static let opening =
    "Hello. I am Cerber, a rescue robot. This is an automatic voice. I have no connection to the rescue team right now, so I am writing down what you tell me, to pass it on to them."
  /// What to ask, from a firefighter (2026-11-29): the SAMPLE interview, then whether the person was alone, and if
  /// not, where the others are, how many, and in what state. Before it, the two that tell whether the person
  /// answers at all and who they are. The words are in src/medbot/voice/questions.json, the one list the laptop
  /// asks too (dialogue.py): the app bundles that file (project.yml). On a Mac (the tests) the file named by
  /// MEDBOT_QUESTIONS is read, else src/medbot/voice/questions.json from the folder it runs in.
  /// Empty when no file could be read: then no interview starts (OfflineWords.ready).
  static var questions: [String] { list.questions }
  static var others: String { list.others }
  /// Only when there are others.
  static var othersMore: String { list.othersMore }

  /// The questions could be read.
  static var ready: Bool { !list.questions.isEmpty }

  /// questions.json: {"questions": [...], "others": "...", "others_more": "..."}.
  static func parse(_ data: Data) -> (questions: [String], others: String, othersMore: String)? {
    guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
      let questions = object["questions"] as? [String], !questions.isEmpty,
      let others = object["others"] as? String, let othersMore = object["others_more"] as? String
    else { return nil }
    return (questions, others, othersMore)
  }

  private static let list: (questions: [String], others: String, othersMore: String) = {
    let places = [
      Bundle.main.url(forResource: "questions", withExtension: "json"),
      ProcessInfo.processInfo.environment["MEDBOT_QUESTIONS"].map { URL(fileURLWithPath: $0) },
      URL(fileURLWithPath: "src/medbot/voice/questions.json"),
    ]
    for case let url? in places {
      if let data = try? Data(contentsOf: url), let read = parse(data) { return read }
    }
    return ([], "", "")
  }()

  // Did the person say that nobody else is there? The same rule, word for word, as the laptop's (`says_alone` in
  // src/medbot/voice/dialogue.py, with ALONE_PHRASES, ALONE_SAYS, ALONE_BESIDE and ALONE_OPEN): the two must agree,
  // and tests/test_phone_find.py runs the same answers through both.

  /// Words that say it only together are made one word first, so that "one", "my" and "me" never count alone.
  static let alonePhrases: [(said: [String], means: String)] = [
    (["no", "one"], "nobody"), (["on", "my", "own"], "alone"), (["by", "myself"], "alone"), (["just", "me"], "alone"), (["only", "me"], "alone"),
  ]
  /// One of these has to be there.
  static let aloneSays: Set<String> = ["no", "nope", "nobody", "noone", "none", "alone"]
  /// And nothing but these beside it.
  static let aloneBeside: Set<String> = ["i", "im", "am", "it", "its", "is", "all", "here", "else", "sir", "maam"]
  /// An answer that ends on one of these is half a sentence: "No, I am".
  static let aloneOpen: Set<String> = ["i", "im", "am", "it", "its", "is", "all"]

  /// Did the person say that nobody else is there? Only a plain no counts: when in doubt, the next question is asked.
  ///
  /// A wrong yes here is the dangerous mistake: the question about the others is then never asked, and "No, a
  /// man is upstairs" begins with no. So an answer is not searched for a no. It counts only when EVERY word of
  /// it is one of a few that can only make up "nobody else is here", and one of them says it. One other word
  /// (a man, upstairs, not, idea, knows, we) and it does not; nor does an empty answer, or one that stops in
  /// the middle of a sentence.
  static func saysAlone(_ answer: String) -> Bool {
    // Small letters; an apostrophe goes ("I'm" is "im"); whatever else is not a letter or a digit parts two words.
    let letters = answer.lowercased().filter { $0 != "'" && $0 != "\u{2019}" }.map { $0.isLetter || $0.isNumber ? $0 : " " }
    let heard = String(letters).split(separator: " ").map(String.init)
    var words: [String] = []
    var at = 0
    while at < heard.count {
      if let phrase = alonePhrases.first(where: { heard[at...].starts(with: $0.said) }) {
        words.append(phrase.means)
        at += phrase.said.count
      } else {
        words.append(heard[at])
        at += 1
      }
    }
    guard let last = words.last, !aloneOpen.contains(last) else { return false }
    return words.allSatisfy { aloneSays.contains($0) || aloneBeside.contains($0) } && words.contains(where: aloneSays.contains)
  }
  /// Ends a line that was cut off while it was spoken, in the turns: the laptop's mark (CUT in src/medbot/voice/robot.py).
  static let cut = "…"
  static let got = ["Okay.", "Got it.", "Understood."]
  static let nudge = "I am still here. Can you hear me? Say something if you can."
  /// The link to the laptop is back while the phone asks: the medic takes over. No promise of who hears what.
  static let back = "The connection to the rescue team is back."
  static func closing(placeKnown: Bool) -> String {
    // The robot does not walk back after the interview (the watchdog since 2026-11-29): it waits where it is.
    "Okay. I have that. I will pass on what you told me" + (placeKnown ? " and where I found you" : "") + " as soon as I have a connection."
  }
  static func noAnswer(placeKnown: Bool) -> String {
    "I did not hear an answer. I will tell the rescue team" + (placeKnown ? " where I found you" : " that I found you") + " as soon as I have a connection."
  }
}

/// Why an interview ended. The raw values are the robot link's words (docs/phone-robot-link.md).
nonisolated enum EndReason: String, Sendable, Equatable {
  case unknown
  case done
  case noAnswer = "no_answer"
  case personLeft = "person_left"
  case byOperator = "operator"
  case error
}

/// One thing somebody said. The channels are the laptop's: "robot" is the phone's own voice, "scene" the person.
nonisolated struct InterviewTurn: Sendable, Equatable, Codable {
  var channel: String
  var text: String
  /// The phone's clock, seconds since 1970.
  var started: Double
  var ended: Double
}

nonisolated struct OfflineInterview: Sendable {
  enum Action: Sendable, Equatable {
    /// Speak this line, and tell `spoken` when the voice has finished it.
    case say(String)
    /// Listen to the person, and tell `heard` what has been understood of this answer so far.
    case listen
    case stopListening
    case picture
    /// The interview is over. Nothing follows.
    case finish(EndReason)
  }

  enum Phase: Sendable, Equatable {
    case idle, speaking, listening
    case ended(EndReason)
  }

  /// The interview's times. The defaults are the app's; the bench runs it faster.
  struct Timing: Sendable {
    /// An answer is over when nothing new was understood for this long.
    var answerGapS = 2.0
    /// However it goes on, an answer is taken after this long: the robot has to leave.
    var longestAnswerS = 45.0
    /// No word for this long after a question: it is asked whether the person hears.
    var answerWaitS = 15.0
    /// That many times; then the interview ends with "no answer".
    var nudges = 2
    /// Under the watchdog's own limit for a hold (600 s): after this, the next line is the last, whether the
    /// person answers or is silent. Ten questions at about half a minute each fit.
    var longestS = 420.0
    /// A voice that never says it has finished a line is broken.
    var longestLineS = 60.0
    var mostPictures = 6

    init() {}
  }

  let timing: Timing
  let placeKnown: Bool
  private(set) var phase: Phase = .idle
  private(set) var turns: [InterviewTurn] = []
  private(set) var startedAt: Double?
  private(set) var endedAt: Double?
  private(set) var pictures = 0

  private var question = 0
  private var line = ""
  private var lineAt = 0.0
  private var lastLine: EndReason?  // set while the last line is spoken: why the interview ends after it
  private var listenAt = 0.0
  private var heardText = ""
  private var heardFirstAt = 0.0
  private var heardChangedAt = 0.0
  private var unanswered = 0
  private var nudged = false

  init(placeKnown: Bool, timing: Timing = Timing()) {
    self.placeKnown = placeKnown
    self.timing = timing
  }

  var running: Bool { phase == .speaking || phase == .listening }

  /// The question the person is being asked now, for the screen.
  var asking: String? { running && lastLine == nil ? OfflineWords.questions[min(question, OfflineWords.questions.count - 1)] : nil }

  private mutating func say(_ text: String, now: Double) -> Action {
    line = text
    lineAt = now
    phase = .speaking
    return .say(text)
  }

  private mutating func picture() -> [Action] {
    guard pictures < timing.mostPictures else { return [] }
    pictures += 1
    return [.picture]
  }

  /// A turn, with times the laptop takes: it refuses a record that ends before it starts, and the caller's clock
  /// may be the wall clock, which can be set back in the middle of an interview.
  private mutating func turn(_ channel: String, _ text: String, from started: Double, to ended: Double) {
    turns.append(InterviewTurn(channel: channel, text: text, started: started, ended: max(started, ended)))
  }

  private mutating func end(_ reason: EndReason, now: Double) -> [Action] {
    phase = .ended(reason)
    endedAt = max(now, startedAt ?? now)  // never before it started, whatever the clock did
    return [.finish(reason)]
  }

  private func outOfTime(_ now: Double) -> Bool { now - (startedAt ?? now) >= timing.longestS }

  mutating func start(now: Double) -> [Action] {
    guard phase == .idle, OfflineWords.ready else { return [] }
    startedAt = now
    return picture() + [say("\(OfflineWords.opening) \(OfflineWords.questions[0])", now: now)]
  }

  /// The voice has finished the line.
  mutating func spoken(now: Double) -> [Action] {
    guard phase == .speaking else { return [] }
    turn("robot", line, from: lineAt, to: now)
    if let reason = lastLine { return end(reason, now: now) }
    phase = .listening
    listenAt = now
    heardText = ""
    return picture() + [.listen]
  }

  /// Everything understood of this answer so far. The recognizer says it again and again as it grows and changes.
  mutating func heard(_ text: String, now: Double) {
    guard phase == .listening else { return }
    let words = text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
    guard !words.isEmpty, words != heardText else { return }
    if heardText.isEmpty { heardFirstAt = now }
    heardText = words
    heardChangedAt = now
  }

  /// Time has passed. Call it a few times a second.
  mutating func tick(now: Double) -> [Action] {
    switch phase {
    case .speaking:
      guard now - lineAt > timing.longestLineS else { return [] }
      turn("robot", line + OfflineWords.cut, from: lineAt, to: now)  // how much of it was said is not known
      return [.stopListening] + end(.error, now: now)
    case .listening:
      if !heardText.isEmpty {
        guard now - heardChangedAt >= timing.answerGapS || now - heardFirstAt >= timing.longestAnswerS else { return [] }
        turn("scene", heardText, from: heardFirstAt, to: heardChangedAt)
        unanswered = 0
        // An answer to "can you hear me?" after a silence is not the answer to the question that met the silence.
        if !(nudged && question > 0) {
          let asked = OfflineWords.questions[min(question, OfflineWords.questions.count - 1)]
          question += 1
          // Nobody else is there: nothing to ask about them.
          if asked == OfflineWords.others, question < OfflineWords.questions.count, OfflineWords.questions[question] == OfflineWords.othersMore,
            OfflineWords.saysAlone(heardText)
          {
            question += 1
          }
        }
        nudged = false
        if question >= OfflineWords.questions.count || outOfTime(now) {
          lastLine = .done
          return [.stopListening, say(OfflineWords.closing(placeKnown: placeKnown), now: now)]
        }
        let got = OfflineWords.got[(turns.count / 2) % OfflineWords.got.count]
        return [.stopListening, say("\(got) \(OfflineWords.questions[question])", now: now)]
      }
      guard now - listenAt >= timing.answerWaitS else { return [] }
      if outOfTime(now), turns.contains(where: { $0.channel == "scene" }) {
        // Out of time in a silence, after answers: no more "can you hear me?". The robot has to leave, and says
        // what it does with what it was told.
        lastLine = .done
        return [.stopListening, say(OfflineWords.closing(placeKnown: placeKnown), now: now)]
      }
      if unanswered >= timing.nudges || outOfTime(now) {
        lastLine = .noAnswer
        return [.stopListening, say(OfflineWords.noAnswer(placeKnown: placeKnown), now: now)]
      }
      unanswered += 1
      nudged = true
      return [.stopListening, say(OfflineWords.nudge, now: now)]
    case .idle, .ended:
      return []
    }
  }

  /// The link to the laptop came back: one last line (OfflineWords.back), then the end (reason: operator).
  /// What was heard of an answer so far is kept, and so is a line this one cuts off, marked as cut (as in `stop`).
  /// Once only, and only while it runs: a second call, or one during the last line, does nothing.
  mutating func linkBack(now: Double) -> [Action] {
    guard running, lastLine == nil else { return [] }
    if phase == .listening, !heardText.isEmpty {
      turn("scene", heardText, from: heardFirstAt, to: heardChangedAt)
    } else if phase == .speaking {
      turn("robot", line + OfflineWords.cut, from: lineAt, to: now)
    }
    lastLine = .byOperator
    return [.stopListening, say(OfflineWords.back, now: now)]
  }

  /// Ended from outside: the operator, the person gone, or the phone's ears or voice failing. What was being
  /// said or heard at that moment is kept: an answer as far as it was understood, and a line that was cut off
  /// with the laptop's mark for one. The phone does not know how far the voice got, so the line is as written.
  mutating func stop(_ reason: EndReason, now: Double) -> [Action] {
    guard running else { return [] }
    if phase == .listening, !heardText.isEmpty {
      turn("scene", heardText, from: heardFirstAt, to: heardChangedAt)
    } else if phase == .speaking {
      turn("robot", line + OfflineWords.cut, from: lineAt, to: now)
    }
    return [.stopListening] + end(reason, now: now)
  }
}

/// When the phone starts an interview by itself.
nonisolated enum OfflineStart {
  enum Rule: String, Sendable {
    /// Only when the phone sees a person ahead.
    case personSeen
    /// At every lost link: for the bench, and for a phone with no way to see a person.
    case everyLoss
    /// Never by itself: a person starts it.
    case byHand
  }

  /// A robot's answer older than this says nothing about the robot now.
  static let answerFreshS = 1.5

  /// The link to the laptop is lost, the robot has stopped, and it walks back after the watchdog's pause
  /// (--pause-ms) unless an interview runs (the robot link's answer: state "back", leg 0). That is the moment.
  /// The watchdog says "back" only for a link lost while the robot walked: with the robot already standing
  /// when the link goes, its answer stays "drive", and no interview starts by this rule.
  static func stands(_ answer: PhoneLinkWire.Answer) -> Bool { answer.watchdogHears && answer.state == "back" && answer.leg == 0 }

  /// The robot's last answer and its age, what the phone sees ahead, and whether this lost link has had its
  /// interview already (one for each loss: after it the robot walks back, and must not be held again).
  static func now(answer: PhoneLinkWire.Answer?, answerAgeS: Double?, person: Bool?, hadOne: Bool, rule: Rule) -> Bool {
    guard rule != .byHand, !hadOne, let answer, let answerAgeS, answerAgeS <= answerFreshS, stands(answer) else { return false }
    return rule == .everyLoss || person == true
  }

  /// The lost link is over when the operator drives again: the next loss may have an interview of its own,
  /// and an interview this rule started for this one is ended, as when the laptop's answers come back
  /// (OfflineRoutine.look, OfflineInterview.linkBack).
  static func lossIsOver(answer: PhoneLinkWire.Answer?) -> Bool {
    guard let answer else { return false }
    return answer.watchdogHears && answer.state == "drive"
  }
}
