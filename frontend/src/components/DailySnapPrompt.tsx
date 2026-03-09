import React, { useState, useEffect, useRef } from 'react';
import { Text, TouchableOpacity } from 'react-native';
import Animated, { FadeIn, FadeOut, SlideInUp, SlideOutUp } from 'react-native-reanimated';
import { Camera, Flame } from 'lucide-react-native';
import { useTheme } from '../theme/ThemeContext';
import { getDailySnapStatus } from '../services/api/dailySnap.service';

const AUTO_DISMISS_MS = 5000;

interface DailySnapPillProps {
  onPress: () => void;
  onStatusLoaded?: (canSnap: boolean, streak: number) => void;
}

export function DailySnapPill({ onPress, onStatusLoaded }: DailySnapPillProps) {
  const { colors } = useTheme();
  const [visible, setVisible] = useState(false);
  const [streak, setStreak] = useState(0);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    checkStatus();
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, []);

  async function checkStatus() {
    try {
      const status = await getDailySnapStatus();
      setStreak(status.streak);
      onStatusLoaded?.(status.canSnap, status.streak);

      if (!status.canSnap) return;

      setVisible(true);

      // Auto-dismiss after 5 seconds
      timerRef.current = setTimeout(() => {
        setVisible(false);
      }, AUTO_DISMISS_MS);
    } catch {
      // Silently fail
    }
  }

  function handlePress() {
    if (timerRef.current) clearTimeout(timerRef.current);
    setVisible(false);
    onPress();
  }

  if (!visible) return null;

  return (
    <Animated.View
      entering={SlideInUp.duration(300).springify().damping(18)}
      exiting={SlideOutUp.duration(200)}
      style={{
        position: 'absolute',
        top: 115,
        alignSelf: 'center',
        zIndex: 9998,
      }}
    >
      <TouchableOpacity
        onPress={handlePress}
        activeOpacity={0.8}
        style={{
          flexDirection: 'row',
          alignItems: 'center',
          backgroundColor: 'rgba(13, 13, 15, 0.75)',
          paddingHorizontal: 16,
          paddingVertical: 10,
          borderRadius: 24,
          gap: 8,
        }}
      >
        <Camera size={16} color="#F7F6F3" />
        <Text style={{ color: '#F7F6F3', fontSize: 14, fontWeight: '500' }}>
          What are you wearing?
        </Text>
        {streak > 0 && (
          <>
            <Text style={{ color: 'rgba(247, 246, 243, 0.3)', fontSize: 14 }}>|</Text>
            <Flame size={14} color={colors.primary} />
            <Text style={{ color: colors.primary, fontSize: 13, fontWeight: '600' }}>
              {streak}
            </Text>
          </>
        )}
      </TouchableOpacity>
    </Animated.View>
  );
}
