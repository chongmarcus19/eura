import React from 'react';
import { TextInput, View, Text, TextInputProps } from 'react-native';
import { cn } from '../../utils/cn';

interface InputProps extends TextInputProps {
  label?: string;
  error?: string;
  containerClassName?: string;
}

export function Input({
  label,
  error,
  containerClassName,
  className,
  ...props
}: InputProps) {
  return (
    <View className={cn('gap-2', containerClassName)}>
      {label && (
        <Text className="text-base font-medium text-charcoal dark:text-off-white">
          {label}
        </Text>
      )}
      <TextInput
        {...props}
        placeholderTextColor="rgba(28, 28, 32, 0.5)"
        className={cn(
          'h-12 px-4 rounded-xl',
          'bg-soft-stone dark:bg-slate-gray',
          'text-charcoal dark:text-off-white',
          'border border-transparent',
          'focus:border-periwinkle',
          error && 'border-[#d4183d]',
          className
        )}
      />
      {error && (
        <Text className="text-sm text-[#d4183d]">{error}</Text>
      )}
    </View>
  );
}
