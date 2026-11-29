import SwiftUI

/// One screen, for a tired person: a state line that says what is going on and
/// what to do, the four steps of a session with the done ones ticked, and one
/// big button for the next step. Everything else is smaller, below, or behind
/// the Details fold. The camera picture stays behind it all.
struct ContentView: View {
  @State private var model = AppModel()
  @Environment(\.scenePhase) private var scenePhase

  var body: some View {
    ZStack(alignment: .leading) {
      CameraPreview(session: model.session)
        .ignoresSafeArea()
      if !model.isStreaming {
        // No picture while stopped: the AR session, and so the camera, is off.
        Color.black.opacity(0.75).ignoresSafeArea()
      }
      VStack(spacing: 0) {
        FullBanner(fill: model.scanFill)
        InterviewBanner(model: model)
        MicrophoneBand(status: model.voiceStatus)
        HStack(alignment: .top, spacing: 0) {
          GuidePanel(model: model)
          Spacer(minLength: 8)
          SidePanel(model: model)
        }
        .padding(.vertical, 8)
      }
    }
    .preferredColorScheme(.dark)
    // A scan that fills up must be felt, not only seen: the phone is in a hand, the eyes on the room.
    .sensoryFeedback(trigger: model.scanFill) { _, fill in
      switch fill {
      case .full: .error
      case .nearly: .warning
      case .room: nil
      }
    }
    .onAppear { model.opened() }
    .onChange(of: scenePhase) { _, phase in
      model.scenePhaseChanged(to: phase)
    }
  }
}

/// Across the whole screen when the scan is nearly full (amber) or full (red):
/// what to do, in words nobody can miss.
private struct FullBanner: View {
  let fill: AppModel.ScanFill

  var body: some View {
    if fill != .room {
      Label(fill == .full ? AppModel.fullWords : AppModel.nearlyWords, systemImage: fill == .full ? "exclamationmark.octagon.fill" : "exclamationmark.triangle.fill")
        .font(.title3.bold())
        .foregroundStyle(fill == .full ? Color.white : .black)
        .frame(maxWidth: .infinity, alignment: .leading)
        .fixedSize(horizontal: false, vertical: true)
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
        .background(fill == .full ? Color.red : .orange)
        .accessibilityAddTraits(.isHeader)
    }
  }
}

private struct GuidePanel: View {
  @Bindable var model: AppModel
  @FocusState private var typing: Bool
  @State private var confirmClear = false
  @State private var confirmNewPlace = false

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 12) {
        StateLine(model: model)
        StepsRow(steps: model.steps)

        if !model.isStreaming { address }

        Button {
          typing = false
          model.doNext()
        } label: {
          Label(nextTitle, systemImage: nextSymbol)
            .font(.title3.bold())
            .frame(maxWidth: .infinity, minHeight: 44)
        }
        .buttonStyle(.borderedProminent)
        .controlSize(.extraLarge)
        .tint(nextTint)
        .disabled(!nextEnabled)
        .accessibilityHint(model.stateLine.words)

        secondary

        if let send = model.scanSend, send.kind != .problem || model.next.step != .send {
          Label(send.words, systemImage: send.kind == .done ? "checkmark.circle.fill" : send.kind == .problem ? "exclamationmark.triangle.fill" : "arrow.up.circle")
            .foregroundStyle(send.kind == .done ? Color.green : send.kind == .problem ? .yellow : .primary)
            .fixedSize(horizontal: false, vertical: true)
        }

        if model.scan.points == 0 && !model.scan.isOn {
          ScanTips(expanded: model.next == .startScan)
        }

        SavedScans(model: model)
        SavedInterviews(model: model)

        DisclosureGroup("Details and settings") {
          settings
            .padding(.top, 6)
        }
      }
      .font(.body)
      .padding(14)
    }
    .scrollBounceBehavior(.basedOnSize)
    .frame(width: 380)
    .background(.regularMaterial, in: .rect(cornerRadius: 18))
    .sheet(item: $model.exportedScan) { scan in
      ShareSheet(url: scan.url)
    }
    .confirmationDialog("Clear the scan?", isPresented: $confirmClear, titleVisibility: .visible) {
      Button("New empty scan, keep this one in Saved scans") { model.clearScan(deleteToo: false) }
      Button("New empty scan, delete this one", role: .destructive) { model.clearScan(deleteToo: true) }
    } message: {
      Text("Connect and Stop never clear the scan. It is saved on this phone every few seconds.")
    }
    .confirmationDialog("Start a new place here?", isPresented: $confirmNewPlace, titleVisibility: .visible) {
      Button("New place here") { model.resetOrigin() }
    } message: {
      Text(
        "The phone stops looking for the saved place. A map made from now on will not fit the robot's saved place until you save this one."
          + (model.snapshot.lookingForPlace
            ? "\nThis ends the search for the saved place. Not found yet? Hold the phone in your hand at chest height and look slowly around the place you scanned; mount it on the robot after it is found."
            : ""))
    }
  }

  // The laptop's address, while stopped: typed, or one tap on one that answered before.
  private var address: some View {
    VStack(alignment: .leading, spacing: 8) {
      HStack(spacing: 8) {
        TextField("Laptop address", text: $model.host)
          .keyboardType(.numbersAndPunctuation)
          .textInputAutocapitalization(.never)
          .autocorrectionDisabled()
          .focused($typing)
          .accessibilityLabel("Laptop address")
        TextField("Port", text: $model.port)
          .keyboardType(.numbersAndPunctuation)
          .focused($typing)
          .frame(minWidth: 80)
          .fixedSize(horizontal: true, vertical: false)
          .accessibilityLabel("Port")
      }
      .textFieldStyle(.roundedBorder)
      .submitLabel(.done)
      if !model.recentHosts.isEmpty {
        ScrollView(.horizontal, showsIndicators: false) {
          HStack(spacing: 8) {
            Text("Used before:").font(.footnote).foregroundStyle(.secondary)
            ForEach(model.recentHosts, id: \.self) { host in
              Button(host) {
                typing = false
                model.useRecent(host)
              }
              .buttonStyle(.bordered)
              .buttonBorderShape(.capsule)
              .tint(host == model.host ? .green : nil)
            }
          }
        }
      }
    }
  }

  @ViewBuilder private var secondary: some View {
    let next = model.next
    HStack(spacing: 8) {
      if model.isStreaming {
        Button("Stop") {
          model.stopByHand()
        }
      }
      switch next {
      case .lookingForPlace:
        Button("New place here…") { confirmNewPlace = true }
      case .savePlace where model.savedPlace != nil:
        Button("Load saved place") { model.loadPlace() }
      case .continueScan:
        Button("Send what is scanned") { model.sendScan() }
          .disabled(!model.canSendScans)
      case .send, .scanMore, .sending:
        if next != .scanMore {
          Button("Scan more") { model.toggleScan() }
            .disabled(next == .sending)
        }
        Button("Clear scan…", role: .destructive) { confirmClear = true }
          .disabled(next == .sending)
      default:
        EmptyView()
      }
    }
    .buttonStyle(.bordered)
    .controlSize(.large)
  }

  private var nextTitle: String {
    switch model.next {
    case .cannotTrack: "Cannot track here"
    case .typeAddress: "Type the address first"
    case .finding: "Looking for the laptop…"
    case .start: model.savedPlace != nil ? "Connect (in the saved place)" : "Connect"
    case .lookingForPlace: "Finding the saved place…"
    case .savePlace: "Save this place"
    case .savingPlace: "Saving the place…"
    case .startScan: "Start scan"
    case .stopScan: "Stop scan"
    case .send: "Send scan to laptop"
    case .sending: "Sending…"
    case .scanMore: "Scan more"
    case .continueScan: "Start a new scan here"
    }
  }

  private var nextSymbol: String {
    switch model.next {
    case .cannotTrack: "xmark.octagon"
    case .typeAddress: "keyboard"
    case .finding: "magnifyingglass"
    case .start: "antenna.radiowaves.left.and.right"
    case .lookingForPlace, .savingPlace: "hourglass"
    case .savePlace: "mappin.and.ellipse"
    case .startScan: "viewfinder"
    case .stopScan: "stop.fill"
    case .send, .sending: "arrow.up.circle.fill"
    case .scanMore, .continueScan: "plus.viewfinder"
    }
  }

  private var nextTint: Color {
    switch model.next {
    case .stopScan: .red
    case .startScan, .start, .continueScan: .green
    default: .accentColor
    }
  }

  private var nextEnabled: Bool {
    switch model.next {
    case .start, .startScan, .stopScan, .scanMore, .continueScan: true
    case .savePlace(let can): can
    case .send(let can): can
    default: false
    }
  }

  // The rest, for who needs it: as before, behind the fold.
  @ViewBuilder private var settings: some View {
    VStack(alignment: .leading, spacing: 10) {
      Group {
        Toggle("Find the laptop by itself (no wifi needed)", isOn: $model.findsLaptop)
        Stepper(value: $model.rate, in: Wire.rateRange, step: 5) {
          Text("Send \(model.rate) poses per second")
        }
        HStack(spacing: 8) {
          Toggle("Camera picture to port", isOn: $model.sendsVideo)
          TextField("Port", text: $model.videoPort)
            .keyboardType(.numbersAndPunctuation)
            .textFieldStyle(.roundedBorder)
            .focused($typing)
            .frame(width: 80)
            .disabled(!model.sendsVideo)
            .accessibilityLabel("Camera picture port")
        }
        DisclosureGroup("Obstacle corridor: \(model.corridorWidthCm) cm wide, up to \(model.corridorTopCm) cm; phone \(model.phoneHeightCm) cm up") {
          Stepper("\(model.corridorWidthCm) cm wide", value: $model.corridorWidthCm, in: AppModel.corridorWidthRange, step: 5)
          Stepper("Up to \(model.corridorTopCm) cm above the floor", value: $model.corridorTopCm, in: AppModel.corridorTopRange, step: 5)
          Stepper("Phone \(model.phoneHeightCm) cm above the floor (robot about 40, hand about 120)", value: $model.phoneHeightCm, in: AppModel.phoneHeightRange, step: 5)
          Text("Used until ARKit finds the floor by itself.").font(.caption).foregroundStyle(.secondary)
        }
      }
      .disabled(model.isStreaming)

      HStack(spacing: 8) {
        Button("Reset origin here") { model.resetOrigin() }
          .disabled(!model.isStreaming)
        Button(model.isSavingPlace ? "Saving…" : "Save this place") { model.savePlace() }
          .disabled(!model.isStreaming || model.isSavingPlace || !model.snapshot.mapping.canSave)
      }
      HStack(spacing: 8) {
        Button("Load saved place") {
          typing = false
          model.loadPlace()
        }
        .disabled(model.savedPlace == nil || !model.canTrack)
        Button("Clear scan…", role: .destructive) { confirmClear = true }
          .disabled(model.scan.points == 0)
      }
      StatusRows(model: model)
    }
    .buttonStyle(.bordered)
    .font(.subheadline)
  }
}

/// The one line that says what is going on, and what to do when something is wrong.
private struct StateLine: View {
  let model: AppModel

  var body: some View {
    let line = model.stateLine
    Label {
      Text(line.words).fixedSize(horizontal: false, vertical: true)
    } icon: {
      Image(systemName: line.mood == .good ? "checkmark.circle.fill" : line.mood == .problem ? "exclamationmark.triangle.fill" : "info.circle.fill")
    }
    .font(.headline)
    .foregroundStyle(line.mood == .working ? Color.primary : Color.black)
    .padding(12)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(line.mood == .good ? Color.green : line.mood == .problem ? Color.yellow : Color.white.opacity(0.14), in: .rect(cornerRadius: 12))
    .accessibilityAddTraits(.isHeader)
    .accessibilityElement(children: .combine)
  }
}

/// 1 Connect, 2 Place, 3 Scan, 4 Send: the done ones ticked, the one to do now marked.
private struct StepsRow: View {
  let steps: [(step: AppModel.Step, state: AppModel.StepState)]

  var body: some View {
    // Large text: the numbers and ticks alone, the step's name under them for the one to do now.
    ViewThatFits(in: .horizontal) {
      row(names: true)
      VStack(alignment: .leading, spacing: 4) {
        row(names: false)
        if let now = steps.first(where: { $0.state == .now }) {
          Text("Step \(now.step.rawValue + 1): \(now.step.title)").bold()
        }
      }
    }
    .font(.subheadline)
  }

  private func row(names: Bool) -> some View {
    HStack(spacing: 6) {
      ForEach(steps, id: \.step) { item in
        HStack(spacing: 4) {
          Image(systemName: item.state == .done ? "checkmark.circle.fill" : "\(item.step.rawValue + 1).circle\(item.state == .now ? ".fill" : "")")
            .foregroundStyle(item.state == .done ? Color.green : item.state == .now ? Color.accentColor : .secondary)
          if names {
            Text(item.step.title)
              .fontWeight(item.state == .now ? .bold : .regular)
              .foregroundStyle(item.state == .later ? .secondary : .primary)
              .lineLimit(1)
              .fixedSize()
          }
        }
        .frame(maxWidth: .infinity)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("Step \(item.step.rawValue + 1), \(item.step.title): \(item.state == .done ? "done" : item.state == .now ? "now" : "later")")
      }
    }
  }
}

/// How to scan a floor well. The same card is in docs/mapping.md.
private struct ScanTips: View {
  @State private var expanded: Bool

  init(expanded: Bool) {
    _expanded = State(initialValue: expanded)
  }

  static let lines = [
    "Begin in the room where the place is saved; end there too, after a loop.",
    "Walk slowly, half your normal pace, and turn slowly.",
    "Hold the phone at chest height. At each wall, tilt it up once to the top of the wall, then back down to the floor.",
    "Go through each door slowly and straight; look back into the room from the door.",
    "Glass and mirrors fool the depth sensor: walk past them, do not scan into them.",
    "Lights on. Aim at walls with things on them, not at blank walls.",
    "Follow the amber marks on the map: each is an open edge, where the scan stops. Go there until it goes. Stop only when the map says the floor is closed.",
    "One scan holds a floor of about 4,000 m²; when it is full, Start a new scan here: Send joins them.",
  ]

  var body: some View {
    DisclosureGroup(isExpanded: $expanded) {
      VStack(alignment: .leading, spacing: 6) {
        ForEach(Array(Self.lines.enumerated()), id: \.offset) { index, line in
          HStack(alignment: .firstTextBaseline, spacing: 6) {
            Text("\(index + 1).").monospacedDigit().foregroundStyle(.secondary)
            Text(line).fixedSize(horizontal: false, vertical: true)
          }
        }
      }
      .font(.subheadline)
      .padding(.top, 4)
    } label: {
      Label("How to scan a floor well", systemImage: "lightbulb")
        .font(.headline)
    }
  }
}

/// The right side: while there is a scan, the floor seen so far from above and
/// its numbers; else what the phone is connected to.
private struct SidePanel: View {
  let model: AppModel

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 10) {
        if model.scan.points > 0 || model.scan.isOn || !model.coverage.isEmpty {
          Text(model.scan.isOn ? "Scanned so far" : "This scan").font(.headline)
          CoverageMap(
            picture: model.coverage, cell: Coverage.cell,
            position: model.isStreaming ? model.snapshot.position : nil,
            forward: model.isStreaming ? model.snapshot.forward : nil,
            guide: model.guide, skipped: model.skippedHere
          )
          .frame(height: 190)
          .background(Color.black.opacity(0.55), in: .rect(cornerRadius: 10))
          if model.scan.isOn || model.goOnRead != nil, let words = model.guideWords {
            GuideLine(words: words, isOpen: model.goOnRead != nil || model.guide.nearest != nil || !model.guide.small.isEmpty || model.guide.lowWalls)
            if model.goOnRead == nil, model.guide.nearest != nil {
              Button {
                model.skipNearest()
              } label: {
                Label("I cannot go there", systemImage: "nosign")
                  .frame(maxWidth: .infinity)
              }
              .buttonStyle(.bordered)
              .tint(.white)
              .accessibilityHint("Skips the nearest open edge, such as a locked door or a glass wall")
            }
          }
          numbers
          ForEach(model.advice, id: \.self) { advice in
            Label(advice, systemImage: "exclamationmark.triangle.fill")
              .font(.subheadline.bold())
              .foregroundStyle(.yellow)
              .fixedSize(horizontal: false, vertical: true)
          }
        } else {
          Row("Laptop", model.isStreaming ? model.headline.words : (model.host.isEmpty ? "No address yet" : "\(model.host), not connected"))
          Row("Place", placeWords)
          Row("This phone", model.phoneAddress.map { "On wifi, \($0)" } ?? "On no wifi")
        }
        if let robot = model.robotWords {
          Row("Robot", robot)
        }
        InterviewControls(model: model)
        VoiceControls(model: model)
      }
      .frame(maxWidth: .infinity, alignment: .leading)
      .padding(12)
    }
    .scrollBounceBehavior(.basedOnSize)
    .frame(width: 290)
    .background(.regularMaterial, in: .rect(cornerRadius: 18))
  }

  private var numbers: some View {
    let scan = model.scan
    let minutes = Int(scan.seconds) / 60
    let seconds = Int(scan.seconds) % 60
    let mb = Double(scan.points * ScanDisk.pointBytes) / 1_000_000
    return Grid(alignment: .leading, horizontalSpacing: 10, verticalSpacing: 4) {
      GridRow {
        Text("Floor seen").foregroundStyle(.secondary)
        Text("\(Int(model.floorArea.rounded())) m²").bold().monospacedDigit()
      }
      GridRow {
        Text("Time").foregroundStyle(.secondary)
        Text(String(format: "%d:%02d", minutes, seconds)).bold().monospacedDigit()
      }
      GridRow {
        Text("Mesh blocks").foregroundStyle(.secondary)
        Text("\(model.snapshot.meshBlocks)").bold().monospacedDigit()
      }
      GridRow {
        Text("Points").foregroundStyle(.secondary)
        Text(String(format: "%.1f M of %.0f M, %.0f MB", Double(scan.points) / 1e6, Double(PointCloud.maxPoints) / 1e6, mb))
          .monospacedDigit()
      }
    }
    .font(.subheadline)
  }

  private var placeWords: String {
    guard model.isStreaming else {
      return model.savedPlace.map { "Saved \($0.savedAt.formatted(date: .abbreviated, time: .shortened))" } ?? "No place saved yet"
    }
    if model.snapshot.lookingForPlace { return "Finding the saved place" }
    return model.snapshot.map == .relocalized ? "In the saved place" : "A new place, not saved"
  }
}

/// Scan guide's line: where to scan next, or that the floor is closed.
private struct GuideLine: View {
  let words: String
  let isOpen: Bool

  var body: some View {
    Label(words, systemImage: isOpen ? "arrow.triangle.turn.up.right.diamond.fill" : "checkmark.circle.fill")
      .font(.subheadline.bold())
      .foregroundStyle(isOpen ? CoverageMap.amber : .green)
      .fixedSize(horizontal: false, vertical: true)
  }
}

/// The floor scanned so far, from above: the floor grey, walls and things
/// white, the phone a dot with its look. Up is where the camera looked when the
/// session began. Scan guide: open edges amber (the nearest bigger, with its
/// distance), skipped ones grey, and an arrow from the phone along the way to
/// the nearest.
private struct CoverageMap: View {
  static let amber = Color(red: 1, green: 0.72, blue: 0.1)
  let picture: Coverage.Picture
  let cell: Float
  let position: SIMD3<Float>?
  let forward: SIMD2<Float>?
  var guide = ScanGuide.Result()
  var skipped: [Coverage.Spot] = []

  var body: some View {
    Canvas { context, size in
      let skippedKeys = skipped.map { Coverage.key($0.x, $0.z) }
      let keys = picture.floor + picture.walls + skippedKeys
      guard !picture.isEmpty else {
        context.draw(Text("The map grows here as you scan").font(.footnote).foregroundStyle(.secondary), at: CGPoint(x: size.width / 2, y: size.height / 2))
        return
      }
      var minX = keys.map(\.x).min()!, maxX = keys.map(\.x).max()!
      var minZ = keys.map(\.z).min()!, maxZ = keys.map(\.z).max()!
      let phone = position.map { (x: Int32(($0.x / cell).rounded(.down)), z: Int32(($0.z / cell).rounded(.down))) }
      if let phone {
        minX = min(minX, phone.x); maxX = max(maxX, phone.x)
        minZ = min(minZ, phone.z); maxZ = max(maxZ, phone.z)
      }
      let pad: CGFloat = 8
      let columns = CGFloat(maxX - minX + 1), rows = CGFloat(maxZ - minZ + 1)
      let side = min((size.width - 2 * pad) / columns, (size.height - 2 * pad) / rows)
      let left = (size.width - side * columns) / 2, top = (size.height - side * rows) / 2
      func rect(_ key: Coverage.Key) -> CGRect {
        CGRect(x: left + CGFloat(key.x - minX) * side, y: top + CGFloat(key.z - minZ) * side, width: side + 0.3, height: side + 0.3)
      }
      var floor = Path()
      for key in picture.floor { floor.addRect(rect(key)) }
      context.fill(floor, with: .color(Color(white: 0.45)))
      var walls = Path()
      for key in picture.walls { walls.addRect(rect(key)) }
      context.fill(walls, with: .color(.white))
      func point(_ spot: Coverage.Spot) -> CGPoint {
        CGPoint(x: left + (CGFloat(spot.x / cell) - CGFloat(minX)) * side, y: top + (CGFloat(spot.z / cell) - CGFloat(minZ)) * side)
      }
      // Skipped: grey, under the open edges.
      var grey = Path()
      for key in skippedKeys + guide.skipped.flatMap(\.cells) { grey.addRect(rect(key).insetBy(dx: -0.5, dy: -0.5)) }
      context.fill(grey, with: .color(Color(white: 0.62)))
      // Small gaps: amber, faint, no dot.
      var gaps = Path()
      for key in guide.small.flatMap(\.cells) { gaps.addRect(rect(key)) }
      context.fill(gaps, with: .color(Self.amber.opacity(0.55)))
      // Open edges: amber cells and a dot; the nearest one bigger, with its distance.
      for (n, edge) in guide.open.enumerated().reversed() {
        let grow: CGFloat = n == 0 ? 1.5 : 0.5
        var line = Path()
        for key in edge.cells { line.addRect(rect(key).insetBy(dx: -grow, dy: -grow)) }
        context.fill(line, with: .color(Self.amber))
        let dot = point(edge.middle), r: CGFloat = n == 0 ? 6 : 3.5
        context.fill(Path(ellipseIn: CGRect(x: dot.x - r, y: dot.y - r, width: 2 * r, height: 2 * r)), with: .color(Self.amber))
        if n == 0, let metres = edge.distance ?? edge.straight {
          let label = Text("\(max(1, Int(metres.rounded()))) m").font(.caption.bold()).foregroundStyle(.black)
          let resolved = context.resolve(label)
          let box = resolved.measure(in: size)
          let at = CGPoint(x: min(max(dot.x, box.width / 2 + 2), size.width - box.width / 2 - 2), y: max(dot.y - 15, box.height / 2 + 2))
          let back = CGRect(x: at.x - box.width / 2 - 4, y: at.y - box.height / 2 - 1, width: box.width + 8, height: box.height + 2)
          context.fill(Path(roundedRect: back, cornerRadius: 4), with: .color(Self.amber))
          context.draw(resolved, at: at)
        }
      }
      if let position {
        let x = left + (CGFloat(position.x / cell) - CGFloat(minX)) * side
        let y = top + (CGFloat(position.z / cell) - CGFloat(minZ)) * side
        if let forward {
          var look = Path()
          let length: CGFloat = 22
          let angle = atan2(CGFloat(forward.y), CGFloat(forward.x))
          look.move(to: CGPoint(x: x, y: y))
          look.addArc(center: CGPoint(x: x, y: y), radius: length, startAngle: .radians(angle - 0.45), endAngle: .radians(angle + 0.45), clockwise: false)
          look.closeSubpath()
          context.fill(look, with: .color(.cyan.opacity(0.45)))
        }
        // The arrow to the nearest open edge, along the way there.
        if let toward = guide.toward {
          let to = point(toward)
          let angle = atan2(to.y - y, to.x - x)
          let length: CGFloat = 30
          let tip = CGPoint(x: x + cos(angle) * length, y: y + sin(angle) * length)
          var arrow = Path()
          arrow.move(to: CGPoint(x: x, y: y))
          arrow.addLine(to: tip)
          arrow.move(to: CGPoint(x: tip.x - cos(angle - 0.5) * 9, y: tip.y - sin(angle - 0.5) * 9))
          arrow.addLine(to: tip)
          arrow.addLine(to: CGPoint(x: tip.x - cos(angle + 0.5) * 9, y: tip.y - sin(angle + 0.5) * 9))
          context.stroke(arrow, with: .color(.black.opacity(0.6)), style: StrokeStyle(lineWidth: 6, lineCap: .round, lineJoin: .round))
          context.stroke(arrow, with: .color(Self.amber), style: StrokeStyle(lineWidth: 3, lineCap: .round, lineJoin: .round))
        }
        context.fill(Path(ellipseIn: CGRect(x: x - 5, y: y - 5, width: 10, height: 10)), with: .color(.cyan))
      }
    }
    .accessibilityLabel("Map of the floor scanned so far, from above" + (guide.words.map { ". \($0)" } ?? ""))
  }
}

/// Across the whole screen while the phone talks to the person by itself: what
/// it says, large, for the person in front of it; and Stop.
private struct InterviewBanner: View {
  let model: AppModel

  var body: some View {
    let status = model.interviewStatus
    if status.running {
      let listening = !status.hearing.isEmpty
      HStack(alignment: .center, spacing: 14) {
        Image(systemName: listening ? "ear" : "speaker.wave.2.fill")
          .font(.largeTitle)
          .accessibilityHidden(true)
        VStack(alignment: .leading, spacing: 4) {
          Text(status.asking ?? "Automatic voice.")
            .font(.title2.bold())
            .fixedSize(horizontal: false, vertical: true)
          Text(listening ? "Heard: \(status.hearing)" : "Automatic voice. No connection to the medic.")
            .font(.headline)
            .lineLimit(2)
        }
        Spacer(minLength: 8)
        Button("Stop") { model.stopInterview() }
          .buttonStyle(.borderedProminent)
          .tint(.black)
          .controlSize(.large)
          .accessibilityHint("Stops the questions. What was said is saved on the phone.")
      }
      .foregroundStyle(.black)
      .frame(maxWidth: .infinity, alignment: .leading)
      .padding(.horizontal, 16)
      .padding(.vertical, 10)
      .background(Color.yellow)
      .accessibilityElement(children: .combine)
    }
  }
}

/// Across the whole screen while the voice link runs: the person near the
/// phone must know that the laptop hears them. Red while the microphone's
/// sound goes out; grey while it is held for the laptop's turn.
private struct MicrophoneBand: View {
  let status: VoiceLink.Status

  var body: some View {
    if status.isOn, status.mic.isLive {
      let held = status.micHeldForTurn
      HStack(spacing: 12) {
        Image(systemName: held ? "mic.slash.fill" : "mic.fill")
          .font(.title2)
          .accessibilityHidden(true)
        Text(held ? "Microphone held: the rescue team speaks" : "Microphone live: the rescue team hears this phone")
          .font(.title3.bold())
          .fixedSize(horizontal: false, vertical: true)
        Spacer(minLength: 8)
        if !held {
          LevelBar(level: status.micLevel, tint: .white)
            .frame(width: 120)
            .accessibilityHidden(true)
        }
      }
      .foregroundStyle(.white)
      .frame(maxWidth: .infinity, alignment: .leading)
      .padding(.horizontal, 16)
      .padding(.vertical, 8)
      .background(held ? Color.gray : .red)
      .accessibilityElement(children: .combine)
    }
  }
}

/// How loud, as a bar: 0 to 1 root mean square, shown on a scale that makes a voice fill about half.
private struct LevelBar: View {
  let level: Float
  var tint: Color = .green

  var body: some View {
    // A voice near the phone is about 0.05 to 0.2: the square root spreads it out.
    let fill = CGFloat(min(1, (level * 4).squareRoot()))
    GeometryReader { size in
      ZStack(alignment: .leading) {
        Capsule().fill(Color.primary.opacity(0.2))
        Capsule().fill(tint).frame(width: size.size.width * fill)
      }
    }
    .frame(height: 8)
  }
}

/// The live call's sound: the switch, speaking in turns, and how loud each way is.
private struct VoiceControls: View {
  let model: AppModel

  var body: some View {
    let status = model.voiceStatus
    VStack(alignment: .leading, spacing: 8) {
      Divider()
      Toggle("Voice link", isOn: Binding(get: { model.voiceLinkOn }, set: { model.setVoiceLink($0) }))
        .font(.subheadline.bold())
        .accessibilityHint("Sends this phone's microphone to the laptop and plays the operator and the robot on the loudspeaker. No sound is kept.")
      Text(model.voiceWords)
        .font(.caption)
        .foregroundStyle(status.problem == nil ? Color.secondary : .orange)
        .fixedSize(horizontal: false, vertical: true)
      if status.isOn {
        LevelRow(name: "This phone", level: status.micLevel, live: status.mic.isLive)
        LevelRow(name: "Operator", level: status.operatorLevel, live: status.operatorLine.isLive)
        LevelRow(name: "Robot", level: status.robotLevel, live: status.robot.isLive)
      }
      Toggle("Speak in turns", isOn: Binding(get: { model.speaksInTurns }, set: { model.setSpeaksInTurns($0) }))
        .font(.subheadline)
        .accessibilityHint("The microphone sends silence while the laptop's voice plays. For when the laptop hears its own voice back.")
    }
    .padding(.top, 4)
  }

  private struct LevelRow: View {
    let name: String
    let level: Float
    let live: Bool

    var body: some View {
      HStack(spacing: 8) {
        Text(name).font(.caption).frame(width: 74, alignment: .leading)
        if live {
          LevelBar(level: level)
        } else {
          Text("not connected").font(.caption).foregroundStyle(.secondary)
        }
      }
      .accessibilityElement(children: .combine)
      .accessibilityValue(live ? "\(Int(level * 100)) percent" : "not connected")
    }
  }
}

/// The interview without connection's switch and its big button.
private struct InterviewControls: View {
  let model: AppModel

  var body: some View {
    VStack(alignment: .leading, spacing: 8) {
        Toggle("Talk to the person when the link is lost", isOn: Binding(get: { model.talkWhenLost }, set: { model.setTalkWhenLost($0) }))
          .font(.subheadline)
        if let problem = model.interviewProblem {
          Text(problem).font(.caption.bold()).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
        }
        if !model.interviewStatus.running {
          Button {
            model.talkToMe()
          } label: {
            Label("Talk to me", systemImage: "person.wave.2.fill")
              .font(.title3.bold())
              .frame(maxWidth: .infinity, minHeight: 44)
          }
          .buttonStyle(.borderedProminent)
          .tint(.yellow)
          .foregroundStyle(.black)
          .accessibilityHint("The phone asks the person the fixed questions itself and writes the answers down. No sound is kept.")
        }
        if let words = model.interviewWords {
          Text(words).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }
    .padding(.top, 4)
  }
}

/// Every interview made without connection on this phone. Each can be sent again or deleted.
private struct SavedInterviews: View {
  let model: AppModel
  @State private var deleting: FindStore.Info?

  var body: some View {
    DisclosureGroup("Saved interviews on this phone (\(model.savedInterviews.count))") {
      if model.savedInterviews.isEmpty {
        Text("None yet. An interview made without connection is saved here: its words and pictures. No sound is kept.").font(.caption).foregroundStyle(.secondary)
      }
      ForEach(model.savedInterviews) { interview in
        VStack(alignment: .leading, spacing: 4) {
          Text(interview.started.formatted(date: .abbreviated, time: .shortened)).font(.subheadline.bold())
          Text(Self.facts(interview)).font(.caption).foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
          HStack(spacing: 6) {
            Button(interview.sent ? "Send again" : "Send") { model.sendInterviews(interview.id) }
              .disabled(model.sendingInterviews || !model.isStreaming)
            Button("Delete", role: .destructive) { deleting = interview }
          }
          .buttonStyle(.bordered)
          .controlSize(.small)
        }
        .padding(.vertical, 4)
      }
    }
    .confirmationDialog(
      "Delete this interview and its pictures from the phone?", isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } }),
      titleVisibility: .visible, presenting: deleting
    ) { interview in
      Button("Delete", role: .destructive) { model.deleteInterview(interview.id) }
    } message: { interview in
      Text(interview.sent ? "The laptop has a copy." : "The laptop does not have it yet: it is lost for good.")
    }
  }

  static func facts(_ interview: FindStore.Info) -> String {
    let ended: String =
      switch interview.reason {
      case "done": "all questions asked"
      case "no_answer": "no answer"
      case "operator": "the medic came back or it was stopped"
      case "person_left": "the person left"
      case "error": "the phone's voice or speech recognition failed"
      default: "not known"
      }
    return "\(interview.answers) \(interview.answers == 1 ? "answer" : "answers"), \(interview.pictures) \(interview.pictures == 1 ? "picture" : "pictures"). Ended: \(ended). "
      + (interview.onMap ? "The place is on the laptop's map. " : "The place is not known on the map. ")
      + (interview.sent ? "The laptop has it." : "Not on the laptop yet.")
  }
}

/// Every scan on this phone. Each can be sent (again), shared or deleted.
private struct SavedScans: View {
  let model: AppModel
  @State private var deleting: ScanInfo?

  var body: some View {
    DisclosureGroup("Saved scans on this phone (\(model.savedScans.count))") {
      if let why = model.whyNoSend, !model.savedScans.isEmpty {
        Text(why).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
      }
      if model.savedScans.isEmpty {
        Text("None yet. A scan is saved here while you scan.").font(.caption).foregroundStyle(.secondary)
      }
      // Scans of one saved place share its frame: they can make one map together.
      ForEach(Self.places(model.savedScans), id: \.place) { group in
        Button {
          model.sendScans(group.ids)
        } label: {
          Label("Send the \(group.ids.count) scans of one place as one map", systemImage: "square.stack.3d.up")
            .frame(maxWidth: .infinity)
        }
        .buttonStyle(.borderedProminent)
        .disabled(!model.canSendScans)
      }
      ForEach(model.savedScans) { scan in
        VStack(alignment: .leading, spacing: 4) {
          Text(Self.title(scan, inHand: scan.id == model.scan.id)).font(.subheadline.bold())
          Text(Self.facts(scan)).font(.caption).foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
          HStack(spacing: 6) {
            Button("Send") { model.sendScan(scan.id) }
              .disabled(!model.canSendScans)
            Button("Share") { model.exportScan(scan.id) }
            Button("Delete", role: .destructive) { deleting = scan }
              .disabled(scan.id == model.scan.id && model.scan.points > 0)
          }
          .buttonStyle(.bordered)
          .controlSize(.small)
          if scan.id != model.scan.id, scan.place != nil {
            let why = model.whyNotGoOn(from: scan)
            Button {
              model.goOn(fromSaved: scan.id)
            } label: {
              Label("Go on from this scan", systemImage: "arrow.triangle.branch")
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(why != nil)
            if let why {
              Text(why).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
          }
        }
        .padding(.vertical, 4)
      }
    }
    .confirmationDialog(
      "Delete this scan from the phone?", isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } }),
      titleVisibility: .visible, presenting: deleting
    ) { scan in
      Button("Delete", role: .destructive) { model.deleteScan(scan.id) }
    } message: { scan in
      Text("\(Self.title(scan, inHand: false)). A map the laptop made from it stays on the laptop.")
    }
  }

  /// The saved places with two or more scans, the newest scans first.
  static func places(_ scans: [ScanInfo]) -> [(place: UUID, ids: [UUID])] {
    var order: [UUID] = []
    var ids: [UUID: [UUID]] = [:]
    for scan in scans {
      guard let place = scan.place else { continue }
      if ids[place] == nil { order.append(place) }
      ids[place, default: []].append(scan.id)
    }
    return order.compactMap { place in ids[place].flatMap { $0.count > 1 ? (place, $0) : nil } }
  }

  static func title(_ scan: ScanInfo, inHand: Bool) -> String {
    scan.started.formatted(date: .abbreviated, time: .shortened) + (inHand ? " (this scan)" : "")
  }

  static func facts(_ scan: ScanInfo) -> String {
    let minutes = Int((scan.seconds / 60).rounded())
    let mb = Double(scan.points * ScanDisk.pointBytes) / 1_000_000
    // A scan that goes on from others counts their floor too (its coverage holds theirs).
    return "\(Int(scan.areaM2.rounded())) m² of floor\(scan.follows != nil ? " with the scans it goes on from" : ""), \(minutes) min, \(scan.points.formatted()) points, "
      + String(format: "%.0f MB", mb) + ". "
      + (scan.place != nil ? "In the saved place." : "Not in a saved place: the robot's pose will not match it.")
  }
}

/// Everything the app knows, for the person who wants it: behind the Details fold.
private struct StatusRows: View {
  let model: AppModel

  var body: some View {
    VStack(alignment: .leading, spacing: 7) {
      Row("Link", model.headline.words)
      Row("Tracking", tracking)
      Row("Place", place)
      Row("Camera picture", video)
      Row("Scan", scan)
      Row("Nearest thing ahead", front)
      Row("Sent", sent)
      Row("Last send error", sendError)
      Row(model.snapshot.links.count > 1 ? "Laptop addresses (each gets every pose)" : "Network", network)
      Row("This phone", model.phoneAddress ?? "No wifi address")
      if let session = model.snapshot.session {
        Row("Session", String(session.uuidString.prefix(8)))
      }
    }
    .font(.footnote)
    .frame(maxWidth: .infinity, alignment: .leading)
  }

  private var tracking: String {
    guard model.isStreaming else { return "Not running" }
    if model.snapshot.interrupted { return "The camera is interrupted. No pose." }
    return model.snapshot.track?.plainWords ?? "Waiting for the camera"
  }

  private var place: String {
    let saved =
      model.savedPlace.map {
        "Saved \($0.savedAt.formatted(date: .abbreviated, time: .shortened)), "
          + $0.bytes.formatted(.byteCount(style: .file))
      } ?? "No place saved"
    guard model.isStreaming else { return saved }
    if model.snapshot.lookingForPlace {
      return "Looking for the saved place. Show the phone what it saw when you saved it."
    }
    if model.snapshot.map == .relocalized { return "In the saved place: the pose is in its frame" }
    return "New origin, not the saved place. Map: \(model.snapshot.mapping.plainWords). \(saved)."
  }

  private var video: String {
    guard model.video.isOn else { return model.sendsVideo ? "Starts with Start" : "Not sent" }
    if let failure = model.video.encoder.failure { return failure }
    let publisher = model.video.publisher
    guard publisher.isLive else { return publisher.state }
    let rate = model.videoPerSecond.formatted(.number.precision(.fractionLength(1)))
    let dropped = publisher.picturesDropped + model.video.encoder.skipped
    return "\(rate) pictures per second to the laptop" + (dropped > 0 ? ", \(dropped) left out" : "")
  }

  private var scan: String {
    let scan = model.scan
    if scan.points == 0 { return scan.isOn ? "On. No points yet: it needs good tracking." : "Off" }
    var words = "\(scan.points.formatted()) points" + (scan.isOn ? ", collecting" : "")
    if scan.isFull { words += ". " + AppModel.fullWords }
    if scan.place == nil {
      words += ". Press Save this place, or the map and the robot's pose will not share a frame."
    }
    return words
  }

  private var front: String {
    guard model.isStreaming else { return "Not running" }
    let snapshot = model.snapshot
    guard let metres = snapshot.front else { return "No reading (no depth, or the phone looks up or down)" }
    let words = "\(metres.formatted(.number.precision(.fractionLength(2)))) m"
    let floor: String =
      if let floorY = snapshot.floorY, let y = snapshot.position?.y {
        switch FloorLevel.height(phoneY: y, floorY: floorY, setting: Float(model.phoneHeightCm) / 100).source {
        case .plane: "floor found, phone \(Int(((y - floorY) * 100).rounded())) cm up"
        default: "the floor found says \(Int(((y - floorY) * 100).rounded())) cm: not believed, \(model.phoneHeightCm) cm as set is used"
        }
      } else {
        "floor not found yet, phone \(model.phoneHeightCm) cm up as set"
      }
    return (snapshot.frontIsObstacle ? words : "Clear for \(words)") + " (\(floor))"
  }

  private var sent: String {
    guard model.isStreaming else { return "Nothing (stopped)" }
    let dropped = model.snapshot.link?.dropped ?? 0
    let rate = model.sentPerSecond.formatted(.number.precision(.fractionLength(1)))
    return "\(rate) per second" + (dropped > 0 ? ", \(dropped) not sent" : "")
  }

  private var sendError: String {
    guard let link = model.snapshot.link, let error = link.lastError,
      let seconds = model.secondsSinceSendError
    else { return "None" }
    return "\(seconds) s ago: \(error)"
  }

  private var network: String {
    guard model.isStreaming, !model.snapshot.links.isEmpty else { return "Not connected" }
    // One line per laptop address: every pose goes to each of them.
    return model.paths.joined(separator: "\n")
  }

}

private struct Row: View {
  let title: String
  let value: String

  init(_ title: String, _ value: String) {
    self.title = title
    self.value = value
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 1) {
      Text(title).font(.caption).foregroundStyle(.secondary)
      Text(value).fixedSize(horizontal: false, vertical: true)
    }
    .accessibilityElement(children: .combine)
  }
}
