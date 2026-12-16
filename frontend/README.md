# Eura iOS app

The Expo / React Native client for Eura. It holds the live voice screen, the camera flow, the Mart feed and voice-first onboarding. See the [root README](../README.md) for how it fits with the backend and Hume.

## Layout

| Path | What's there |
|---|---|
| `src/screens/` | Top-level screens |
| `src/components/` | UI components, including onboarding and profile |
| `src/hooks/` | Session, voice and onboarding hooks |
| `src/services/` | API client, auth and voice connection |
| `modules/audio/` | Custom native audio module, with patches to the Hume iOS SDK |
| `modules/expo-native-photo/` | Native photo capture module |
| `tests/` | `node:test` suites |

## Running it

Native audio needs a development build, not Expo Go.

```bash
npm install
cp .env.example .env      # set EXPO_PUBLIC_API_URL and EXPO_PUBLIC_HUME_CONFIG_ID
npx expo run:ios          # build and run in the iOS simulator
npm test                  # unit tests
npx tsc --noEmit          # type check
```

The production API is shut down, so point `EXPO_PUBLIC_API_URL` at a local backend.
