const { getDefaultConfig } = require('expo/metro-config');
const { withNativeWind } = require('nativewind/metro');

// Warn if ios/ predates a config-plugin or pod-patch change (see scripts/check-native-stale.js).
// Hooked here rather than only in an npm script because Metro starts on EVERY path into the
// app — `npx expo start`, `npx expo run:ios`, `npm start` — so the check cannot be walked past.
// Never fatal: a guard that can break the dev server is worse than the staleness it reports.
try {
  require('./scripts/check-native-stale').check();
} catch {
  // Guard is advisory. If it throws, that is the guard's problem, not the bundler's.
}

const config = getDefaultConfig(__dirname);

// 2026-05-28: was `true`, which WIPED Metro's transform cache on every start and
// forced a full from-scratch rebundle each launch — the main reason the on-device
// "Downloading" took forever (watchman only speeds file crawling, not re-transform).
// `false` lets Metro reuse its cache across starts: the first build is still full,
// every launch after is fast. Run `npx expo start --clear` to force a clean cache.
config.resetCache = false;
config.transformer = {
  ...config.transformer,
  minifierConfig: {
    keep_classnames: true,
    keep_fnames: true,
    mangle: {
      keep_classnames: true,
      keep_fnames: true,
    },
  },
};

module.exports = withNativeWind(config, { input: './global.css' });
