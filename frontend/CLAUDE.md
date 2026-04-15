# Eura Frontend (iOS)
<!-- Last verified: 2026-04-15 -->

Native iOS app for Eura — the GRWM voice-first AI stylist. Expo SDK 54 + React Native 0.81 + TypeScript strict. The product is **Eura** in all user-facing strings; "Mira" remains in some internal filenames (e.g. `MiraOrb.tsx`) but new user-visible strings should always say Eura.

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
                                                      ├── Screens (Live, Closet, OutfitLab, Mart, Profile, Onboarding...)
                                                      └── Hooks (useHumeEVI, useEuraSidecar, useAddMode, useOutfits)
```
- **Navigation**: React Navigation 7 (NativeStack + BottomTabs with `tabBarStyle: { display: 'none' }`). Navigation happens via custom Sidebar — edge-swipe (<30px from left) or hamburger icon, not the tab bar.
- **State**: React Context API (Auth, Theme, Sidebar) — no Redux/Zustand. Local component state with `useState`/`useCallback`/`useRef`.
- **Styling**: NativeWind (Tailwind for RN) for layout/spacing + inline `style={{}}` for theme-dependent colors via `useTheme().colors`.
- **HTTP**: Axios via `src/services/api/client.ts` with auto token refresh on 401.
- **Persistence**: AsyncStorage (tokens, onboarding flag, preferences). No offline cache.

## Layout
```
frontend/
├── App.tsx, app.config.js, eas.json, package.json (name: "ios")
├── babel.config.js (reanimated plugin MUST be last), metro.config.js, tailwind.config.js
└── src/
    ├── screens/        (LiveScreen — largest, ~1000+ lines; ClosetScreen ~1000; OnboardingScreen, etc.)
    ├── components/     (MiraOrb, MiraLive, Sidebar, OutfitBuilder, AddMode*, onboarding/, ui/)
    ├── hooks/          (useHumeEVI, useEuraSidecar, useAddMode, useOutfits, useVoiceActivation)
    ├── services/api/   (client.ts, config.ts, types.ts, *.service.ts per domain)
    ├── contexts/       (AuthContext)
    ├── theme/          (ThemeContext, colors.ts)
    ├── navigation/     (RootNavigator.tsx — sidebar context + tab/stack setup)
    └── types/          (navigation.ts param lists)
```

## Eura Live screen (the flagship)
- Camera + voice + Eura orb. States: idle / connecting / active coaching / waiting (after Eura suggests a swap) / sleep (muted or 60s silent).
- **Voice always on** for Eura's response — it's her identity. Subtitles always visible regardless of audio state.
- Smart audio default: no headphones → audio off, subtitles on; headphones → audio on. Mute kills audio, keeps subtitles.
- DJ mode = camera off but session active. The default state for new sessions; user opts into camera when ready to show something.

## Conventions
- Functional components only, TypeScript strict mode
- Use `useTheme().colors` for all colors — never hardcode color values
- Use `className` for layout/spacing, `style={{}}` for theme-dependent colors
- API calls go through service files in `src/services/api/` — never use axios directly
- New screens: add to `src/types/navigation.ts` param list FIRST, then create the screen, then register in `RootNavigator.tsx`
- Icons: import from `lucide-react-native`
- Typography: DM Sans for UI; **Cormorant Garamond light italic exclusively for Eura's voice** (chat bubbles, transcripts, style summaries, stat numbers)

## API Contract with Backend
- Backend wraps all responses: `{"success": true, "data": ..., "error": ...}`
- Frontend unwraps via `client.ts` interceptor → you get `response.data.data`
- Backend sends camelCase field names (Pydantic aliases)
- Auth tokens in AsyncStorage: `mira_access_token`, `mira_refresh_token`, `mira_user`
- Base URL: `https://api.eura.style` (override: `EXPO_PUBLIC_API_URL` env var)

## Key Files
- `src/hooks/useHumeEVI.ts` — Hume EVI voice connection (STT/TTS) — **replaces former `useLiveKit`**
- `src/hooks/useEuraSidecar.ts` — WebSocket sidecar for outfit cards, auto-capture signals (replaces LiveKit data channel)
- `src/hooks/useAddMode.ts` — Multi-photo capture pipeline: capture → grade quality → background upload via `closetService.analyzeAndAddItems`
- `src/contexts/AuthContext.tsx` — JWT auth, login/register/logout, onboarding flow gating
- `src/services/api/client.ts` — Axios instance, token management, 401 auto-refresh + retry
- `src/services/api/config.ts` — API base URL, storage keys, timeouts
- `src/services/livekit/index.ts` — Legacy LiveKit token fetcher (kept while Hume migration completes)
- `app.config.js` — Bundle ID, permissions (camera, mic, speech, background audio), plugins, deep links (`mira://pinterest-success`, `mira://pinterest-error`)

## Eura context
- **Closet builds passively** during coaching — the closet screen is a viewer, not a primary upload flow. Don't push users into bulk upload.
- Three modes (Coach Me / Build For This / Inspire Me) blend mid-session under the hood — they're not separate top-level features. The user just talks to Eura.
- **First session quality is the #1 retention metric.** Don't introduce frictions in the GRWM flow (extra taps, modals, confirmations) without coordinating.
- The post-onboarding **bridge** flow (Style Read → First Outfit → Handoff) lives in dedicated bridge components and pre-generates an outfit during onboarding for instant gratification on session 1. Backed by `api/routes/bridge.py`.

## Pitfalls
- Hume EVI **requires a dev client build** (not Expo Go) — `npx expo run:ios` with the native audio module
- Reanimated plugin must be **last** in `babel.config.js` plugins array
- NativeWind: not all Tailwind classes work in RN (no `hover:`, limited `grid`)
- No automated tests — manual testing on iOS Simulator only
- `metro.config.js` has `resetCache: true` which slows cold starts — leave it; cache desync bites harder than the cost
- Tokens stored in AsyncStorage (not Keychain) — known limitation; revisit before App Store launch
- LiveScreen and ClosetScreen each ~1000+ lines — read carefully before refactoring; many subtle state interactions
