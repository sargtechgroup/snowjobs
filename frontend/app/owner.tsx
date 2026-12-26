import Ionicons from "@react-native-vector-icons/ionicons";
import { Image } from "expo-image";
import { useRouter } from "expo-router";
import React, { useCallback, useEffect, useState } from "react";
import { ActivityIndicator, Pressable, RefreshControl, Text, TextInput, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api, fileUrl, Job, money } from "@/src/api";
import { ChipRow } from "@/src/components/Chips";
import { JobsMap } from "@/src/components/JobsMap";
import { Button, Centered, Stars, StatusChip, useToast } from "@/src/components/ui";
import { font, radius, space } from "@/src/fonts";
import { makeStyles, useTheme } from "@/src/theme";

type Contractor = {
  user_id: string;
  name: string;
  email: string;
  vetting_status: "pending" | "approved" | "rejected";
  vetting: { phone: string; experience: string; id_photo: string | null };
  is_demo?: boolean;
  rating: number;
  rating_count: number;
};
type Svc = "snow" | "lawn" | "yard" | "junk" | "pressure_wash" | "gutter" | "pet_waste";
type Client = { user_id: string; name: string; email: string; client_rating: number; client_rating_count: number; posting_paused: boolean; comments: { stars: number; comment: string; contractor_name: string }[] };
type Overview = {
  clients: Client[];
  contractors: Contractor[];
  jobs: Job[];
  disputes: Job[];
  pricing: { services: Record<Svc, { label: string; rate: number; minimum: number }>; conditions: Record<string, { label: string; pct: number }>; surge: { multiplier: number; until: string; note: string } | null; updated_at: string | null };
  sample_jobs: number;
  rewards: { kind: "loyalty" | "referral" | "welcome"; jobs: number; cost: number }[];
  auto_surge: { enabled: boolean; min_inches: number; multiplier: number; hours: number; last_day?: string; last_inches?: number };
};
const REWARD_LABEL = { loyalty: "Loyalty (every 5th job)", referral: "Invited a neighbour", welcome: "Welcome (invited neighbour)" };
type Tab = "jobs" | "people" | "clients" | "disputes" | "rates";

export default function OfficeDashboard() {
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const router = useRouter();
  const toast = useToast();
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("jobs");
  const [busy, setBusy] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [picking, setPicking] = useState<string | null>(null);
  const [rates, setRates] = useState<Record<string, { rate: string; minimum: string }>>({});

  const [conds, setConds] = useState<Record<string, string>>({});
  const [mult, setMult] = useState("1.5");
  const [auto, setAuto] = useState({ min_inches: "6", multiplier: "1.5", hours: "12" });
  const saveAuto = (enabled: boolean) =>
    act(enabled ? "auto-on" : "auto-off", () => api("/owner/auto-surge", { body: { enabled, min_inches: parseFloat(auto.min_inches), multiplier: parseFloat(auto.multiplier), hours: parseInt(auto.hours, 10) } }), enabled ? "Automatic surge is on" : "Automatic surge is off");
  const [hours, setHours] = useState("12");

  const load = useCallback(async () => {
    try {
      const d = await api<Overview>("/owner/overview");
      setData(d);
      setRates(Object.fromEntries(Object.entries(d.pricing.services).map(([k, v]) => [k, { rate: String(v.rate), minimum: String(v.minimum) }])));
      setAuto({ min_inches: String(d.auto_surge.min_inches), multiplier: String(d.auto_surge.multiplier), hours: String(d.auto_surge.hours) });
      setConds(Object.fromEntries(Object.entries(d.pricing.conditions).map(([k, v]) => [k, String(Math.round(v.pct * 100))])));
      setError(null);
    } catch (e: any) {
      setError(e.message);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const act = async (key: string, fn: () => Promise<any>, ok: string) => {
    setBusy(key);
    try {
      await fn();
      toast(ok, "success");
      setPicking(null);
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      await load();
      setBusy(null);
    }
  };

  const saveRates = () => {
    const services: Record<string, { rate: number; minimum: number }> = {};
    for (const [k, v] of Object.entries(rates)) {
      const rate = parseFloat(v.rate), minimum = parseFloat(v.minimum);
      if (!(rate > 0) || !(minimum >= 0)) return toast("Enter valid numbers for every rate", "error");
      services[k] = { rate, minimum };
    }
    const conditions: Record<string, number> = {};
    for (const [k, v] of Object.entries(conds)) {
      const pct = parseFloat(v);
      if (!(pct >= 0 && pct <= 200)) return toast("Extras must be between 0% and 200%", "error");
      conditions[k] = pct / 100;
    }
    act("rates", () => api("/owner/pricing", { method: "PUT", body: { services, conditions } }), "Rates updated");
  };

  const openJob = useCallback((id: string) => setPicking(id), []);

  const approved = (data?.contractors ?? []).filter((c) => c.vetting_status === "approved");
  const open = (data?.jobs ?? []).filter((j) => j.status === "open");
  const pending = (data?.contractors ?? []).filter((c) => c.vetting_status === "pending").length;
  const pins = open.filter((j) => j.lat != null && j.lng != null).map((j) => ({ id: j.id, lat: j.lat as number, lng: j.lng as number, label: `${j.service_label} · ${money(j.price)}` }));

  return (
    <View style={[styles.root, { paddingTop: insets.top }]} testID="office-dashboard">
      <View style={styles.topBar}>
        <Pressable testID="office-back-button" onPress={() => (router.canGoBack() ? router.back() : router.replace("/profile"))} style={styles.back} hitSlop={8}>
          <Ionicons name="chevron-back" size={24} color={colors.onSurface} />
        </Pressable>
        <Text style={styles.topTitle}>Office dashboard</Text>
        <View style={{ width: 44 }} />
      </View>
      <View style={{ paddingHorizontal: space.lg }}>
        <ChipRow
          testPrefix="office-tab"
          value={tab}
          onChange={setTab}
          items={[
            { key: "jobs", label: `Jobs${open.length ? ` (${open.length} open)` : ""}` },
            { key: "people", label: `Contractors${pending ? ` (${pending})` : ""}` },
            { key: "clients", label: "Clients" },
            { key: "disputes", label: `Disputes${data?.disputes.length ? ` (${data.disputes.length})` : ""}` },
            { key: "rates", label: "Rates" },
          ]}
        />
      </View>
      {!data ? (
        <Centered testID={error ? "office-error" : undefined}>
          {error ? <><Text style={styles.body}>{error}</Text><Button testID="office-retry-button" title="Retry" onPress={load} /></> : <ActivityIndicator color={colors.brandPrimary} />}
        </Centered>
      ) : (
        <KeyboardAwareScrollView
          bottomOffset={24}
          contentContainerStyle={{ padding: space.lg, paddingTop: 0, gap: space.md, paddingBottom: insets.bottom + space.xl }}
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={async () => { setRefreshing(true); await load(); setRefreshing(false); }} tintColor={colors.brandPrimary} />}
        >
          {tab === "jobs" ? (
            <>
              {pins.length ? <JobsMap pins={pins} onSelect={openJob} height={200} /> : null}
              {data.jobs.length === 0 ? <Text style={styles.body}>No jobs yet.</Text> : null}
              {[...open, ...data.jobs.filter((j) => j.status !== "open")].map((j) => (
                <View key={j.id} style={[styles.card, picking === j.id && { borderColor: colors.brandPrimary }]} testID={`office-job-${j.id}`}>
                  <Pressable onPress={() => setPicking(picking === j.id ? null : j.id)} style={{ gap: space.sm }}>
                    <View style={styles.between}>
                      <Text style={[styles.title, { flex: 1 }]} numberOfLines={1}>{j.service_label}{j.is_demo ? " · Sample" : ""}</Text>
                      <Text style={styles.title}>{money(j.price)}</Text>
                    </View>
                    <Text style={styles.body} numberOfLines={1}>{j.address}</Text>
                    <View style={styles.between}>
                      <StatusChip status={j.status} />
                      <Text style={styles.body}>Commission {money(j.platform_fee)}</Text>
                    </View>
                    <Text style={styles.body}>
                      Client: {j.customer_name}{j.contractor_name ? ` · Contractor: ${j.contractor_name}` : ""}{j.rating ? ` · ★ ${j.rating.stars}` : ""}
                    </Text>
                  </Pressable>
                  {j.status === "open" && picking === j.id ? (
                    <View style={{ gap: space.sm }} testID="allocate-list">
                      <Text style={styles.label}>Allocate to (best rated first)</Text>
                      {approved.length === 0 ? <Text style={styles.body}>No approved contractors yet.</Text> : null}
                      {approved.map((c) => (
                        <View key={c.user_id} style={styles.between}>
                          <View style={{ flex: 1 }}>
                            <Text style={styles.name} numberOfLines={1}>{c.name}</Text>
                            <View style={styles.rowC}><Stars value={c.rating} size={14} /><Text style={styles.body}>{c.rating.toFixed(1)} ({c.rating_count})</Text></View>
                          </View>
                          <Button testID={`allocate-${j.id}-${c.user_id}`} title="Assign" style={styles.small} loading={busy === `assign-${c.user_id}`} onPress={() => act(`assign-${c.user_id}`, () => api(`/owner/jobs/${j.id}/assign`, { body: { contractor_id: c.user_id } }), `Assigned to ${c.name} — client charged`)} />
                        </View>
                      ))}
                    </View>
                  ) : j.status === "open" ? (
                    <Text style={styles.link}>Tap to allocate a contractor</Text>
                  ) : null}
                </View>
              ))}
            </>
          ) : null}

          {tab === "people" ? (
            <>
              {data.contractors.length === 0 ? <Text style={styles.body}>No contractor applications yet.</Text> : null}
              {data.contractors.map((c) => (
                <View key={c.user_id} style={styles.card} testID={`office-contractor-${c.user_id}`}>
                  <View style={styles.between}>
                    <Text style={[styles.title, { flex: 1 }]} numberOfLines={1}>{c.name}</Text>
                    <Text style={[styles.badge, { color: c.vetting_status === "approved" ? colors.success : c.vetting_status === "rejected" ? colors.error : colors.onSurface }]}>{c.vetting_status.toUpperCase()}</Text>
                  </View>
                  <View style={styles.rowC}><Stars value={c.rating} size={16} /><Text style={styles.body}>{c.rating.toFixed(1)} · {c.rating_count} rating{c.rating_count === 1 ? "" : "s"}</Text></View>
                  <Text style={styles.body}>{c.email} · {c.vetting?.phone}</Text>
                  <Text style={styles.body}>{c.vetting?.experience}</Text>
                  {c.vetting?.id_photo ? <Image source={{ uri: fileUrl(c.vetting.id_photo) }} style={styles.idPhoto} contentFit="cover" testID="contractor-id-photo" /> : <Text style={styles.body}>No ID photo on file.</Text>}
                  <View style={{ flexDirection: "row", gap: space.sm }}>
                    {c.vetting_status !== "rejected" ? <Button testID={`reject-${c.user_id}`} title={c.vetting_status === "approved" ? "Remove approval" : "Reject"} variant="ghost" style={{ flex: 1 }} loading={busy === `no-${c.user_id}`} onPress={() => act(`no-${c.user_id}`, () => api(`/owner/contractors/${c.user_id}/decision`, { body: { approve: false } }), "Contractor not approved")} /> : null}
                    {c.vetting_status !== "approved" ? <Button testID={`approve-${c.user_id}`} title="Approve" style={{ flex: 1 }} loading={busy === `ok-${c.user_id}`} onPress={() => act(`ok-${c.user_id}`, () => api(`/owner/contractors/${c.user_id}/decision`, { body: { approve: true } }), "Contractor approved")} /> : null}
                  </View>
                </View>
              ))}
            </>
          ) : null}

          {tab === "clients" ? (
            <>
              <View style={styles.card} testID="rewards-report">
                <Text style={styles.title}>Discounts given</Text>
                {data.rewards.map((r) => (
                  <View key={r.kind} style={styles.between} testID={`rewards-${r.kind}`}>
                    <Text style={[styles.name, { flex: 1 }]}>{REWARD_LABEL[r.kind]}</Text>
                    <Text style={styles.body}>{r.jobs} job{r.jobs === 1 ? "" : "s"}</Text>
                    <Text style={[styles.name, { width: 80, textAlign: "right" }]}>{money(r.cost)}</Text>
                  </View>
                ))}
                <View style={styles.between}>
                  <Text style={[styles.title, { flex: 1 }]}>Total cost to the app</Text>
                  <Text style={styles.title} testID="rewards-total">{money(data.rewards.reduce((t, r) => t + r.cost, 0))}</Text>
                </View>
                <Text style={styles.body}>Each discount is 15% off, paid from the app&apos;s 30%. Cancelled jobs are not counted.</Text>
              </View>
              <Text style={styles.body}>Clients rated by contractors, lowest first. Clients never see these ratings.</Text>
              {data.clients.length === 0 ? <Text style={styles.body} testID="clients-empty">No client ratings yet. Every client starts at 5.0.</Text> : null}
              {data.clients.map((c) => (
                <View key={c.user_id} style={[styles.card, c.client_rating < 3.5 && { borderColor: colors.error }]} testID={`office-client-${c.user_id}`}>
                  <View style={styles.between}>
                    <Text style={[styles.title, { flex: 1 }]} numberOfLines={1}>{c.name}</Text>
                    {c.client_rating < 3.5 ? <Text style={[styles.badge, { color: colors.error }]}>NEEDS REVIEW</Text> : null}
                  </View>
                  <View style={styles.rowC}><Stars value={c.client_rating} size={16} /><Text style={styles.body}>{c.client_rating.toFixed(1)} · {c.client_rating_count} rating{c.client_rating_count === 1 ? "" : "s"}</Text></View>
                  <Text style={styles.body}>{c.email}</Text>
                  {c.comments.filter((m) => m.comment).map((m, i) => (
                    <Text key={i} style={styles.body}>★ {m.stars} · {m.contractor_name}: “{m.comment}”</Text>
                  ))}
                  {c.posting_paused ? <Text style={[styles.badge, { color: colors.error }]} testID={`client-paused-${c.user_id}`}>PAUSED — CAN&apos;T POST NEW JOBS</Text> : null}
                  <Button
                    testID={`client-pause-${c.user_id}`}
                    title={c.posting_paused ? "Allow posting again" : "Pause new jobs"}
                    variant={c.posting_paused ? "primary" : "ghost"}
                    loading={busy === `pause-${c.user_id}`}
                    onPress={() => act(`pause-${c.user_id}`, () => api(`/owner/clients/${c.user_id}/pause`, { body: { paused: !c.posting_paused } }), c.posting_paused ? "Client can post again" : "Client paused")}
                  />
                </View>
              ))}
            </>
          ) : null}

          {tab === "disputes" ? (
            <>
              {data.disputes.length === 0 ? <Text style={styles.body} testID="disputes-empty">No open rating disputes.</Text> : null}
              {data.disputes.map((j) => (
                <View key={j.id} style={styles.card} testID={`office-dispute-${j.id}`}>
                  <Text style={styles.title}>{j.service_label} · {j.contractor_name}</Text>
                  <View style={styles.rowC}><Stars value={j.rating?.stars ?? 0} size={16} /><Text style={styles.body}>from {j.customer_name}</Text></View>
                  {j.rating?.comment ? <Text style={styles.body}>Client: “{j.rating.comment}”</Text> : null}
                  <Text style={styles.body}>Contractor: “{j.dispute?.reason}”</Text>
                  <Button testID={`dispute-view-${j.id}`} title="View job & photos" variant="ghost" onPress={() => router.push(`/job/${j.id}`)} />
                  <View style={{ flexDirection: "row", gap: space.sm }}>
                    <Button testID={`dispute-keep-${j.id}`} title="Keep rating" variant="secondary" style={{ flex: 1 }} loading={busy === `keep-${j.id}`} onPress={() => act(`keep-${j.id}`, () => api(`/owner/disputes/${j.id}/decision`, { body: { uphold: false } }), "Rating kept")} />
                    <Button testID={`dispute-remove-${j.id}`} title="Remove rating" style={{ flex: 1 }} loading={busy === `rm-${j.id}`} onPress={() => act(`rm-${j.id}`, () => api(`/owner/disputes/${j.id}/decision`, { body: { uphold: true } }), "Rating removed from score")} />
                  </View>
                </View>
              ))}
            </>
          ) : null}

          {tab === "rates" ? (
            <>
              <Text style={styles.body}>
                Prices are area × rate (never below the minimum), plus condition surcharges. Contractors keep 70%, the app keeps 30%.
                {data.pricing.updated_at ? ` Last updated ${new Date(data.pricing.updated_at).toLocaleDateString()}.` : " Starting rates are based on typical US prices."}
              </Text>
              {(Object.keys(data.pricing.services) as Svc[]).map((k) => (
                <View key={k} style={styles.card}>
                  <Text style={styles.title}>{data.pricing.services[k].label}</Text>
                  <View style={{ flexDirection: "row", gap: space.md }}>
                    <View style={{ flex: 1, gap: 4 }}>
                      <Text style={styles.label}>$ per sq ft</Text>
                      <TextInput testID={`rate-${k}-input`} value={rates[k]?.rate ?? ""} onChangeText={(t) => setRates((r) => ({ ...r, [k]: { ...r[k], rate: t.replace(/[^0-9.]/g, "") } }))} keyboardType="decimal-pad" style={styles.field} />
                    </View>
                    <View style={{ flex: 1, gap: 4 }}>
                      <Text style={styles.label}>Minimum $</Text>
                      <TextInput testID={`minimum-${k}-input`} value={rates[k]?.minimum ?? ""} onChangeText={(t) => setRates((r) => ({ ...r, [k]: { ...r[k], minimum: t.replace(/[^0-9.]/g, "") } }))} keyboardType="decimal-pad" style={styles.field} />
                    </View>
                  </View>
                </View>
              ))}
              <View style={styles.card} testID="modifiers-card">
                <Text style={styles.title}>Extras (added on top of the base price)</Text>
                {Object.entries(data.pricing.conditions).map(([k, c]) => (
                  <View key={k} style={styles.between}>
                    <Text style={[styles.name, { flex: 1 }]}>{c.label}</Text>
                    <Text style={styles.body}>+</Text>
                    <TextInput testID={`modifier-${k}-input`} value={conds[k] ?? ""} onChangeText={(t) => setConds((r) => ({ ...r, [k]: t.replace(/[^0-9.]/g, "") }))} keyboardType="decimal-pad" style={[styles.field, { width: 80, textAlign: "right" }]} />
                    <Text style={styles.body}>%</Text>
                  </View>
                ))}
              </View>
              <Button testID="rates-save-button" title="Save rates and extras" onPress={saveRates} loading={busy === "rates"} />
              <View style={[styles.card, data.pricing.surge && { borderColor: colors.warning }]} testID="surge-card">
                <Text style={styles.title}>Storm surge</Text>
                {data.pricing.surge ? (
                  <>
                    <Text style={styles.body} testID="surge-active">
                      ON: snow jobs posted now cost ×{data.pricing.surge.multiplier} until {new Date(data.pricing.surge.until).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" })}. Contractors still keep 70%.
                    </Text>
                    <Button testID="surge-stop-button" title="End surge now" variant="ghost" loading={busy === "surge"} onPress={() => act("surge", () => api("/owner/surge", { body: { multiplier: 1 } }), "Storm surge ended")} />
                  </>
                ) : (
                  <>
                    <Text style={styles.body}>Multiplies the price of new snow jobs for a set time, so contractors earn more on heavy snow days. Jobs already posted keep their price. It switches off by itself.</Text>
                    <Text style={styles.label}>Multiplier</Text>
                    <ChipRow testPrefix="surge-mult" value={mult} onChange={setMult} items={[{ key: "1.25", label: "×1.25" }, { key: "1.5", label: "×1.5" }, { key: "2", label: "×2" }, { key: "2.5", label: "×2.5" }]} />
                    <Text style={styles.label}>For how long</Text>
                    <ChipRow testPrefix="surge-hours" value={hours} onChange={setHours} items={[{ key: "6", label: "6 hours" }, { key: "12", label: "12 hours" }, { key: "24", label: "24 hours" }, { key: "48", label: "48 hours" }]} />
                    <Button testID="surge-start-button" title={`Start ×${mult} surge for ${hours} hours`} icon="thunderstorm" loading={busy === "surge"} onPress={() => act("surge", () => api("/owner/surge", { body: { multiplier: parseFloat(mult), hours: parseInt(hours, 10) } }), "Storm surge is on")} />
                  </>
                )}
              </View>
              <View style={styles.card} testID="auto-surge-card">
                <Text style={styles.title}>Automatic storm surge {data.auto_surge.enabled ? "· ON" : "· off"}</Text>
                <Text style={styles.body}>
                  We check the forecast every few hours where your recent snow jobs are. If today&apos;s snowfall reaches your trigger, the surge starts by itself with the limits below. At most once a day, and never over a surge that is already running.
                  {data.auto_surge.last_day ? ` Last started ${data.auto_surge.last_day} (${data.auto_surge.last_inches}" forecast).` : ""}
                </Text>
                <Text style={styles.label}>Start when snow forecast reaches</Text>
                <ChipRow testPrefix="auto-inches" value={auto.min_inches} onChange={(v) => setAuto((a) => ({ ...a, min_inches: v }))} items={[{ key: "3", label: '3"' }, { key: "6", label: '6"' }, { key: "10", label: '10"' }, { key: "15", label: '15"' }]} />
                <Text style={styles.label}>Multiplier</Text>
                <ChipRow testPrefix="auto-mult" value={auto.multiplier} onChange={(v) => setAuto((a) => ({ ...a, multiplier: v }))} items={[{ key: "1.25", label: "×1.25" }, { key: "1.5", label: "×1.5" }, { key: "2", label: "×2" }, { key: "2.5", label: "×2.5" }]} />
                <Text style={styles.label}>Runs for</Text>
                <ChipRow testPrefix="auto-hours" value={auto.hours} onChange={(v) => setAuto((a) => ({ ...a, hours: v }))} items={[{ key: "6", label: "6 hours" }, { key: "12", label: "12 hours" }, { key: "24", label: "24 hours" }]} />
                <View style={{ flexDirection: "row", gap: space.sm }}>
                  {data.auto_surge.enabled ? <Button testID="auto-surge-off-button" title="Turn off" variant="ghost" style={{ flex: 1 }} loading={busy === "auto-off"} onPress={() => saveAuto(false)} /> : null}
                  <Button testID="auto-surge-save-button" title={data.auto_surge.enabled ? "Save limits" : "Turn on"} style={{ flex: 1 }} loading={busy === "auto-on"} onPress={() => saveAuto(true)} />
                </View>
              </View>
              <View style={styles.card} testID="sample-data-card">
                <Text style={styles.title}>Sample data</Text>
                <Text style={styles.body}>{data.sample_jobs ? `${data.sample_jobs} sample job${data.sample_jobs > 1 ? "s" : ""} are in the app so you can try it out.` : "No sample jobs in the app."}</Text>
                {data.sample_jobs ? <Button testID="remove-samples-button" title="Remove sample jobs" variant="ghost" loading={busy === "samples"} onPress={() => act("samples", () => api("/owner/sample-data/remove", { method: "POST" }), "Sample jobs removed")} /> : null}
              </View>
            </>
          ) : null}
        </KeyboardAwareScrollView>
      )}
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  root: { flex: 1, backgroundColor: c.surface },
  topBar: { flexDirection: "row", alignItems: "center", paddingHorizontal: space.sm, height: 52 },
  back: { width: 44, height: 44, alignItems: "center", justifyContent: "center" },
  topTitle: { flex: 1, textAlign: "center", fontFamily: font.bold, fontSize: 17, color: c.onSurface },
  card: { backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, padding: space.lg, gap: space.sm, borderWidth: 1, borderColor: c.border },
  between: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: space.md },
  rowC: { flexDirection: "row", alignItems: "center", gap: space.sm },
  title: { fontFamily: font.bold, fontSize: 16, color: c.onSurface },
  name: { fontFamily: font.semibold, fontSize: 14, color: c.onSurface },
  body: { fontFamily: font.regular, fontSize: 13, lineHeight: 19, color: c.muted },
  label: { fontFamily: font.bold, fontSize: 13, color: c.onSurface },
  link: { fontFamily: font.semibold, fontSize: 13, color: c.brandPrimary },
  badge: { fontFamily: font.bold, fontSize: 11, letterSpacing: 1 },
  small: { minHeight: 44, paddingHorizontal: space.lg },
  idPhoto: { width: "100%", aspectRatio: 16 / 10, borderRadius: radius.md, backgroundColor: c.surfaceTertiary },
  field: { backgroundColor: c.surface, borderRadius: radius.md, borderWidth: 1, borderColor: c.border, paddingHorizontal: space.lg, height: 48, fontFamily: font.semibold, fontSize: 15, color: c.onSurface },
}));
