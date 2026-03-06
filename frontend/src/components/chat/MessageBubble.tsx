import React, { useMemo } from 'react';
import { View, Text, TouchableOpacity, ScrollView } from 'react-native';
import { Image } from 'expo-image';
import { Bookmark, Sparkles } from 'lucide-react-native';
import { useTheme } from '../../theme/ThemeContext';
import type { Message } from '../../services/api/types';

interface OutfitItemData {
  item_id: string;
  display_name: string;
  category?: string;
  color?: string;
  image?: string; // base64
}

interface MessageBubbleProps {
  message: Message;
  onSuggestionPress?: (label: string) => void;
  onActionPress?: (action: { type: string; label: string; payload: any }) => void;
  onOutfitAction?: (action: 'save' | 'visualize', items: OutfitItemData[]) => void;
  outfitSaveState?: 'idle' | 'saving' | 'saved';
  isVisualizingOutfit?: boolean;
}

export function MessageBubble({ message, onSuggestionPress, onActionPress, onOutfitAction, outfitSaveState = 'idle', isVisualizingOutfit = false }: MessageBubbleProps) {
  const { colors } = useTheme();
  const isUser = message.role === 'user';

  // Parse outfit attachment for inline display
  const outfitItems: OutfitItemData[] = useMemo(() => {
    if (isUser || !message.attachments) return [];
    const outfitAttachment = message.attachments.find(
      a => a.type === 'outfit' && typeof a.data === 'string',
    );
    if (!outfitAttachment?.data) return [];
    try {
      const payload = JSON.parse(outfitAttachment.data);
      const items = Array.isArray(payload?.items) ? payload.items : [];
      return items.filter((it: any) => it.item_id);
    } catch {
      return [];
    }
  }, [isUser, message.attachments]);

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
        maxWidth: '85%',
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

        {/* Inline outfit card */}
        {outfitItems.length > 0 && (
          <View style={{ marginTop: message.content ? 12 : 0 }}>
            <ScrollView
              horizontal
              showsHorizontalScrollIndicator={false}
              contentContainerStyle={{ gap: 8 }}
            >
              {outfitItems.map((item, index) => (
                <View
                  key={`${item.item_id}-${index}`}
                  style={{
                    width: 80,
                    alignItems: 'center',
                  }}
                >
                  <View
                    style={{
                      width: 80,
                      height: 100,
                      borderRadius: 10,
                      backgroundColor: colors.muted,
                      overflow: 'hidden',
                      marginBottom: 4,
                    }}
                  >
                    {item.image ? (
                      <Image
                        source={{ uri: `data:image/jpeg;base64,${item.image}` }}
                        style={{ width: '100%', height: '100%' }}
                        contentFit="cover"
                      />
                    ) : (
                      <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center', padding: 4 }}>
                        <Text style={{ color: colors.mutedForeground, fontSize: 10, textAlign: 'center' }} numberOfLines={2}>
                          {item.display_name}
                        </Text>
                      </View>
                    )}
                  </View>
                  <Text
                    style={{ color: colors.foreground, fontSize: 10, textAlign: 'center' }}
                    numberOfLines={1}
                  >
                    {item.display_name}
                  </Text>
                </View>
              ))}
            </ScrollView>

            {/* Inline action buttons */}
            <View style={{ flexDirection: 'row', gap: 8, marginTop: 10 }}>
              <TouchableOpacity
                onPress={() => onOutfitAction?.('visualize', outfitItems)}
                disabled={isVisualizingOutfit}
                style={{
                  flex: 1,
                  flexDirection: 'row',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 4,
                  backgroundColor: colors.primary,
                  borderRadius: 12,
                  paddingVertical: 8,
                  opacity: isVisualizingOutfit ? 0.6 : 1,
                }}
              >
                <Sparkles size={14} color={colors.primaryForeground} />
                <Text style={{ color: colors.primaryForeground, fontSize: 12, fontWeight: '600' }}>
                  {isVisualizingOutfit ? 'Visualizing...' : 'Visualize'}
                </Text>
              </TouchableOpacity>
              <TouchableOpacity
                onPress={() => onOutfitAction?.('save', outfitItems)}
                disabled={outfitSaveState !== 'idle'}
                style={{
                  flex: 1,
                  flexDirection: 'row',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 4,
                  backgroundColor: outfitSaveState === 'saved' ? colors.muted : colors.card,
                  borderRadius: 12,
                  paddingVertical: 8,
                  borderWidth: outfitSaveState === 'saved' ? 0 : 1,
                  borderColor: colors.border,
                  opacity: outfitSaveState === 'saving' ? 0.6 : 1,
                }}
              >
                <Bookmark size={14} color={outfitSaveState === 'saved' ? colors.primary : colors.foreground} />
                <Text style={{ color: outfitSaveState === 'saved' ? colors.primary : colors.foreground, fontSize: 12, fontWeight: '600' }}>
                  {outfitSaveState === 'saving' ? 'Saving...' : outfitSaveState === 'saved' ? 'Saved' : 'Save'}
                </Text>
              </TouchableOpacity>
            </View>
          </View>
        )}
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

      {/* Action buttons (assistant only) — skip outfit_preview since it's inline */}
      {!isUser && message.actions && message.actions.filter(a => a.type !== 'outfit_preview').length > 0 && (
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', marginTop: 8, maxWidth: '80%', gap: 8 }}>
          {message.actions.filter(a => a.type !== 'outfit_preview').map((action, idx) => (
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
