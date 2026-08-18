import { AppText as Text, AppTextInput as TextInput } from "./AppText";
import React, { useState } from "react";
import { View, TextInputProps } from "react-native";
import { cn } from "../../utils/cn";
import { useTheme } from "../../theme/ThemeContext";
import { withAlpha } from "../../utils/withAlpha";

interface InputProps extends TextInputProps {
  label?: string;
  error?: string;
  containerClassName?: string;
}

export function Input({ label, error, containerClassName, className, ...props }: InputProps) {
  const { colors } = useTheme();
  const [focused, setFocused] = useState(false);

  return (
    <View className={cn("gap-2", containerClassName)}>
      {label && (
        <Text style={{ color: colors.foreground }} className="text-base font-medium">
          {label}
        </Text>
      )}
      <TextInput
        {...props}
        onFocus={(e) => {
          setFocused(true);
          props.onFocus?.(e);
        }}
        onBlur={(e) => {
          setFocused(false);
          props.onBlur?.(e);
        }}
        placeholderTextColor={withAlpha(colors.mutedForeground, 0.5)}
        style={{
          backgroundColor: colors.secondary,
          color: colors.foreground,
          borderWidth: 1,
          borderColor: error ? colors.destructive : focused ? colors.primary : "transparent",
        }}
        className={cn("h-12 px-4 rounded-xl", className)}
      />
      {error && (
        <Text style={{ color: colors.destructive }} className="text-sm">
          {error}
        </Text>
      )}
    </View>
  );
}
