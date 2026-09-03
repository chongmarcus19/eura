import AVFoundation
import ExpoModulesCore
import Foundation
import Hume

// NAME COLLISION — do not rename back to `AudioModule`.
//
// expo-audio also ships `public class AudioModule` (node_modules/expo-audio/ios/AudioModule.swift).
// expo-modules-autolinking generates ios/Pods/Target Support Files/Pods-Mira/ExpoModulesProvider.swift,
// which imports BOTH pods and then registers the bare, unqualified name:
//
//     internal import Audio
//     internal import ExpoAudio
//     ...
//     (module: AudioModule.self, name: nil),   // <- ours
//     (module: AudioModule.self, name: nil),   // <- meant to be expo-audio's
//
// Swift resolves both of those to ONE class. Ours won, so `Name("Audio")` registered twice and
// expo-audio's `Name("ExpoAudio")` never registered at all — `require("expo-audio")` threw
// "Cannot find native module 'ExpoAudio'" and every onboarding beat fell to silence. The pod was
// installed and linked the whole time (1121 ExpoAudio symbols in the built dylib), which is why
// `expo prebuild --clean` never fixed it.
//
// The JS side resolves this module by its `Name("Audio")` via requireNativeModule('Audio')
// (modules/audio/src/AudioModule.ts), NOT by the Swift class name — so the class is free to be
// renamed and nothing in JS changes.
public class EuraAudioModule: Module {
    private let audioHub = AudioHub.shared
    private var audioHubIsPrepared = false
    private var _soundPlayer: SoundPlayer?
    private var lastMeterEventAt: TimeInterval = 0
    private var audioSessionObservers: [NSObjectProtocol] = []

    private static let audioFormat = AVAudioFormat(
        commonFormat: .pcmFormatInt16,
        sampleRate: 48000,
        channels: 1,
        interleaved: false
    )!

    private func handleMicrophoneData(_ data: Data, _: Float) {
        self.sendEvent("onAudioInput", ["base64EncodedAudio": data.base64EncodedString()])
    }

    private func observeAudioSession() {
        guard audioSessionObservers.isEmpty else { return }
        let center = NotificationCenter.default

        audioSessionObservers.append(center.addObserver(
            forName: AVAudioSession.interruptionNotification,
            object: nil,
            queue: .main
        ) { [weak self] notification in
            let rawType = notification.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt ?? 0
            let type = AVAudioSession.InterruptionType(rawValue: rawType)
            self?.sendEvent("onAudioSessionEvent", [
                "kind": "interruption",
                "phase": type == .began ? "began" : "ended",
            ])
        })

        audioSessionObservers.append(center.addObserver(
            forName: AVAudioSession.routeChangeNotification,
            object: nil,
            queue: .main
        ) { [weak self] notification in
            let reason = notification.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt ?? 0
            self?.sendEvent("onAudioSessionEvent", ["kind": "route_change", "reason": reason])
        })

        audioSessionObservers.append(center.addObserver(
            forName: AVAudioSession.mediaServicesWereResetNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            self?.audioHubIsPrepared = false
            self?.sendEvent("onAudioSessionEvent", ["kind": "media_services_reset"])
        })

        audioSessionObservers.append(center.addObserver(
            forName: .AVAudioEngineConfigurationChange,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            self?.sendEvent("onAudioSessionEvent", ["kind": "engine_configuration"])
        })
    }

    deinit {
        let center = NotificationCenter.default
        for observer in audioSessionObservers {
            center.removeObserver(observer)
        }
    }

    private func handleAudioOutput(_ audioOutput: AudioOutput) {
        guard let clip = SoundClip.from(audioOutput) else {
            self.sendEvent("onError", ["message": "Failed to decode audio output"])
            return
        }
        playAudioClip(clip)
    }

    private func playAudioClip(_ clip: SoundClip) {
        Task {
            do {
                let soundPlayer = try await getSoundPlayer(format: Self.audioFormat)
                await soundPlayer.enqueueAudio(soundClip: clip)
            } catch {
                self.sendEvent("onError", ["message": error.localizedDescription])
            }
        }
    }

    private func getSoundPlayer(format: AVAudioFormat) async throws -> SoundPlayer {
        if let _soundPlayer {
            return _soundPlayer
        } else {
            _soundPlayer = SoundPlayer(format: format)
        }
        try await audioHub.addNode(_soundPlayer!.audioSourceNode, format: format)
        await _soundPlayer!.startMetering { [weak self] decibels in
            guard let self else { return }
            let now = Date().timeIntervalSinceReferenceDate
            // Keep the native bridge animation-friendly; the render callback is
            // substantially hotter than the UI can display.
            guard now - self.lastMeterEventAt >= (1.0 / 30.0) else { return }
            self.lastMeterEventAt = now
            self.sendEvent("onAudioOutputLevel", ["decibels": decibels.isFinite ? decibels : -80])
        }
        return _soundPlayer!
    }

    public func definition() -> ModuleDefinition {
        Name("Audio")

        Constants(["sampleRate": 48000, "isLinear16PCM": true])

        Events("onAudioInput", "onAudioOutputLevel", "onAudioSessionEvent", "onError")

        AsyncFunction("getPermissions") {
            return try await self.getPermissions()
        }

        AsyncFunction("startRecording") {
            self.observeAudioSession()
            let hasPermission = try await self.getPermissions()
            guard hasPermission else {
                throw NSError(domain: "AudioModule", code: 2,
                    userInfo: [NSLocalizedDescriptionKey: "Microphone permission not granted"])
            }
            try await prepare()
            try await self.audioHub.startMicrophone(handler: handleMicrophoneData)
        }

        AsyncFunction("stopRecording") {
            try await prepare()
            await self.audioHub.stopMicrophone()
        }

        // System-owned surfaces such as PHPicker can interrupt AVAudioSession without closing the
        // Hume WebSocket. The text-injected photo turn still succeeds in that state, which makes
        // the dead microphone invisible until the user tries to answer Eura. Rebuild the input
        // path explicitly when the picker returns. Stop-before-start is intentional: AudioHub can
        // still report an input node after iOS has invalidated its underlying audio session, so an
        // "isRecording" check would preserve the broken node instead of repairing it.
        AsyncFunction("restartRecording") {
            self.observeAudioSession()
            let hasPermission = try await self.getPermissions()
            guard hasPermission else {
                throw NSError(domain: "AudioModule", code: 2,
                    userInfo: [NSLocalizedDescriptionKey: "Microphone permission not granted"])
            }
            try await prepare()
            await self.audioHub.stopMicrophone()
            try await self.audioHub.startMicrophone(handler: handleMicrophoneData)
        }

        AsyncFunction("mute") {
            await audioHub.muteMic(true)
        }

        AsyncFunction("unmute") {
            await audioHub.muteMic(false)
        }

        AsyncFunction("enqueueAudio") { (base64EncodedAudio: String) in
            try await prepare()
            guard let audioData = Data(base64Encoded: base64EncodedAudio) else {
                self.sendEvent("onError", ["message": "Invalid base64 audio data"])
                return
            }
            guard let clip = SoundClip.from(audioData) else {
                self.sendEvent("onError", ["message": "Failed to create sound clip"])
                return
            }
            self.playAudioClip(clip)
        }

        AsyncFunction("stopPlayback") {
            await _soundPlayer?.clearQueue()
        }

        // A real barge-in should be immediate without ending on a hard sample boundary. Hume's
        // queue exposes volume, so ramp it down over 100ms, clear the stale response, then restore
        // full volume for the next turn. Teardown and suppression still use stopPlayback().
        AsyncFunction("interruptPlayback") {
            guard let player = self._soundPlayer else { return }
            for step in stride(from: 4, through: 0, by: -1) {
                await player.setVolume(Float(step) / 5.0)
                try? await Task.sleep(for: .milliseconds(20))
            }
            await player.clearQueue()
            await player.setVolume(1.0)
        }

        AsyncFunction("showMicrophoneModes") {
            if #available(iOS 15.0, *) {
                let wasRecording = await self.audioHub.isRecording
                if !wasRecording {
                    try await self.prepare()
                    try await self.audioHub.startMicrophone(handler: { _, _ in })
                }
                AVCaptureDevice.showSystemUserInterface(.microphoneModes)
                if !wasRecording {
                    await self.audioHub.stopMicrophone()
                }
            } else {
                throw NSError(domain: "AudioModule", code: 3,
                    userInfo: [NSLocalizedDescriptionKey: "Microphone modes are only available on iOS 15+"])
            }
        }

        AsyncFunction("getMicrophoneMode") { () -> String in
            if #available(iOS 15.0, *) {
                let mode = AVCaptureDevice.preferredMicrophoneMode
                switch mode {
                case .standard: return "Standard"
                case .voiceIsolation: return "Voice Isolation"
                case .wideSpectrum: return "Wide Spectrum"
                default:
                    throw NSError(domain: "AudioModule", code: 4,
                        userInfo: [NSLocalizedDescriptionKey: "Unknown microphone mode"])
                }
            } else {
                return "N/A"
            }
        }
    }

    private func getPermissions() async throws -> Bool {
        let audioSession = AVAudioSession.sharedInstance()
        switch audioSession.recordPermission {
        case .granted: return true
        case .denied: return false
        case .undetermined:
            return await withCheckedContinuation { continuation in
                audioSession.requestRecordPermission { granted in
                    continuation.resume(returning: granted)
                }
            }
        @unknown default:
            throw NSError(domain: "AudioModule", code: 1,
                userInfo: [NSLocalizedDescriptionKey: "Unknown permission state"])
        }
    }

    private func prepare() async throws {
        guard !audioHubIsPrepared else { return }
        await self.audioHub.prepare()
        audioHubIsPrepared = true
    }
}
