import Foundation

// The interview without connection: what tests/test_phone_interview.py checks of the app's own code that
// tests/test_phone_find.py does not. Compiled on the laptop with the app's Offline/ and Wire/ files.
//
//   interview-sample questions        the questions as the app reads them (questions.json: MEDBOT_QUESTIONS, else
//                                     src/medbot/voice/questions.json from the folder it runs in), and whether it starts
//   interview-sample linkback         the link comes back while the phone asks: one last line, then the end
//   interview-sample wire ACK_JSON... a pose with "interview", and how the app reads the laptop's acks

let args = CommandLine.arguments

func show(_ actions: [OfflineInterview.Action]) -> String {
  actions.map { action -> String in
    switch action {
    case .say(let text): "say \(text)"
    case .listen: "listen"
    case .stopListening: "stop-listening"
    case .picture: "picture"
    case .finish(let reason): "finish \(reason.rawValue)"
    }
  }.joined(separator: " / ")
}

switch args.count > 1 ? args[1] : "" {
case "questions":
  print("ready \(OfflineWords.ready)")
  print("questions \(OfflineWords.questions.joined(separator: "|"))")
  print("others \(OfflineWords.others)")
  print("others_more \(OfflineWords.othersMore)")
  var interview = OfflineInterview(placeKnown: true)
  print("start \(show(interview.start(now: 0)))")

case "linkback":
  // In the middle of an answer: what was heard so far is kept, the line is said, and then it ends as the operator's.
  var interview = OfflineInterview(placeKnown: true)
  _ = interview.start(now: 0)
  _ = interview.spoken(now: 5)
  interview.heard("my leg is", now: 6)
  print("back \(show(interview.linkBack(now: 7)))")
  print("again \(show(interview.linkBack(now: 7.5)))")  // once only
  print("spoken \(show(interview.spoken(now: 9)))")
  print("turns " + interview.turns.map { "\($0.channel):\($0.text)" }.joined(separator: " / "))
  print("phase \(interview.phase)")
  // Before it started, and after it ended: nothing.
  var idle = OfflineInterview(placeKnown: true)
  print("idle \(show(idle.linkBack(now: 1)))")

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
  print("interview-sample questions | linkback | wire ACK_JSON...")
  exit(2)
}
