import { AppText as Text } from "./AppText";
import React from "react";
import { Modal, View, Pressable, ModalProps, TouchableOpacity } from "react-native";
import { BlurView } from "@react-native-community/blur";
import { X } from "lucide-react-native";
import { cn } from "../../utils/cn";
import { useTheme } from "../../theme/ThemeContext";

interface DialogProps extends Omit<ModalProps, "children"> {
  visible: boolean;
  onClose: () => void;
  title?: string;
  children: React.ReactNode;
  className?: string;
  showCloseButton?: boolean;
}

export function Dialog({
  visible,
  onClose,
  title,
  children,
  className,
  showCloseButton = false,
  ...props
}: DialogProps) {
  const { colors } = useTheme();

  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={onClose} {...props}>
      <Pressable
        className="flex-1 items-center justify-center"
        style={{ backgroundColor: "rgba(0,0,0,0.6)" }}
        onPress={onClose}
      >
        <Pressable
          accessibilityRole="none"
          accessibilityViewIsModal={true}
          className={cn("w-11/12 max-w-lg rounded-3xl p-8 shadow-2xl", className)}
          style={{
            backgroundColor: colors.popover,
            borderWidth: 1,
            borderColor: colors.border,
          }}
          onPress={(e) => e.stopPropagation()}
        >
          <View className="flex-row items-center justify-between mb-4">
            <View className="flex-1">
              {title && (
                <Text
                  accessibilityRole="header"
                  style={{ color: colors.popoverForeground }}
                  className="font-display text-2xl"
                >
                  {title}
                </Text>
              )}
            </View>
            {showCloseButton && (
              <TouchableOpacity
                onPress={onClose}
                accessibilityRole="button"
                accessibilityLabel="Close dialog"
                className="ml-2 p-2"
              >
                <X size={24} color={colors.popoverForeground} />
              </TouchableOpacity>
            )}
          </View>
          {children}
        </Pressable>
      </Pressable>
    </Modal>
  );
}
