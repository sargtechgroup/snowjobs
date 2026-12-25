import Ionicons from "@react-native-vector-icons/ionicons";
import { useFocusEffect, useRouter } from "expo-router";
import * as WebBrowser from "expo-web-browser";
import React, { useCallback, useState } from "react";
import { ActivityIndicator, Pressable, RefreshControl, ScrollView, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api, BACKEND, money, User } from "@/src/api";
import { useAuth } from "@/src/auth";
import { Header } from "@/src/components/Header";
import { Button, Centered, useToast } from "@/src/components/ui";
import { font, radius, space } from "@/src/fonts";
import { usesNativeTabs } from "@/src/navigation";
import { makeStyles, useTheme } from "@/src/theme";

type Earnings = {
  total_earned: number;
  commission_paid: number;
  jobs_total: number;
  available: number;
  held: number;
  requested: number;
  paid_out: number;
  next_unlock_at: string | null;
  this_week: number;
  jobs_done: number;
  share_pct: number;
  transactions: { id: string; service_label: string; address: string; price: number; contractor_share: number; platform_fee: number; payout_status: string; available_at: string }[];
};

type Rank = { rank: number; name: string; rating: number; jobs: number; me: boolean };
type Board = { month: string; total: number; top: Rank[]; me: Rank | null; badge: string | null };

const when = (iso: string) => new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
const PAYOUT: Record<string, string> = { available: "Ready to cash out", requested: "Cashout requested", paid: "Sent to bank" };

export default function EarningsScreen() {
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const router = useRouter();
  const toast = useToast();
  const { user, setUser } = useAuth();
  const [data, setData] = useState<Earnings | null>(null);
  const [board, setBoard] = useState<Board | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [busy, setBusy] = useState<"bank" | "cashout" | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await api<Earnings>("/contractor/earnings"));
      api<Board>("/contractor/leaderboard").then(setBoard).catch(() => {});
      setError(null);
    } catch (e: any) {
      setError(e.message);
    }
  }, []);
  useFocusEffect(useCallback(() => { load(); }, [load]));

  const setupPayouts = async () => {
    setBusy("bank");
    try {
      const { url } = await api<{ url: string }>("/contractor/payout-setup", { body: { origin_url: `${BACKEND}/api` } });
      await WebBrowser.openBrowserAsync(url);
      setUser(await api<User>("/contractor/payout-refresh", { method: "POST" }));
      load();
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(null);
    }
  };

  const cashout = async () => {
    setBusy("cashout");
    try {
      const r = await api<{ message: string }>("/contractor/cashout", { method: "POST" });
      toast(r.message, "success");
      await load();
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(null);
    }
  };

  const bottomChrome = usesNativeTabs ? insets.bottom : 0;
  const pct = data?.share_pct ?? 70;

  if (!data && !error) return <View style={styles.root}><Header title="Earnings" /><Centered><ActivityIndicator color={colors.brandPrimary} /></Centered></View>;

  return (
    <View style={styles.root} testID="earnings-screen">
      <Header title="Earnings" subtitle={`You keep ${pct}% · app commission ${100 - pct}%`} />
      {error ? (
        <Centered testID="earnings-error">
          <Text style={styles.txLabel}>{error}</Text>
          <Button testID="earnings-retry-button" title="Retry" onPress={load} />
        </Centered>
      ) : data ? (
        <ScrollView
          contentContainerStyle={{ padding: space.lg, gap: space.lg, paddingBottom: bottomChrome + space.xl }}
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={async () => { setRefreshing(true); await load(); setRefreshing(false); }} tintColor={colors.brandPrimary} />}
        >
          <View style={styles.hero}>
            <Text style={styles.heroLabel}>Ready to cash out</Text>
            <Text style={styles.heroValue} testID="earnings-available">{money(data.available)}</Text>
            <Text style={styles.heroSub}>
              {data.next_unlock_at ? `${money(data.held)} more unlocks ${when(data.next_unlock_at)}` : `${money(data.this_week)} earned this week`}
            </Text>
            <Button testID="cashout-button" title="Cash out" icon="cash-outline" variant="secondary" onPress={cashout} loading={busy === "cashout"} disabled={data.available <= 0} style={{ marginTop: space.sm }} />
          </View>
          <Text style={styles.cardBody} testID="cashout-rule">
            Your first cashout unlocks 7 days after your first finished job. After that, each job&apos;s money unlocks 24 hours after it&apos;s done.
          </Text>
          <View style={styles.statRow}>
            <Stat label="On hold" value={money(data.held)} testID="earnings-held" />
            <Stat label="Requested" value={money(data.requested)} testID="earnings-requested" />
            <Stat label="Sent to bank" value={money(data.paid_out)} testID="earnings-paid-out" />
          </View>

          <View style={styles.card} testID="commission-card">
            <Text style={styles.cardTitle}>Your commission</Text>
            <Row label={`Jobs total (${data.jobs_done})`} value={money(data.jobs_total)} />
            <Row label={`App commission (${100 - pct}%)`} value={`− ${money(data.commission_paid)}`} />
            <Row label={`You earned (${pct}%)`} value={money(data.total_earned)} bold testID="earnings-total" />
          </View>

          <View style={styles.card} testID="payout-setup-card">
            <View style={{ flexDirection: "row", alignItems: "center", gap: space.md }}>
              <Ionicons name={user?.payouts_enabled ? "checkmark-circle" : "business-outline"} size={28} color={user?.payouts_enabled ? colors.success : colors.brandPrimary} />
              <View style={{ flex: 1 }}>
                <Text style={styles.cardTitle}>{user?.payouts_enabled ? "Bank connected" : "Connect your bank"}</Text>
                <Text style={styles.cardBody}>
                  {user?.payouts_enabled ? "Cashouts go straight to your bank account." : "Connect once so cashouts can be sent to your bank."}
                </Text>
              </View>
            </View>
            {!user?.payouts_enabled ? (
              <Button testID="payout-setup-button" title={user?.payout_account_connected ? "Finish bank setup" : "Set up bank"} icon="card-outline" variant="ghost" onPress={setupPayouts} loading={busy === "bank"} />
            ) : null}
          </View>

          {board ? (
            <View style={styles.card} testID="leaderboard-card">
              <Text style={styles.cardTitle}>{board.month} leaderboard</Text>
              <Text style={styles.cardBody} testID="leaderboard-me">
                {board.me ? `You're #${board.me.rank} of ${board.total} contractors with ${board.me.jobs} finished job${board.me.jobs === 1 ? "" : "s"} this month.` : "Get approved to join the leaderboard."}
              </Text>
              {[...board.top, ...(board.me && board.me.rank > board.top.length ? [board.me] : [])].map((r) => (
                <View key={r.rank} style={{ flexDirection: "row", alignItems: "center", gap: space.md }} testID={`leaderboard-row-${r.rank}`}>
                  <Text style={[styles.txLabel, { width: 28 }]}>#{r.rank}</Text>
                  <Text style={[r.me ? styles.txAmt : styles.txLabel, { flex: 1, color: r.me ? colors.brandPrimary : colors.onSurface }]} numberOfLines={1}>{r.me ? "You" : r.name}</Text>
                  <Text style={styles.cardBody}>★ {r.rating.toFixed(1)}</Text>
                  <Text style={[styles.txLabel, { width: 64, textAlign: "right" }]}>{r.jobs} job{r.jobs === 1 ? "" : "s"}</Text>
                </View>
              ))}
              {board.badge ? <Text style={[styles.txLabel, { color: colors.brandPrimary }]} testID="leaderboard-badge">🏆 You were the top contractor of {board.badge}. Clients see this badge on your jobs all month.</Text> : null}
              <Text style={styles.cardBody}>Ranked by jobs finished this month, then rating. Each month&apos;s winner gets a badge clients can see.</Text>
            </View>
          ) : null}

          <Text style={styles.section}>Finished jobs</Text>
          {data.transactions.length === 0 ? (
            <View style={styles.card} testID="earnings-empty">
              <Text style={styles.cardBody}>No finished jobs yet.</Text>
              <Button testID="earnings-find-cta" title="Find gigs" onPress={() => router.push("/find")} />
            </View>
          ) : (
            data.transactions.map((t) => (
              <Pressable key={t.id} testID={`earning-row-${t.id}`} onPress={() => router.push(`/job/${t.id}`)} style={styles.tx}>
                <View style={{ flex: 1 }}>
                  <Text style={styles.txLabel}>{t.service_label}</Text>
                  <Text style={styles.cardBody} numberOfLines={1}>{money(t.price)} job · {money(t.platform_fee)} commission</Text>
                </View>
                <View style={{ alignItems: "flex-end" }}>
                  <Text style={styles.txAmt}>+{money(t.contractor_share)}</Text>
                  <Text style={[styles.txStatus, { color: t.payout_status === "paid" ? colors.success : colors.muted }]}>
                    {PAYOUT[t.payout_status] ?? `Unlocks ${when(t.available_at)}`}
                  </Text>
                </View>
              </Pressable>
            ))
          )}
        </ScrollView>
      ) : null}
    </View>
  );
}

function Stat({ label, value, testID }: { label: string; value: string; testID: string }) {
  const styles = useStyles();
  return (
    <View style={styles.stat}>
      <Text style={styles.statValue} testID={testID} numberOfLines={1} adjustsFontSizeToFit>{value}</Text>
      <Text style={styles.statLabel}>{label}</Text>
    </View>
  );
}

function Row({ label, value, bold, testID }: { label: string; value: string; bold?: boolean; testID?: string }) {
  const styles = useStyles();
  return (
    <View style={{ flexDirection: "row", justifyContent: "space-between" }}>
      <Text style={bold ? styles.txLabel : styles.cardBody}>{label}</Text>
      <Text style={bold ? styles.txAmt : styles.txLabel} testID={testID}>{value}</Text>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  root: { flex: 1, backgroundColor: c.surface },
  hero: { backgroundColor: c.brandPrimary, borderRadius: radius.lg, padding: space.xl, gap: 4 },
  heroLabel: { fontFamily: font.medium, fontSize: 14, color: c.onBrandPrimary, opacity: 0.8 },
  heroValue: { fontFamily: font.extrabold, fontSize: 44, color: c.onBrandPrimary },
  heroSub: { fontFamily: font.medium, fontSize: 13, color: c.onBrandPrimary, opacity: 0.8 },
  statRow: { flexDirection: "row", gap: space.sm },
  stat: { flex: 1, backgroundColor: c.surfaceSecondary, borderRadius: radius.md, padding: space.md, borderWidth: 1, borderColor: c.border, gap: 2 },
  statValue: { fontFamily: font.extrabold, fontSize: 17, color: c.onSurface },
  statLabel: { fontFamily: font.medium, fontSize: 11, color: c.muted },
  card: { backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, padding: space.lg, gap: space.md, borderWidth: 1, borderColor: c.border },
  cardTitle: { fontFamily: font.bold, fontSize: 16, color: c.onSurface },
  cardBody: { fontFamily: font.regular, fontSize: 13, color: c.muted, lineHeight: 18 },
  section: { fontFamily: font.bold, fontSize: 18, color: c.onSurface },
  tx: { flexDirection: "row", alignItems: "center", gap: space.md, padding: space.lg, backgroundColor: c.surfaceSecondary, borderRadius: radius.md, borderWidth: 1, borderColor: c.border },
  txLabel: { fontFamily: font.semibold, fontSize: 15, color: c.onSurface },
  txAmt: { fontFamily: font.bold, fontSize: 16, color: c.onSurface },
  txStatus: { fontFamily: font.medium, fontSize: 12 },
}));
