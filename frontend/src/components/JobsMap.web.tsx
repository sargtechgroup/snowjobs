import React, { useEffect } from "react";
import { View } from "react-native";

import { mapHtml, Pin, SurgeZone, WorkRadius } from "@/src/components/mapHtml";
import { radius } from "@/src/fonts";
import { useTheme } from "@/src/theme";

export function JobsMap({ pins, zones = [], workRadius = null, onSelect, height = 240, fullScreen = false }: { pins: Pin[]; zones?: SurgeZone[]; workRadius?: WorkRadius | null; onSelect: (id: string) => void; height?: number; fullScreen?: boolean }) {
  const { colors } = useTheme();
  useEffect(() => {
    const onMsg = (e: MessageEvent) => {
      try {
        const id = JSON.parse(e.data).job;
        if (id) onSelect(id);
      } catch {}
    };
    window.addEventListener("message", onMsg);
    return () => window.removeEventListener("message", onMsg);
  }, [onSelect]);
  return (
    <View
      testID="jobs-map"
      style={
        fullScreen
          ? { flex: 1, overflow: "hidden" }
          : { height, borderRadius: radius.lg, overflow: "hidden", borderWidth: 1, borderColor: colors.border }
      }
    >
      {React.createElement("iframe", { srcDoc: mapHtml(pins, zones, workRadius), title: "Jobs map", style: { border: 0, width: "100%", height: "100%" } })}
    </View>
  );
}
