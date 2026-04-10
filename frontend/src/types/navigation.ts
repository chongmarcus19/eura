import { NavigatorScreenParams } from "@react-navigation/native";

export type RootStackParamList = {
  Main: NavigatorScreenParams<MainTabParamList>;
  Onboarding: undefined;
  TasteProfile: { autoConnect?: boolean } | undefined;
  ColorPalette: undefined;
  AddItemDialog: undefined;
  FilterDialog: undefined;
};

export interface BridgeParams {
  fromOnboarding?: boolean;
  colorPalette?: {
    season: string;
    undertone: string;
    best_colors: string[];
    avoid_colors: string[];
    depth?: string;
    chroma?: string;
  };
  gender?: string;
  aestheticPicks?: string[];
}

export type MainTabParamList = {
  Live: BridgeParams | undefined;
  Closet: { sortBy?: string } | undefined;
  OutfitLab: undefined;
  Mart: undefined;
  Profile: undefined;
};

declare global {
  namespace ReactNavigation {
    interface RootParamList extends RootStackParamList {}
  }
}
