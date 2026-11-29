import AVFoundation
import Foundation
import Speech

// The interview with no connection, to talk to on a Mac: the same rules, ears
// and voice written for the phone (phone/MedbotPhone/Offline/), with this computer's
// microphone and loudspeaker in place of the phone's. No robot, no link, no
// camera: the interview is started by hand, and its find is written to a folder.
//
//   scripts/talk-offline.sh check          what this Mac can do, with no prompt and no sound
//   scripts/talk-offline.sh talk [FOLDER] [LOCALE]
//
// The first "talk" asks for the microphone and for speech recognition.

func out(_ line: String) {
  print(line)
  fflush(stdout)
}

let arguments = CommandLine.arguments
let mode = arguments.count > 1 ? arguments[1] : ""

if mode == "check" {
  let speech = ["notDetermined", "denied", "restricted", "authorized"]
  out("speech recognition allowed: \(speech[min(SFSpeechRecognizer.authorizationStatus().rawValue, 3)])")
  out("microphone allowed: \(speech[min(AVCaptureDevice.authorizationStatus(for: .audio).rawValue, 3)].replacingOccurrences(of: "restricted", with: "restricted"))")
  for identifier in ["en-US", "en-GB", "pl-PL", "de-DE", "fr-FR", "es-ES"] {
    let recognizer = SFSpeechRecognizer(locale: Locale(identifier: identifier))
    let voice = AVSpeechSynthesisVoice(language: identifier)
    out("\(identifier): recognizer \(recognizer == nil ? "none" : "yes"), on this device \(recognizer?.supportsOnDeviceRecognition == true ? "yes" : "no"), available now \(recognizer?.isAvailable == true ? "yes" : "no"), voice \(voice.map { "\($0.name) (\($0.language))" } ?? "none")")
  }
  out("ready (en-US): \(SpeechEars.ready().words)")
  exit(0)
}

guard mode == "talk" else {
  out("usage: talk-sample check | talk [FOLDER] [LOCALE]")
  exit(2)
}

/// No camera here: no picture, no place, and nobody is seen.
final class NoEyes: FindEyes {
  func picture() -> Data? { nil }
  func place() -> FindPlace? { nil }
  func person() -> Bool? { nil }
}

/// The voice, with each line printed as it is said.
final class PrintedVoice: FindVoice {
  let voice: SpokenVoice
  init(_ voice: SpokenVoice) { self.voice = voice }
  func say(_ text: String, done: @escaping @Sendable (Bool) -> Void) {
    out("\nCERBER: \(text)")
    voice.say(text, done: done)
  }
  func stop() { voice.stop() }
}

let folder = URL(fileURLWithPath: arguments.count > 2 ? arguments[2] : NSTemporaryDirectory() + "medbot-talk", isDirectory: true)
let locale = Locale(identifier: arguments.count > 3 ? arguments[3] : "en-US")
let store = FindStore(folder: folder)
let routine = OfflineRoutine(
  tell: { _, _ in }, robot: { nil },  // there is no robot here
  voice: PrintedVoice(SpokenVoice(language: locale.identifier == "en-US" ? "en-GB" : locale.identifier)), ears: SpeechEars(locale: locale), eyes: NoEyes(),
  store: store, session: { "00000000-0000-4000-8000-000000000000" }, rule: .everyLoss, language: String(locale.identifier.prefix(2)),
  hearing: "apple, on device (a Mac)")

out("Asking for the microphone and speech recognition…")
SpeechEars.ask { allowed in
  let ready = SpeechEars.ready(locale: locale)
  guard allowed, ready.ok else {
    out("Cannot listen: \(ready.words).")
    exit(1)
  }
  out("Ready: \(ready.words). Answer aloud after each question. Ctrl-C ends it.")
  routine.begin()
}

// The main thread stays free: the voice's "I have finished" comes there.
let timer = DispatchSource.makeTimerSource(queue: .global())
nonisolated(unsafe) var lastHeard = ""
nonisolated(unsafe) var wasRunning = false
timer.schedule(deadline: .now() + 0.2, repeating: 0.2)
timer.setEventHandler {
  let status = routine.status
  if status.hearing != lastHeard {
    lastHeard = status.hearing
    if !status.hearing.isEmpty { out("   heard: \(status.hearing)") }
  }
  if status.running { wasRunning = true }
  if wasRunning, !status.running {
    out("\n\(status.words)")
    if let id = store.unsent().last, let (record, _) = store.load(id), let find = FindRecord.decoded(record) {
      out("The find, as the laptop would get it (\(folder.path)/\(id)/find.json):")
      for turn in find.turns { out("  \(turn.channel == "robot" ? "CERBER" : "PERSON"): \(turn.text)") }
    }
    exit(0)
  }
}
timer.resume()
dispatchMain()
