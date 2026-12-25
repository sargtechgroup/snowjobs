import React from "react";
import { Pressable, ScrollView, Text } from "react-native";

import { font, radius, space } from "@/src/fonts";
import { useTheme } from "@/src/theme";

export function ChipRow<T extends string>({ items, value, onChange, testPrefix }: { items: { key: T; label: string }[]; value: T; onChange: (k: T) => void; testPrefix: string }) {
  const { colors } = useTheme();
  return (
    <ScrollView
      horizontal
      showsHorizontalScrollIndicator={false}
      style={{ height: 56, flexGrow: 0 }}
      contentContainerStyle={{ gap: space.sm, alignItems: "center" }}
    >
      {items.map((it) => {
        const sel = it.key === value;
        return (
          <Pressable
            key={it.key}
            testID={`${testPrefix}-${it.key || "all"}`}
            onPress={() => onChange(it.key)}
            style={{
              flexShrink: 0,
              height: 36,
              paddingHorizontal: space.lg,
              borderRadius: radius.pill,
              justifyContent: "center",
              borderWidth: 1,
              backgroundColor: sel ? colors.brandPrimary : colors.surfaceSecondary,
              borderColor: sel ? colors.brandPrimary : colors.border,
            }}
          >
            <Text style={{ fontFamily: font.semibold, fontSize: 14, color: sel ? colors.onBrandPrimary : colors.onSurface }}>{it.label}</Text>
          </Pressable>
        );
      })}
    </ScrollView>
  );
}
