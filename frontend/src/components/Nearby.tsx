import Ionicons from "@react-native-vector-icons/ionicons";
import * as Location from "expo-location";
import React, { useCallback, useEffect, useState } from "react";
import { Linking, Platform, Pressable, Text, View } from "react-native";

import { font, radius, space } from "@/src/fonts";
import { makeStyles, useTheme } from "@/src/theme";

export type Coords = { lat: number; lng: number };

export function milesBetween(a: Coords, b: Coords): number {
  const rad = (d: number) => (d * Math.PI) / 180;
  const h = Math.sin(rad(b.lat - a.lat) / 2) ** 2 + Math.cos(rad(a.lat)) * Math.cos(rad(b.lat)) * Math.sin(rad(b.lng - a.lng) / 2) ** 2;
  return 3958.8 * 2 * Math.asin(Math.sqrt(h));
}

// "Nearest first" row: explains why location is wanted, asks only when tapped, and never blocks the list.
export function NearbyToggle({ coords, onCoords }: { coords: Coords | null; onCoords: (c: Coords | null) => void }) {
  const styles = useStyles();
  const { colors } = useTheme();
  const [state, setState] = useState<"idle" | "loading" | "blocked" | "failed">("idle");

  const locate = useCallback(async () => {
    setState("loading");
    try {
      const pos = (await Location.getLastKnownPositionAsync()) ?? (await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced }));
      onCoords({ lat: pos.coords.latitude, lng: pos.coords.longitude });
      setState("idle");
    } catch {
      setState("failed");
    }
  }, [onCoords]);

  // Already allowed earlier: sort by distance right away, without asking again.
  useEffect(() => {
    Location.getForegroundPermissionsAsync().then((p) => { if (p.granted) locate(); }).catch(() => {});
  }, [locate]);

  const enable = async () => {
    let p = await Location.getForegroundPermissionsAsync();
    if (!p.granted && p.canAskAgain) p = await Location.requestForegroundPermissionsAsync();
    if (!p.granted) return setState("blocked");
    locate();
  };

  if (coords) {
    return (
      <View style={styles.row} testID="nearby-on">
        <Ionicons name="navigate" size={18} color={colors.brandPrimary} />
        <Text style={styles.text}>Showing the closest gigs first</Text>
        <Pressable testID="nearby-off-button" onPress={() => onCoords(null)} hitSlop={10}><Text style={styles.link}>Turn off</Text></Pressable>
      </View>
    );
  }
  if (state === "blocked") {
    return (
      <View style={styles.row} testID="nearby-blocked">
        <Ionicons name="lock-closed" size={18} color={colors.error} />
        <Text style={styles.text}>Location is off, so gigs are shown newest first.</Text>
        {Platform.OS !== "web" ? <Pressable testID="nearby-settings-button" onPress={() => Linking.openSettings()} hitSlop={10}><Text style={styles.link}>Open Settings</Text></Pressable> : null}
      </View>
    );
  }
  return (
    <Pressable style={styles.row} onPress={enable} disabled={state === "loading"} testID="nearby-enable-button">
      <Ionicons name="navigate-outline" size={18} color={colors.brandPrimary} />
      <Text style={styles.text}>
        {state === "loading" ? "Finding your location…" : state === "failed" ? "Couldn't get your location. Tap to try again." : "Use your location to see the closest gigs first and how far each one is."}
      </Text>
      {state !== "loading" ? <Text style={styles.link}>Nearest first</Text> : null}
    </Pressable>
  );
}

const useStyles = makeStyles((c) => ({
  row: { flexDirection: "row", alignItems: "center", gap: space.sm, minHeight: 48, paddingHorizontal: space.md, paddingVertical: space.sm, borderRadius: radius.md, backgroundColor: c.brandTertiary },
  text: { flex: 1, fontFamily: font.medium, fontSize: 13, lineHeight: 18, color: c.onSurface },
  link: { fontFamily: font.bold, fontSize: 13, color: c.brandPrimary },
}));
