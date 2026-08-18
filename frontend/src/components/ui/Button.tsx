import { AppText as Text } from "./AppText";
import React from "react";
import { Pressable, PressableProps } from "react-native";
import { cn } from "../../utils/cn";
import { HangerLoader } from "./HangerLoader";
import { useTheme } from "../../theme/ThemeContext";

interface ButtonProps extends Omit<PressableProps, "children"> {
  variant?: "default" | "destructive" | "outline" | "secondary" | "ghost" | "link";
  size?: "default" | "sm" | "lg" | "icon";
  children?: React.ReactNode;
  loading?: boolean;
  className?: string;
}

export function Button({
  variant = "default",
  size = "default",
  children,
  loading = false,
  disabled,
  className,
  ...props
}: ButtonProps) {
  const { colors } = useTheme();
  const variantClasses = {
    default: "bg-evergreen",
    destructive: "bg-destructive",
    outline: "border border-border bg-background",
    secondary: "bg-soft-stone",
    ghost: "bg-transparent",
    link: "bg-transparent",
  };

  const sizeClasses = {
    default: "h-12 px-4 py-3",
    sm: "h-10 px-3 py-2",
    lg: "h-14 px-6 py-4",
    icon: "h-12 w-12",
  };

  const textVariantClasses = {
    default: "text-off-white",
    destructive: "text-white",
    outline: "text-charcoal dark:text-off-white",
    secondary: "text-charcoal",
    ghost: "text-charcoal dark:text-off-white",
    link: "text-evergreen underline",
  };

  const textSizeClasses = {
    default: "text-base",
    sm: "text-sm",
    lg: "text-lg",
    icon: "text-base",
  };

  return (
    <Pressable
      accessibilityRole="button"
      {...props}
      disabled={disabled || loading}
      className={cn(
        "rounded-xl items-center justify-center flex-row",
        "transition-all duration-200",
        "active:opacity-80",
        variantClasses[variant],
        sizeClasses[size],
        (disabled || loading) && "opacity-50",
        className,
      )}
    >
      {loading ? (
        <HangerLoader
          size={20}
          color={variant === "default" ? colors.primaryForeground : colors.foreground}
        />
      ) : typeof children === "string" ? (
        <Text className={cn("font-medium", textVariantClasses[variant], textSizeClasses[size])}>
          {children}
        </Text>
      ) : (
        children
      )}
    </Pressable>
  );
}
