# Mira Frontend (iOS)
<!-- Last verified: 2026-03-03 -->

## Branding
The product is **Eura**, not Mira. Use "Eura" in all user-facing strings, comments, and UI copy. "Mira" is the internal codebase name only — do not introduce it in any new user-facing context.

## Running
```bash
npm install
npx expo start            # Dev server (Metro)
npx expo start --clear    # Dev server with cache clear
npx expo run:ios          # iOS Simulator
npx tsc --noEmit          # Type check (run before committing)
```

## Architecture
```
index.js → App.tsx → ThemeProvider → AuthProvider → RootNavigator
                                                      ├── SidebarContext (custom nav, not tab bar)
                                                      ├── Screens (Closet, Outfits, Live, etc.)
                                                      └── Hooks (useHumeEVI, useEuraSidecar, useAddMode, useOutfits)
```
- **Navigation**: React Navigation 7 (NativeStack + BottomTabs with hidden tab bar). Navigation happens via custom Sidebar — not the tab bar.
- **State**: React Context API (AuthContext, ThemeContext, SidebarContext) — no Redux/Zustand.
- **Styling**: NativeWind (Tailwind for RN) for layout/spacing + inline `style={{}}` for theme colors via `useTheme().colors`.
- **HTTP**: Axios via `src/services/api/client.ts` with auto token refresh on 401.

## Conventions
- Functional components only, TypeScript strict mode
- Use `useTheme().colors` for all colors — never hardcode color values
- Use `className` for layout/spacing, `style={{}}` for theme-dependent colors
- API calls go through service files in `src/services/api/` — never use axios directly
- New screens: add to `src/types/navigation.ts` param list FIRST, then create screen, then add to RootNavigator
- Icons: import from `lucide-react-native`

## API Contract with Backend
- Backend wraps all responses: `{"success": true, "data": ..., "error": ...}`
- Frontend unwraps via client.ts interceptor → you get `response.data.data`
- Backend sends camelCase field names (via Pydantic aliases)
- Auth tokens stored in AsyncStorage: `mira_access_token`, `mira_refresh_token`
- Base URL: `https://api.eura.style` (override: `EXPO_PUBLIC_API_URL` env var)

## Key Files
- `src/hooks/useHumeEVI.ts` — Hume EVI voice connection (STT/TTS)
- `src/hooks/useEuraSidecar.ts` — WebSocket sidecar for outfit cards, data channel
- `src/hooks/useAddMode.ts` — Photo capture pipeline
- `src/contexts/AuthContext.tsx` — JWT auth state, onboarding flow
- `src/services/api/client.ts` — Axios instance, token management, 401 auto-refresh
- `src/services/api/config.ts` — API base URL, storage keys, timeouts
- `app.config.js` — Bundle ID, permissions, plugins, deep links (`mira://`)

## Pitfalls
- Hume EVI **requires** a dev client build (not Expo Go) — `npx expo run:ios` (native audio module)
- Reanimated plugin must be **LAST** in `babel.config.js` plugins array
- NativeWind: not all Tailwind CSS classes work in React Native (no `hover:`, limited `grid`)
- No automated tests configured — test manually on iOS Simulator
- `metro.config.js` has `resetCache: true` which slows cold starts

## For detailed architecture and patterns, see `agent.md` in this directory.
