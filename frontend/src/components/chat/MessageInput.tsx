import { AppTextInput as TextInput } from "../ui/AppText";
import React from "react";
import { View, TouchableOpacity } from "react-native";
import { Image } from "expo-image";
import { Send, ImagePlus, X } from "lucide-react-native";
import { useTheme } from "../../theme/ThemeContext";

interface Attachment {
  uri: string;
  base64: string;
}

interface MessageInputProps {
  value: string;
  onChangeText: (text: string) => void;
  onSend: () => void;
  onAttach: () => void;
  attachment: Attachment | null;
  onRemoveAttachment: () => void;
  isSending: boolean;
  bottomInset?: number;
  onFocusInput?: () => void;
}

export function MessageInput({
  value,
  onChangeText,
  onSend,
  onAttach,
  attachment,
  onRemoveAttachment,
  isSending,
  bottomInset = 0,
  onFocusInput,
}: MessageInputProps) {
  const { colors, colorScheme } = useTheme();
  const canSend = (value.trim().length > 0 || attachment) && !isSending;

  return (
    <View
      style={{
        borderTopWidth: 1,
        borderTopColor: colors.border,
        backgroundColor: colors.background,
        paddingHorizontal: 12,
        paddingVertical: 8,
        paddingBottom: 8 + bottomInset,
      }}
    >
      {/* Attachment preview */}
      {attachment && (
        <View style={{ flexDirection: "row", alignItems: "center", marginBottom: 8 }}>
          <Image
            source={{ uri: attachment.uri }}
            style={{ width: 60, height: 60, borderRadius: 8 }}
            contentFit="cover"
          />
          <TouchableOpacity
            onPress={onRemoveAttachment}
            style={{
              backgroundColor: colors.muted,
              borderRadius: 12,
              padding: 4,
              marginLeft: -12,
              marginTop: -12,
            }}
          >
            <X size={14} color={colors.foreground} />
          </TouchableOpacity>
        </View>
      )}

      {/* Input row */}
      <View
        style={{
          flexDirection: "row",
          alignItems: "flex-end",
          gap: 8,
        }}
      >
        {/* Attach button */}
        <TouchableOpacity onPress={onAttach} style={{ paddingBottom: 6 }}>
          <ImagePlus size={22} color={colors.mutedForeground} />
        </TouchableOpacity>

        {/* Text input */}
        <TextInput
          value={value}
          onChangeText={onChangeText}
          onFocus={onFocusInput}
          placeholder="Message Eura..."
          placeholderTextColor={colors.mutedForeground}
          // Match iOS's keyboard host surface to Eura's explicit in-app theme. Without this,
          // the system can keep a light backdrop behind a dark rounded keyboard, producing white
          // corner wedges even when every React view underneath is correctly themed.
          keyboardAppearance={colorScheme}
          multiline
          maxLength={2000}
          style={{
            flex: 1,
            backgroundColor: colors.input,
            borderRadius: 20,
            paddingHorizontal: 16,
            paddingTop: 10,
            paddingBottom: 10,
            fontSize: 15,
            color: colors.foreground,
            maxHeight: 100,
          }}
        />

        {/* Send button */}
        <TouchableOpacity
          onPress={onSend}
          disabled={!canSend}
          style={{
            backgroundColor: canSend ? colors.primary : colors.muted,
            borderRadius: 18,
            width: 36,
            height: 36,
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          <Send size={18} color={canSend ? colors.primaryForeground : colors.mutedForeground} />
        </TouchableOpacity>
      </View>
    </View>
  );
}
