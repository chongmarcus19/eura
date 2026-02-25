/**
 * CalendarGrid — Reusable month calendar for React Native.
 *
 * Renders a navigable month grid with optional dot indicators for days
 * that have scheduled outfits. Used in the Outfit Lab Calendar tab and
 * in scheduling dialogs (Save & Schedule, Schedule from Saved).
 *
 * Uses date-fns for all date math. Week starts on Monday.
 */

import React, { useMemo } from 'react';
import { View, Text, TouchableOpacity, StyleSheet } from 'react-native';
import {
  startOfMonth,
  endOfMonth,
  startOfWeek,
  endOfWeek,
  eachDayOfInterval,
  isSameMonth,
  isSameDay,
  isToday,
  format,
  addMonths,
  subMonths,
} from 'date-fns';
import { ChevronLeft, ChevronRight } from 'lucide-react-native';
import { useTheme } from '../theme/ThemeContext';

// ---- Types ----

export interface CalendarGridProps {
  /** The month currently displayed. */
  currentMonth: Date;
  /** The user-selected date (highlighted). */
  selectedDate: Date | null;
  /** Called when the user taps a day cell. */
  onSelectDate: (date: Date) => void;
  /** Called when the user navigates to a different month. */
  onMonthChange: (date: Date) => void;
  /** Set of "YYYY-MM-DD" strings that should show a dot indicator. */
  datesWithOutfits?: Set<string>;
  /** Show month navigation arrows. Default true. */
  showNavigation?: boolean;
}

// ---- Constants ----

const WEEK_STARTS_ON = 1; // Monday
const DAY_HEADERS = ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'];

// ---- Component ----

export function CalendarGrid({
  currentMonth,
  selectedDate,
  onSelectDate,
  onMonthChange,
  datesWithOutfits,
  showNavigation = true,
}: CalendarGridProps) {
  const { colors } = useTheme();

  const days = useMemo(() => {
    const monthStart = startOfMonth(currentMonth);
    const monthEnd = endOfMonth(currentMonth);
    const gridStart = startOfWeek(monthStart, { weekStartsOn: WEEK_STARTS_ON });
    const gridEnd = endOfWeek(monthEnd, { weekStartsOn: WEEK_STARTS_ON });
    return eachDayOfInterval({ start: gridStart, end: gridEnd });
  }, [currentMonth.getTime()]);

  return (
    <View>
      {/* Month header with optional navigation */}
      <View style={styles.header}>
        {showNavigation ? (
          <TouchableOpacity
            onPress={() => onMonthChange(subMonths(currentMonth, 1))}
            accessibilityLabel="Previous month"
            hitSlop={{ top: 10, bottom: 10, left: 10, right: 10 }}
          >
            <ChevronLeft size={22} color={colors.foreground} />
          </TouchableOpacity>
        ) : (
          <View style={{ width: 22 }} />
        )}

        <Text style={[styles.monthLabel, { color: colors.foreground }]}>
          {format(currentMonth, 'MMMM yyyy')}
        </Text>

        {showNavigation ? (
          <TouchableOpacity
            onPress={() => onMonthChange(addMonths(currentMonth, 1))}
            accessibilityLabel="Next month"
            hitSlop={{ top: 10, bottom: 10, left: 10, right: 10 }}
          >
            <ChevronRight size={22} color={colors.foreground} />
          </TouchableOpacity>
        ) : (
          <View style={{ width: 22 }} />
        )}
      </View>

      {/* Day-of-week headers */}
      <View style={styles.row}>
        {DAY_HEADERS.map((d) => (
          <View key={d} style={styles.cell}>
            <Text style={[styles.dayHeader, { color: colors.mutedForeground }]}>
              {d}
            </Text>
          </View>
        ))}
      </View>

      {/* Day cells — rendered in rows of 7 */}
      {Array.from({ length: Math.ceil(days.length / 7) }, (_, weekIdx) => (
        <View key={weekIdx} style={styles.row}>
          {days.slice(weekIdx * 7, weekIdx * 7 + 7).map((day) => {
            const inMonth = isSameMonth(day, currentMonth);
            const selected = selectedDate != null && isSameDay(day, selectedDate);
            const today = isToday(day);
            const dateKey = format(day, 'yyyy-MM-dd');
            const hasOutfit = datesWithOutfits?.has(dateKey) ?? false;

            let a11yLabel = format(day, 'EEEE, MMMM d, yyyy');
            if (hasOutfit) a11yLabel += ' - has scheduled outfits';

            return (
              <TouchableOpacity
                key={dateKey}
                style={styles.cell}
                onPress={() => inMonth && onSelectDate(day)}
                disabled={!inMonth}
                accessibilityLabel={a11yLabel}
                accessibilityRole="button"
              >
                <View
                  style={[
                    styles.dayCircle,
                    selected && { backgroundColor: colors.primary },
                    today && !selected && {
                      borderWidth: 1.5,
                      borderColor: colors.primary,
                    },
                  ]}
                >
                  <Text
                    style={[
                      styles.dayText,
                      { color: inMonth ? colors.foreground : colors.mutedForeground },
                      !inMonth && { opacity: 0.35 },
                      selected && { color: colors.primaryForeground },
                    ]}
                  >
                    {format(day, 'd')}
                  </Text>
                </View>

                {/* Dot indicator for days with scheduled outfits */}
                {hasOutfit && (
                  <View
                    style={[
                      styles.dot,
                      { backgroundColor: selected ? colors.primaryForeground : colors.primary },
                    ]}
                  />
                )}
              </TouchableOpacity>
            );
          })}
        </View>
      ))}
    </View>
  );
}

// ---- Styles ----

const styles = StyleSheet.create({
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 4,
    marginBottom: 12,
  },
  monthLabel: {
    fontSize: 16,
    fontWeight: '600',
  },
  row: {
    flexDirection: 'row',
  },
  cell: {
    flex: 1,
    alignItems: 'center',
    paddingVertical: 4,
  },
  dayHeader: {
    fontSize: 12,
    fontWeight: '500',
    marginBottom: 4,
  },
  dayCircle: {
    width: 34,
    height: 34,
    borderRadius: 17,
    alignItems: 'center',
    justifyContent: 'center',
  },
  dayText: {
    fontSize: 14,
    fontWeight: '500',
  },
  dot: {
    width: 6,
    height: 6,
    borderRadius: 3,
    marginTop: 2,
  },
});

