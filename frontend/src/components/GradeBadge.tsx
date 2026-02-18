import React from 'react';
import { View, Text, ActivityIndicator } from 'react-native';
import { Check, AlertTriangle, AlertCircle } from 'lucide-react-native';

interface GradeBadgeProps {
  tier: 'good' | 'okay' | 'poor' | null;
  label: string | null;
  isGrading: boolean;
}

export function GradeBadge({ tier, label, isGrading }: GradeBadgeProps) {
  if (isGrading) {
    return (
      <View
        style={{
          position: 'absolute',
          top: 4,
          right: 4,
          width: 20,
          height: 20,
          borderRadius: 10,
          backgroundColor: 'rgba(0, 0, 0, 0.5)',
          alignItems: 'center',
          justifyContent: 'center',
        }}
      >
        <ActivityIndicator size="small" color="#FFFFFF" />
      </View>
    );
  }

  if (tier === null) return null;

  const colors = {
    good: '#22C55E',
    okay: '#F59E0B',
    poor: '#EF4444',
  };

  const bgColor = colors[tier];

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
          backgroundColor: bgColor,
          alignItems: 'center',
          justifyContent: 'center',
        }}
      >
        {tier === 'good' && <Check size={12} color="#FFFFFF" />}
        {tier === 'okay' && <AlertTriangle size={12} color="#FFFFFF" />}
        {tier === 'poor' && <AlertCircle size={12} color="#FFFFFF" />}
      </View>
      {tier === 'poor' && label && (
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
