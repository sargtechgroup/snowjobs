import { Redirect, useLocalSearchParams } from "expo-router";
import React from "react";
import { ActivityIndicator, Text, View } from "react-native";

import { useAuth } from "@/src/auth";
import { font, space } from "@/src/fonts";
import { useTheme } from "@/src/theme";

export default function AuthCallbackScreen() {
  const { colors } = useTheme();
  const { user, busy } = useAuth();
  const params = useLocalSearchParams<{ session_id?: string }>();

  // Once auth finishes exchanging ?session_id=..., redirect straight into the app
  if (!busy && user !== undefined) {
    return <Redirect href="/" />;
  }

  return (
    <View style={{ flex: 1, alignItems: "center", justifyContent: "center", backgroundColor: colors.surface, gap: space.md, padding: space.xl }}>
      <ActivityIndicator size="large" color={colors.brandPrimary} />
      <Text style={{ fontFamily: font.bold, fontSize: 16, color: colors.onSurface }}>
        {params.session_id ? "Signing you into GroundWorkr…" : "Opening GroundWorkr…"}
      </Text>
    </View>
  );
}
