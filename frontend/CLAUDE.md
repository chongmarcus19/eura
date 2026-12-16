# Eura Frontend (iOS)
<!-- Last verified: 2026-09-08 -->

Native iOS app for Eura — the GRWM voice-first AI stylist. Expo SDK 55 (`expo@55.0.14`) + React Native 0.83.4 + TypeScript strict. The product is **Eura** in all user-facing strings; "Eura" remains in some internal filenames (e.g. `EuraOrb.tsx`) but new user-visible strings should always say Eura.

## Running
```bash
npm install
npx expo start            # Dev server (Metro)
npx expo start --clear    # Dev server with cache clear
npx expo run:ios          # iOS Simulator (REQUIRED for Hume EVI / native audio module)
npx tsc --noEmit          # Type check (run before committing)

# EAS builds
npx eas build --profile development --platform ios   # Physical device dev build
npx eas build --profile preview --platform ios       # Internal preview (TestFlight-like)
npx eas build --profile production --platform ios    # App Store
```

iOS-only — no Android or web targets in production.

## Architecture
```
index.js → App.tsx → ThemeProvider → AuthProvider → RootNavigator
                                                      ├── SidebarContext (custom nav, NOT tab bar)
                                                      ├── Screens (Live, Mart, Onboarding, Profile, TasteProfile*, ColorPalette*)
                                                      └── Hooks (useHumeEVI, useEuraSidecar, useConversation)
```
- **Navigation**: React Navigation 7 (NativeStack + BottomTabs with `tabBarStyle: { display: 'none' }`). Navigation happens via custom Sidebar — edge-swipe (<30px from left) or hamburger icon, not the tab bar.
- **State**: React Context API (Auth, Theme, Sidebar) — no Redux/Zustand. Local component state with `useState`/`useCallback`/`useRef`.
- **Styling**: NativeWind (Tailwind for RN) for layout/spacing + inline `style={{}}` for theme-dependent colors via `useTheme().colors`.
- **HTTP**: Axios via `src/services/api/client.ts` with auto token refresh on 401.
- **Persistence**: Auth tokens (access + refresh) in `expo-secure-store` (iOS Keychain); user profile cache, onboarding flag, and preferences in AsyncStorage. No offline cache.

## Layout
```
frontend/
├── App.tsx, app.config.js, eas.json, package.json (name: "ios")
├── babel.config.js (reanimated plugin MUST be last), metro.config.js, tailwind.config.js
└── src/
    ├── screens/        LiveScreen (by far the largest), MartScreen, OnboardingScreen,
    │                   ProfileScreen. *TasteProfileScreen and ColorPaletteScreen are
    │                   decommissioned-but-present: nothing routes to them, and
    │                   screens/index.ts + types/navigation.ts keep them compiling.
    │                   There is NO ClosetScreen and NO OutfitLabScreen.
    ├── components/     live/ (18 files — CameraInvocationSheet, LiveArtifactStage,
    │                   PhotoDisclosure, PhotoReviewSheet, SessionPhotoTray,
    │                   ShopProductStrip, WeatherGlance, plus the thinkingAck/
    │                   spokenBeat/voiceStatus logic modules), onboarding/ (8),
    │                   mart/, profile/, ui/, chat/, ErrorBoundary, Skeleton.
    │                   Bridge* components no longer exist.
    ├── hooks/          useHumeEVI, useEuraSidecar, useConversation, useBridgeTTS,
    │                   useEuraLocation, useOnboardingBeats, useWeatherGlance,
    │                   useCityPicker, voiceMicHealth. usePostOnboardingBridge is gone.
    ├── services/api/   (client.ts, config.ts, types.ts, *.service.ts per domain)
    ├── contexts/       (AuthContext)
    ├── theme/          (ThemeContext, colors.ts)
    ├── navigation/     (RootNavigator.tsx — sidebar context + tab/stack setup)
    └── types/          (navigation.ts param lists)
```

## Eura Live screen (the flagship)
- Camera + voice + Eura orb. Connection states (`useHumeEVI.ts`): `disconnected` / `connecting` / `connected` / `error`. Agent states: `idle` / `listening` / `thinking` / `speaking`.
- **Voice always on** for Eura's response — it's her identity. Subtitles always visible regardless of audio state.
- **Eura starts OFF.** No connection, no mic, no permission prompt until the user taps the orb — "button-activated voice, not wake word" is structural, not a claim. She used to pre-connect on mount; that was deleted. Don't reintroduce a mount-time `connect()` to save the 2-3s; the orb's `thinking` state covers it.
- **The mic follows her to the screen.** A live session survives leaving the Live screen (she suggests a jacket, you browse Mart, you come back and she remembers) but *capture* does not — `setMicPaused` mutes on blur and on the swipe to text mode. Her voice still plays while you're away.
- Mic state is **derived** from two independent off-switches — the user's own mute (`isAudioEnabled`) and the on-screen pause (`micPaused`) — and re-derived via `applyMicState()`, never set directly. Set it directly and the auto-unmute on return silently undoes a mute the user chose. `startRecording()` opens a fresh, unmuted microphone, so `applyMicState()` must run after it.
- **An idle mic suspends the Hume socket** (`MIC_IDLE_SUSPEND_MS`, 45s). An open EVI socket bills whether or not anyone speaks, so a muted/away user pays for nothing; Hume also force-closes on 120s of silence (`E0714`), so that session was dying anyway — just by surprise. Suspend drops **only the Hume socket**. It must NEVER drop the sidecar: the backend ends a session (distil + evict the per-user controller) when the *sidecar* closes, not when Hume does. Leave the sidecar up and the controller — the whole conversation — survives, so resume is just `connect()` again. Tearing the sidecar down too would fire a distillation LLM call on every idle-out and fragment one conversation into many.
- **`isSessionActive` is the call; `connectionStatus` is the transport.** They diverge while suspended. Render the call, or a parked user gets told to "tap the orb to connect" mid-conversation. The orb hangs up on `isSessionActive`, not on the socket.
- Camera is **blind by default** — it exists only while the invocation sheet is open (see `CameraInvocationSheet`). There is no preview and no passive capture.

## Conventions
- Functional components only, TypeScript strict mode
- Use `useTheme().colors` for all colors — never hardcode color values
- Use `className` for layout/spacing, `style={{}}` for theme-dependent colors
- API calls go through service files in `src/services/api/` — never use axios directly
- New screens: add to `src/types/navigation.ts` param list FIRST, then create the screen, then register in `RootNavigator.tsx`
- Icons: import from `lucide-react-native`

## API Contract with Backend
- Backend wraps all responses: `{"success": true, "data": ..., "error": ...}`
- Frontend unwraps via a manual `request()` helper in `client.ts` (not an axios interceptor) → you get `response.data.data`
- Backend sends camelCase field names (Pydantic aliases)
- `mira_access_token`/`mira_refresh_token` are in `expo-secure-store` (Keychain); only `mira_user` is in AsyncStorage
- Base URL: `https://api.eura.style` (override: `EXPO_PUBLIC_API_URL` env var)

## Key Files
- `src/hooks/useHumeEVI.ts` — Hume EVI voice connection (STT/TTS) — **replaces former `useLiveKit`**
- `src/hooks/useEuraSidecar.ts` — WebSocket sidecar for outfit cards, auto-capture signals (replaces LiveKit data channel)
- `src/contexts/AuthContext.tsx` — JWT auth, login/register/logout, onboarding flow gating
- `src/services/api/client.ts` — Axios instance, token management, 401 auto-refresh + retry
- `src/services/api/config.ts` — API base URL, storage keys, timeouts
- `src/services/api/secureStorage.ts` — Token storage via `expo-secure-store` (Keychain); migrates any legacy AsyncStorage tokens on first read
- `app.config.js` — Bundle ID, permissions (camera, mic, speech, background audio), plugins, deep links (`mira://pinterest-success`, `mira://pinterest-error`)

## Eura context
- **The closet is invisible.** It builds passively during coaching and there is no closet screen at all — not a viewer, not an upload flow. This is the taste-first decision made concrete; do not add one.
- Three modes (Coach Me / Build For This / Inspire Me) blend mid-session under the hood — they're not separate top-level features. The user just talks to Eura.
- **First session quality is the #1 retention metric.** Don't introduce frictions in the GRWM flow (extra taps, modals, confirmations) without coordinating.
- The post-onboarding **bridge** flow (Style Read → First Outfit → Handoff) lives in dedicated bridge components and pre-generates an outfit during onboarding for instant gratification on session 1. Backed by `api/routes/bridge.py`.

## Pitfalls
- Hume EVI **requires a dev client build** (not Expo Go) — `npx expo run:ios` with the native audio module
- Reanimated plugin must be **last** in `babel.config.js` plugins array
- NativeWind: not all Tailwind classes work in RN (no `hover:`, limited `grid`)
- `frontend/tests/` holds 16 `node:test` suites (voice/mic state machines, thinkingAck gate,
  auth route). Run them with `npm test`.
- **They need Node 22.6+ and are NOT in CI.** 11 of the 16 `import` a `.ts` source file
  directly, which only works where node can strip types (`--experimental-strip-types`, Node
  22.6+; default in 23+). CI pins Node 20 to match the app, so a **Frontend Tests** job was
  added and then removed after it failed on exactly this: `ERR_UNKNOWN_FILE_EXTENSION ".ts"`.
  Wiring them up needs either a CI Node bump or a transpiler dependency — a deliberate
  decision, not a passing side-effect of a cleanup. Until then `npm test` is a local gate,
  so run it by hand when you touch the voice/mic or artifact logic.
- Anything device-shaped (audio, camera, native modules) is still manual on the iOS Simulator.
- `metro.config.js` sets `resetCache = false` (changed 2026-05-28) — `true` was wiping Metro's transform cache on every start, forcing a full rebundle each launch
- Auth tokens are in `expo-secure-store` (Keychain), not AsyncStorage — migrated via `secureStorage.ts`
- LiveScreen and MartScreen are both very large — read carefully before refactoring; many subtle state interactions
