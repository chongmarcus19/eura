import React from "react";
import { Pressable, View, Animated } from "react-native";
import { cn } from "../../utils/cn";
import { selectionHaptic } from "../../utils/haptics";

interface SwitchProps {
  value: boolean;
  onValueChange: (value: boolean) => void;
  disabled?: boolean;
  className?: string;
}

export function Switch({ value, onValueChange, disabled = false, className }: SwitchProps) {
  const animatedValue = React.useRef(new Animated.Value(value ? 1 : 0)).current;

  React.useEffect(() => {
    Animated.spring(animatedValue, {
      toValue: value ? 1 : 0,
      useNativeDriver: true,
      friction: 7,
      tension: 40,
    }).start();
  }, [value]);

  const translateX = animatedValue.interpolate({
    inputRange: [0, 1],
    outputRange: [2, 22],
  });

  return (
    <Pressable
      onPress={() => {
        if (disabled) return;
        selectionHaptic();
        onValueChange(!value);
      }}
      disabled={disabled}
      accessibilityRole="switch"
      accessibilityState={{ checked: value, disabled }}
      className={cn(
        "w-11 h-6 rounded-full justify-center",
        value ? "bg-evergreen" : "bg-soft-stone dark:bg-slate-gray",
        disabled && "opacity-50",
        className,
      )}
    >
      <Animated.View
        className="w-5 h-5 rounded-full bg-white shadow-md"
        style={{
          transform: [{ translateX }],
        }}
      />
    </Pressable>
  );
}
