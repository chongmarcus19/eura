import React from 'react';
import { Modal, View, Pressable, Text, ModalProps, TouchableOpacity } from 'react-native';
import { BlurView } from '@react-native-community/blur';
import { X } from 'lucide-react-native';
import { cn } from '../../utils/cn';
import { useTheme } from '../../theme/ThemeContext';

interface DialogProps extends Omit<ModalProps, 'children'> {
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
  const { colorScheme } = useTheme();
  const colors = {
    light: { bg: '#F7F6F3', text: '#0D0D0F', border: '#E6E5E1' },
    dark: { bg: '#1C1C20', text: '#F7F6F3', border: '#444' }
  };
  const currentColors = colorScheme === 'dark' ? colors.dark : colors.light;

  return (
    <Modal
      visible={visible}
      transparent
      animationType="fade"
      onRequestClose={onClose}
      {...props}
    >
      <Pressable
        className="flex-1 items-center justify-center bg-charcoal/60"
        onPress={onClose}
      >
        <Pressable
          className={cn(
            'w-11/12 max-w-lg rounded-3xl p-8',
            'bg-off-white dark:bg-slate-gray',
            'border border-border',
            'shadow-2xl',
            className
          )}
          onPress={(e) => e.stopPropagation()}
        >
          <View className="flex-row items-center justify-between mb-4">
            <View className="flex-1">
              {title && (
                <Text className="text-2xl font-medium text-charcoal dark:text-off-white">
                  {title}
                </Text>
              )}
            </View>
            {showCloseButton && (
              <TouchableOpacity
                onPress={onClose}
                className="ml-2 p-2"
              >
                <X size={24} color={currentColors.text} />
              </TouchableOpacity>
            )}
          </View>
          {children}
        </Pressable>
      </Pressable>
    </Modal>
  );
}
