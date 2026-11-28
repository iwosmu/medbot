import SwiftUI

struct ContentView: View {
  @State private var model = AppModel()
  @Environment(\.scenePhase) private var scenePhase

  var body: some View {
    ZStack(alignment: .leading) {
      CameraPreview(session: model.session)
        .ignoresSafeArea()
      if !model.isStreaming {
        Color.black.opacity(0.75).ignoresSafeArea()
        Text("The camera picture shows here while streaming.")
          .font(.callout)
          .foregroundStyle(.secondary)
          .frame(maxWidth: .infinity, alignment: .trailing)
          .padding(.trailing, 32)
      }
      ControlPanel(model: model)
        .padding(.vertical, 8)
    }
    .preferredColorScheme(.dark)
    .onChange(of: scenePhase) { _, phase in
      model.scenePhaseChanged(to: phase)
    }
  }
}

private struct ControlPanel: View {
  @Bindable var model: AppModel
  @FocusState private var typing: Bool

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 10) {
        Text("Medbot Phone").font(.headline)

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
            .frame(width: 76)
            .accessibilityLabel("Port")
        }
        .textFieldStyle(.roundedBorder)
        .submitLabel(.done)
        .disabled(model.isStreaming)

        Stepper(value: $model.rate, in: Wire.rateRange, step: 5) {
          Text("Send \(model.rate) poses per second")
        }
        .disabled(model.isStreaming)

        HStack(spacing: 8) {
          Button {
            typing = false
            if model.isStreaming { model.stop() } else { model.start() }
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

        if let notice = model.notice {
          Label(notice, systemImage: "exclamationmark.triangle.fill")
            .foregroundStyle(.yellow)
            .fixedSize(horizontal: false, vertical: true)
        }

        Divider()

        Row("Tracking", tracking)
        Row("Sent", sent)
        Row("Last send error", sendError)
        Row("Network", network)
        if let session = model.snapshot.session {
          Row("Session", String(session.uuidString.prefix(8)))
        }
      }
      .font(.subheadline)
      .padding(14)
    }
    .scrollBounceBehavior(.basedOnSize)
    .frame(width: 350)
    .background(.regularMaterial, in: .rect(cornerRadius: 18))
  }

  private var tracking: String {
    guard model.isStreaming else { return "Not running" }
    if model.snapshot.interrupted { return "The camera is interrupted. No pose." }
    return model.snapshot.track?.plainWords ?? "Waiting for the camera"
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
    guard model.isStreaming, let link = model.snapshot.link else { return "Not connected" }
    if link.ready { return "Ready (wifi)" }
    return "\(link.state). Check the wifi, and Local Network in Settings > Privacy & Security."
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
