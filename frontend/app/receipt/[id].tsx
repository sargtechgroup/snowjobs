import Ionicons from "@react-native-vector-icons/ionicons";
import * as WebBrowser from "expo-web-browser";
import { useLocalSearchParams, useRouter } from "expo-router";
import React, { useEffect, useState } from "react";
import { ActivityIndicator, Platform, ScrollView, Share, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api, BACKEND, getToken } from "@/src/api";
import { BeforeAfter } from "@/src/components/BeforeAfter";
import { Header } from "@/src/components/Header";
import { Button, Centered } from "@/src/components/ui";
import { font, money, radius, space } from "@/src/fonts";
import { makeStyles, useTheme } from "@/src/theme";

type Receipt = {
  receipt_number: string;
  job_id: string;
  issued_at: string;
  completed_at?: string | null;
  status: string;
  payment_status: string;
  merchant: { name: string; operator: string; tax_id?: string | null };
  service_label: string;
  sqft?: number;
  address: string;
  customer_name: string;
  contractor_name: string;
  contractor_insured?: boolean;
  lines: { label: string; amount: number }[];
  subtotal: number;
  tax_amount: number;
  total: number;
  payment_method?: string;
  payment_ref?: string | null;
  contractor_payout?: number;
  payout_status?: string;
  before_photo?: { path: string; at: string } | null;
  after_photo?: { path: string; at: string } | null;
  viewer: "customer" | "contractor" | "owner";
  legal_notice: string;
};

export default function ReceiptScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const router = useRouter();
  const [rec, setRec] = useState<Receipt | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!id) return;
    api<Receipt>(`/jobs/${id}/receipt`)
      .then((d) => { setRec(d); setError(null); })
      .catch((e: any) => setError(e?.message || "Could not load receipt"));
  }, [id]);

  const openPrintable = async () => {
    const tok = getToken() ?? "";
    const url = `${BACKEND}/api/jobs/${id}/receipt/html?auth=${encodeURIComponent(tok)}`;
    if (Platform.OS === "web") {
      window.open(url, "_blank", "noopener,noreferrer");
    } else {
      await WebBrowser.openBrowserAsync(url);
    }
  };

  const shareReceipt = async () => {
    if (!rec) return;
    const isPro = rec.viewer === "contractor";
    const amt = money(isPro ? (rec.contractor_payout ?? 0) : rec.total);
    await Share.share({
      message: `${rec.merchant.name} Receipt ${rec.receipt_number}\n${rec.service_label} — ${rec.address}\nDate: ${rec.issued_at.slice(0, 10)}\n${isPro ? "Payout" : "Total Paid"}: ${amt}\nStatus: ${rec.payment_status}`,
    });
  };

  const isPro = rec?.viewer === "contractor";

  return (
    <View style={styles.root} testID="receipt-screen">
      <Header
        title="Receipt"
        subtitle={rec ? rec.receipt_number : undefined}
        back={() => (router.canGoBack() ? router.back() : router.replace("/jobs"))}
      />
      {!rec && !error ? (
        <Centered><ActivityIndicator color={colors.brandPrimary} /></Centered>
      ) : error ? (
        <Centered><Text style={styles.body}>{error}</Text></Centered>
      ) : rec ? (
        <ScrollView contentContainerStyle={{ padding: space.lg, gap: space.lg, paddingBottom: insets.bottom + space.xl }}>
          {/* Hero summary */}
          <View style={styles.heroCard}>
            <View style={styles.heroTop}>
              <View>
                <Text style={styles.brand}>{rec.merchant.name}</Text>
                <Text style={styles.small}>
                  {rec.merchant.operator}{rec.merchant.tax_id ? ` · Tax ID ${rec.merchant.tax_id}` : ""}
                </Text>
              </View>
              <View style={styles.statusPill}>
                <Ionicons name="checkmark-circle" size={14} color={colors.brandPrimary} />
                <Text style={styles.statusText}>{rec.payment_status.toUpperCase()}</Text>
              </View>
            </View>

            <View style={styles.divider} />

            <Text style={styles.small}>{isPro ? "Your payout" : "Total charged"}</Text>
            <Text style={styles.bigTotal} testID="receipt-total">
              {money(isPro ? (rec.contractor_payout ?? 0) : rec.total)}
            </Text>
            <Text style={styles.small}>
              Receipt #{rec.receipt_number} · {rec.issued_at.slice(0, 10)}
            </Text>
          </View>

          {/* Service & party details */}
          <View style={styles.card}>
            <Text style={styles.sectionTitle}>Job details</Text>
            <Row label="Service" value={`${rec.service_label}${rec.sqft ? ` (${rec.sqft} sq ft)` : ""}`} />
            <Row label="Location" value={rec.address} />
            <Row label="Client" value={rec.customer_name} />
            <View style={styles.row}>
              <Text style={styles.rowLabel}>Provider</Text>
              <View style={{ flexDirection: "row", alignItems: "center", gap: 6, flex: 1, justifyContent: "flex-end" }}>
                <Text style={styles.rowVal} numberOfLines={1}>{rec.contractor_name}</Text>
                {rec.contractor_insured ? (
                  <View style={styles.insuredPill}>
                    <Ionicons name="shield-checkmark" size={12} color={colors.brandPrimary} />
                    <Text style={styles.insuredText}>Insured</Text>
                  </View>
                ) : null}
              </View>
            </View>
          </View>

          {/* Itemized charges */}
          <View style={styles.card}>
            <Text style={styles.sectionTitle}>{isPro ? "Payout summary" : "Price breakdown"}</Text>
            {isPro ? (
              <>
                <Row label="Your payout" value={money(rec.contractor_payout ?? 0)} bold />
                <Row label="Payout status" value={(rec.payout_status || "held").toUpperCase()} />
              </>
            ) : (
              <>
                {rec.lines.map((ln, idx) => (
                  <Row
                    key={`${ln.label}-${idx}`}
                    label={ln.label}
                    value={ln.amount < 0 ? `− ${money(Math.abs(ln.amount))}` : money(ln.amount)}
                  />
                ))}
                <Row label="Tax" value={money(rec.tax_amount)} />
                <View style={styles.divider} />
                <Row label="Total" value={money(rec.total)} bold />
              </>
            )}
          </View>

          {/* Payment method proof */}
          {rec.payment_method ? (
            <View style={styles.card}>
              <Text style={styles.sectionTitle}>Payment method</Text>
              <Row label="Paid with" value={rec.payment_method} />
              {rec.payment_ref ? <Row label="Reference" value={rec.payment_ref} /> : null}
              <Row label="Status" value={rec.payment_status} />
            </View>
          ) : null}

          {/* Photo verification */}
          {rec.before_photo || rec.after_photo ? (
            <View style={styles.card}>
              <Text style={styles.sectionTitle}>Photo proof</Text>
              <BeforeAfter before={rec.before_photo ?? null} after={rec.after_photo ?? null} />
            </View>
          ) : null}

          {/* Actions */}
          <View style={{ gap: space.sm }}>
            <Button testID="receipt-print-button" title="Print / Save PDF" icon="print-outline" onPress={openPrintable} />
            <Button testID="receipt-share-button" title="Share receipt" icon="share-outline" variant="secondary" onPress={shareReceipt} />
          </View>

          <Text style={styles.legal}>{rec.legal_notice}</Text>
        </ScrollView>
      ) : null}
    </View>
  );
}

function Row({ label, value, bold }: { label: string; value: string; bold?: boolean }) {
  const styles = useStyles();
  return (
    <View style={styles.row}>
      <Text style={bold ? styles.rowValBold : styles.rowLabel}>{label}</Text>
      <Text style={[bold ? styles.rowValBold : styles.rowVal, { flex: 1, textAlign: "right" }]} numberOfLines={2}>
        {value}
      </Text>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  root: { flex: 1, backgroundColor: c.surface },
  heroCard: {
    backgroundColor: c.surfaceSecondary,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: c.border,
    padding: space.lg,
    gap: space.sm,
  },
  heroTop: { flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start" },
  brand: { fontFamily: font.extrabold, fontSize: 20, color: c.brandPrimary },
  bigTotal: { fontFamily: font.extrabold, fontSize: 34, color: c.onSurface },
  statusPill: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    backgroundColor: "rgba(47, 82, 51, 0.12)",
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: 99,
  },
  statusText: { fontFamily: font.bold, fontSize: 11, color: c.brandPrimary },
  insuredPill: {
    flexDirection: "row",
    alignItems: "center",
    gap: 3,
    backgroundColor: "rgba(47, 82, 51, 0.12)",
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 99,
  },
  insuredText: { fontFamily: font.bold, fontSize: 11, color: c.brandPrimary },
  card: {
    backgroundColor: c.surfaceSecondary,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: c.border,
    padding: space.lg,
    gap: space.sm,
  },
  sectionTitle: { fontFamily: font.bold, fontSize: 15, color: c.onSurface, marginBottom: 2 },
  row: { flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start", gap: space.md },
  rowLabel: { fontFamily: font.regular, fontSize: 14, color: c.muted },
  rowVal: { fontFamily: font.semibold, fontSize: 14, color: c.onSurface },
  rowValBold: { fontFamily: font.extrabold, fontSize: 15, color: c.onSurface },
  divider: { height: 1, backgroundColor: c.border, marginVertical: 4 },
  small: { fontFamily: font.medium, fontSize: 12, color: c.muted },
  body: { fontFamily: font.regular, fontSize: 14, color: c.muted },
  legal: { fontFamily: font.regular, fontSize: 12, lineHeight: 18, color: c.muted, textAlign: "center", paddingHorizontal: space.sm },
}));
