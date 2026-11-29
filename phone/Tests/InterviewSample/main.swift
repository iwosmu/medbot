import Foundation
import Network

// The interview without connection, on the laptop (tests/test_phone_interview.py).
//   interview-sample logic QUESTIONS_JSON          scenarios with a fake voice and a fake recogniser
//   interview-sample file QUESTIONS_JSON DIR       two interviews written as the phone writes them
//   interview-sample send DIR SESSION PORT         one saved interview sent to medbot
//   interview-sample wire ACK_JSON...              a pose with "interview", and how the app reads acks

/// The fake voice speaks 12 characters a second. The fake person answers each question as the scenario says.
struct Person {
  /// For question i: nil = silent; else (seconds after listening starts, seconds of talk, words).
  var answer: (Int) -> (delay: Double, length: Double, words: String)?
  /// Loud while the phone speaks question i, from this second of the line, for this long (to speak over it).
  var over: (Int) -> (at: Double, length: Double, words: String)? = { _ in nil }
  /// A sound in the tail after question i (the phone's own echo): seconds after the line ended.
  var echo: Bool = false
}

struct Run {
  var logic: InterviewLogic
  var now = 1_764_369_000.0  // a wall clock
  var log: [String] = []
  var speakingUntil: Double?
  var speakingLine = ""
  var listening = false
  var heardWhileSpeaking = false
  var spokeAt = 0.0
  var person: Person
  var listenedAt: Double?
  var question = -1
  var tailEnd: Double?

  mutating func apply(_ actions: [InterviewAction]) {
    for a in actions {
      switch a {
      case .say(let text):
        if listening { heardWhileSpeaking = true }
        speakingUntil = now + Double(text.count) / 12
        speakingLine = text
        spokeAt = now
        if let i = logic.script.questions.firstIndex(of: text) { question = i }
        log.append("say \(text)")
      case .stopSpeaking:
        speakingUntil = nil
        tailEnd = now
        log.append("stop-speaking")
      case .listen:
        if speakingUntil != nil { heardWhileSpeaking = true }
        listening = true
        listenedAt = now
        log.append("listen")
      case .stopListening:
        listening = false
        log.append("stop-listening")
      case .ended(let why):
        log.append("ended \(why.rawValue)")
      }
    }
  }

  mutating func go(until limit: Double, linkBackAt: Double? = nil, stopAt: Double? = nil) {
    let start = now
    apply(logic.start(now: now))
    var linkBack = linkBackAt
    var stop = stopAt
    while logic.isRunning && now - start < limit {
      now += 0.05
      if let at = linkBack, now - start >= at {
        linkBack = nil
        apply(logic.linkBack(now: now))
      }
      if let at = stop, now - start >= at {
        stop = nil
        apply(logic.stop(now: now))
      }
      if let until = speakingUntil, now >= until {
        speakingUntil = nil
        tailEnd = now
        apply(logic.finishedSpeaking(now: now))
      }
      // The microphone: the person's voice, over the phone's line or as an answer, and the phone's own echo.
      var loud = false
      var said: String?
      if question >= 0, let over = person.over(question), logic.script.questions[question] == speakingLine {
        let t = now - spokeAt
        if t >= over.at && t < over.at + over.length {
          loud = true
          let words = over.words.split(separator: " ")
          if listening, !words.isEmpty {
            let share = (t - over.at) / over.length
            said = words.prefix(max(1, Int((Double(words.count) * share).rounded(.up)))).joined(separator: " ")
          }
        }
      }
      if person.echo, let end = tailEnd, now - end < 0.4 { loud = true }
      if listening, let from = listenedAt, question >= 0, let a = person.answer(question) {
        let t = now - from
        if t >= a.delay && t < a.delay + a.length {
          loud = true
          let share = (t - a.delay) / a.length
          let words = a.words.split(separator: " ")
          said = words.prefix(max(1, Int((Double(words.count) * share).rounded(.up)))).joined(separator: " ")
        }
      }
      apply(logic.sound(now: now, loud: loud))
      if let said, logic.recognises { apply(logic.heard(now: now, text: said)) }
      apply(logic.tick(now: now))
    }
  }
}

func load(_ path: String) -> InterviewScript {
  guard let script = InterviewScript.load(try! Data(contentsOf: URL(fileURLWithPath: path))) else { fatalError("questions.json") }
  return script
}

func summary(_ name: String, _ r: Run) -> String {
  let qa = r.logic.asked.map { "\($0.question)=\($0.answer.map { "[\($0)]" } ?? "-")" }.joined(separator: "|")
  return "\(name) end=\(r.logic.end?.rawValue ?? "running") answers=\(r.logic.answers) asked=\(r.logic.asked.count) heard-itself=\(r.heardWhileSpeaking) seconds=\(Int(((r.logic.endedAt ?? r.now) - (r.logic.startedAt ?? r.now)).rounded())) qa=\(qa)"
}

let words = ["Yes I can hear you", "the test person", "My left leg", "No I cannot", "My brother is here"]
let answersAll = Person(answer: { i in (1.0, 2.0, words[i]) })

@MainActor func scenarios(_ script: InterviewScript) -> [(String, Run)] {
  var out: [(String, Run)] = []
  func run(_ name: String, _ person: Person, recognises: Bool = true, rules: InterviewRules = InterviewRules(), limit: Double = 700,
           linkBackAt: Double? = nil, stopAt: Double? = nil) {
    var r = Run(logic: InterviewLogic(script: script, rules: rules, recognises: recognises), person: person)
    r.go(until: limit, linkBackAt: linkBackAt, stopAt: stopAt)
    out.append((name, r))
  }
  run("all", answersAll)
  run("silent", Person(answer: { _ in nil }))
  run("one-then-silent", Person(answer: { i in i == 0 ? (1.0, 1.5, "yes") : nil }))
  run("speaks-over", Person(answer: { i in i == 2 ? nil : (1.0, 2.0, words[i]) }, over: { i in i == 2 ? (0.5, 2.5, "my left leg") : nil }))
  run("blip", Person(answer: { i in (1.0, 2.0, words[i]) }, over: { i in i == 1 ? (0.3, 0.2, "") : nil }))
  run("echo", Person(answer: { _ in nil }, echo: true))
  run("sound-only", answersAll, recognises: false)
  run("link-back", Person(answer: { i in i == 1 ? (1.0, 20.0, "the test person and I am stuck under the table and") : (1.0, 2.0, words[i]) }), linkBackAt: 12)
  run("time-up", Person(answer: { i in (1.0, 2.0, words[i]) }), rules: InterviewRules(totalS: 15))
  run("stopped", answersAll, stopAt: 6)
  run("long-answer", Person(answer: { i in i == 0 ? (0.5, 40.0, "and then and then and then") : (1.0, 2.0, words[i]) }))
  return out
}

let args = CommandLine.arguments
switch args.count > 1 ? args[1] : "" {
case "logic":
  let script = load(args[2])
  print("script", script.questions.joined(separator: "|"))
  for (name, r) in scenarios(script) {
    print(summary(name, r))
    print("\(name)-log", r.log.joined(separator: " / "))
    print("\(name)-turns", r.logic.turns.map { "\($0.channel):\($0.text)" }.joined(separator: " / "))
  }
  print("reasons", [InterviewEnd.done, .noAnswer, .timeUp, .linkBack, .stopped].map { "\($0.rawValue)=\($0.robotReason)" }.joined(separator: " "))

case "file":
  let script = load(args[2])
  let store = InterviewStore(folder: URL(fileURLWithPath: args[3]))
  for (name, recognised) in [("all", true), ("sound-only", false)] {
    var r = Run(logic: InterviewLogic(script: script, recognises: recognised), person: answersAll)
    r.go(until: 700)
    let id = "ph_test_" + name
    let data = InterviewFile.make(id: id, logic: r.logic, language: "en-US", recognisedOnDevice: recognised, audioStart: r.logic.startedAt! - 0.2)
    try! store.save(data, id: id)
    // A stand-in for the sound: an MPEG-4 file's head and some bytes.
    try! (Data([0, 0, 0, 24]) + Data("ftypM4A ".utf8) + Data(repeating: 7, count: 2000)).write(to: store.audio(id))
  }
  let list = store.list()
  print("list", list.map { "\($0.id):\($0.answers)/\($0.questions):\($0.recognisedOnDevice):\($0.ended):\($0.hasAudio):\($0.sent)" }.joined(separator: " "))
  store.markSent("ph_test_sound-only")
  print("sent", store.list().filter(\.sent).map(\.id).joined(separator: ","))
  try! Data(contentsOf: store.json("ph_test_all")).write(to: store.json("ph_test_gone"))
  try! Data(contentsOf: store.audio("ph_test_all")).write(to: store.audio("ph_test_gone"))
  print("before-delete", store.list().map(\.id).joined(separator: ","))
  store.delete("ph_test_gone")
  print("after-delete", store.list().map(\.id).joined(separator: ","))

case "send":
  let store = InterviewStore(folder: URL(fileURLWithPath: args[2]))
  let session = UUID(uuidString: args[3])!
  let port = UInt16(args[4])!
  let routes = [Route(address: "127.0.0.1", port: port, via: .wifi)]
  for info in store.list() {
    let outcome = await InterviewUpload.send(info, session: session, to: routes)
    print(info.id, outcome)
  }

case "wire":
  let session = UUID(uuidString: "3F2504E0-4F89-41D3-9A0C-0305E82C3301")!
  for state in [InterviewMessage(state: "running", why: "done", since: 1_764_369_000.25), InterviewMessage(state: "ended", why: "no_answer", since: 1_764_369_100)] {
    let pose = PoseMessage(
      seq: 1, session: session, ts: 1, wall: 1_764_369_200, p: .zero, q: SIMD4(0, 0, 0, 1), track: .normal, front: nil, interview: state)
    print("pose", String(decoding: pose.encoded()!, as: UTF8.self))
  }
  for text in args.dropFirst(2) {
    let ack = AckMessage(datagram: Data(text.utf8))
    print("ack", ack.map { "\($0.seq) \($0.talkWhenLost.map { "\($0)" } ?? "none")" } ?? "nil")
  }

default:
  print("interview-sample logic Q | file Q DIR | send DIR SESSION PORT")
  exit(2)
}
