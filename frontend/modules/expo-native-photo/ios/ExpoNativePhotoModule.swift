import ExpoModulesCore
import AVFoundation

public class ExpoNativePhotoModule: Module, AVCapturePhotoCaptureDelegate {
  // All mutable state accessed on DispatchQueue.main only.
  private weak var captureSession: AVCaptureSession?
  private var photoOutput: AVCapturePhotoOutput?
  private var pendingCapture: Promise?

  public func definition() -> ModuleDefinition {
    Name("ExpoNativePhoto")

    OnCreate {
      NotificationCenter.default.addObserver(
        self,
        selector: #selector(self.sessionStarted(_:)),
        name: .AVCaptureSessionDidStartRunning,
        object: nil
      )
    }

    OnDestroy {
      NotificationCenter.default.removeObserver(self)
      DispatchQueue.main.async { self.detachPhotoOutput() }
    }

    AsyncFunction("capturePhoto") { (promise: Promise) in
      DispatchQueue.main.async {
        guard let session = self.captureSession,
              let output = self.photoOutput,
              session.isRunning else {
          promise.reject("NO_SESSION", "No active capture session")
          return
        }
        // Guard against concurrent captures (e.g. user taps manual snap during auto-mode).
        // Both share this AVCapturePhotoOutput — overwriting pendingCapture would drop
        // the first Promise, leaving it unresolved. Reject immediately instead.
        guard self.pendingCapture == nil else {
          promise.reject("BUSY", "A capture is already in progress")
          return
        }
        self.pendingCapture = promise
        let settings = AVCapturePhotoSettings()
        settings.flashMode = .off
        output.capturePhoto(with: settings, delegate: self)

        // Safety timeout — AVFoundation should always invoke the delegate, but
        // session interruption (phone call, backgrounding) can prevent it.
        // Timeout and delegate both dispatch to main, so the nil-check races safely.
        DispatchQueue.main.asyncAfter(deadline: .now() + 5.0) { [weak self] in
          guard self?.pendingCapture != nil else { return }
          self?.pendingCapture?.reject("TIMEOUT", "Capture delegate never fired")
          self?.pendingCapture = nil
        }
      }
    }

    Function("isReady") { () -> Bool in
      // Advisory check — slight read race vs main queue is acceptable here.
      return self.captureSession?.isRunning == true && self.photoOutput != nil
    }
  }

  @objc private func sessionStarted(_ notification: Notification) {
    guard let session = notification.object as? AVCaptureSession else { return }
    // Dispatch to main to serialize with all other state mutations.
    DispatchQueue.main.async { [weak self] in
      self?.handleSessionStarted(session)
    }
  }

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
    // Do NOT add/remove inputs inside this block.
    session.beginConfiguration()
    session.addOutput(output)
    session.commitConfiguration()

    captureSession = session
    photoOutput = output
    print("[ExpoNativePhoto] Attached AVCapturePhotoOutput to session")
  }

  private func detachPhotoOutput() {
    guard let session = captureSession, let output = photoOutput else { return }
    session.beginConfiguration()
    session.removeOutput(output)
    session.commitConfiguration()
    photoOutput = nil
    // captureSession is weak — auto-nils when LiveKit's session deallocates.
    // Nil explicitly here to signal deliberate detachment.
    captureSession = nil
  }

  // MARK: - AVCapturePhotoCaptureDelegate
  // Declared on the class (not in an extension) so Swift can verify NSObjectProtocol
  // conformance through Module/BaseModule's NSObject inheritance chain.

  public func photoOutput(_ output: AVCapturePhotoOutput,
                          didFinishProcessingPhoto photo: AVCapturePhoto,
                          error: Error?) {
    // Dispatch to main to safely access pendingCapture alongside capturePhoto()
    // and the 5s timeout — all three paths serialize on main queue.
    DispatchQueue.main.async {
      defer { self.pendingCapture = nil }

      if let error = error {
        self.pendingCapture?.reject("CAPTURE_FAILED", error.localizedDescription)
        return
      }
      guard let data = photo.fileDataRepresentation() else {
        self.pendingCapture?.reject("NO_DATA", "Photo data was nil")
        return
      }
      self.pendingCapture?.resolve(data.base64EncodedString())
    }
  }
}
