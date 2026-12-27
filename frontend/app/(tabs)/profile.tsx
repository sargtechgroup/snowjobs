import Ionicons from "@react-native-vector-icons/ionicons";
import { Image } from "expo-image";
import { useFocusEffect, useRouter } from "expo-router";
import React, { useCallback, useState } from "react";
import { Pressable, Share, Text, TextInput, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api, BACKEND, EQUIPMENT_OPTIONS, User } from "@/src/api";
import { useAuth } from "@/src/auth";
import { setupCard } from "@/src/card";
import { Header } from "@/src/components/Header";
import { Button, Stars, useToast } from "@/src/components/ui";
import { font, radius, space } from "@/src/fonts";
import { usesNativeTabs } from "@/src/navigation";
import { useSubscription } from "@/src/revenuecat";
import { makeStyles, useTheme } from "@/src/theme";

type Rewards = {
  loyalty: { ready: boolean; jobs_to_go: number; pct: number; every: number; steps_done: number };
  referral: { invited: number; earned: number; credits: number; code: string; pct: number; invited_by_someone: boolean; can_enter_code: boolean };
};
type Fav = { user_id: string; name: string; rating: number };

export default function Profile() {
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const router = useRouter();
  const toast = useToast();
  const { user, setUser, signOut, setWantRole } = useAuth();
  const [busy, setBusy] = useState<"role" | "card" | "code" | null>(null);
  const isPro = user?.role === "contractor";
  const { isSubscribed } = useSubscription();
  const [favs, setFavs] = useState<Fav[]>([]);
  useFocusEffect(useCallback(() => { api<Fav[]>("/favorites").then(setFavs).catch(() => {}); }, []));
  const [rewards, setRewards] = useState<Rewards | null>(null);
  const [code, setCode] = useState("");
  const loadRewards = useCallback(() => { api<Rewards>("/rewards").then(setRewards).catch(() => {}); }, []);
  useFocusEffect(loadRewards);
  const shareCode = async () => {
    try {
      await Share.share({ message: `Join me on GroundWorkr for snow, lawn and yard work. Sign up with my link and get a discount on your first job: ${BACKEND}/api/invite/${rewards?.referral.code} (or add code ${rewards?.referral.code} in your Profile).` });
    } catch {
      toast(`Your code is ${rewards?.referral.code}`, "success");
    }
  };
  const toggleEquipment = async (key: string) => {
    const cur = user?.equipment ?? [];
    const next = cur.includes(key) ? cur.filter((x) => x !== key) : [...cur, key];
    setBusy("equip");
    try {
      const updated = await api<User>("/contractor/equipment", { method: "PUT", body: { equipment: next } });
      setUser(updated);
      toast("Equipment updated", "success");
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(null);
    }
  };

  const redeem = async () => {
    setBusy("code");
    try {
      const r = await api<{ inviter_name: string }>("/referral/redeem", { body: { code } });
      toast(`Invite from ${r.inviter_name} added`, "success");
      setCode("");
      loadRewards();
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(null);
    }
  };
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
        ["cash-outline", "Clear job payouts", "See your payout upfront before you accept any gig."],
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
      <KeyboardAwareScrollView bottomOffset={24} keyboardShouldPersistTaps="handled" contentContainerStyle={{ padding: space.lg, gap: space.lg, paddingBottom: bottomChrome + space.xl }}>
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
            {isPro && user?.contractor_uuid ? (
              <Text style={[styles.email, { fontSize: 11, marginTop: 2 }]} selectable>
                Contractor ID: {user.contractor_uuid}
              </Text>
            ) : !isPro && user?.client_uuid ? (
              <Text style={[styles.email, { fontSize: 11, marginTop: 2 }]} selectable>
                Client ID: {user.client_uuid}
              </Text>
            ) : null}
            {isPro && user?.is_insured ? (
              <View style={{ flexDirection: "row", alignItems: "center", gap: 4, marginTop: 4 }}>
                <Ionicons name="shield-checkmark" size={14} color={colors.brandPrimary} />
                <Text style={[styles.email, { color: colors.brandPrimary, fontFamily: font.bold }]}>Insured contractor</Text>
              </View>
            ) : null}
            <View style={styles.role}>
              <Text style={styles.roleText} testID="profile-role">{isPro ? "Contractor" : "Client"}{isSubscribed ? " · Plus" : ""}</Text>
            </View>
          </View>
        </View>

        {isPro && ((user as any)?.vetting_status === "needs_info" || Object.values(((user as any)?.vetting_review_checks || {}) as Record<string, any>).some((v) => v?.needs_info)) ? (
          <Pressable
            onPress={() => router.push("/find")}
            style={[styles.row, { borderColor: "#D97706", backgroundColor: "#FFFBEB", borderWidth: 1.5 }]}
            testID="profile-needs-info-banner"
          >
            <Ionicons name="alert-circle" size={24} color="#B45309" />
            <View style={{ flex: 1, gap: 4 }}>
              <Text style={[styles.rowTitle, { color: "#92400E" }]}>Action Required: Flagged Items on Application</Text>
              <Text style={[styles.email, { color: "#78350F" }]}>
                {(user as any)?.vetting_info_request?.comment || "An admin flagged one or more items on your contractor application. Tap here to review and re-upload."}
              </Text>
              <Text style={{ fontFamily: font.bold, fontSize: 13, color: "#B45309", marginTop: 2 }}>View Flagged Items &amp; Update →</Text>
            </View>
          </Pressable>
        ) : null}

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

        {!isPro && rewards ? (
          <View style={[styles.row, { flexDirection: "column" }]} testID="loyalty-card">
            <Text style={styles.rowTitle}>{rewards.loyalty.ready ? "Your next job has a loyalty discount" : `Loyalty discount after every ${rewards.loyalty.every} finished jobs`}</Text>
            <View style={{ flexDirection: "row", gap: space.sm }} testID="loyalty-steps">
              {Array.from({ length: rewards.loyalty.every }, (_, i) => {
                const done = i < rewards.loyalty.steps_done;
                return (
                  <View key={i} testID={`loyalty-step-${i + 1}-${done ? "done" : "todo"}`} style={[styles.step, done && { backgroundColor: colors.brandPrimary, borderColor: colors.brandPrimary }]}>
                    <Ionicons name={done ? "checkmark" : i === rewards.loyalty.every - 1 ? "gift-outline" : "ellipse-outline"} size={18} color={done ? colors.onBrandPrimary : colors.muted} />
                  </View>
                );
              })}
            </View>
            <Text style={styles.email} testID="loyalty-progress-text">
              {rewards.loyalty.ready ? "The discount is applied automatically when you post your next job." : `${rewards.loyalty.steps_done} of ${rewards.loyalty.every} done. ${rewards.loyalty.jobs_to_go} more finished job${rewards.loyalty.jobs_to_go === 1 ? "" : "s"} to go.`}
            </Text>
          </View>
        ) : null}

        {!isPro && rewards ? (
          <View style={[styles.row, { flexDirection: "column" }]} testID="referral-card">
            <Text style={styles.rowTitle}>Invite a neighbour, get a discount</Text>
            <Text style={styles.email}>Share your link. Your neighbour gets a discount on their first job, and when they finish it, you get a discount on your next job too.</Text>
            <Text style={styles.code} selectable testID="referral-code">{rewards.referral.code}</Text>
            <Button testID="referral-share-button" title="Share my invite link" icon="share-outline" variant="secondary" onPress={shareCode} />
            <Text style={styles.email} testID="referral-stats">
              {rewards.referral.invited} invited · {rewards.referral.earned} finished a first job · {rewards.referral.credits} discount{rewards.referral.credits === 1 ? "" : "s"} waiting
            </Text>
            {rewards.referral.can_enter_code ? (
              <>
                <Text style={styles.rowTitle}>Were you invited?</Text>
                <TextInput testID="referral-code-input" value={code} onChangeText={(t) => setCode(t.toUpperCase())} autoCapitalize="characters" autoCorrect={false} maxLength={12} placeholder="Neighbour's code" placeholderTextColor={colors.muted} style={styles.field} />
                <Button testID="referral-redeem-button" title="Add invite code" variant="ghost" disabled={code.trim().length < 4} loading={busy === "code"} onPress={redeem} />
              </>
            ) : rewards.referral.invited_by_someone ? (
              <Text style={styles.email} testID="referral-invited-note">You joined with a neighbour&apos;s invite code.</Text>
            ) : null}
          </View>
        ) : null}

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

        {isPro ? (
          <View style={[styles.row, { flexDirection: "column" }]} testID="profile-equipment">
            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", width: "100%" }}>
              <Text style={styles.rowTitle}>My equipment</Text>
              {user?.owns_truck ? (
                <View style={{ flexDirection: "row", alignItems: "center", gap: 4, backgroundColor: "rgba(47,82,51,0.12)", paddingHorizontal: 8, paddingVertical: 3, borderRadius: 99 }}>
                  <Ionicons name="car" size={13} color={colors.brandPrimary} />
                  <Text style={{ fontFamily: font.bold, fontSize: 11, color: colors.brandPrimary }}>Junk Removal ready</Text>
                </View>
              ) : null}
            </View>
            <Text style={styles.email}>Tap to show what equipment you own. Owning a Pickup Truck / Van unlocks Junk Removal jobs.</Text>
            <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8, marginTop: 4 }}>
              {EQUIPMENT_OPTIONS.map((item) => {
                const on = (user?.equipment ?? []).includes(item.key);
                return (
                  <Pressable
                    key={item.key}
                    testID={`profile-equip-${item.key}`}
                    disabled={busy === "equip"}
                    onPress={() => toggleEquipment(item.key)}
                    style={{
                      flexDirection: "row",
                      alignItems: "center",
                      gap: 6,
                      paddingHorizontal: 11,
                      paddingVertical: 7,
                      borderRadius: 99,
                      borderWidth: 1,
                      borderColor: on ? colors.brandPrimary : colors.border,
                      backgroundColor: on ? colors.brandPrimary : colors.surface,
                    }}
                  >
                    <Ionicons name={item.icon as any} size={15} color={on ? colors.onBrandPrimary : colors.brandPrimary} />
                    <Text style={{ fontFamily: font.semibold, fontSize: 12, color: on ? colors.onBrandPrimary : colors.onSurface }}>
                      {item.label}
                    </Text>
                  </Pressable>
                );
              })}
            </View>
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
            <Text style={styles.rowTitle}>{isSubscribed ? "GroundWorkr Plus member" : "GroundWorkr Plus"}</Text>
            <Text style={styles.email}>{isPro ? "See new gigs 30 minutes before everyone else." : "Automatic weekly and after-snowfall booking."}</Text>
            <Button testID="profile-membership-button" title={isSubscribed ? "View membership" : "See plans"} variant={isSubscribed ? "ghost" : "primary"} onPress={() => router.push("/paywall")} />
          </View>
        </View>

        {user?.is_owner ? (
          <Button testID="office-dashboard-button" title="Office dashboard" icon="grid-outline" onPress={() => router.push("/owner")} />
        ) : null}
        <Button testID="terms-button" title="Terms & Conditions" icon="document-text-outline" variant="ghost" onPress={() => router.push("/terms")} />
        <Button testID="switch-role-button" title={isPro ? "Switch to Client" : "Switch to Contractor"} icon="swap-horizontal" variant="secondary" onPress={switchRole} loading={busy === "role"} />
        <Button testID="sign-out-button" title="Sign out" icon="log-out-outline" variant="ghost" onPress={signOut} />
      </KeyboardAwareScrollView>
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
  step: { flex: 1, height: 40, borderRadius: radius.md, borderWidth: 1, borderColor: c.border, alignItems: "center", justifyContent: "center", backgroundColor: c.surface },
  code: { fontFamily: font.extrabold, fontSize: 28, letterSpacing: 4, color: c.onSurface, textAlign: "center" },
  field: { backgroundColor: c.surface, borderRadius: radius.md, borderWidth: 1, borderColor: c.border, paddingHorizontal: space.lg, height: 52, fontFamily: font.semibold, fontSize: 16, color: c.onSurface },
  rowTitle: { fontFamily: font.bold, fontSize: 15, color: c.onSurface },
}));
