import { AppText as Text } from "./ui/AppText";
import React, { Component, ErrorInfo, ReactNode } from "react";
import { View, TouchableOpacity } from "react-native";
import * as Sentry from "@sentry/react-native";
import { colors as themeColorMap } from "../theme/colors";
import { Appearance } from "react-native";

interface Props {
  children: ReactNode;
}

interface State {
  hasError: boolean;
  error: Error | null;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false, error: null };

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("ErrorBoundary caught:", error, info.componentStack);
    Sentry.captureException(error, { extra: { componentStack: info.componentStack } });
  }

  handleReset = () => {
    this.setState({ hasError: false, error: null });
  };

  render() {
    if (this.state.hasError) {
      // Class components can't use hooks, so read system appearance directly
      const isDark = Appearance.getColorScheme() === "dark";
      const themeColors = isDark ? themeColorMap.dark : themeColorMap.light;

      return (
        <View
          style={{
            flex: 1,
            justifyContent: "center",
            alignItems: "center",
            backgroundColor: themeColors.background,
            padding: 24,
          }}
        >
          <Text
            style={{
              fontSize: 24,
              fontWeight: "600",
              color: themeColors.foreground,
              marginBottom: 8,
            }}
          >
            Something went wrong
          </Text>
          <Text
            style={{
              fontSize: 14,
              color: themeColors.mutedForeground,
              opacity: 0.7,
              textAlign: "center",
              marginBottom: 24,
            }}
          >
            The app encountered an unexpected error. Please try again.
          </Text>
          <TouchableOpacity
            onPress={this.handleReset}
            style={{
              backgroundColor: themeColors.primary,
              borderRadius: 999,
              paddingHorizontal: 32,
              paddingVertical: 12,
            }}
          >
            <Text style={{ color: themeColors.primaryForeground, fontWeight: "600", fontSize: 16 }}>
              Try Again
            </Text>
          </TouchableOpacity>
        </View>
      );
    }

    return this.props.children;
  }
}
