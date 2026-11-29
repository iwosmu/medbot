import Foundation
import Synchronization

// The interview with no connection on the laptop, for tests/test_phone_find.py:
// the app's own link server (Net/PhoneLinkServer.swift), the interview's rules,
// the store and the upload (phone/MedbotPhone/Offline/), with a stand-in voice (says
// nothing, takes a moment), stand-in ears (a script of answers) and stand-in
// eyes. What it prints, one line each, is what the test reads.
//
//   find-sample rules                      run the interview's rules against scripted events
//   find-sample alone ANSWER...            for each answer, 1 when it says that nobody else is there, 0 when not
//   find-sample run LINK_PORT STORE SESSION ANSWERS [UPLOAD_HOST UPLOAD_PORT]
//       ANSWERS: "yes|Anna|-|..." one for each time the phone listens; "-": the person says nothing;
//       "!": the ears stop in the middle of listening; "x": the ears cannot listen at all.
//   find-sample hand STORE ANSWERS [stop-first]
//       an interview begun by hand (begin()) with no start() before it, and no robot; with "stop-first":
//       start(), stop(), and then begin()
//   find-sample scene heals|watch|twice|cut STORE   the routine against a scripted robot or voice (see each below)
//   find-sample store FOLDER               what the store keeps of pictures it cannot keep all of
//   find-sample upload STORE SESSION HOSTS PORT PICTURES PICTURE_BYTES WRITE_S
//       one find in STORE (made when there is none) sent as the app sends it; HOSTS: "::1,127.0.0.1"

func out(_ line: String) {
  print(line)
  fflush(stdout)
}

let arguments = CommandLine.arguments
let mode = arguments.count > 1 ? arguments[1] : ""

if mode == "alone" {
  for answer in arguments.dropFirst(2) { out(OfflineWords.saysAlone(answer) ? "1" : "0") }
  exit(0)
}

if mode == "rules" {
  // The interview's rules against a clock the test can read: each line is "t action".
  var timing = OfflineInterview.Timing()
  timing.mostPictures = 3
  func show(_ t: Double, _ actions: [OfflineInterview.Action]) {
    for action in actions {
      switch action {
      case .say(let text): out("\(t) say \(text)")
      case .listen: out("\(t) listen")
      case .stopListening: out("\(t) stop-listening")
      case .picture: out("\(t) picture")
      case .finish(let reason): out("\(t) finish \(reason.rawValue)")
      }
    }
  }
  // 1: every question answered, and the person is alone. The third answer comes after a silence and a nudge.
  var interview = OfflineInterview(placeKnown: true, timing: timing)
  var t = 100.0
  show(t, interview.start(now: t))
  let answers = ["yes  I can", "Anna", "", "my leg", "none", "no", "no", "this morning", "the ceiling fell", "no I am alone"]
  for answer in answers {
    t += 5
    show(t, interview.spoken(now: t))
    if answer.isEmpty {
      t += 14.9
      show(t, interview.tick(now: t))  // not yet
      t += 0.2
      show(t, interview.tick(now: t))  // the nudge
      t += 3
      show(t, interview.spoken(now: t))
      interview.heard("yes", now: t + 1)
      t += 3.1
      show(t, interview.tick(now: t))  // the same question again
      continue
    }
    interview.heard(String(answer.prefix(3)), now: t + 1)
    interview.heard(answer, now: t + 2)
    show(t + 3.9, interview.tick(now: t + 3.9))  // 1.9 s after the last change: not yet
    t += 4.1
    show(t, interview.tick(now: t))
  }
  t += 4
  show(t, interview.spoken(now: t))
  out("turns " + interview.turns.map { "\($0.channel):\($0.text)" }.joined(separator: " / "))
  out("phase \(interview.phase) pictures \(interview.pictures)")
  // 2: nobody answers.
  var silent = OfflineInterview(placeKnown: false, timing: timing)
  t = 0
  show(t, silent.start(now: t))
  for _ in 0..<3 {
    t += 4
    show(t, silent.spoken(now: t))
    t += 15.1
    show(t, silent.tick(now: t))
  }
  t += 4
  show(t, silent.spoken(now: t))
  out("turns \(silent.turns.count) phase \(silent.phase)")
  // 3: stopped from outside in the middle of an answer; and a voice that never finishes.
  var stopped = OfflineInterview(placeKnown: true, timing: timing)
  _ = stopped.start(now: 0)
  _ = stopped.spoken(now: 3)
  stopped.heard("help me", now: 4)
  show(5, stopped.stop(.byOperator, now: 5))
  out("turns " + stopped.turns.map { "\($0.channel):\($0.text)" }.suffix(1).joined() + " phase \(stopped.phase)")
  var mute = OfflineInterview(placeKnown: true, timing: timing)
  _ = mute.start(now: 0)
  show(59, mute.tick(now: 59))
  show(61, mute.tick(now: 61))
  // 4: out of time: the next line is the last.
  var long = OfflineInterview(placeKnown: true, timing: timing)
  _ = long.start(now: 0)
  _ = long.spoken(now: 5)
  long.heard("yes", now: 400)
  show(450, long.tick(now: 450))
  // 6: others are there: where, how many, in what state is asked. Nobody else: it is not.
  for last in ["yes, two people", "No, my wife is in the kitchen", "I do not know", "nobody", "No. Just me."] {
    var others = OfflineInterview(placeKnown: true, timing: timing)
    var at = 0.0
    _ = others.start(now: at)
    var next: [OfflineInterview.Action] = []
    for index in OfflineWords.questions.indices.dropLast() {
      at += 3
      _ = others.spoken(now: at)
      others.heard(index == OfflineWords.questions.count - 2 ? last : "ok", now: at + 1)
      at += 4
      next = others.tick(now: at)
    }
    if case .say(let text)? = next.last { out("others \(last) -> \(text)") }
  }
  out("alone " + ["no", "No, I am alone.", "I'm on my own here", "yes, my brother", "no, but there is a man upstairs", "I don't know", "No one else", "there's someone next door", ""]
    .map { OfflineWords.saysAlone($0) ? "1" : "0" }.joined())
  // 7: a clock that is set back in the middle: nothing in the record ends before it starts.
  var back = OfflineInterview(placeKnown: true, timing: timing)
  _ = back.start(now: 1000)
  _ = back.spoken(now: 990)  // the first line "ended" ten seconds before it began
  back.heard("yes", now: 985)
  back.heard("yes I can", now: 980)
  _ = back.tick(now: 990)
  _ = back.stop(.byOperator, now: 900)
  out("clock started \(back.startedAt ?? -1) ended \(back.endedAt ?? -1) turns " + back.turns.map { "\($0.channel) \($0.started)-\($0.ended)" }.joined(separator: " / "))
  // 8: stopped while a line is spoken: the line is in the turns, marked as cut off.
  var cut = OfflineInterview(placeKnown: true, timing: timing)
  _ = cut.start(now: 0)
  _ = cut.spoken(now: 3)
  cut.heard("yes", now: 4)
  _ = cut.tick(now: 7)  // "Got it. What is your name?" is being said
  show(8, cut.stop(.byOperator, now: 8))
  out("cut " + cut.turns.map { "\($0.channel):\($0.text)" }.suffix(2).joined(separator: " / "))
  // 9: out of time while the person is silent: no more "can you hear me?", the next line is the last.
  var short = timing
  short.longestS = 40
  var quiet = OfflineInterview(placeKnown: true, timing: short)  // answered once, then silent
  _ = quiet.start(now: 0)
  _ = quiet.spoken(now: 5)
  quiet.heard("yes", now: 6)
  _ = quiet.tick(now: 9)
  _ = quiet.spoken(now: 12)
  show(27.1, quiet.tick(now: 27.1))  // in time: it asks whether the person hears
  _ = quiet.spoken(now: 30)
  show(44.9, quiet.tick(now: 44.9))  // out of time, but the wait for an answer is not over
  show(45.1, quiet.tick(now: 45.1))  // not a second "can you hear me?": the last line
  show(50, quiet.spoken(now: 50))
  var never = OfflineInterview(placeKnown: false, timing: short)  // never answered, and the first line took its time
  _ = never.start(now: 0)
  _ = never.spoken(now: 30)
  show(45.2, never.tick(now: 45.2))
  show(51, never.spoken(now: 51))
  // 10: the link comes back while a line is being said: that line is in the turns, marked as cut off, then the
  // one last line, and the end. (In the middle of an answer: phone/Tests/InterviewSample.)
  var returned = OfflineInterview(placeKnown: true, timing: timing)
  _ = returned.start(now: 0)
  _ = returned.spoken(now: 3)
  returned.heard("yes", now: 4)
  _ = returned.tick(now: 7)  // "Got it. What is your name?" is being said
  show(8, returned.linkBack(now: 8))
  show(8.5, returned.linkBack(now: 8.5))  // once only
  show(8.6, returned.tick(now: 8.6))
  show(10, returned.spoken(now: 10))
  out("returned " + returned.turns.map { "\($0.channel):\($0.text)" }.suffix(3).joined(separator: " / "))
  // 5: when to start by itself.
  let stands = PhoneLinkWire.Answer(seq: 1, heard: 7, bad: 0, watchdogHears: true, state: "back", leg: 0)
  let walks = PhoneLinkWire.Answer(seq: 1, heard: 7, bad: 0, watchdogHears: true, state: "back", leg: 1)
  let drives = PhoneLinkWire.Answer(seq: 1, heard: 7, bad: 0, watchdogHears: true, state: "drive", leg: 0)
  let deaf = PhoneLinkWire.Answer(seq: 1, heard: 7, bad: 0, watchdogHears: false, state: "back", leg: 0)
  func start(_ answer: PhoneLinkWire.Answer?, age: Double? = 0.1, person: Bool? = nil, had: Bool = false, rule: OfflineStart.Rule = .everyLoss) -> Bool {
    OfflineStart.now(answer: answer, answerAgeS: age, person: person, hadOne: had, rule: rule)
  }
  out("start " + [
    start(stands), start(walks), start(drives), start(deaf), start(nil), start(stands, age: 2), start(stands, had: true),
    start(stands, rule: .personSeen), start(stands, person: false, rule: .personSeen), start(stands, person: true, rule: .personSeen),
    start(stands, person: true, rule: .byHand),
  ].map { $0 ? "1" : "0" }.joined())
  out("over \(OfflineStart.lossIsOver(answer: drives)) \(OfflineStart.lossIsOver(answer: stands)) \(OfflineStart.lossIsOver(answer: nil))")
  exit(0)
}

/// Says nothing, and takes as long as a short line would.
final class StandInVoice: FindVoice {
  /// `twice`: it says "finished" a second time for each line, that long after the first (a voice that does
  /// that is broken, and the routine must not take it for the next line's finish).
  let lineS: Double
  let twice: Double?
  private let lines = Mutex(0)
  init(lineS: Double = 0.3, twice: Double? = nil) {
    self.lineS = lineS
    self.twice = twice
  }
  func say(_ text: String, done: @escaping @Sendable (Bool) -> Void) {
    let number = lines.withLock { count -> Int in
      count += 1
      return count
    }
    out(twice == nil ? "say \(text)" : "say \(number) \(text)")
    DispatchQueue.global().asyncAfter(deadline: .now() + lineS) { [twice] in
      if twice != nil { out("finished \(number)") }
      done(true)
    }
    if let twice {
      DispatchQueue.global().asyncAfter(deadline: .now() + lineS + twice) {
        out("finished \(number) again")
        done(true)
      }
    }
  }
  /// The routine stops the voice when the interview is over, just before it tells the robot so (and before the
  /// one last line when the link is back: the line being said is cut off).
  func stop() { out("interview over") }
}

/// The person, from a script: each time the phone listens, the next answer, a word at a time.
final class StandInEars: FindEars {
  private let answers: Mutex<[String]>
  private let listening = Mutex(0)
  init(_ answers: [String]) { self.answers = Mutex(answers) }

  func listen(heard: @escaping @Sendable (String) -> Void, failed: @escaping @Sendable (EarsFailure) -> Void) {
    let answer = answers.withLock { $0.isEmpty ? "-" : $0.removeFirst() }
    let mine = listening.withLock { count -> Int in
      count += 1
      return count
    }
    out("listen")
    if answer == "x" {
      failed(.cannotStart("stand-in ears that cannot listen"))
      return
    }
    if answer == "!" {
      DispatchQueue.global().asyncAfter(deadline: .now() + 0.2) { [self] in
        if self.listening.withLock({ $0 == mine }) { failed(.stopped("stand-in ears that stop")) }
      }
      return
    }
    guard answer != "-" else { return }
    let words = answer.split(separator: " ").map(String.init)
    for index in words.indices {
      DispatchQueue.global().asyncAfter(deadline: .now() + 0.2 + 0.1 * Double(index)) { [self] in
        if self.listening.withLock({ $0 == mine }) { heard(words[0...index].joined(separator: " ")) }
      }
    }
  }
  func stop() { listening.withLock { $0 += 1 } }
}

final class StandInEyes: FindEyes {
  private let taken = Mutex(0)
  func picture() -> Data? {
    let number = taken.withLock { count -> Int in
      count += 1
      return count
    }
    out("picture \(number)")
    return Data([0xFF, 0xD8, 0xFF, 0xE0]) + Data(repeating: UInt8(number), count: 200) + Data([0xFF, 0xD9])
  }
  func place() -> FindPlace? {
    FindPlace(p: [1.25, 0.9, -2.5], q: [0, 0, 0, 1], map: "relocalized", place: "6ba7b810-9dad-11d1-80b4-00c04fd430c8", track: "normal")
  }
  func person() -> Bool? { nil }
}

/// What the link says about the interview, as the app keeps it (AppModel's InterviewNow).
final class SaidNow: Sendable {
  private let value = Mutex((interview: PhoneLinkWire.Interview.none, reason: String?.none, at: ProcessInfo.processInfo.systemUptime))
  func set(_ interview: PhoneLinkWire.Interview, reason: String?) {
    value.withLock { $0 = (interview, interview == .ended ? reason : nil, ProcessInfo.processInfo.systemUptime) }
  }
  func read(now: TimeInterval) -> (interview: PhoneLinkWire.Interview, reason: String?, since: Double) {
    value.withLock { ($0.interview, $0.reason, max(0, now - $0.at)) }
  }
}

/// The robot's answer on the link, as a test sets it: fresh for as long as it stands.
final class ScriptedRobot: Sendable {
  private let state = Mutex(String?.none)
  func says(_ state: String?) {
    out("robot \(state ?? "nothing")")
    self.state.withLock { $0 = state }
  }
  func answer() -> (answer: PhoneLinkWire.Answer, ageS: Double)? {
    state.withLock { $0 }.map { (PhoneLinkWire.Answer(seq: 1, heard: 10, bad: 0, watchdogHears: true, state: $0, leg: 0), 0.1) }
  }
}

func fastTiming() -> OfflineInterview.Timing {
  var timing = OfflineInterview.Timing()
  timing.answerGapS = 0.5
  timing.answerWaitS = 1.5
  return timing
}

/// Wait until the routine's line for the screen holds, at most that long. Each new line is printed.
@discardableResult
func wait(_ routine: OfflineRoutine, for seconds: Double, until done: (OfflineRoutine.Status) -> Bool) -> Bool {
  let end = Date().addingTimeInterval(seconds)
  var last = ""
  while Date() < end {
    let status = routine.status
    let line = "routine running=\(status.running) finds=\(status.finds) unsent=\(status.unsent) | \(status.words)"
    if line != last {
      last = line
      out(line)
    }
    if done(status) { return true }
    Thread.sleep(forTimeInterval: 0.05)
  }
  return false
}

/// The newest find in the store, as one line: why it ended, what heard it, and its turns.
func showFind(_ store: FindStore) {
  let finds = (store.unsent().compactMap { store.load($0) }.compactMap { FindRecord.decoded($0.record) }).sorted { $0.started < $1.started }
  guard let find = finds.last else {
    out("find none")
    return
  }
  out("find reason=\(find.reason) hearing=\(find.hearing) pictures=\(find.pictures.count) turns " + find.turns.map { "\($0.channel):\($0.text)" }.joined(separator: " / "))
}

if mode == "hand", arguments.count >= 4 {
  // An interview begun by hand with no start() before it (as phone/Tests/TalkSample does), or after a stop():
  // it must run to its end. Without a timer of its own it stood at its first answer, "running" told for good.
  let store = FindStore(folder: URL(fileURLWithPath: arguments[2], isDirectory: true))
  let routine = OfflineRoutine(
    tell: { interview, reason in out("tell \(interview.rawValue) \(reason ?? "")") }, robot: { nil },
    voice: StandInVoice(), ears: StandInEars(arguments[3].split(separator: "|").map(String.init)), eyes: StandInEyes(), store: store,
    session: { "00000000-0000-4000-8000-000000000000" }, rule: .everyLoss, hearing: "stand-in", timing: fastTiming())
  if arguments.count > 4, arguments[4] == "stop-first" {
    routine.start()
    Thread.sleep(forTimeInterval: 0.5)
    routine.stop()
    Thread.sleep(forTimeInterval: 0.3)
  }
  routine.begin()
  let began = wait(routine, for: 5) { $0.running }
  let ended = began && wait(routine, for: 40) { !$0.running }
  showFind(store)
  out(ended ? "hand ended" : "hand STUCK")
  exit(ended ? 0 : 1)
}

if mode == "scene", arguments.count >= 4 {
  let store = FindStore(folder: URL(fileURLWithPath: arguments[3], isDirectory: true))
  let robot = ScriptedRobot()
  func routine(_ voice: StandInVoice, _ answers: [String]) -> OfflineRoutine {
    OfflineRoutine(
      tell: { interview, reason in out("tell \(interview.rawValue) \(reason ?? "")") }, robot: { robot.answer() },
      voice: voice, ears: StandInEars(answers), eyes: StandInEyes(), store: store,
      session: { "00000000-0000-4000-8000-000000000000" }, rule: .everyLoss, hearing: "stand-in", timing: fastTiming())
  }
  switch arguments[2] {
  case "heals":
    // A link that is lost and back inside the watchdog's pause: the robot said "back", the phone began to
    // interview, and the robot says "drive" again. The operator drives: the phone must not ask on. It says
    // that the connection is back, once, and ends.
    let routine = routine(StandInVoice(), ["yes", "-", "-", "-", "-", "-", "-", "-", "-"])
    robot.says("drive")
    routine.start()
    Thread.sleep(forTimeInterval: 0.5)
    robot.says("back")
    out("1 began by itself: \(wait(routine, for: 2) { $0.running })")
    Thread.sleep(forTimeInterval: 0.6)
    robot.says("drive")
    out("1 ended: \(wait(routine, for: 2) { !$0.running })")
    showFind(store)
    // The next lost link has its own interview, and the robot holds for it: that one goes on.
    Thread.sleep(forTimeInterval: 0.5)
    robot.says("back")
    out("2 began by itself: \(wait(routine, for: 2) { $0.running })")
    robot.says("hold")
    out("2 goes on in the hold: \(!wait(routine, for: 1.5) { !$0.running })")
    routine.end()
    out("2 ended by hand: \(wait(routine, for: 1) { !$0.running })")
    // One a person started by hand goes on while the operator drives.
    robot.says("drive")
    Thread.sleep(forTimeInterval: 0.5)
    routine.begin()
    out("3 began by hand: \(wait(routine, for: 2) { $0.running })")
    out("3 goes on while the robot says drive: \(!wait(routine, for: 1.5) { !$0.running })")
    routine.end()
    wait(routine, for: 1) { !$0.running }
    exit(0)
  case "watch":
    // The app's own watch (AppModel.checkLoss): no answer from the laptop for a while, and the robot says
    // "drive" all along (it stood when the link went, or its own link is whole). begin(why:) starts the
    // interview, and the robot's "drive" does not end it. The laptop's answers come again: linkBack(), told
    // twice here, is one last line and one end.
    let routine = routine(StandInVoice(), ["yes", "-", "-", "-", "-", "-", "-", "-", "-"])
    robot.says("drive")
    routine.start()
    Thread.sleep(forTimeInterval: 0.5)
    routine.begin(why: "no answer from the laptop for 10 s")
    out("1 began by the app's watch: \(wait(routine, for: 2) { $0.running })")
    out("1 goes on while the robot says drive: \(!wait(routine, for: 1.2) { !$0.running })")
    routine.linkBack()
    routine.linkBack()
    out("1 ended by the link back: \(wait(routine, for: 2) { !$0.running })")
    showFind(store)
    // One the rule started, with both at once: the robot says "drive" again and the app says the link is back.
    // One last line and one end all the same.
    Thread.sleep(forTimeInterval: 0.5)
    robot.says("back")
    out("2 began by itself: \(wait(routine, for: 2) { $0.running })")
    Thread.sleep(forTimeInterval: 0.6)
    robot.says("drive")
    routine.linkBack()
    out("2 ended: \(wait(routine, for: 2) { !$0.running })")
    // With no interview, the link back is nothing.
    routine.linkBack()
    Thread.sleep(forTimeInterval: 0.6)
    out("watch over")
    exit(0)
  case "twice":
    // A voice that says "finished" twice for each line, the second time while the next line is being said.
    let routine = routine(StandInVoice(lineS: 0.6, twice: 0.9), ["yes", "Anna", "my leg"])
    routine.begin()
    wait(routine, for: 2) { $0.running }
    Thread.sleep(forTimeInterval: 6)
    routine.end()
    wait(routine, for: 1) { !$0.running }
    exit(0)
  case "cut":
    // Ended by hand while the first line is being said: the line is in the find, marked as cut off.
    let routine = routine(StandInVoice(lineS: 2.0), [])
    routine.begin()
    wait(routine, for: 2) { $0.running }
    Thread.sleep(forTimeInterval: 0.3)
    routine.end()
    wait(routine, for: 1) { !$0.running }
    showFind(store)
    exit(0)
  default: break
  }
}

if mode == "store", arguments.count >= 3 {
  // Three pictures, each with its own time: one over the wire's limit, one empty, one good. The good one is
  // kept with ITS time, not the first one's.
  let store = FindStore(folder: URL(fileURLWithPath: arguments[2], isDirectory: true))
  func jpeg(_ bytes: Int) -> Data { Data([0xFF, 0xD8]) + Data(repeating: 1, count: bytes - 4) + Data([0xFF, 0xD9]) }
  let pictures = [jpeg(FindWire.maxPictureBytes + 1), Data(), jpeg(100), jpeg(200)]
  let record = FindRecord(
    id: "aaaaaaaa-0000-4000-8000-000000000001", session: "s", started: 1000, ended: 1100, reason: "done", language: "en", hearing: "x", place: nil, turns: [],
    pictures: [1001.0, 1002.0, 1003.0, 1004.0].map { FindPicture(name: "", wall: $0, bytes: 0) })
  out("saved \(store.save(record, pictures: pictures))")
  let kept = store.load(record.id).flatMap { FindRecord.decoded($0.record) }
  out("kept " + (kept?.pictures.map { "\($0.name) wall=\($0.wall) bytes=\($0.bytes)" }.joined(separator: " / ") ?? "nothing"))
  exit(0)
}

if mode == "upload", arguments.count >= 9, let port = UInt16(arguments[5]), let count = Int(arguments[6]), let bytes = Int(arguments[7]), let writeS = Double(arguments[8]) {
  let store = FindStore(folder: URL(fileURLWithPath: arguments[2], isDirectory: true))
  let session = arguments[3]
  if store.count().all == 0 {
    let now = Date().timeIntervalSince1970
    let picture = Data([0xFF, 0xD8]) + Data(repeating: 7, count: max(0, bytes - 4)) + Data([0xFF, 0xD9])
    let record = FindRecord(
      id: UUID().uuidString.lowercased(), session: session, started: now - 30, ended: now, reason: "done", language: "en", hearing: "stand-in",
      place: FindPlace(p: [1, 0.9, -2], q: [0, 0, 0, 1], map: "relocalized", place: "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d", track: "normal"),
      turns: [
        InterviewTurn(channel: "robot", text: "Can you hear me?", started: now - 29, ended: now - 27),
        InterviewTurn(channel: "scene", text: "yes", started: now - 26, ended: now - 25),
      ],
      pictures: (0..<count).map { _ in FindPicture(name: "", wall: now - 28, bytes: picture.count) })
    out("saved \(store.save(record, pictures: Array(repeating: picture, count: count)))")
  }
  let routine = OfflineRoutine(
    tell: { _, _ in }, robot: { nil }, voice: StandInVoice(), ears: StandInEars([]), eyes: StandInEyes(), store: store, session: { session },
    rule: .byHand, hearing: "stand-in")
  var limits = FindUpload.Limits()
  limits.writeS = writeS
  let hosts = arguments[4].split(separator: ",").map(String.init)
  let began = Date()
  // Detached, and the main thread parked: an await here would make all of this file's own code asynchronous.
  Task.detached {
    for line in await routine.upload(hosts: hosts, port: port, limits: limits) { out("upload \(line)") }
    let after = store.count()
    out(String(format: "took %.1f", Date().timeIntervalSince(began)))
    out("after-upload finds=\(after.all) unsent=\(after.unsent)")
    exit(0)
  }
  dispatchMain()
}

guard mode == "run", arguments.count >= 6, let linkPort = UInt16(arguments[2]) else {
  out("usage: find-sample rules | alone ANSWER... | run LINK_PORT STORE SESSION ANSWERS [UPLOAD_HOST UPLOAD_PORT] | hand STORE ANSWERS [stop-first] | scene heals|watch|twice|cut STORE | store FOLDER | upload STORE SESSION HOSTS PORT PICTURES PICTURE_BYTES WRITE_S")
  exit(2)
}

let store = FindStore(folder: URL(fileURLWithPath: arguments[3], isDirectory: true))
let session = arguments[4]
let said = SaidNow()
// The app's own server, fed as the app feeds it: nothing is known of what is ahead here.
let link = PhoneLinkServer(port: linkPort) {
  let now = ProcessInfo.processInfo.systemUptime
  let interview = said.read(now: now)
  return PhoneLinkWire.State(seq: 0, clock: now, interview: interview.interview, reason: interview.reason, since: interview.since, ahead: .unknown, person: nil, aheadAge: nil)
}
let routine = OfflineRoutine(
  tell: { interview, reason in said.set(interview, reason: reason) },
  robot: {
    let status = link.status
    guard let answer = status.answer, let at = status.answerAt else { return nil }
    return (answer, ProcessInfo.processInfo.systemUptime - at)
  },
  voice: StandInVoice(), ears: StandInEars(arguments[5].split(separator: "|").map(String.init)), eyes: StandInEyes(), store: store,
  session: { session }, rule: .everyLoss, hearing: "stand-in", timing: fastTiming())
link.start()
routine.start()
out("listening \(linkPort)")

// Print what changes: the robot's answer and the routine's line. And send the finds when the test says the laptop is back.
let upload: (host: String, port: UInt16)? = arguments.count >= 8 ? UInt16(arguments[7]).map { (arguments[6], $0) } : nil
var lastRobot = ""
var lastRoutine = ""
var sent = false
while true {
  Thread.sleep(forTimeInterval: 0.1)
  let linkNow = link.status
  let fresh = linkNow.answerAt.map { ProcessInfo.processInfo.systemUptime - $0 <= OfflineStart.answerFreshS } ?? false
  let robot = fresh ? linkNow.answer.map { "robot \($0.state) leg=\($0.leg) heard=\($0.heard > 0)" } ?? "robot none" : (linkNow.connected ? "robot connected" : "robot none")
  if robot != lastRobot {
    lastRobot = robot
    out(robot)
  }
  let status = routine.status
  let line = "routine running=\(status.running) finds=\(status.finds) unsent=\(status.unsent) | \(status.words)"
  if line != lastRoutine {
    lastRoutine = line
    out(line)
  }
  if let upload, !sent, status.unsent > 0, !status.running, FileManager.default.fileExists(atPath: arguments[3] + "/laptop-is-back") {
    sent = true
    // Detached: this file's own code is the main thread, which the loop below never leaves.
    Task.detached {
      for line in await routine.upload(hosts: [upload.host], port: upload.port) { out("upload \(line)") }
      let after = routine.status
      out("after-upload finds=\(after.finds) unsent=\(after.unsent)")
    }
  }
}
