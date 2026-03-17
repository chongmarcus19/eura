import ExpoModulesCore
import AVFoundation

// Separate NSObject subclass required for AVCapturePhotoCaptureDelegate.
// expo-modules-core's Module is a pure Swift class (no NSObject inheritance),
// so it cannot conform to protocols requiring NSObjectProtocol.
private class PhotoCaptureDelegate: NSObject, AVCapturePhotoCaptureDelegate {
  private let onComplete: (AVCapturePhoto?, Error?) -> Void

  init(onComplete: @escaping (AVCapturePhoto?, Error?) -> Void) {
    self.onComplete = onComplete
  }

  func photoOutput(_ output: AVCapturePhotoOutput,
                   didFinishProcessingPhoto photo: AVCapturePhoto,
                   error: Error?) {
    onComplete(photo, error)
  }
}

public class ExpoNativePhotoModule: Module {
  // All mutable state accessed on DispatchQueue.main only.
  private weak var captureSession: AVCaptureSession?
  private var photoOutput: AVCapturePhotoOutput?
  private var pendingCapture: Promise?
  // Strong reference kept during capture so AVFoundation can call the delegate back.
  private var captureDelegate: PhotoCaptureDelegate?
  // Token from block-based NotificationCenter observer (avoids @objc requirement).
  private var sessionObserverToken: NSObjectProtocol?

  public func definition() -> ModuleDefinition {
    Name("ExpoNativePhoto")

    OnCreate {
      // Block-based observer — no @objc needed since Module doesn't inherit NSObject.
      self.sessionObserverToken = NotificationCenter.default.addObserver(
        forName: .AVCaptureSessionDidStartRunning,
        object: nil,
        queue: nil
      ) { [weak self] notification in
        guard let session = notification.object as? AVCaptureSession else { return }
        DispatchQueue.main.async { self?.handleSessionStarted(session) }
      }
    }

    OnDestroy {
      if let token = self.sessionObserverToken {
        NotificationCenter.default.removeObserver(token)
        self.sessionObserverToken = nil
      }
      DispatchQueue.main.async { self.detachPhotoOutput() }
    }

    AsyncFunction("capturePhoto") { (promise: Promise) in
      DispatchQueue.main.async {
        guard let session = self.captureSession,
              session.isRunning else {
          promise.reject("NO_SESSION", "No active capture session")
          return
        }

        // Ensure photo output has an active video connection before capturing.
        // capturePhoto(with:delegate:) throws an uncatchable ObjC NSInvalidArgumentException
        // if the connection is missing. The connection can be lost when LiveKit reconfigures
        // the session (camera switch, setCameraEnabled toggle, reconnect).
        // ensureActivePhotoOutput attempts one re-attach cycle if the connection is dead.
        guard let output = self.ensureActivePhotoOutput(for: session) else {
          promise.reject("NO_CONNECTION", "No active video connection on photo output")
          return
        }

        // Guard against concurrent captures (e.g. user taps manual snap during auto-mode).
        guard self.pendingCapture == nil else {
          promise.reject("BUSY", "A capture is already in progress")
          return
        }
        self.pendingCapture = promise

        let delegate = PhotoCaptureDelegate { [weak self] photo, error in
          // AVFoundation calls this on its own queue; dispatch to main to
          // serialize with capturePhoto() and the 5s timeout.
          DispatchQueue.main.async {
            defer {
              self?.pendingCapture = nil
              self?.captureDelegate = nil
            }
            if let error = error {
              self?.pendingCapture?.reject("CAPTURE_FAILED", error.localizedDescription)
              return
            }
            guard let data = photo?.fileDataRepresentation() else {
              self?.pendingCapture?.reject("NO_DATA", "Photo data was nil")
              return
            }
            self?.pendingCapture?.resolve(data.base64EncodedString())
          }
        }
        self.captureDelegate = delegate

        let settings = AVCapturePhotoSettings()
        settings.flashMode = .off
        output.capturePhoto(with: settings, delegate: delegate)

        // Safety timeout — session interruption (phone call, backgrounding) can
        // prevent the delegate from firing.
        DispatchQueue.main.asyncAfter(deadline: .now() + 5.0) { [weak self] in
          guard self?.pendingCapture != nil else { return }
          self?.pendingCapture?.reject("TIMEOUT", "Capture delegate never fired")
          self?.pendingCapture = nil
          self?.captureDelegate = nil
        }
      }
    }

    Function("isReady") { () -> Bool in
      // Advisory gate: session running + output attached.
      // The video connection check happens lazily at capture time
      // (ensureActivePhotoOutput) because isActive can briefly be false
      // during session reconfiguration.
      return self.captureSession?.isRunning == true && self.photoOutput != nil
    }
  }

  // MARK: - Video connection management

  /// Returns the current photoOutput if it has an active video connection.
  /// If the connection is lost, attempts one re-attach cycle.
  /// Returns nil if re-attach also fails (e.g. no video input in session).
  private func ensureActivePhotoOutput(for session: AVCaptureSession) -> AVCapturePhotoOutput? {
    if let output = photoOutput, output.connection(with: .video)?.isActive == true {
      return output
    }
    print("[ExpoNativePhoto] No active video connection — attempting re-attach")
    detachPhotoOutput()
    attachPhotoOutput(to: session)

    // Two distinct failure modes after re-attach:
    //   1. photoOutput == nil: canAddOutput returned false (no video input, permanent failure)
    //   2. connection == nil: output added but session has no video connection (also permanent)
    //   3. connection.isActive == false: connection exists but hasn't settled yet (transient —
    //      do NOT check this; isActive is always false immediately after commitConfiguration())
    guard let output = photoOutput else {
      print("[ExpoNativePhoto] Re-attach failed — canAddOutput returned false")
      return nil
    }
    guard output.connection(with: .video) != nil else {
      print("[ExpoNativePhoto] Re-attach failed — no video connection (no video input in session)")
      return nil
    }
    print("[ExpoNativePhoto] Re-attach succeeded — connection settling async")
    return output
  }

  // MARK: - Session lifecycle

  private func handleSessionStarted(_ session: AVCaptureSession) {
    // Handle LiveKit reconnects: if a different session object is starting,
    // detach from the old one before re-attaching to the new one.
    if let existing = captureSession, existing !== session {
      detachPhotoOutput()
    }
    // If already attached to this exact session (e.g. LiveKit restarted the same
    // session internally), our AVCapturePhotoOutput is still in it — nothing to do.
    guard captureSession == nil else { return }

    // Verify this session has a video device input (LiveKit's camera session).
    // Guards against non-camera sessions (e.g. AVSpeechSynthesizer internals).
    let hasVideo = session.inputs.contains {
      ($0 as? AVCaptureDeviceInput)?.device.hasMediaType(.video) == true
    }
    guard hasVideo else { return }

    attachPhotoOutput(to: session)
  }

  private func attachPhotoOutput(to session: AVCaptureSession) {
    let output = AVCapturePhotoOutput()
    guard session.canAddOutput(output) else {
      print("[ExpoNativePhoto] canAddOutput returned false — captures will be no-ops")
      return
    }

    // beginConfiguration/commitConfiguration is safe during active streaming.
    // Adding an output does NOT modify inputs or session preset, so LiveKit's
    // ongoing AVCaptureVideoDataOutput capture continues uninterrupted.
    session.beginConfiguration()
    session.addOutput(output)
    session.commitConfiguration()

    // Note: we do NOT check connection(with: .video)?.isActive here because
    // the connection may not be immediately active after commitConfiguration().
    // The connection check happens lazily at capture time via ensureActivePhotoOutput(),
    // which also handles re-attach if the connection becomes stale.
    captureSession = session
    photoOutput = output
    print("[ExpoNativePhoto] Attached AVCapturePhotoOutput to session")
  }

  private func detachPhotoOutput() {
    // Handle case where captureSession weak ref may have already deallocated.
    if let session = captureSession, let output = photoOutput {
      session.beginConfiguration()
      session.removeOutput(output)
      session.commitConfiguration()
    }
    photoOutput = nil
    captureSession = nil
  }
}
