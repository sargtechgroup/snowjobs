import { QueryClientProvider } from "@tanstack/react-query";
import { useFonts } from "expo-font";
import { Stack, useRouter, useSegments } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { useEffect } from "react";
import { ActivityIndicator, LogBox, StyleSheet, View } from "react-native";
import { GestureHandlerRootView } from "react-native-gesture-handler";
import { KeyboardProvider } from "react-native-keyboard-controller";

import { AuthProvider, useAuth } from "@/src/auth";
import { ErrorBoundary } from "@/src/components/error-boundary";
import { ToastProvider } from "@/src/components/ui";
import { fontAssets } from "@/src/fonts";
import { queryClient } from "@/src/query-client";
import { initializeRevenueCat, SubscriptionProvider } from "@/src/revenuecat";
import { WELCOME_SEEN_KEY } from "@/src/company";
import { storage } from "@/src/utils/storage";
import { useTheme } from "@/src/theme";

// Disable logbox errors etc so that users can see the app
// and agent works as expected.
LogBox.ignoreAllLogs(true);

try {
  initializeRevenueCat();
} catch (err) {
  console.warn("RevenueCat unavailable:", err);
}

function Gate() {
  const { user, wantRole } = useAuth();
  const segments = useSegments();
  const router = useRouter();
  const { colors } = useTheme();

  useEffect(() => {
    if (user === undefined) return;
    const first = segments[0] as string | undefined;
    if (user === null) {
      if (first === "login" || first === "welcome" || first === "terms") return;
      // first visit on this phone: show the short intro before sign-in
      storage.getItem(WELCOME_SEEN_KEY, false).then((seen) => router.replace(seen ? "/login" : "/welcome"));
    } else if (!user.role || wantRole) {
      if (first !== "role" && first !== "terms") router.replace("/role");
    } else if (!first || first === "login" || first === "welcome" || first === "role") {
      router.replace(user.role === "contractor" ? "/find" : "/jobs");
    }
  }, [user, wantRole, segments, router]);

  if (user === undefined) {
    return (
      <View style={[styles.root, { alignItems: "center", justifyContent: "center", backgroundColor: colors.brandPrimary }]} testID="app-loading">
        <ActivityIndicator color={colors.onBrandPrimary} size="large" />
      </View>
    );
  }
  return (
    <Stack screenOptions={{ headerShown: false, contentStyle: { backgroundColor: colors.surface } }}>
      <Stack.Screen name="job/[id]" options={{ animation: "slide_from_right" }} />
    </Stack>
  );
}

export default function RootLayout() {
  const [loaded] = useFonts(fontAssets);
  // One app level ErrorBoundary; a render crash shows a reload screen
  // instead of a blank app. GestureHandlerRootView must wrap the whole tree
  // or any gesture/swipe/drawer screen crashes in Expo Go.
  return (
    <GestureHandlerRootView style={styles.root}>
      <ErrorBoundary>
        <QueryClientProvider client={queryClient}>
          <KeyboardProvider>
            <ToastProvider>
              <AuthProvider>
                <StatusBar style="dark" />
                <SubscriptionProvider>{loaded ? <Gate /> : <View style={styles.root} />}</SubscriptionProvider>
              </AuthProvider>
            </ToastProvider>
          </KeyboardProvider>
        </QueryClientProvider>
      </ErrorBoundary>
    </GestureHandlerRootView>
  );
}

const styles = StyleSheet.create({
  root: {
    flex: 1,
  },
});
