import Foundation
import Synchronization

/// The phone's voice: says a line aloud. `done(true)` when it was said in whole.
nonisolated protocol FindVoice: Sendable {
  func say(_ text: String, done: @escaping @Sendable (Bool) -> Void)
  func stop()
}

/// The phone's ears: turns the person's speech into text, on the phone.
/// `heard`: everything understood since listen() was called, again each time it grows or changes.
/// `failed`: the ears do not listen (any more), and which of the two it is. At most once for each listen().
nonisolated protocol FindEars: Sendable {
  func listen(heard: @escaping @Sendable (String) -> Void, failed: @escaping @Sendable (EarsFailure) -> Void)
  func stop()
}

/// How the ears failed. The words are for the screen.
nonisolated enum EarsFailure: Sendable, Equatable {
  /// They cannot listen at all: no permission, no model for the language on the device, no microphone. No
  /// interview can be held: it ends with "error", and with it the robot's hold.
  case cannotStart(String)
  /// They listened and then stopped. That says nothing about the next question: this one counts as not heard,
  /// and the rules go on as after a silence (they ask whether the person hears, and listen again).
  case stopped(String)

  var words: String {
    switch self {
    case .cannotStart(let words), .stopped(let words): words
    }
  }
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
/// rules); it tells the robot "ended" (the robot then waits where it is for
/// the operator: the watchdog, onboard/README.md); and it keeps the find on
/// the phone until the laptop has it.
///
/// The link itself is the app's own (Net/PhoneLinkServer.swift). This class
/// is given two small things from it: `tell`, which sets what the link says
/// about the interview (AppModel.interviewNow.set), and `robot`, the robot's
/// newest answer with its age. "Running" is told before anything is said or
/// heard, and the link's heartbeat does not wait for the voice or the ears.
///
/// An interview is started by the rule (OfflineStart, while the watch is on:
/// start()) or from outside (begin(): a button, or the app's own watch on
/// the laptop's answers; with or without the watch here).
///
/// The link back ends it in one way, whoever sees it first: the phone says
/// so (OfflineWords.back), and the interview ends with the reason
/// "operator". For one the rule started, this class sees it itself: the
/// robot's fresh answer says the operator drives again. For any interview
/// the app can say it (linkBack(), when the laptop's answers come again).
/// The second to say it finds the last line under way, and does nothing.
/// One begun from outside is NOT ended by the robot's "drive": a robot that
/// stood when the link went says "drive" all along, and that is the very
/// case the app's own watch starts an interview for.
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
    /// The watch for the moment to start is on (start()). The timer also runs without it, for an interview begun by hand.
    var on = false
    var timer: DispatchSourceTimer?
    var interview: OfflineInterview?
    /// The interview's number: what the voice and the ears of an earlier one say is dropped.
    var generation = 0
    /// The line being said has this number. Its finish is taken once; a finish for any other line is for no line.
    var line = 0
    /// The same for each time the ears listen.
    var listening = 0
    /// The interview that runs was started by the rule (look()), not from outside (begin()).
    var byRule = false
    var id = ""
    var place: FindPlace?
    var pictures: [(data: Data, wall: Double)] = []
    var tooBig = 0  // pictures of this interview that are over the wire's limit, and so not kept
    var earsStopped = 0  // times the ears stopped in the middle of this interview
    var cannotListen: String?  // why this interview ends with "error", when it is the ears
    var hadOne = false
    var rule: OfflineStart.Rule
    var status = Status()
  }

  /// The interview's clock: the wall clock at the interview's start, and the time since by a clock nobody sets.
  /// The wall clock alone can step back in the middle (the network sets it), and a record that ends before
  /// it starts is one the laptop refuses for ever.
  private struct Clock {
    var wall = Date().timeIntervalSince1970
    var up = ProcessInfo.processInfo.systemUptime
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
  private let clock = Mutex(Clock())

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

  /// Seconds since 1970 by the interview's clock: it never goes back within one interview.
  private func now() -> Double { clock.withLock { $0.wall + (ProcessInfo.processInfo.systemUptime - $0.up) } }

  // --- on and off: the watch for the moment to start ---------------------------------------------

  /// Watch for the moment to start an interview by the rule.
  func start() {
    queue.async { [weak self] in
      guard let self, !self.state.withLock({ $0.on }) else { return }
      self.keepTime()
      let counts = self.store.count()
      self.state.withLock {
        $0.on = true
        $0.status.finds = counts.all
        $0.status.unsent = counts.unsent
      }
    }
  }

  /// End the watch, and an interview that runs.
  func stop() {
    queue.async { [weak self] in
      guard let self else { return }
      let now = self.now()
      self.finish(self.state.withLock { $0.interview?.stop(.byOperator, now: now) ?? [] })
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
  /// It needs no start(): the interview's own time runs here too.
  func begin(why: String = "started by hand") {
    queue.async { [weak self] in
      guard let self else { return }
      self.keepTime()
      self.beginNow(why: why, byRule: false)
    }
  }

  /// The link to the laptop is back while the phone asks: it says so (OfflineWords.back) and ends (reason: operator).
  /// Once for an interview: a second call does nothing, nor does one after look() saw the same from the robot.
  func linkBack() {
    queue.async { [weak self] in
      guard let self else { return }
      let now = self.now()
      self.sayBack(self.state.withLock { Self.back(&$0, now: now) })
    }
  }

  /// The interview's last line for a link that is back, if it is not on already. The line or the listening
  /// under way is over with it: the interview gets a new number, so their late calls are dropped.
  private static func back(_ state: inout State, now: Double) -> [OfflineInterview.Action] {
    let actions = state.interview?.linkBack(now: now) ?? []
    if !actions.isEmpty { state.generation += 1 }
    return actions
  }

  private func sayBack(_ actions: [OfflineInterview.Action]) {
    guard !actions.isEmpty else { return }
    voice.stop()  // the line being said: the next one is the last
    finish(actions)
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
      let now = self.now()
      self.finish(self.state.withLock { $0.interview?.stop(reason, now: now) ?? [] })
    }
  }

  /// Make sure the timer runs: it is the rules' sense of time (an answer is over, nobody answers), and the watch.
  /// An interview with no timer would stop at its first answer, with "running" told to the robot for good.
  private func keepTime() {
    guard state.withLock({ $0.timer == nil }) else { return }
    let timer = DispatchSource.makeTimerSource(queue: queue)
    timer.schedule(deadline: .now() + 0.2, repeating: 0.2, leeway: .milliseconds(20))
    timer.setEventHandler { [weak self] in self?.look() }
    state.withLock { $0.timer = timer }
    timer.resume()
  }

  private func look() {
    let heard = robot()
    let fresh = heard.flatMap { $0.ageS <= OfflineStart.answerFreshS ? $0.answer : nil }
    let age = heard?.ageS
    let person = eyes.person()
    let drives = OfflineStart.lossIsOver(answer: fresh)
    let now = now()
    enum Next { case begin, back([OfflineInterview.Action]), actions([OfflineInterview.Action]), rest(DispatchSourceTimer?) }
    let next = state.withLock { state -> Next in
      if state.interview?.running == true {
        // The operator drives again (a loss that healed in the watchdog's pause, or "drive again" in a hold):
        // the robot waits for nothing now, and an interview the rule started for its "back" must not ask on
        // while it walks. The link is back: one last line says so, and it ends (as linkBack() from the app).
        // Not one begun from outside: see the class's own comment.
        if drives, state.byRule {
          let actions = Self.back(&state, now: now)
          if !actions.isEmpty { return .back(actions) }  // empty: that line is on already, and time goes on for it
        }
        return .actions(state.interview?.tick(now: now) ?? [])
      }
      if drives { state.hadOne = false }  // only with no interview: in the middle of one, this loss has had its own
      guard state.on else {
        // No watch: the timer ran for an interview begun by hand, and that is over.
        defer { state.timer = nil }
        return .rest(state.timer)
      }
      return OfflineStart.now(answer: fresh, answerAgeS: age, person: person, hadOne: state.hadOne, rule: state.rule) ? .begin : .actions([])
    }
    switch next {
    case .begin: beginNow(why: "the link to the laptop is lost and the robot stands", byRule: true)
    case .back(let actions): sayBack(actions)
    case .actions(let actions): finish(actions)
    case .rest(let timer): timer?.cancel()
    }
  }

  // --- one interview --------------------------------------------------------------------------

  private func beginNow(why: String, byRule: Bool) {
    guard !state.withLock({ $0.interview?.running == true }) else { return }
    tell(.running, nil)  // first: the robot's two seconds before the walk back are short
    let place = eyes.place()
    clock.withLock { $0 = Clock() }
    let now = now()
    let actions = state.withLock { state -> [OfflineInterview.Action] in
      state.generation += 1
      state.byRule = byRule
      state.id = UUID().uuidString.lowercased()
      state.place = place
      state.pictures = []
      state.tooBig = 0
      state.earsStopped = 0
      state.cannotListen = nil
      state.hadOne = true
      var interview = OfflineInterview(placeKnown: place?.map == "relocalized", timing: timing)
      let actions = interview.start(now: now)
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
        let line = state.withLock { state -> Int in
          state.line += 1
          state.status.asking = state.interview?.asking
          state.status.hearing = ""
          return state.line
        }
        voice.say(text) { [weak self] whole in
          guard let self else { return }
          self.queue.async {
            let now = self.now()
            self.finish(self.state.withLock { state -> [OfflineInterview.Action] in
              // A voice may say "finished" twice for one line. Taken for the next line's, the phone would
              // listen while it speaks, and hear itself.
              guard state.generation == generation, state.line == line else { return [] }
              state.line += 1
              return whole ? state.interview?.spoken(now: now) ?? [] : state.interview?.stop(.error, now: now) ?? []
            })
          }
        }
      case .listen:
        let listening = state.withLock { state -> Int in
          state.listening += 1
          return state.listening
        }
        ears.listen(
          heard: { [weak self] text in
            guard let self else { return }
            self.queue.async {
              let now = self.now()
              self.state.withLock { state in
                guard state.generation == generation, state.listening == listening else { return }
                state.interview?.heard(text, now: now)
                state.status.hearing = text
              }
            }
          },
          failed: { [weak self] failure in
            guard let self else { return }
            self.queue.async {
              let now = self.now()
              self.finish(self.state.withLock { state -> [OfflineInterview.Action] in
                guard state.generation == generation, state.listening == listening else { return [] }
                switch failure {
                case .cannotStart(let why):
                  state.cannotListen = why
                  return state.interview?.stop(.error, now: now) ?? []
                case .stopped(let why):
                  // Not the interview's end, and the robot is not released for it: what was understood so far
                  // stays, and the rules wait as for a silence, then ask whether the person hears and listen anew.
                  state.listening += 1
                  state.earsStopped += 1
                  state.status.words = "Interview: the phone stopped listening (\(why)); it will ask again."
                  return []
                }
              })
            }
          })
      case .stopListening:
        state.withLock { $0.listening += 1 }
        ears.stop()
      case .picture:
        guard let data = eyes.picture() else { break }
        let now = now()
        state.withLock { state in
          // One that cannot be sent is not kept, and is counted: the find says so on the screen.
          if FindStore.keeps(data) { state.pictures.append((data, now)) } else { state.tooBig += 1 }
        }
      case .finish(let reason):
        voice.stop()
        tell(.ended, reason.rawValue)  // the robot's hold is over
        let now = now()
        let saved = state.withLock { state -> (FindRecord, [Data], Int)? in
          guard let interview = state.interview, let started = interview.startedAt else { return nil }
          state.generation += 1
          let stopped = state.earsStopped == 0 ? "" : "; stopped \(state.earsStopped)x"  // a "no answer" may be the ears'
          let record = FindRecord(
            id: state.id, session: session(), started: started, ended: max(started, interview.endedAt ?? now), reason: reason.rawValue,
            language: language, hearing: hearing + stopped, place: state.place, turns: interview.turns,
            pictures: state.pictures.map { FindPicture(name: "", wall: $0.wall, bytes: $0.data.count) })
          return (record, state.pictures.map(\.data), state.tooBig)
        }
        var kept = false
        var more = ""
        if let (record, pictures, dropped) = saved {
          kept = store.save(record, pictures: pictures)
          if dropped > 0 { more = " \(dropped) \(dropped == 1 ? "picture was" : "pictures were") too big to keep." }
        }
        let counts = store.count()
        state.withLock {
          if let why = $0.cannotListen { more += " The phone cannot listen: \(why)." }
          $0.status.running = false
          $0.status.asking = nil
          $0.status.words = "Interview ended (\(reason.rawValue))" + (kept ? ": saved on the phone." : ": it could NOT be saved.") + more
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
  ///
  /// It reads the finds from the disk, pictures and all. Under the app's settings a plain `async` function runs on
  /// its caller's actor, which for the app is the main thread: so this one is `@concurrent`, as ScanUpload.send is,
  /// and the reads are off it. (Swift 6.1, which the laptop's tests build with, has neither that rule nor the
  /// word: there a nonisolated `async` function is off the caller's actor by itself.)
  #if compiler(>=6.2)
    @concurrent
    func upload(hosts: [String], port: UInt16, only: String? = nil, limits: FindUpload.Limits = FindUpload.Limits()) async -> [String] {
      await sendAll(hosts: hosts, port: port, only: only, limits: limits)
    }
  #else
    func upload(hosts: [String], port: UInt16, only: String? = nil, limits: FindUpload.Limits = FindUpload.Limits()) async -> [String] {
      await sendAll(hosts: hosts, port: port, only: only, limits: limits)
    }
  #endif

  private func sendAll(hosts: [String], port: UInt16, only: String?, limits: FindUpload.Limits) async -> [String] {
    var lines: [String] = []
    for id in only.map({ [$0] }) ?? store.unsent() {
      guard let (record, pictures) = store.load(id) else {
        lines.append("find \(id.prefix(8)): cannot be read on this phone")
        continue
      }
      let session = FindRecord.decoded(record)?.session ?? session()
      switch await FindUpload.send(id: id, session: session, record: record, pictures: pictures, hosts: hosts, port: port, limits: limits) {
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
