import { NavigatorScreenParams } from "@react-navigation/native";

export type RootStackParamList = {
  Main: NavigatorScreenParams<MainTabParamList>;
  Onboarding: undefined;
  TasteProfile: { autoConnect?: boolean } | undefined;
  ColorPalette: undefined;
};

/**
 * Params LiveScreen accepts. `onboardingBeats` is set once, by the auth screen,
 * to run Beats 2-5 as an overlay on first launch.
 *
 * colorPalette is gone: the selfie/palette step is deferred to a post-session-1
 * deepener, and usePostOnboardingBridge — its only consumer — was removed.
 */
export interface LiveScreenParams {
  onboardingBeats?: boolean;
}

export type MainTabParamList = {
  Live: LiveScreenParams | undefined;
  Mart: undefined;
  Profile: undefined;
};

declare global {
  namespace ReactNavigation {
    interface RootParamList extends RootStackParamList {}
  }
}
