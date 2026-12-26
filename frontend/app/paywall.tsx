import Ionicons from "@react-native-vector-icons/ionicons";
import { useRouter } from "expo-router";
import React, { useEffect, useState } from "react";
import { ActivityIndicator, Modal, Pressable, ScrollView, Text, View } from "react-native";
import type { PurchasesPackage } from "react-native-purchases";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { Button, Centered, useToast } from "@/src/components/ui";
import { font, radius, space } from "@/src/fonts";
import { rcSimulated, useSubscription } from "@/src/revenuecat";
import { makeStyles, useTheme } from "@/src/theme";

const PERKS: [string, string, string][] = [
  ["flash", "First pick of new gigs", "Contractors: see gigs the moment they're posted, 30 minutes before everyone else."],
  ["ribbon", "Plus badge", "Contractors: a member badge on your profile."],
  ["repeat", "Weekly auto-booking", "Clients: your contractor is booked again every week."],
  ["snow", "Booked after every snowfall", "Clients: we watch the weather and book your contractor when it snows."],
];

export default function Paywall() {
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const router = useRouter();
  const toast = useToast();
  const { purchaseIdentityError } = useAuth();
  const { offerings, isSubscribed, identityReady, isLoading, purchase, restore, isPurchasing, isRestoring } = useSubscription();
  const [perks, setPerks] = useState<{ early_gigs: number; auto_booked: number } | null>(null);
  useEffect(() => {
    if (isSubscribed) api<{ early_gigs: number; auto_booked: number }>("/plus/perks").then(setPerks).catch(() => {});
  }, [isSubscribed]);
  const [confirm, setConfirm] = useState<PurchasesPackage | null>(null);
  const packages = offerings?.current?.availablePackages ?? [];
  const close = () => (router.canGoBack() ? router.back() : router.replace("/profile"));

  const buy = async (pkg: PurchasesPackage) => {
    setConfirm(null);
    try {
      await purchase(pkg);
      await api("/subscription/sync", { method: "POST" }).catch(() => {});
      toast("You're a GroundWorkr Plus member", "success");
    } catch (e: any) {
      if (e?.userCancelled) return;
      toast(e?.message === "identity_not_ready" ? "Your account isn't ready for purchases yet. Try again in a moment." : e?.message ?? "Purchase failed", "error");
    }
  };

  const doRestore = async () => {
    try {
      await restore();
      await api("/subscription/sync", { method: "POST" }).catch(() => {});
      toast("Purchases restored", "success");
    } catch (e: any) {
      toast(e?.message ?? "Could not restore purchases", "error");
    }
  };

  return (
    <View style={[styles.root, { paddingTop: insets.top }]} testID="paywall-screen">
      <View style={styles.topBar}>
        <Pressable testID="paywall-close-button" onPress={close} style={styles.back} hitSlop={8}>
          <Ionicons name="close" size={24} color={colors.onSurface} />
        </Pressable>
      </View>
      <ScrollView contentContainerStyle={{ padding: space.xl, paddingTop: 0, gap: space.lg, paddingBottom: insets.bottom + space.xl }}>
        <Text style={styles.h1}>GroundWorkr Plus</Text>
        <Text style={styles.body}>One membership for both sides of the app. Job payments are separate and unchanged.</Text>
        {PERKS.map(([icon, title, body]) => (
          <View key={title} style={styles.perk}>
            <Ionicons name={icon as any} size={22} color={colors.brandPrimary} />
            <View style={{ flex: 1, gap: 2 }}>
              <Text style={styles.title}>{title}</Text>
              <Text style={styles.body}>{body}</Text>
            </View>
          </View>
        ))}

        {purchaseIdentityError ? <Text style={styles.error} testID="paywall-identity-error">We couldn&apos;t link purchases to your account: {purchaseIdentityError}</Text> : null}

        {isSubscribed ? (
          <View style={styles.active} testID="paywall-active">
            <Ionicons name="checkmark-circle" size={24} color={colors.success} />
            <Text style={[styles.title, { flex: 1 }]}>You&apos;re a member. All perks are on.</Text>
          </View>
        ) : null}
        {isSubscribed && perks ? (
          <View style={styles.statRow} testID="paywall-perks">
            <View style={styles.stat}>
              <Text style={styles.price} testID="perk-early-gigs">{perks.early_gigs}</Text>
              <Text style={styles.body}>gigs you took within 30 minutes of posting</Text>
            </View>
            <View style={styles.stat}>
              <Text style={styles.price} testID="perk-auto-booked">{perks.auto_booked}</Text>
              <Text style={styles.body}>visits booked for you automatically</Text>
            </View>
          </View>
        ) : null}
        {isSubscribed ? null : isLoading ? (
          <Centered><ActivityIndicator color={colors.brandPrimary} /></Centered>
        ) : packages.length === 0 ? (
          <Text style={styles.body} testID="paywall-unavailable">Subscription options are unavailable right now. Please try again later.</Text>
        ) : (
          packages.map((pkg) => (
            <Pressable key={pkg.identifier} testID={`paywall-package-${pkg.identifier}`} disabled={!identityReady || isPurchasing} onPress={() => (rcSimulated ? setConfirm(pkg) : buy(pkg))} style={[styles.pkg, { opacity: identityReady ? 1 : 0.5 }]}>
              <View style={{ flex: 1 }}>
                <Text style={styles.title}>{pkg.product.title}</Text>
                <Text style={styles.body}>{pkg.product.introPrice?.price === 0 ? "First week free, then " : "Billed "}{pkg.packageType === "ANNUAL" ? "yearly" : pkg.packageType === "MONTHLY" ? "monthly" : pkg.product.description}</Text>
              </View>
              {isPurchasing ? <ActivityIndicator color={colors.brandPrimary} /> : <Text style={styles.price}>{pkg.product.priceString}</Text>}
            </Pressable>
          ))
        )}
        {rcSimulated && !isSubscribed ? <Text style={styles.note} testID="paywall-simulated-note">Preview mode: purchases here are simulated and no money is charged.</Text> : null}
        <Button testID="paywall-restore-button" title="Restore purchases" variant="ghost" onPress={doRestore} loading={isRestoring} />
        <Text style={styles.note}>Subscriptions renew automatically until cancelled in your App Store or Google Play account.</Text>
      </ScrollView>

      <Modal visible={confirm !== null} transparent animationType="fade" onRequestClose={() => setConfirm(null)}>
        <View style={styles.backdrop}>
          <View style={styles.dialog} testID="paywall-confirm-dialog">
            <Text style={styles.title}>Simulated purchase</Text>
            <Text style={styles.body}>This is a test purchase of {confirm?.product.title} for {confirm?.product.priceString}. No money is charged.</Text>
            <View style={{ flexDirection: "row", gap: space.sm }}>
              <Button testID="paywall-confirm-cancel" title="Cancel" variant="ghost" style={{ flex: 1 }} onPress={() => setConfirm(null)} />
              <Button testID="paywall-confirm-buy" title="Continue" style={{ flex: 1 }} onPress={() => confirm && buy(confirm)} />
            </View>
          </View>
        </View>
      </Modal>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  root: { flex: 1, backgroundColor: c.surface },
  topBar: { height: 52, paddingHorizontal: space.sm, justifyContent: "center" },
  back: { width: 44, height: 44, alignItems: "center", justifyContent: "center" },
  h1: { fontFamily: font.extrabold, fontSize: 30, color: c.onSurface },
  title: { fontFamily: font.bold, fontSize: 16, color: c.onSurface },
  body: { fontFamily: font.regular, fontSize: 14, lineHeight: 20, color: c.muted },
  note: { fontFamily: font.regular, fontSize: 12, lineHeight: 17, color: c.muted, textAlign: "center" },
  error: { fontFamily: font.semibold, fontSize: 13, color: c.onError, backgroundColor: c.error, padding: space.md, borderRadius: radius.md, overflow: "hidden" },
  statRow: { flexDirection: "row", gap: space.md },
  stat: { flex: 1, padding: space.lg, gap: 4, borderRadius: radius.lg, borderWidth: 1, borderColor: c.border, backgroundColor: c.surfaceSecondary },
  perk: { flexDirection: "row", gap: space.md },
  active: { flexDirection: "row", alignItems: "center", gap: space.md, padding: space.lg, borderRadius: radius.lg, backgroundColor: c.brandTertiary },
  pkg: { flexDirection: "row", alignItems: "center", gap: space.md, padding: space.lg, minHeight: 72, borderRadius: radius.lg, borderWidth: 1.5, borderColor: c.brandPrimary, backgroundColor: c.surfaceSecondary },
  price: { fontFamily: font.extrabold, fontSize: 20, color: c.onSurface },
  backdrop: { flex: 1, backgroundColor: "rgba(0,0,0,0.4)", alignItems: "center", justifyContent: "center", padding: space.xl },
  dialog: { width: "100%", maxWidth: 360, backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, padding: space.xl, gap: space.lg },
}));
