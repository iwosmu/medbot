import ARKit

/// The ARKit set-up used for every run.
nonisolated enum Tracking {
  static var isSupported: Bool { ARWorldTrackingConfiguration.isSupported }

  /// place: a saved map (PlaceStore). ARKit then looks for that place, and
  /// once it has found it the world frame is the saved one.
  static func makeConfiguration(place: ARWorldMap? = nil) -> ARWorldTrackingConfiguration {
    let configuration = ARWorldTrackingConfiguration()
    configuration.initialWorldMap = place
    // y up along gravity; origin and heading where the session started.
    configuration.worldAlignment = .gravity
    // Depth and the mesh are not sent in v1. They are on because the LiDAR
    // makes tracking steadier, and the map export (later) needs them.
    if ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth) {
      configuration.frameSemantics.insert(.sceneDepth)
    }
    // Horizontal planes, so ARKit can name the floor: the front corridor
    // measures heights from it (FrontCorridor).
    configuration.planeDetection = [.horizontal]
    if ARWorldTrackingConfiguration.supportsSceneReconstruction(.mesh) {
      configuration.sceneReconstruction = .mesh
    }
    return configuration
  }

  /// Start from a new origin: forget the old world.
  static let freshStart: ARSession.RunOptions = [.resetTracking, .removeExistingAnchors]
}

extension TrackState {
  nonisolated init(_ state: ARCamera.TrackingState) {
    self =
      switch state {
      case .normal: .normal
      case .notAvailable: .notAvailable
      case .limited(.initializing): .limitedInitializing
      case .limited(.excessiveMotion): .limitedExcessiveMotion
      case .limited(.insufficientFeatures): .limitedInsufficientFeatures
      case .limited(.relocalizing): .limitedRelocalizing
      // A reason added by a later iOS. v1 has no word for it, and "normal"
      // would be a lie, so say the pose cannot be trusted.
      case .limited: .notAvailable
      }
  }

  /// For the person holding the phone.
  nonisolated var plainWords: String {
    switch self {
    case .normal: "Tracking well"
    case .limitedInitializing: "Starting up. Move the phone slowly."
    case .limitedExcessiveMotion: "Limited: moving too fast"
    case .limitedInsufficientFeatures: "Limited: cannot see enough detail (dark, or a blank wall)"
    case .limitedRelocalizing: "Limited: finding its place again"
    case .notAvailable: "No tracking"
    }
  }
}
