import React from "react";
import { View, ViewProps } from "react-native";
import { cn } from "../../utils/cn";

interface CardProps extends ViewProps {
  children: React.ReactNode;
}

export function Card({ children, className, ...props }: CardProps) {
  return (
    <View
      {...props}
      className={cn(
        "rounded-2xl p-6",
        "bg-off-white dark:bg-slate-gray",
        "border border-border",
        "shadow-sm",
        className,
      )}
    >
      {children}
    </View>
  );
}
