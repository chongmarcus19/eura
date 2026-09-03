const { withDangerousMod } = require("expo/config-plugins");
const fs = require("fs");
const path = require("path");

const MIC_CRASH_PATCH = "hume-0.0.1-beta8-mic-crash.patch";
const PLAYBACK_TAIL_PATCH = "hume-0.0.1-beta8-playback-tail.patch";

/**
 * Config plugin that injects post_install hooks into the Podfile.
 *
 * 1. HUME_IOS — the Hume SDK gates all iOS types (AudioHub, SoundPlayer, SoundClip)
 *    behind `#if HUME_IOS`, so both the Hume and Audio pod targets need the flag.
 * 2. The mic-crash patch — see modules/audio/patches/ for the diagnosis.
 * 3. The playback-tail patch, kept separately so partial patch states remain recoverable.
 *
 * Why a config plugin and not just an edit: BOTH `ios/` (expo prebuild owns it) and
 * `ios/Pods/` (CocoaPods owns it) are gitignored and regenerated. The only durable place
 * for either change is here, in the tracked JS tree.
 */
module.exports = (config) => {
  return withDangerousMod(config, [
    "ios",
    (mod) => {
      const podfilePath = path.join(mod.modRequest.platformProjectRoot, "Podfile");
      let podfile = fs.readFileSync(podfilePath, "utf-8");
      let changed = false;

      const humeHook = `
    # [Audio] Hume SDK requires HUME_IOS flag for iOS type definitions
    installer.pods_project.targets.each do |target|
      if ['Hume', 'Audio'].include?(target.name)
        target.build_configurations.each do |bc|
          swift_flags = bc.build_settings['OTHER_SWIFT_FLAGS'] || '$(inherited)'
          unless swift_flags.include?('HUME_IOS')
            bc.build_settings['OTHER_SWIFT_FLAGS'] = "\#{swift_flags} -D HUME_IOS"
          end
        end
      end
    end`;

      if (!podfile.includes("HUME_IOS")) {
        // Insert before the closing `end` of the post_install block
        podfile = podfile.replace(
          /(\s*react_native_post_install\([\s\S]*?\)\s*\n)([ \t]*end\s*\nend)/,
          `$1${humeHook}\n  $2`,
        );
        changed = true;
      }

      // Re-apply the vendored Hume source patch on every `pod install`. Anchored on the
      // opening of post_install rather than its end so it doesn't have to reason about
      // whatever other hooks are already in there — the two are independent.
      const micCrashHook = `
    # [Audio] Hume 0.0.1-beta8 aborts the PROCESS when the microphone is unusable. Two
    # NSExceptions out of AVAudioEngine, neither catchable from Swift, so both are SIGABRT
    # rather than a thrown error:
    #   Microphone.swift — connect() is handed a 0 Hz input format and never validates it,
    #                      raising IsFormatSampleRateAndChannelCountValid.
    #   AudioHub.swift   — the input node's HARDWARE format is validated independently of
    #                      the format passed in, raising 'Input HW format is invalid', so no
    #                      format substitution can rescue it. Skip wiring capture instead.
    # beta8 is the latest published pod, so there is no upgrade to take; the pod ships as
    # source, so it is patchable. Pods/ is regenerated on every install, hence this hook.
    #
    # UPSTREAM: the Microphone.swift half is a clean defensive fix worth sending to
    # https://github.com/HumeAI/hume-swift-sdk. Drop that hunk from the patch when a
    # release carries it; drop this whole hook when both halves land.
    hume_patch = File.expand_path('../modules/audio/patches/${MIC_CRASH_PATCH}', __dir__)
    hume_root = File.join(installer.sandbox.root, 'Hume')

    if File.directory?(hume_root)
      raise "[Audio] Hume mic-crash patch is missing: \#{hume_patch}" unless File.exist?(hume_patch)

      hume_version = installer.pod_targets.find { |t| t.pod_name == 'Hume' }&.root_spec&.version.to_s
      Dir.chdir(hume_root) do
        null = { out: File::NULL, err: File::NULL }
        if system('git', 'apply', '--reverse', '--check', hume_patch, **null)
          Pod::UI.puts '[Audio] Hume mic-crash patch already applied.'
        elsif system('git', 'apply', hume_patch, **null)
          Pod::UI.puts "[Audio] Applied Hume mic-crash patch to Hume \#{hume_version}."
        else
          raise <<~MSG
            [Audio] Could not apply the Hume mic-crash patch (installed Hume: \#{hume_version}).
            It was written against 0.0.1-beta8. If Hume has since shipped the fix, delete
            modules/audio/patches/${MIC_CRASH_PATCH} and this hook from
            modules/audio/app.plugin.js. Otherwise rebase the patch onto the new sources.
            Failing the install is deliberate: unpatched, an unusable mic aborts the app.
          MSG
        end
      end
    end
`;

      // Keep this independent from the mic patch. Existing installations can have the mic
      // workaround already applied while Pods is regenerated; combining them would make `git
      // apply` reject the whole file before it reached this playback-only correction.
      const playbackTailHook = `
    # [Audio] Hume marks a partially filled final playback buffer as silent even after copying
    # speech into its prefix. Core Audio may discard it, clipping Eura's last phoneme.
    hume_playback_patch = File.expand_path('../modules/audio/patches/${PLAYBACK_TAIL_PATCH}', __dir__)
    hume_playback_root = File.join(installer.sandbox.root, 'Hume')

    if File.directory?(hume_playback_root)
      raise "[Audio] Hume playback-tail patch is missing: \#{hume_playback_patch}" unless File.exist?(hume_playback_patch)

      Dir.chdir(hume_playback_root) do
        null = { out: File::NULL, err: File::NULL }
        if system('git', 'apply', '--reverse', '--check', hume_playback_patch, **null)
          Pod::UI.puts '[Audio] Hume playback-tail patch already applied.'
        elsif system('git', 'apply', hume_playback_patch, **null)
          Pod::UI.puts '[Audio] Applied Hume playback-tail patch.'
        else
          raise '[Audio] Could not apply the Hume playback-tail patch. It was written against 0.0.1-beta8.'
        end
      end
    end
`;

      if (!podfile.includes(MIC_CRASH_PATCH)) {
        podfile = podfile.replace(/(\n[ \t]*post_install do \|installer\|\n)/, `$1${micCrashHook}`);
        changed = true;
      }

      if (!podfile.includes(PLAYBACK_TAIL_PATCH)) {
        podfile = podfile.replace(
          /(\n[ \t]*post_install do \|installer\|\n)/,
          `$1${playbackTailHook}`,
        );
        changed = true;
      }

      if (changed) {
        fs.writeFileSync(podfilePath, podfile);
      }

      return mod;
    },
  ]);
};
