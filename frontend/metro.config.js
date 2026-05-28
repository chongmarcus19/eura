const { getDefaultConfig } = require('expo/metro-config');
const { withNativeWind } = require('nativewind/metro');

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
