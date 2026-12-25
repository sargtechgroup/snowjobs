import Ionicons from "@react-native-vector-icons/ionicons";
import { Image } from "expo-image";
import { LinearGradient } from "expo-linear-gradient";
import React from "react";
import { Text, View } from "react-native";
import Animated, { FadeInDown } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { useAuth } from "@/src/auth";
import { Button } from "@/src/components/ui";
import { font, radius, space } from "@/src/fonts";
import { makeStyles, useTheme } from "@/src/theme";

const HERO = "https://images.unsplash.com/photo-1674049406206-83d38bd15c8a?crop=entropy&cs=srgb&fm=jpg&q=85&w=1200";

export default function Login() {
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const { signIn, error, busy } = useAuth();

  return (
    <View style={styles.root} testID="login-screen">
      <Image source={{ uri: HERO }} style={styles.hero} contentFit="cover" transition={300} />
      <LinearGradient colors={["transparent", colors.surfaceInverse]} style={styles.scrim} />
      <View style={[styles.top, { paddingTop: insets.top + space.xl }]}>
        <View style={styles.logo}>
          <Ionicons name="leaf" size={22} color={colors.onBrandPrimary} />
        </View>
        <Text style={styles.brand}>YardHero</Text>
      </View>
      <Animated.View entering={FadeInDown.duration(500)} style={[styles.bottom, { paddingBottom: insets.bottom + space.xl }]}>
        <Text style={styles.headline}>Snow, lawn & yard work.{"\n"}Done, proven, paid.</Text>
        <Text style={styles.sub}>
          Post a job with an instant estimate, or pick up gigs as an independent contractor. Before & after photos on every job.
        </Text>
        {error ? (
          <Text style={styles.error} testID="login-error-text">{error}</Text>
        ) : null}
        <Button testID="login-client-button" title="Continue as Client" icon="home" onPress={() => signIn("customer")} loading={busy} />
        <Button testID="login-contractor-button" title="Continue as Contractor" icon="construct" variant="secondary" onPress={() => signIn("contractor")} disabled={busy} />
        <Text style={styles.note}>Sign in with Google · one account can do both</Text>
      </Animated.View>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  root: { flex: 1, backgroundColor: c.surfaceInverse },
  hero: { ...({ position: "absolute", top: 0, left: 0, right: 0, bottom: 0 } as const) },
  scrim: { position: "absolute", left: 0, right: 0, bottom: 0, height: "65%" },
  top: { flexDirection: "row", alignItems: "center", gap: space.sm, paddingHorizontal: space.xl },
  logo: { width: 40, height: 40, borderRadius: radius.md, backgroundColor: c.brandPrimary, alignItems: "center", justifyContent: "center" },
  brand: { fontFamily: font.extrabold, fontSize: 22, color: c.onSurfaceInverse },
  bottom: { marginTop: "auto", paddingHorizontal: space.xl, gap: space.lg },
  headline: { fontFamily: font.extrabold, fontSize: 32, lineHeight: 38, color: c.onSurfaceInverse },
  sub: { fontFamily: font.regular, fontSize: 15, lineHeight: 22, color: c.onSurfaceInverse, opacity: 0.85 },
  note: { fontFamily: font.medium, fontSize: 12, color: c.onSurfaceInverse, opacity: 0.75, textAlign: "center" },
  error: { fontFamily: font.semibold, color: c.onError, backgroundColor: c.error, padding: space.md, borderRadius: radius.md, overflow: "hidden" },
}));
