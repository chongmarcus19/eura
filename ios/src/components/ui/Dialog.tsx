import React from 'react';
import { Modal, View, Pressable, Text, ModalProps } from 'react-native';
import { BlurView } from '@react-native-community/blur';
import { cn } from '../../utils/cn';
import { useTheme } from '../../theme/ThemeContext';

interface DialogProps extends Omit<ModalProps, 'children'> {
  visible: boolean;
  onClose: () => void;
  title?: string;
  children: React.ReactNode;
  className?: string;
}

export function Dialog({
  visible,
  onClose,
  title,
  children,
  className,
  ...props
}: DialogProps) {
  const { colorScheme } = useTheme();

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
          {title && (
            <Text className="text-2xl font-medium text-charcoal dark:text-off-white mb-4">
              {title}
            </Text>
          )}
          {children}
        </Pressable>
      </Pressable>
    </Modal>
  );
}
