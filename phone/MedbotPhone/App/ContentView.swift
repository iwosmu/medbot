import SwiftUI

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
      HStack(alignment: .top, spacing: 0) {
        ControlPanel(model: model)
        Spacer(minLength: 8)
        StatusPanel(model: model)
      }
      .padding(.vertical, 8)
    }
    .preferredColorScheme(.dark)
    .onAppear { model.opened() }
    .onChange(of: scenePhase) { _, phase in
      model.scenePhaseChanged(to: phase)
    }
  }
}

private struct ControlPanel: View {
  @Bindable var model: AppModel
  @FocusState private var typing: Bool
  @State private var confirmClear = false

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 10) {
        Text("Medbot Phone").font(.headline)

        HStack(spacing: 8) {
          TextField("Laptop address (several: commas between; each gets every pose)", text: $model.host)
            .keyboardType(.numbersAndPunctuation)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
            .focused($typing)
            .accessibilityLabel("Laptop address")
          TextField("Port", text: $model.port)
            .keyboardType(.numbersAndPunctuation)
            .focused($typing)
            .frame(width: 76)
            .accessibilityLabel("Port")
        }
        .textFieldStyle(.roundedBorder)
        .submitLabel(.done)
        .disabled(model.isStreaming)

        Toggle("Find the laptop by itself (no wifi needed)", isOn: $model.findsLaptop)
          .disabled(model.isStreaming)

        Stepper(value: $model.rate, in: Wire.rateRange, step: 5) {
          Text("Send \(model.rate) poses per second")
        }
        .disabled(model.isStreaming)

        HStack(spacing: 8) {
          Toggle("Camera picture to port", isOn: $model.sendsVideo)
          TextField("Port", text: $model.videoPort)
            .keyboardType(.numbersAndPunctuation)
            .textFieldStyle(.roundedBorder)
            .focused($typing)
            .frame(width: 76)
            .disabled(!model.sendsVideo)
            .accessibilityLabel("Camera picture port")
        }
        .disabled(model.isStreaming)

        DisclosureGroup("Obstacle corridor: \(model.corridorWidthCm) cm wide, up to \(model.corridorTopCm) cm; phone \(model.phoneHeightCm) cm up") {
          Stepper("\(model.corridorWidthCm) cm wide", value: $model.corridorWidthCm,
            in: AppModel.corridorWidthRange, step: 5)
          Stepper("Up to \(model.corridorTopCm) cm above the floor", value: $model.corridorTopCm,
            in: AppModel.corridorTopRange, step: 5)
          Stepper("Phone \(model.phoneHeightCm) cm above the floor (robot about 40, hand about 120)",
            value: $model.phoneHeightCm, in: AppModel.phoneHeightRange, step: 5)
          Text("Used until ARKit finds the floor by itself.").font(.caption).foregroundStyle(.secondary)
        }
        .disabled(model.isStreaming)

        HStack(spacing: 8) {
          Button {
            typing = false
            if model.isStreaming { model.stopByHand() } else { model.start() }
          } label: {
            Text(model.isStreaming ? "Stop" : "Start")
              .frame(maxWidth: .infinity)
          }
          .buttonStyle(.borderedProminent)
          .tint(model.isStreaming ? .red : .green)
          .disabled(!model.canTrack)

          Button {
            model.resetOrigin()
          } label: {
            Text("Reset origin here").frame(maxWidth: .infinity)
          }
          .buttonStyle(.bordered)
          .disabled(!model.isStreaming)
        }
        .controlSize(.large)

        HStack(spacing: 8) {
          Button {
            model.savePlace()
          } label: {
            Text(model.isSavingPlace ? "Saving…" : "Save this place").frame(maxWidth: .infinity)
          }
          .disabled(!model.isStreaming || model.isSavingPlace || !model.snapshot.mapping.canSave)

          Button {
            typing = false
            model.loadPlace()
          } label: {
            Text("Load saved place").frame(maxWidth: .infinity)
          }
          .disabled(model.savedPlace == nil || !model.canTrack)
        }
        .buttonStyle(.bordered)

        HStack(spacing: 8) {
          Button {
            model.toggleScan()
          } label: {
            Text(model.scan.isOn ? "Stop scan" : "Scan for the map").frame(maxWidth: .infinity)
          }
          .tint(model.scan.isOn ? .red : nil)
          .disabled(!model.isStreaming)

          Button(role: .destructive) {
            confirmClear = true
          } label: {
            Text("Clear scan…").frame(maxWidth: .infinity)
          }
          .disabled(model.scan.points == 0)
        }
        .buttonStyle(.bordered)
        .confirmationDialog("Clear the scan?", isPresented: $confirmClear, titleVisibility: .visible) {
          Button("New empty scan, keep this one in Saved scans") { model.clearScan(deleteToo: false) }
          Button("New empty scan, delete this one", role: .destructive) { model.clearScan(deleteToo: true) }
        } message: {
          Text("Start and Stop never clear the scan. It is saved on this phone every few seconds.")
        }

        // After Stop scan: the scan to medbot in one press (medbot --phone-scan makes the map).
        if model.scan.points > 0 && !model.scan.isOn {
          Button {
            model.sendScan()
          } label: {
            Text(model.scanSend?.busy == true ? "Sending…" : "Send scan to laptop").frame(maxWidth: .infinity)
          }
          .buttonStyle(.borderedProminent)
          .disabled(!model.canSendScans)
        }

        if let send = model.scanSend {
          Label(
            send.words,
            systemImage: send.kind == .done
              ? "checkmark.circle.fill" : send.kind == .problem ? "exclamationmark.triangle.fill" : "arrow.up.circle"
          )
          .foregroundStyle(send.kind == .done ? Color.green : send.kind == .problem ? .yellow : .primary)
          .fixedSize(horizontal: false, vertical: true)
        }

        if let notice = model.notice {
          Label(notice, systemImage: "exclamationmark.triangle.fill")
            .foregroundStyle(.yellow)
            .fixedSize(horizontal: false, vertical: true)
        }

        SavedScans(model: model)

      }
      .font(.subheadline)
      .padding(14)
    }
    .scrollBounceBehavior(.basedOnSize)
    .frame(width: 340)
    .background(.regularMaterial, in: .rect(cornerRadius: 18))
    .sheet(item: $model.exportedScan) { scan in
      ShareSheet(url: scan.url)
    }
  }
}

/// What the app is doing. Always in view: nothing here needs a scroll on the phone.
private struct StatusPanel: View {
  let model: AppModel

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 7) {
        Text(model.headline.words)
          .font(.title3.bold())
          .foregroundStyle(
            model.headline.hearing == .heard ? Color.green : model.headline.hearing == .noAnswer ? .orange : .red)
          .fixedSize(horizontal: false, vertical: true)
          .accessibilityAddTraits(.isHeader)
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
      .padding(12)
    }
    .scrollBounceBehavior(.basedOnSize)
    .frame(width: 270)
    .background(.regularMaterial, in: .rect(cornerRadius: 18))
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
    if scan.isFull { words += ". Full: Stop scan, send it, then Clear scan for the next part." }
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
    let floor =
      if let floorY = snapshot.floorY, let y = snapshot.position?.y {
        "floor found, phone \(Int(((y - floorY) * 100).rounded())) cm up"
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

  static func title(_ scan: ScanInfo, inHand: Bool) -> String {
    scan.started.formatted(date: .abbreviated, time: .shortened) + (inHand ? " (this scan)" : "")
  }

  static func facts(_ scan: ScanInfo) -> String {
    let minutes = Int((scan.seconds / 60).rounded())
    let mb = Double(scan.points * ScanDisk.pointBytes) / 1_000_000
    return "\(Int(scan.areaM2.rounded())) m² of floor, \(minutes) min, \(scan.points.formatted()) points, "
      + String(format: "%.0f MB", mb) + ". "
      + (scan.place != nil ? "In the saved place." : "Not in a saved place: the robot's pose will not match it.")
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
