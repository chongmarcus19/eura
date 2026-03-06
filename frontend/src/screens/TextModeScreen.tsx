import React, { useState, useEffect, useRef, useCallback } from 'react';
import { View, FlatList, KeyboardAvoidingView, Platform, Text, TouchableOpacity, Keyboard } from 'react-native';
import * as ImagePicker from 'expo-image-picker';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useTheme } from '../theme/ThemeContext';
import { useSidebar } from '../navigation/RootNavigator';
import { useConversation } from '../hooks/useConversation';
import { ChatHeader } from '../components/chat/ChatHeader';
import { MessageBubble } from '../components/chat/MessageBubble';
import { MessageInput } from '../components/chat/MessageInput';
import { TypingIndicator } from '../components/chat/TypingIndicator';
import type { Message, MessageAttachment } from '../services/api/types';

export function TextModeScreen() {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const { setActiveScreen } = useSidebar();
  const {
    messages,
    isLoading,
    isSending,
    error,
    startNewConversation,
    sendMessage,
    setError,
    clearError,
  } = useConversation();

  const [inputText, setInputText] = useState('');
  const [attachment, setAttachment] = useState<{ uri: string; base64: string } | null>(null);
  const flatListRef = useRef<FlatList>(null);
  const scrollToBottom = useCallback((animated = true) => {
    requestAnimationFrame(() => {
      flatListRef.current?.scrollToEnd({ animated });
    });
  }, []);

  useEffect(() => {
    setActiveScreen('TextMode');
    startNewConversation();
  }, []);

  // Scroll to bottom on new messages
  useEffect(() => {
    if (messages.length > 0) {
      setTimeout(() => scrollToBottom(true), 100);
    }
  }, [messages.length, scrollToBottom]);

  useEffect(() => {
    const showSub = Keyboard.addListener('keyboardDidShow', () => {
      setTimeout(() => scrollToBottom(false), 50);
    });
    return () => showSub.remove();
  }, [scrollToBottom]);

  const handleSend = useCallback(async () => {
    const text = inputText.trim();
    if (!text && !attachment) return;

    const attachments: MessageAttachment[] | undefined = attachment
      ? [{ type: 'image', data: attachment.base64 }]
      : undefined;

    setInputText('');
    setAttachment(null);
    await sendMessage(text || 'Check out this image', attachments);
  }, [inputText, attachment, sendMessage]);

  const handleAttach = useCallback(async () => {
    try {
      const result = await ImagePicker.launchImageLibraryAsync({
        mediaTypes: ['images'],
        base64: true,
        quality: 0.8,
      });
      if (result.canceled) return;
      const asset = result.assets?.[0];
      if (!asset?.base64) {
        setError('Selected image could not be processed. Try another photo.');
        return;
      }
      setAttachment({ uri: asset.uri, base64: asset.base64 });
    } catch {
      setError('Could not open photo library — check permissions');
    }
  }, [setError]);

  const handleSuggestionPress = useCallback(async (label: string) => {
    if (isSending) return;
    await sendMessage(label);
  }, [sendMessage, isSending]);

  const handleActionPress = useCallback(async (action: { type: string; label: string; payload: any }) => {
    if (isSending) return;
    if (action.type === 'outfit_preview') return; // Handled inline
    await sendMessage(action.label);
  }, [sendMessage, isSending]);

  const renderMessage = useCallback(({ item }: { item: Message }) => (
    <MessageBubble
      message={item}
      onSuggestionPress={handleSuggestionPress}
      onActionPress={handleActionPress}
    />
  ), [handleSuggestionPress, handleActionPress]);

  const keyExtractor = useCallback((item: Message) => item.id, []);

  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <ChatHeader onNewConversation={startNewConversation} />

      {/* Error banner */}
      {error && (
        <TouchableOpacity
          onPress={clearError}
          style={{
            backgroundColor: colors.destructive,
            paddingHorizontal: 16,
            paddingVertical: 10,
          }}
        >
          <Text style={{ color: '#fff', fontSize: 13 }}>
            {error} — tap to dismiss
          </Text>
        </TouchableOpacity>
      )}

      <KeyboardAvoidingView
        style={{ flex: 1, backgroundColor: colors.background }}
        behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
        keyboardVerticalOffset={Platform.OS === 'ios' ? 72 : 0}
      >
        {/* Messages */}
        <FlatList
          ref={flatListRef}
          data={messages}
          renderItem={renderMessage}
          keyExtractor={keyExtractor}
          contentContainerStyle={{ paddingTop: 12, paddingBottom: 128 }}
          style={{ backgroundColor: colors.background }}
          keyboardShouldPersistTaps="handled"
          showsVerticalScrollIndicator={false}
          ListEmptyComponent={
            isLoading ? (
              <View style={{ alignItems: 'center', paddingTop: 40 }}>
                <Text style={{ color: colors.mutedForeground, fontSize: 14 }}>
                  Starting conversation...
                </Text>
              </View>
            ) : null
          }
          ListFooterComponent={isSending ? <TypingIndicator /> : null}
          onContentSizeChange={() => {
            scrollToBottom(false);
          }}
        />

        {/* Input */}
        <MessageInput
          value={inputText}
          onChangeText={setInputText}
          onSend={handleSend}
          onAttach={handleAttach}
          attachment={attachment}
          onRemoveAttachment={() => setAttachment(null)}
          isSending={isSending}
          bottomInset={insets.bottom}
          onFocusInput={() => scrollToBottom(false)}
        />
      </KeyboardAvoidingView>
    </View>
  );
}
