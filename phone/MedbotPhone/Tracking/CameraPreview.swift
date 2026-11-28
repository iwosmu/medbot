import ARKit
import RealityKit
import SwiftUI

/// The camera picture of the shared ARSession, so a person can see what the
/// phone sees. It draws nothing else.
struct CameraPreview: UIViewRepresentable {
  let session: ARSession

  func makeUIView(context: Context) -> ARView {
    let view = ARView(frame: .zero, cameraMode: .ar, automaticallyConfigureSession: false)
    view.session = session
    view.renderOptions = [
      .disableMotionBlur, .disableDepthOfField, .disableHDR, .disableCameraGrain,
      .disableGroundingShadows, .disableFaceMesh, .disablePersonOcclusion, .disableAREnvironmentLighting,
    ]
    view.environment.sceneUnderstanding.options = []
    view.isUserInteractionEnabled = false
    return view
  }

  func updateUIView(_ view: ARView, context: Context) {}
}
