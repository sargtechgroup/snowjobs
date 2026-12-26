import React from "react";
import { View } from "react-native";
import { WebView } from "react-native-webview";

import { mapHtml, Pin, SurgeZone } from "@/src/components/mapHtml";
import { radius } from "@/src/fonts";
import { useTheme } from "@/src/theme";

export function JobsMap({ pins, zones = [], onSelect, height = 240, fullScreen = false }: { pins: Pin[]; zones?: SurgeZone[]; onSelect: (id: string) => void; height?: number; fullScreen?: boolean }) {
  const { colors } = useTheme();
  return (
    <View
      testID="jobs-map"
      style={
        fullScreen
          ? { flex: 1, overflow: "hidden" }
          : { height, borderRadius: radius.lg, overflow: "hidden", borderWidth: 1, borderColor: colors.border }
      }
    >
      <WebView
        originWhitelist={["*"]}
        source={{ html: mapHtml(pins, zones) }}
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
