import React from 'react';
import { View, Text } from 'react-native';
import { AlertCircle } from 'lucide-react-native';

interface GradeBadgeProps {
  tier: 'good' | 'okay' | 'poor' | null;
  label: string | null;
  isGrading: boolean;
}

export function GradeBadge({ tier, label, isGrading }: GradeBadgeProps) {
  // Only show badge for poor quality photos — good/okay need no indicator
  if (isGrading || tier !== 'poor') return null;

  return (
    <>
      <View
        style={{
          position: 'absolute',
          top: 4,
          right: 4,
          width: 20,
          height: 20,
          borderRadius: 10,
          backgroundColor: '#EF4444',
          alignItems: 'center',
          justifyContent: 'center',
        }}
      >
        <AlertCircle size={12} color="#FFFFFF" />
      </View>
      {label && (
        <View
          style={{
            position: 'absolute',
            bottom: -18,
            left: 0,
            right: 0,
            alignItems: 'center',
          }}
        >
          <Text
            style={{
              fontSize: 10,
              color: '#EF4444',
              fontWeight: '500',
            }}
            numberOfLines={1}
          >
            {label}
          </Text>
        </View>
      )}
    </>
  );
}
