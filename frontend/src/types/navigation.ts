import { NavigatorScreenParams } from '@react-navigation/native';

export type RootStackParamList = {
  Main: NavigatorScreenParams<MainTabParamList>;
  Onboarding: undefined;
  AddItemDialog: undefined;
  FilterDialog: undefined;
};

export type MainTabParamList = {
  Live: undefined;
  Closet: undefined;
  OutfitLab: undefined;
  Mart: undefined;
  Profile: undefined;
};

declare global {
  namespace ReactNavigation {
    interface RootParamList extends RootStackParamList {}
  }
}
