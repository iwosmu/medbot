@preconcurrency import AVFoundation
import Foundation
import Synchronization

/// The live call's sound on the phone (issue #6): the phone's microphone to
/// the laptop's MediaMTX ("phone-mic"), and the operator's voice
/// ("phone-speaker") and the robot's ("phone-robot-ahead") from it, both to
/// the loudspeaker. Opus over RTSP (RTSPSound, OpusCoder).
///
/// The robot's voice comes a whole line ahead of its time, and the phone plays
/// it evenly from its own store: a network that stalls for a second (a relay,
/// a busy wifi) is not heard. The operator's voice is live, so its store is
/// short; it grows after a stall and shrinks again in the pauses (Ear).
///
/// One AVAudioEngine with Apple's voice processing on the microphone: the
/// echo canceller takes what the loudspeaker plays out of what the microphone
/// hears, so the operator does not hear their own voice back. With
/// `inTurns` the microphone also sends silence while the laptop's sound
/// plays, and for turnHangover after it.
///
/// No sound is kept: the microphone's frames go to the coder and the network,
/// and what comes is played and dropped.
nonisolated final class VoiceLink: Sendable {
  struct Status: Sendable, Equatable {
    var isOn = false
    var host: String?
    /// The microphone's sound goes out now (not silence for a turn).
    var micLive = false
    /// The microphone is held shut: the laptop's sound plays (inTurns).
    var micHeldForTurn = false
    /// How loud, 0 to 1, over the last moment: the microphone, the operator, the robot.
    var micLevel: Float = 0
    var operatorLevel: Float = 0
    var robotLevel: Float = 0
    var mic = RTSPSound.Status()
    var operatorLine = RTSPSound.Status()
    var robot = RTSPSound.Status()
    /// Why the sound could not start; nil when it runs or is off.
    var problem: String?
  }

  /// medbot's own MediaMTX (mediamtx.yml).
  static let port: UInt16 = 8554
  static let micPath = "phone-mic"
  static let operatorPath = "phone-speaker"
  /// The robot's voice, each line sent as soon as it is made (mediamtx.yml). "phone-robot" is the same voice at its
  /// own pace, for the operator's page.
  static let robotPath = "phone-robot-ahead"
  /// In turns: the microphone stays shut this long after the laptop's sound ends.
  static let turnHangover = 0.3
  /// A frame louder than this (root mean square) is speech, not the silence the senders send between words.
  static let speechLevel: Float = 0.005

  private struct Running {
    var generation: Int
    var engine: AVAudioEngine
    var mic: RTSPSound
    var operatorLine: RTSPSound
    var robot: RTSPSound
    var ears: [Ear]
    var host: String
    var observer: NSObjectProtocol?
  }

  private let lifecycle = Mutex(())
  private let generation = Mutex(0)
  private let running = Mutex<Running?>(nil)
  private let turns = Mutex(Turns())
  private let micLevel = Level()
  private let problem = Mutex<String?>(nil)

  private struct Turns {
    var inTurns = false
    var laptopUntil: TimeInterval = 0
    var held = false
    var live = false
  }

  var host: String? { running.withLock { $0?.host } }

  var status: Status {
    let (host, sounds, ears) = running.withLock { running -> (String?, [RTSPSound.Status], [Ear]) in
      guard let running else { return (nil, [], []) }
      return (running.host, [running.mic.status, running.operatorLine.status, running.robot.status], running.ears)
    }
    var status = Status()
    status.problem = problem.withLock { $0 }
    guard let host, sounds.count == 3, ears.count == 2 else { return status }
    let now = ProcessInfo.processInfo.systemUptime
    status.isOn = true
    status.host = host
    (status.mic, status.operatorLine, status.robot) = (sounds[0], sounds[1], sounds[2])
    turns.withLock { turns in
      status.micHeldForTurn = turns.held
      status.micLive = turns.live && !turns.held && status.mic.isLive
    }
    status.micLevel = micLevel.value(now: now)
    status.operatorLevel = ears[0].level.value(now: now)
    status.robotLevel = ears[1].level.value(now: now)
    return status
  }

  func setInTurns(_ on: Bool) { turns.withLock { $0.inTurns = on } }

  /// Start the sound to and from the MediaMTX at host; again with a new host, it moves there.
  /// false: it could not start (status.problem says why).
  @discardableResult
  func start(host: String, inTurns: Bool, port: UInt16 = VoiceLink.port) -> Bool {
    lifecycle.withLock { _ in
      stopLocked(handBack: false)
      turns.withLock { $0 = Turns(inTurns: inTurns) }
      do {
        #if os(iOS)
          // Record and play, through the loudspeaker; voiceChat: the phone's own echo canceller.
          let session = AVAudioSession.sharedInstance()
          try session.setCategory(.playAndRecord, mode: .voiceChat, options: [.defaultToSpeaker])
          try session.setActive(true)
        #endif
        let engine = AVAudioEngine()
        try engine.inputNode.setVoiceProcessingEnabled(true)
        let format = engine.inputNode.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0 else { throw Failure.words("this device has no microphone") }
        // The operator: 120 ms to start, 1 s at most, back to 200 ms in the pauses. The robot: a whole line, up to 30 s.
        guard let pipe = MicPipe(from: format), let operatorEar = Ear(start: 6, most: 50, keep: 10),
          let robotEar = Ear(start: 5, most: 1500, ahead: true)
        else {
          throw Failure.words("the Opus coder could not be made")
        }
        let mic = RTSPSound(host: host, port: port, path: Self.micPath, mode: .send)
        let operatorLine = RTSPSound(
          host: host, port: port, path: Self.operatorPath, mode: .listen,
          heard: { [weak self] in self?.heard($0, by: operatorEar) }, lost: { operatorEar.reset() })
        let robot = RTSPSound(
          host: host, port: port, path: Self.robotPath, mode: .listen,
          heard: { [weak self] in self?.heard($0, by: robotEar) }, lost: { robotEar.reset() })
        for ear in [operatorEar, robotEar] {
          engine.attach(ear.player)
          engine.connect(ear.player, to: engine.mainMixerNode, format: OpusCoder.pcm)
        }
        engine.inputNode.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buffer, _ in
          guard let self else { return }
          for frame in pipe.frames(from: buffer) { self.spoke(frame, encoder: pipe.encoder, to: mic) }
        }
        engine.prepare()
        do {
          try engine.start()
        } catch {
          engine.inputNode.removeTap(onBus: 0)
          throw error
        }
        operatorEar.player.play()
        robotEar.player.play()
        // A new route (a headset in or out, another app's sound) stops the engine: start again on the same host.
        let generation = self.generation.withLock {
          $0 &+= 1
          return $0
        }
        let observer = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main) {
          [weak self] _ in
          guard let self, let host = self.running.withLock({ $0?.generation == generation ? $0?.host : nil }) else { return }
          let inTurns = self.turns.withLock { $0.inTurns }
          self.start(host: host, inTurns: inTurns, port: port)
        }
        running.withLock {
          $0 = Running(
            generation: generation, engine: engine, mic: mic, operatorLine: operatorLine, robot: robot, ears: [operatorEar, robotEar],
            host: host, observer: observer)
        }
        problem.withLock { $0 = nil }
        mic.start()
        operatorLine.start()
        robot.start()
        return true
      } catch {
        let words = (error as? Failure).map { if case .words(let words) = $0 { words } else { "" } } ?? error.localizedDescription
        problem.withLock { $0 = "The sound could not start: \(words)." }
        #if os(iOS)
          try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        #endif
        return false
      }
    }
  }

  /// Everything off: no microphone, no network. handBack: the phone's sound is handed back to
  /// other apps; false when the interview without connection takes it over at once (its voice
  /// may already speak, and a hand-back would cut it).
  func stop(handBack: Bool = true) {
    lifecycle.withLock { _ in stopLocked(handBack: handBack) }
  }

  private func stopLocked(handBack: Bool) {
    problem.withLock { $0 = nil }
    guard let running = running.withLock({ running -> Running? in
      defer { running = nil }
      return running
    }) else { return }
    if let observer = running.observer { NotificationCenter.default.removeObserver(observer) }
    running.mic.close()
    running.operatorLine.close()
    running.robot.close()
    for ear in running.ears { ear.stop() }
    running.engine.inputNode.removeTap(onBus: 0)
    running.engine.stop()
    #if os(iOS)
      if handBack { try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation) }
    #endif
  }

  private enum Failure: Error { case words(String) }

  // MARK: The sound's own threads

  /// One 20 ms frame of the microphone (the tap's thread).
  private func spoke(_ frame: [Float], encoder: OpusEncoder, to mic: RTSPSound) {
    let now = ProcessInfo.processInfo.systemUptime
    micLevel.add(OpusCoder.level(frame), now: now)
    let held = turns.withLock { turns in
      turns.held = turns.inTurns && now < turns.laptopUntil
      turns.live = true
      return turns.held
    }
    if held {
      mic.send(OpusRTP.silence)
    } else if let packet = encoder.encode(frame) {
      mic.send(packet)
    }
  }

  /// One packet from the laptop (the listener's queue).
  private func heard(_ packet: RTPPacket, by ear: Ear) {
    let (level, cut) = ear.play(packet)
    let now = ProcessInfo.processInfo.systemUptime
    // The robot cut its line: what held the microphone shut is not played any more.
    if cut { turns.withLock { $0.laptopUntil = min($0.laptopUntil, now + Self.turnHangover) } }
    guard let level, level > Self.speechLevel else { return }
    let until = now + ear.queuedSeconds + Self.turnHangover
    turns.withLock { $0.laptopUntil = max($0.laptopUntil, until) }
  }
}

/// How loud a sound was over the last moment: the loudest frame, fading.
nonisolated final class Level: Sendable {
  private let state = Mutex<(value: Float, at: TimeInterval)>((0, 0))

  func add(_ level: Float, now: TimeInterval) {
    state.withLock { state in
      let faded = state.value * Float(max(0, 1 - (now - state.at) * 3))
      state = (max(level, faded), now)
    }
  }

  func value(now: TimeInterval) -> Float {
    state.withLock { state in state.value * Float(max(0, 1 - (now - state.at) * 3)) }
  }
}

/// The microphone's buffers, in whatever format the device gives, to 20 ms
/// frames at 48 kHz, one channel. Used on the tap's thread only.
nonisolated final class MicPipe: @unchecked Sendable {
  // @unchecked: the converter, the coder and the samples are used on the tap's thread only.
  let encoder: OpusEncoder
  private let converter: AVAudioConverter
  private let ratio: Double
  private var samples: [Float] = []

  init?(from format: AVAudioFormat) {
    guard let converter = AVAudioConverter(from: format, to: OpusCoder.pcm), let encoder = OpusEncoder() else { return nil }
    converter.downmix = true
    self.converter = converter
    self.encoder = encoder
    ratio = OpusCoder.pcm.sampleRate / format.sampleRate
  }

  func frames(from buffer: AVAudioPCMBuffer) -> [[Float]] {
    let capacity = AVAudioFrameCount((Double(buffer.frameLength) * ratio).rounded(.up)) + 64
    guard let output = AVAudioPCMBuffer(pcmFormat: OpusCoder.pcm, frameCapacity: capacity) else { return [] }
    var given = false
    var error: NSError?
    _ = converter.convert(to: output, error: &error) { _, status in
      if given {
        status.pointee = .noDataNow
        return nil
      }
      given = true
      status.pointee = .haveData
      return buffer
    }
    guard error == nil, let channel = output.floatChannelData?[0] else { return [] }
    samples += UnsafeBufferPointer(start: channel, count: Int(output.frameLength))
    var frames: [[Float]] = []
    while samples.count >= OpusRTP.frameSamples {
      frames.append(Array(samples.prefix(OpusRTP.frameSamples)))
      samples.removeFirst(OpusRTP.frameSamples)
    }
    return frames
  }
}

/// One sound from the laptop: decoded, held back against the network's bursts
/// (Playout), and played.
///
/// `ahead`: the sender sends each line ahead of its time and a jump of its
/// clock when it cuts the line (FlushWatch). Its silence between lines only
/// keeps the path open and is not played, so a line starts as soon as it comes.
nonisolated final class Ear: @unchecked Sendable {
  // @unchecked: the decoder is used on the listener's queue only; the store is behind its lock;
  // an AVAudioPlayerNode takes buffers from any thread.
  let player = AVAudioPlayerNode()
  let level = Level()
  private let decoder: OpusDecoder
  private let ahead: Bool
  private let on = Mutex(true)

  private struct Store {
    var playout: Playout<AVAudioPCMBuffer>
    var watch = FlushWatch()
    /// Goes up when what waits is thrown away: a buffer of an older round that ends is not counted.
    var round = 0
  }
  private let store: Mutex<Store>

  init?(start: Int = 3, most: Int = 10, keep: Int? = nil, ahead: Bool = false) {
    guard let decoder = OpusDecoder() else { return nil }
    self.decoder = decoder
    self.ahead = ahead
    store = Mutex(Store(playout: Playout(start: start, most: most, keep: keep)))
  }

  /// What waits to be played, in seconds.
  var queuedSeconds: Double { Double(store.withLock { $0.playout.queued }) * Double(OpusRTP.frameSamples) / Double(OpusRTP.clockRate) }

  /// One packet. level: how loud it is; nil when it is not played (it could not be read, or it is the sender's
  /// own silence between lines). cut: the sender cut its line, and what waited was thrown away.
  func play(_ packet: RTPPacket) -> (level: Float?, cut: Bool) {
    guard on.withLock({ $0 }) else { return (nil, false) }
    var cut = false
    if ahead {
      if store.withLock({ $0.watch.isFlush(packet.timestamp) }) {
        flush()
        cut = true
      }
      if packet.payload == OpusRTP.silence { return (nil, cut) }
    }
    guard let buffer = decoder.decode(packet.payload) else { return (nil, cut) }
    let loudness = OpusCoder.level(UnsafeBufferPointer(start: buffer.floatChannelData![0], count: Int(buffer.frameLength)))
    level.add(loudness, now: ProcessInfo.processInfo.systemUptime)
    let quiet = loudness <= VoiceLink.speechLevel
    let (now, round) = store.withLock { ($0.playout.arrived(buffer, quiet: quiet), $0.round) }
    for buffer in now {
      player.scheduleBuffer(buffer, completionCallbackType: .dataPlayedBack) { [weak self] _ in
        self?.store.withLock { if $0.round == round { $0.playout.played() } }
      }
    }
    return (loudness, cut)
  }

  /// The sender is gone: what waits is not played, and the next sender's clock starts anywhere.
  func reset() {
    flush()
    store.withLock { $0.watch.reset() }
  }

  func stop() {
    on.withLock { $0 = false }
    player.stop()
    store.withLock {
      $0.round += 1
      $0.playout.reset()
    }
  }

  /// Throw away what waits to be played. The lock is not held while the player stops: the player then calls
  /// back for every buffer it drops, and those calls take the lock.
  private func flush() {
    let had = store.withLock { store -> Bool in
      let had = store.playout.queued > 0
      store.round += 1
      store.playout.reset()
      return had
    }
    guard had else { return }
    player.stop()
    if on.withLock({ $0 }), player.engine?.isRunning == true { player.play() }
  }
}
