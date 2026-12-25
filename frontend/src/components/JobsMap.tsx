import React from "react";
import { View } from "react-native";
import { WebView } from "react-native-webview";

import { mapHtml, Pin } from "@/src/components/mapHtml";
import { radius } from "@/src/fonts";
import { useTheme } from "@/src/theme";

export function JobsMap({ pins, onSelect, height = 240 }: { pins: Pin[]; onSelect: (id: string) => void; height?: number }) {
  const { colors } = useTheme();
  return (
    <View testID="jobs-map" style={{ height, borderRadius: radius.lg, overflow: "hidden", borderWidth: 1, borderColor: colors.border }}>
      <WebView
        originWhitelist={["*"]}
        source={{ html: mapHtml(pins) }}
        onMessage={(e) => {
          try {
            const id = JSON.parse(e.nativeEvent.data).job;
            if (id) onSelect(id);
          } catch {}
        }}
      />
    </View>
  );
}
