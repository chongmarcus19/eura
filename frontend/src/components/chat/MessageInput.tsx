import { AppTextInput as TextInput } from "../ui/AppText";
import { AppText as Text } from "../ui/AppText";
import React, { useEffect, useState } from "react";
import { View, TouchableOpacity } from "react-native";
import { Image } from "expo-image";
import { Camera, Images, Plus, Send, X } from "lucide-react-native";
import { useTheme } from "../../theme/ThemeContext";

interface Attachment {
  uri: string;
  base64: string;
}

interface MessageInputProps {
  value: string;
  onChangeText: (text: string) => void;
  onSend: () => void;
  onTakePhoto: () => void;
  onChoosePhoto: () => void;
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
  onTakePhoto,
  onChoosePhoto,
  attachment,
  onRemoveAttachment,
  isSending,
  bottomInset = 0,
  onFocusInput,
}: MessageInputProps) {
  const { colors, colorScheme } = useTheme();
  const [attachmentMenuOpen, setAttachmentMenuOpen] = useState(false);
  const canSend = (value.trim().length > 0 || attachment) && !isSending;

  useEffect(() => {
    if (attachment || isSending) setAttachmentMenuOpen(false);
  }, [attachment, isSending]);

  const chooseAttachmentSource = (source: "camera" | "library") => {
    setAttachmentMenuOpen(false);
    if (source === "camera") onTakePhoto();
    else onChoosePhoto();
  };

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
      {attachmentMenuOpen && (
        <View
          style={{
            position: "absolute",
            left: 12,
            bottom: 58 + bottomInset,
            zIndex: 20,
            minWidth: 190,
            padding: 6,
            borderRadius: 18,
            backgroundColor: colors.popover,
            borderWidth: 1,
            borderColor: colors.border,
            shadowColor: "#000",
            shadowOffset: { width: 0, height: 5 },
            shadowOpacity: 0.16,
            shadowRadius: 14,
            elevation: 8,
          }}
          accessibilityRole="menu"
        >
          <TouchableOpacity
            onPress={() => chooseAttachmentSource("camera")}
            style={{
              minHeight: 46,
              paddingHorizontal: 12,
              flexDirection: "row",
              alignItems: "center",
              gap: 10,
              borderRadius: 12,
            }}
            accessibilityRole="menuitem"
            accessibilityLabel="Take photo"
          >
            <Camera size={20} color={colors.foreground} />
            <Text style={{ color: colors.foreground, fontSize: 15, fontWeight: "500" }}>
              Take photo
            </Text>
          </TouchableOpacity>
          <TouchableOpacity
            onPress={() => chooseAttachmentSource("library")}
            style={{
              minHeight: 46,
              paddingHorizontal: 12,
              flexDirection: "row",
              alignItems: "center",
              gap: 10,
              borderRadius: 12,
            }}
            accessibilityRole="menuitem"
            accessibilityLabel="Choose from photos"
          >
            <Images size={20} color={colors.foreground} />
            <Text style={{ color: colors.foreground, fontSize: 15, fontWeight: "500" }}>
              Photo library
            </Text>
          </TouchableOpacity>
        </View>
      )}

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
        <TouchableOpacity
          onPress={() => setAttachmentMenuOpen((open) => !open)}
          disabled={isSending}
          style={{
            width: 36,
            height: 36,
            borderRadius: 18,
            alignItems: "center",
            justifyContent: "center",
            backgroundColor: attachmentMenuOpen ? colors.secondary : "transparent",
            opacity: isSending ? 0.45 : 1,
          }}
          accessibilityRole="button"
          accessibilityLabel="Add attachment"
          accessibilityState={{ expanded: attachmentMenuOpen, disabled: isSending }}
        >
          <Plus size={23} color={colors.foreground} />
        </TouchableOpacity>

        {/* Text input */}
        <TextInput
          value={value}
          onChangeText={onChangeText}
          onFocus={() => {
            setAttachmentMenuOpen(false);
            onFocusInput?.();
          }}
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
