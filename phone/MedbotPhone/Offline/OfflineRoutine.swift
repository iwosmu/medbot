import Foundation
import Synchronization

/// The phone's voice: says a line aloud. `done(true)` when it was said in whole.
nonisolated protocol FindVoice: Sendable {
  func say(_ text: String, done: @escaping @Sendable (Bool) -> Void)
  func stop()
}

/// The phone's ears: turns the person's speech into text, on the phone.
/// `heard`: everything understood since listen() was called, again each time it grows or changes.
nonisolated protocol FindEars: Sendable {
  func listen(heard: @escaping @Sendable (String) -> Void, failed: @escaping @Sendable (String) -> Void)
  func stop()
}

/// The phone's eyes: a picture of what the camera sees now, where the phone is, and whether a person is ahead.
nonisolated protocol FindEyes: Sendable {
  /// A JPEG, or nil when there is no picture now.
  func picture() -> Data?
  func place() -> FindPlace?
  /// nil: not known.
  func person() -> Bool?
}

/// What the phone does by itself when the link to the laptop is lost and the
/// robot stands (docs/phone-robot-link.md): it tells the robot "an interview
/// runs", so the robot stays; it takes pictures, notes where it is, asks the
/// questions aloud and writes the answers down (OfflineInterview holds the
/// rules); it tells the robot "ended", so the robot walks back to where the
/// link worked; and it keeps the find on the phone until the laptop has it.
///
/// The link itself is the app's own (Net/PhoneLinkServer.swift). This class
/// is given two small things from it: `tell`, which sets what the link says
/// about the interview (AppModel.interviewNow.set), and `robot`, the robot's
/// newest answer with its age. "Running" is told before anything is said or
/// heard, and the link's heartbeat does not wait for the voice or the ears.
nonisolated final class OfflineRoutine: Sendable {
  struct Status: Sendable, Equatable {
    var running = false
    /// One line for the screen.
    var words = "No interview."
    /// What the person is being asked now.
    var asking: String?
    /// What has been understood of the answer so far.
    var hearing = ""
    var finds = 0
    var unsent = 0
  }

  private struct State {
    var on = false
    var timer: DispatchSourceTimer?
    var interview: OfflineInterview?
    var generation = 0
    var id = ""
    var place: FindPlace?
    var pictures: [(data: Data, wall: Double)] = []
    var hadOne = false
    var rule: OfflineStart.Rule
    var status = Status()
  }

  private let tell: @Sendable (PhoneLinkWire.Interview, String?) -> Void
  private let robot: @Sendable () -> (answer: PhoneLinkWire.Answer, ageS: Double)?
  private let voice: any FindVoice
  private let ears: any FindEars
  private let eyes: any FindEyes
  private let store: FindStore
  private let session: @Sendable () -> String
  private let language: String
  private let hearing: String
  private let timing: OfflineInterview.Timing
  private let queue = DispatchQueue(label: "medbot.phone.interview", qos: .userInitiated)
  private let state: Mutex<State>

  /// `tell`: say on the robot link that an interview runs, or has ended and why. `robot`: the robot's newest
  /// answer on that link and how old it is; nil when there is none. `session`: the pose stream's session now.
  /// `hearing`: what the ears are, for the record ("apple, on device").
  init(
    tell: @escaping @Sendable (PhoneLinkWire.Interview, String?) -> Void,
    robot: @escaping @Sendable () -> (answer: PhoneLinkWire.Answer, ageS: Double)?,
    voice: any FindVoice, ears: any FindEars, eyes: any FindEyes, store: FindStore,
    session: @escaping @Sendable () -> String, rule: OfflineStart.Rule, language: String = "en", hearing: String,
    timing: OfflineInterview.Timing = OfflineInterview.Timing()
  ) {
    self.tell = tell
    self.robot = robot
    self.voice = voice
    self.ears = ears
    self.eyes = eyes
    self.store = store
    self.session = session
    self.language = language
    self.hearing = hearing
    self.timing = timing
    state = Mutex(State(rule: rule))
  }

  var status: Status { state.withLock { $0.status } }

  func setRule(_ rule: OfflineStart.Rule) { state.withLock { $0.rule = rule } }

  private static func now() -> Double { Date().timeIntervalSince1970 }

  // --- on and off: the watch for the moment to start ---------------------------------------------

  func start() {
    queue.async { [weak self] in
      guard let self, !self.state.withLock({ $0.on }) else { return }
      let timer = DispatchSource.makeTimerSource(queue: self.queue)
      timer.schedule(deadline: .now() + 0.2, repeating: 0.2, leeway: .milliseconds(20))
      timer.setEventHandler { [weak self] in self?.look() }
      timer.resume()
      let counts = self.store.count()
      self.state.withLock {
        $0.on = true
        $0.timer = timer
        $0.status.finds = counts.all
        $0.status.unsent = counts.unsent
      }
    }
  }

  func stop() {
    queue.async { [weak self] in
      guard let self else { return }
      self.finish(self.state.withLock { $0.interview?.stop(.byOperator, now: Self.now()) ?? [] })
      let timer = self.state.withLock { state -> DispatchSourceTimer? in
        state.on = false
        defer { state.timer = nil }
        return state.timer
      }
      timer?.cancel()
    }
  }

  /// Start an interview now, whatever the robot says: a button, for the bench and for a phone carried by hand,
  /// and the app's own watch on the laptop's answers (AppModel.checkLoss).
  func begin(why: String = "started by hand") { queue.async { [weak self] in self?.beginNow(why: why) } }

  /// The link to the laptop is back while the phone asks: it says so (OfflineWords.back) and ends (reason: operator).
  func linkBack() {
    queue.async { [weak self] in
      guard let self else { return }
      let actions = self.state.withLock { state -> [OfflineInterview.Action] in
        let actions = state.interview?.linkBack(now: Self.now()) ?? []
        if !actions.isEmpty { state.generation += 1 }  // the line or the listening under way: their late calls are dropped
        return actions
      }
      guard !actions.isEmpty else { return }
      self.voice.stop()
      self.finish(actions)
    }
  }

  /// Count the finds again, after one was deleted.
  func recount() {
    let counts = store.count()
    state.withLock {
      $0.status.finds = counts.all
      $0.status.unsent = counts.unsent
    }
  }

  /// End the interview now: a button.
  func end(_ reason: EndReason = .byOperator) {
    queue.async { [weak self] in
      guard let self else { return }
      self.finish(self.state.withLock { $0.interview?.stop(reason, now: Self.now()) ?? [] })
    }
  }

  private func look() {
    let heard = robot()
    let fresh = heard.flatMap { $0.ageS <= OfflineStart.answerFreshS ? $0.answer : nil }
    let age = heard?.ageS
    let person = eyes.person()
    enum Next { case begin, actions([OfflineInterview.Action]) }
    let next = state.withLock { state -> Next in
      if OfflineStart.lossIsOver(answer: fresh) { state.hadOne = false }
      if state.interview?.running == true { return .actions(state.interview?.tick(now: Self.now()) ?? []) }
      return OfflineStart.now(answer: fresh, answerAgeS: age, person: person, hadOne: state.hadOne, rule: state.rule) ? .begin : .actions([])
    }
    switch next {
    case .begin: beginNow(why: "the link to the laptop is lost and the robot stands")
    case .actions(let actions): finish(actions)
    }
  }

  // --- one interview --------------------------------------------------------------------------

  private func beginNow(why: String) {
    guard !state.withLock({ $0.interview?.running == true }) else { return }
    tell(.running, nil)  // first: the robot's two seconds before the walk back are short
    let place = eyes.place()
    let actions = state.withLock { state -> [OfflineInterview.Action] in
      state.generation += 1
      state.id = UUID().uuidString.lowercased()
      state.place = place
      state.pictures = []
      state.hadOne = true
      var interview = OfflineInterview(placeKnown: place?.map == "relocalized", timing: timing)
      let actions = interview.start(now: Self.now())
      state.interview = interview
      state.status.running = true
      state.status.words = "Interview: \(why)."
      state.status.hearing = ""
      return actions
    }
    finish(actions)
  }

  /// Do what the interview's rules ask for.
  private func finish(_ actions: [OfflineInterview.Action]) {
    for action in actions {
      let generation = state.withLock { $0.generation }
      switch action {
      case .say(let text):
        state.withLock {
          $0.status.asking = $0.interview?.asking
          $0.status.hearing = ""
        }
        voice.say(text) { [weak self] whole in
          guard let self else { return }
          self.queue.async {
            guard self.state.withLock({ $0.generation == generation }) else { return }
            self.finish(self.state.withLock { state -> [OfflineInterview.Action] in
              whole ? state.interview?.spoken(now: Self.now()) ?? [] : state.interview?.stop(.error, now: Self.now()) ?? []
            })
          }
        }
      case .listen:
        ears.listen(
          heard: { [weak self] text in
            guard let self else { return }
            self.queue.async {
              self.state.withLock { state in
                guard state.generation == generation else { return }
                state.interview?.heard(text, now: Self.now())
                state.status.hearing = text
              }
            }
          },
          failed: { [weak self] _ in
            guard let self else { return }
            self.queue.async {
              guard self.state.withLock({ $0.generation == generation }) else { return }
              self.finish(self.state.withLock { $0.interview?.stop(.error, now: Self.now()) ?? [] })
            }
          })
      case .stopListening:
        ears.stop()
      case .picture:
        if let data = eyes.picture() { state.withLock { $0.pictures.append((data, Self.now())) } }
      case .finish(let reason):
        voice.stop()
        tell(.ended, reason.rawValue)  // the robot may walk back now
        let saved = state.withLock { state -> (FindRecord, [Data])? in
          guard let interview = state.interview, let started = interview.startedAt else { return nil }
          state.generation += 1
          let record = FindRecord(
            id: state.id, session: session(), started: started, ended: interview.endedAt ?? Self.now(), reason: reason.rawValue,
            language: language, hearing: hearing, place: state.place, turns: interview.turns,
            pictures: state.pictures.map { FindPicture(name: "", wall: $0.wall, bytes: $0.data.count) })
          return (record, state.pictures.map(\.data))
        }
        var kept = false
        if let (record, pictures) = saved { kept = store.save(record, pictures: pictures) }
        let counts = store.count()
        state.withLock {
          $0.status.running = false
          $0.status.asking = nil
          $0.status.words = "Interview ended (\(reason.rawValue))" + (kept ? ": saved on the phone." : ": it could NOT be saved.")
          $0.status.finds = counts.all
          $0.status.unsent = counts.unsent
          $0.pictures = []
        }
      }
    }
  }

  // --- to the laptop, when it is there again ------------------------------------------------------

  /// Send every find the laptop does not have yet, or only the one named (Send again: also one it has).
  /// One line for each, for the screen and the log: counts, never the words.
  func upload(hosts: [String], port: UInt16, only: String? = nil) async -> [String] {
    var lines: [String] = []
    for id in only.map({ [$0] }) ?? store.unsent() {
      guard let (record, pictures) = store.load(id) else {
        lines.append("find \(id.prefix(8)): cannot be read on this phone")
        continue
      }
      let session = FindRecord.decoded(record)?.session ?? session()
      switch await FindUpload.send(id: id, session: session, record: record, pictures: pictures, hosts: hosts, port: port) {
      case .received(let tag, let pictures, let turns):
        store.markSent(id)
        lines.append("find \(id.prefix(8)): the laptop has it (\(tag.map { "tag \($0)" } ?? "no tag: the place was not known"), \(pictures) pictures, \(turns) turns)")
      case .had:
        store.markSent(id)
        lines.append("find \(id.prefix(8)): the laptop had it already")
      case .refused(let why):
        lines.append("find \(id.prefix(8)): the laptop refused it: \(why)")
      case .unreachable(let why):
        lines.append("find \(id.prefix(8)): not sent, \(why)")
        let counts = store.count()
        state.withLock { $0.status.unsent = counts.unsent }
        return lines  // the laptop is not there: the rest waits too
      }
    }
    let counts = store.count()
    state.withLock {
      $0.status.finds = counts.all
      $0.status.unsent = counts.unsent
    }
    return lines
  }
}
