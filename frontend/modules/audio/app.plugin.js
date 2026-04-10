const { withDangerousMod } = require("expo/config-plugins");
const fs = require("fs");
const path = require("path");

/**
 * Config plugin that injects a post_install hook into the Podfile
 * to add the HUME_IOS Swift compilation flag to both the Hume and Audio pod targets.
 * The Hume SDK gates all iOS types (AudioHub, SoundPlayer, SoundClip) behind #if HUME_IOS.
 */
module.exports = (config) => {
  return withDangerousMod(config, [
    "ios",
    (mod) => {
      const podfilePath = path.join(mod.modRequest.platformProjectRoot, "Podfile");
      let podfile = fs.readFileSync(podfilePath, "utf-8");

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
          `$1${humeHook}\n  $2`
        );
        fs.writeFileSync(podfilePath, podfile);
      }

      return mod;
    },
  ]);
};
