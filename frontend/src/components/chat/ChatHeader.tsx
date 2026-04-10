import React from "react";
import { View, Text, TouchableOpacity, Alert } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { Menu, RotateCcw } from "lucide-react-native";
import { useTheme } from "../../theme/ThemeContext";
import { useSidebar } from "../../navigation/RootNavigator";
import { MiraOrb } from "../MiraOrb";

interface ChatHeaderProps {
  onNewConversation: () => void;
}

export function ChatHeader({ onNewConversation }: ChatHeaderProps) {
  const { colors } = useTheme();
  const { setSidebarVisible } = useSidebar();
  const confirmNewConversation = () => {
    Alert.alert("Restart chat?", "This will clear your current conversation and start a new one.", [
      { text: "Cancel", style: "cancel" },
      { text: "Restart", style: "destructive", onPress: onNewConversation },
    ]);
  };

  return (
    <SafeAreaView edges={["top"]} style={{ backgroundColor: colors.background }}>
      <View
        style={{
          flexDirection: "row",
          alignItems: "center",
          justifyContent: "space-between",
          paddingHorizontal: 16,
          paddingVertical: 12,
          borderBottomWidth: 1,
          borderBottomColor: colors.border,
        }}
      >
        {/* Menu button */}
        <TouchableOpacity onPress={() => setSidebarVisible(true)}>
          <Menu size={24} color={colors.foreground} />
        </TouchableOpacity>

        {/* Title */}
        <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
          <View style={{ transform: [{ scale: 0.4 }] }}>
            <MiraOrb size="sm" state="idle" />
          </View>
          <Text
            style={{
              fontSize: 17,
              fontWeight: "600",
              color: colors.foreground,
            }}
          >
            Eura
          </Text>
        </View>

        {/* New conversation */}
        <TouchableOpacity onPress={confirmNewConversation}>
          <RotateCcw size={22} color={colors.foreground} />
        </TouchableOpacity>
      </View>
    </SafeAreaView>
  );
}
