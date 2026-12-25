import Ionicons from "@react-native-vector-icons/ionicons";
import { Image } from "expo-image";
import { useFocusEffect, useRouter } from "expo-router";
import React, { useCallback, useState } from "react";
import { ScrollView, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api, User } from "@/src/api";
import { useAuth } from "@/src/auth";
import { setupCard } from "@/src/card";
import { Header } from "@/src/components/Header";
import { Button, Stars, useToast } from "@/src/components/ui";
import { font, radius, space } from "@/src/fonts";
import { usesNativeTabs } from "@/src/navigation";
import { useSubscription } from "@/src/revenuecat";
import { makeStyles, useTheme } from "@/src/theme";

type Fav = { user_id: string; name: string; rating: number };

export default function Profile() {
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const router = useRouter();
  const toast = useToast();
  const { user, setUser, signOut, setWantRole } = useAuth();
  const [busy, setBusy] = useState<"role" | "card" | null>(null);
  const isPro = user?.role === "contractor";
  const { isSubscribed } = useSubscription();
  const [favs, setFavs] = useState<Fav[]>([]);
  useFocusEffect(useCallback(() => { api<Fav[]>("/favorites").then(setFavs).catch(() => {}); }, []));
  const bottomChrome = usesNativeTabs ? insets.bottom : 0;

  const switchRole = async () => {
    if (!isPro && !user?.contractor_ack) return setWantRole("contractor"); // confirm independent contractor first
    setBusy("role");
    try {
      const u = await api<User>("/users/role", { body: { role: isPro ? "customer" : "contractor" } });
      setUser(u);
      router.replace(u.role === "contractor" ? "/find" : "/jobs");
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(null);
    }
  };

  const changeCard = async () => {
    if (!user) return;
    setBusy("card");
    try {
      setUser(await setupCard(user));
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(null);
    }
  };

  const rows = isPro
    ? [
        ["briefcase-outline", "Independent contractor", "You're self-employed: set your own hours, use your own tools, handle your own taxes & insurance."],
        ["pie-chart-outline", "70% of every job", "The app keeps a 30% commission for payments, support and finding customers."],
        ["camera-outline", "Photo proof", "Before & after photos are required to start and complete every gig."],
      ]
    : [
        ["calculator-outline", "Instant estimates", "Prices are based on area size and conditions like ice or overgrowth."],
        ["camera-outline", "Before & after proof", "Every job includes photos taken by your contractor."],
        ["shield-checkmark-outline", "Vetted contractors", "Every contractor is checked and rated before taking jobs."],
      ];

  return (
    <View style={styles.root} testID="profile-screen">
      <Header title="Profile" />
      <ScrollView contentContainerStyle={{ padding: space.lg, gap: space.lg, paddingBottom: bottomChrome + space.xl }}>
        <View style={styles.card}>
          {user?.picture ? (
            <Image source={{ uri: user.picture }} style={styles.avatar} />
          ) : (
            <View style={[styles.avatar, { alignItems: "center", justifyContent: "center" }]}>
              <Ionicons name="person" size={28} color={colors.brandPrimary} />
            </View>
          )}
          <View style={{ flex: 1 }}>
            <Text style={styles.name} testID="profile-name">{user?.name}</Text>
            <Text style={styles.email}>{user?.email}</Text>
            <View style={styles.role}>
              <Text style={styles.roleText} testID="profile-role">{isPro ? "Contractor" : "Client"}{isSubscribed ? " · Plus" : ""}</Text>
            </View>
          </View>
        </View>

        {isPro ? (
          <View style={styles.row} testID="profile-rating">
            <Ionicons name="star" size={22} color={colors.warning} />
            <View style={{ flex: 1, gap: 4 }}>
              <Text style={styles.rowTitle}>Your rating: {(user?.rating ?? 5).toFixed(1)}</Text>
              <Stars value={user?.rating ?? 5} />
              <Text style={styles.email}>{user?.rating_count ? `From ${user.rating_count} client rating${user.rating_count > 1 ? "s" : ""}` : "Everyone starts at 5.0"}. Higher-rated contractors get offered jobs first.</Text>
            </View>
          </View>
        ) : (
          <View style={styles.row} testID="profile-card">
            <Ionicons name="card-outline" size={22} color={colors.brandPrimary} />
            <View style={{ flex: 1, gap: space.sm }}>
              <Text style={styles.rowTitle}>{user?.card ? `${user.card.brand.toUpperCase()} •••• ${user.card.last4}` : user?.has_card ? "Sample test card" : "No payment method yet"}</Text>
              <Text style={styles.email}>Your card is charged when a contractor accepts your job.</Text>
              <Button testID="profile-card-button" title={user?.card ? "Change card" : "Add card"} variant="ghost" onPress={changeCard} loading={busy === "card"} />
            </View>
          </View>
        )}

        {!isPro && favs.length ? (
          <View style={[styles.row, { flexDirection: "column" }]} testID="profile-favorites">
            <Text style={styles.rowTitle}>Favourite contractors</Text>
            <Text style={styles.email}>Your new jobs are offered to them first for 24 hours.</Text>
            {favs.map((f) => (
              <View key={f.user_id} style={{ flexDirection: "row", alignItems: "center", gap: space.sm }}>
                <Ionicons name="heart" size={18} color={colors.error} />
                <Text style={[styles.rowTitle, { flex: 1 }]} numberOfLines={1}>{f.name} · ★ {f.rating.toFixed(1)}</Text>
                <Button testID={`favorite-remove-${f.user_id}`} title="Remove" variant="ghost" style={{ minHeight: 44 }} onPress={() => api<Fav[]>("/favorites", { body: { contractor_id: f.user_id, favorite: false } }).then(setFavs).catch((e) => toast(e.message, "error"))} />
              </View>
            ))}
          </View>
        ) : null}

        {rows.map(([icon, title, body]) => (
          <View key={title} style={styles.row}>
            <Ionicons name={icon as any} size={22} color={colors.brandPrimary} />
            <View style={{ flex: 1, gap: 2 }}>
              <Text style={styles.rowTitle}>{title}</Text>
              <Text style={styles.email}>{body}</Text>
            </View>
          </View>
        ))}

        <View style={styles.row} testID="profile-membership">
          <Ionicons name="ribbon" size={22} color={isSubscribed ? colors.success : colors.brandPrimary} />
          <View style={{ flex: 1, gap: space.sm }}>
            <Text style={styles.rowTitle}>{isSubscribed ? "YardHero Plus member" : "YardHero Plus"}</Text>
            <Text style={styles.email}>{isPro ? "See new gigs 30 minutes before everyone else." : "Automatic weekly and after-snowfall booking."}</Text>
            <Button testID="profile-membership-button" title={isSubscribed ? "View membership" : "See plans"} variant={isSubscribed ? "ghost" : "primary"} onPress={() => router.push("/paywall")} />
          </View>
        </View>

        {user?.is_owner ? (
          <Button testID="office-dashboard-button" title="Office dashboard" icon="grid-outline" onPress={() => router.push("/owner")} />
        ) : null}
        <Button testID="switch-role-button" title={isPro ? "Switch to Client" : "Switch to Contractor"} icon="swap-horizontal" variant="secondary" onPress={switchRole} loading={busy === "role"} />
        <Button testID="sign-out-button" title="Sign out" icon="log-out-outline" variant="ghost" onPress={signOut} />
      </ScrollView>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  root: { flex: 1, backgroundColor: c.surface },
  card: { flexDirection: "row", gap: space.lg, alignItems: "center", backgroundColor: c.surfaceSecondary, padding: space.lg, borderRadius: radius.lg, borderWidth: 1, borderColor: c.border },
  avatar: { width: 64, height: 64, borderRadius: 32, backgroundColor: c.brandTertiary },
  name: { fontFamily: font.bold, fontSize: 18, color: c.onSurface },
  email: { fontFamily: font.regular, fontSize: 13, color: c.muted, lineHeight: 18 },
  role: { alignSelf: "flex-start", marginTop: space.sm, backgroundColor: c.brandTertiary, borderRadius: radius.pill, paddingHorizontal: space.md, paddingVertical: 4 },
  roleText: { fontFamily: font.semibold, fontSize: 12, color: c.onBrandTertiary },
  row: { flexDirection: "row", gap: space.md, padding: space.lg, backgroundColor: c.surfaceSecondary, borderRadius: radius.md, borderWidth: 1, borderColor: c.border },
  rowTitle: { fontFamily: font.bold, fontSize: 15, color: c.onSurface },
}));
