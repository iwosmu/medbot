import Foundation
import Synchronization

// The interview with no connection on the laptop, for tests/test_phone_find.py:
// the app's own link server (Net/PhoneLinkServer.swift), the interview's rules,
// the store and the upload (phone/MedbotPhone/Offline/), with a stand-in voice (says
// nothing, takes a moment), stand-in ears (a script of answers) and stand-in
// eyes. What it prints, one line each, is what the test reads.
//
//   find-sample rules                      run the interview's rules against scripted events
//   find-sample run LINK_PORT STORE SESSION ANSWERS [UPLOAD_HOST UPLOAD_PORT]
//       ANSWERS: "yes|Anna|-|..." one for each time the phone listens; "-": the person says nothing.

func out(_ line: String) {
  print(line)
  fflush(stdout)
}

let arguments = CommandLine.arguments
let mode = arguments.count > 1 ? arguments[1] : ""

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

guard mode == "run", arguments.count >= 6, let linkPort = UInt16(arguments[2]) else {
  out("usage: find-sample rules | run LINK_PORT STORE SESSION ANSWERS [UPLOAD_HOST UPLOAD_PORT]")
  exit(2)
}

/// Says nothing, and takes as long as a short line would.
final class StandInVoice: FindVoice {
  func say(_ text: String, done: @escaping @Sendable (Bool) -> Void) {
    out("say \(text)")
    DispatchQueue.global().asyncAfter(deadline: .now() + 0.3) { done(true) }
  }
  /// The routine stops the voice when the interview is over, just before it tells the robot so.
  func stop() { out("interview over") }
}

/// The person, from a script: each time the phone listens, the next answer, a word at a time.
final class StandInEars: FindEars {
  private let answers: Mutex<[String]>
  private let listening = Mutex(0)
  init(_ answers: [String]) { self.answers = Mutex(answers) }

  func listen(heard: @escaping @Sendable (String) -> Void, failed: @escaping @Sendable (String) -> Void) {
    let answer = answers.withLock { $0.isEmpty ? "-" : $0.removeFirst() }
    let mine = listening.withLock { count -> Int in
      count += 1
      return count
    }
    out("listen")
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

let store = FindStore(folder: URL(fileURLWithPath: arguments[3], isDirectory: true))
let session = arguments[4]
let said = SaidNow()
// The app's own server, fed as the app feeds it: nothing is known of what is ahead here.
let link = PhoneLinkServer(port: linkPort) {
  let now = ProcessInfo.processInfo.systemUptime
  let interview = said.read(now: now)
  return PhoneLinkWire.State(seq: 0, clock: now, interview: interview.interview, reason: interview.reason, since: interview.since, ahead: .unknown, person: nil, aheadAge: nil)
}
var timing = OfflineInterview.Timing()
timing.answerGapS = 0.5
timing.answerWaitS = 1.5
let routine = OfflineRoutine(
  tell: { interview, reason in said.set(interview, reason: reason) },
  robot: {
    let status = link.status
    guard let answer = status.answer, let at = status.answerAt else { return nil }
    return (answer, ProcessInfo.processInfo.systemUptime - at)
  },
  voice: StandInVoice(), ears: StandInEars(arguments[5].split(separator: "|").map(String.init)), eyes: StandInEyes(), store: store,
  session: { session }, rule: .everyLoss, hearing: "stand-in", timing: timing)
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
