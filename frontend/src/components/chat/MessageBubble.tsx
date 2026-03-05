import React from 'react';
import { View, Text, TouchableOpacity, ScrollView } from 'react-native';
import { Image } from 'expo-image';
import { useTheme } from '../../theme/ThemeContext';
import type { Message } from '../../services/api/types';

interface MessageBubbleProps {
  message: Message;
  onSuggestionPress?: (label: string) => void;
  onActionPress?: (action: { type: string; label: string; payload: any }) => void;
}

export function MessageBubble({ message, onSuggestionPress, onActionPress }: MessageBubbleProps) {
  const { colors } = useTheme();
  const isUser = message.role === 'user';

  return (
    <View style={{
      alignItems: isUser ? 'flex-end' : 'flex-start',
      marginVertical: 4,
      marginHorizontal: 16,
    }}>
      {/* Message bubble */}
      <View style={{
        backgroundColor: isUser ? colors.primary : colors.secondary,
        borderRadius: 18,
        borderBottomRightRadius: isUser ? 4 : 18,
        borderBottomLeftRadius: isUser ? 18 : 4,
        paddingHorizontal: 14,
        paddingVertical: 10,
        maxWidth: '80%',
      }}>
        {/* Text content */}
        {message.content ? (
          <Text style={{
            color: isUser ? colors.primaryForeground : colors.foreground,
            fontSize: 15,
            lineHeight: 21,
          }}>
            {message.content}
          </Text>
        ) : null}

        {/* Image attachments */}
        {message.attachments
          ?.filter(a => a.type === 'image' && typeof a.data === 'string' && a.data.length > 0)
          .map((attachment, idx) => (
            <Image
              key={idx}
              source={{ uri: attachment.data.startsWith('data:') ? attachment.data : `data:image/jpeg;base64,${attachment.data}` }}
              style={{
                width: 200,
                height: 200,
                borderRadius: 12,
                marginTop: message.content ? 8 : 0,
              }}
              contentFit="cover"
            />
          ))}
      </View>

      {/* Suggestion chips (assistant only) */}
      {!isUser && message.suggestions && message.suggestions.length > 0 && (
        <ScrollView
          horizontal
          showsHorizontalScrollIndicator={false}
          style={{ marginTop: 8, maxWidth: '80%' }}
        >
          {message.suggestions.map((suggestion, idx) => (
            <TouchableOpacity
              key={idx}
              onPress={() => onSuggestionPress?.(suggestion.label)}
              style={{
                borderWidth: 1,
                borderColor: colors.primary,
                borderRadius: 16,
                paddingHorizontal: 12,
                paddingVertical: 6,
                marginRight: 8,
              }}
            >
              <Text style={{ color: colors.primary, fontSize: 13 }}>
                {suggestion.label}
              </Text>
            </TouchableOpacity>
          ))}
        </ScrollView>
      )}

      {/* Action buttons (assistant only) */}
      {!isUser && message.actions && message.actions.length > 0 && (
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', marginTop: 8, maxWidth: '80%', gap: 8 }}>
          {message.actions.map((action, idx) => (
            <TouchableOpacity
              key={idx}
              onPress={() => onActionPress?.(action)}
              style={{
                backgroundColor: colors.primary,
                borderRadius: 16,
                paddingHorizontal: 14,
                paddingVertical: 8,
              }}
            >
              <Text style={{ color: colors.primaryForeground, fontSize: 13, fontWeight: '500' }}>
                {action.label}
              </Text>
            </TouchableOpacity>
          ))}
        </View>
      )}
    </View>
  );
}
