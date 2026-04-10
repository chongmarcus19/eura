import React, { createContext, useContext, useEffect, useRef } from "react";
import { View, Animated, StyleSheet, ViewStyle } from "react-native";
import { useTheme } from "../theme/ThemeContext";

// Shared pulse value — all skeleton boxes animate in sync from one loop
const PulseContext = createContext<Animated.Value | null>(null);

function PulseProvider({ children }: { children: React.ReactNode }) {
  const pulse = useRef(new Animated.Value(0.3)).current;

  useEffect(() => {
    const animation = Animated.loop(
      Animated.sequence([
        Animated.timing(pulse, { toValue: 0.7, duration: 800, useNativeDriver: true }),
        Animated.timing(pulse, { toValue: 0.3, duration: 800, useNativeDriver: true }),
      ]),
    );
    animation.start();
    return () => animation.stop();
  }, [pulse]);

  return <PulseContext.Provider value={pulse}>{children}</PulseContext.Provider>;
}

interface SkeletonProps {
  width?: number | string;
  height?: number | string;
  borderRadius?: number;
  style?: ViewStyle;
}

function SkeletonBox({ width = "100%", height = 20, borderRadius = 8, style }: SkeletonProps) {
  const pulse = useContext(PulseContext);
  const { colors } = useTheme();

  return (
    <Animated.View
      style={[
        {
          width: width as any,
          height: height as any,
          borderRadius,
          backgroundColor: colors.border,
          opacity: pulse ?? 0.5,
        },
        style,
      ]}
    />
  );
}

/** Skeleton grid for ClosetScreen — 2-column item grid */
export function ClosetSkeleton() {
  return (
    <PulseProvider>
      <View style={styles.container}>
        {/* Search bar */}
        <SkeletonBox height={40} borderRadius={20} style={{ marginBottom: 16 }} />
        {/* Filter chips */}
        <View style={styles.row}>
          {[80, 60, 70, 50].map((w, i) => (
            <SkeletonBox
              key={i}
              width={w}
              height={32}
              borderRadius={16}
              style={{ marginRight: 8 }}
            />
          ))}
        </View>
        {/* Grid items */}
        <View style={styles.grid}>
          {Array.from({ length: 6 }).map((_, i) => (
            <View key={i} style={styles.gridItem}>
              <SkeletonBox width="100%" height={160} borderRadius={12} />
              <SkeletonBox width="70%" height={12} borderRadius={4} style={{ marginTop: 8 }} />
            </View>
          ))}
        </View>
      </View>
    </PulseProvider>
  );
}

/** Skeleton list for OutfitLabScreen — outfit cards */
export function OutfitLabSkeleton() {
  return (
    <PulseProvider>
      <View style={styles.container}>
        {/* Tab bar */}
        <View style={[styles.row, { marginBottom: 20 }]}>
          <SkeletonBox width={100} height={36} borderRadius={18} style={{ marginRight: 8 }} />
          <SkeletonBox width={100} height={36} borderRadius={18} style={{ marginRight: 8 }} />
          <SkeletonBox width={80} height={36} borderRadius={18} />
        </View>
        {/* Outfit cards */}
        {Array.from({ length: 3 }).map((_, i) => (
          <View key={i} style={{ marginBottom: 16 }}>
            <SkeletonBox width="100%" height={200} borderRadius={16} />
            <View style={[styles.row, { marginTop: 10 }]}>
              <SkeletonBox width="60%" height={14} borderRadius={4} />
            </View>
            <SkeletonBox width="40%" height={12} borderRadius={4} style={{ marginTop: 6 }} />
          </View>
        ))}
      </View>
    </PulseProvider>
  );
}

/** Skeleton feed for MartScreen — recommendation cards */
export function MartSkeleton() {
  return (
    <PulseProvider>
      <View style={styles.container}>
        {/* Header */}
        <SkeletonBox width={180} height={20} borderRadius={4} style={{ marginBottom: 16 }} />
        {/* Cards */}
        {Array.from({ length: 4 }).map((_, i) => (
          <View key={i} style={[styles.row, { marginBottom: 16 }]}>
            <SkeletonBox width={80} height={80} borderRadius={12} style={{ marginRight: 12 }} />
            <View style={{ flex: 1 }}>
              <SkeletonBox width="80%" height={14} borderRadius={4} />
              <SkeletonBox width="50%" height={12} borderRadius={4} style={{ marginTop: 8 }} />
              <SkeletonBox width={60} height={12} borderRadius={4} style={{ marginTop: 8 }} />
            </View>
          </View>
        ))}
      </View>
    </PulseProvider>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    padding: 16,
  },
  row: {
    flexDirection: "row",
    alignItems: "center",
    marginBottom: 12,
  },
  grid: {
    flexDirection: "row",
    flexWrap: "wrap",
    justifyContent: "space-between",
    marginTop: 16,
  },
  gridItem: {
    width: "48%",
    marginBottom: 16,
  },
});

export { SkeletonBox };
