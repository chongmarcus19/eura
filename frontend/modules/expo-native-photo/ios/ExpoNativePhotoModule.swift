import ExpoModulesCore
import AVFoundation

// Separate NSObject subclass required for AVCapturePhotoCaptureDelegate.
// expo-modules-core's Module class is a pure Swift class (no NSObject inheritance),
// so it cannot itself conform to protocols that require NSObjectProtocol.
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
        // Dispatch to main to serialize with all other state mutations.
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

        // Safety timeout — AVFoundation should always invoke the delegate, but
        // session interruption (phone call, backgrounding) can prevent it.
        // Timeout and delegate both dispatch to main, so the nil-check races safely.
        DispatchQueue.main.asyncAfter(deadline: .now() + 5.0) { [weak self] in
          guard self?.pendingCapture != nil else { return }
          self?.pendingCapture?.reject("TIMEOUT", "Capture delegate never fired")
          self?.pendingCapture = nil
          self?.captureDelegate = nil
        }
      }
    }

    Function("isReady") { () -> Bool in
      // Advisory check — slight read race vs main queue is acceptable here.
      return self.captureSession?.isRunning == true && self.photoOutput != nil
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
}
