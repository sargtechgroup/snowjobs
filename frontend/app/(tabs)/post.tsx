import Ionicons from "@react-native-vector-icons/ionicons";
import { useRouter } from "expo-router";
import React, { useEffect, useMemo, useState } from "react";
import { ActivityIndicator, Pressable, Text, TextInput, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api, Job, money } from "@/src/api";
import { useAuth } from "@/src/auth";
import { setupCard } from "@/src/card";
import { Header } from "@/src/components/Header";
import { Button, useToast } from "@/src/components/ui";
import { font, radius, space } from "@/src/fonts";
import { usesNativeTabs } from "@/src/navigation";
import { makeStyles, useTheme } from "@/src/theme";

type Service = "snow" | "lawn" | "yard" | "junk" | "pressure_wash" | "gutter" | "pet_waste";
type Estimate = { lines: { label: string; amount: number }[]; total: number; contractor_share: number; platform_fee: number; surge: number | null; loyalty?: { ready: boolean; jobs_to_go: number; pct: number }; discount_kind?: "loyalty" | "referral" | "welcome" };

const SERVICES: { key: Service; label: string; icon: string }[] = [
  { key: "snow", label: "Snow", icon: "snow" },
  { key: "lawn", label: "Lawn", icon: "leaf" },
  { key: "yard", label: "Yard", icon: "flower" },
  { key: "junk", label: "Junk", icon: "trash" },
  { key: "pressure_wash", label: "Pressure Wash", icon: "water" },
  { key: "gutter", label: "Gutters", icon: "rainy" },
  { key: "pet_waste", label: "Dog Poop", icon: "paw" },
];
const CONDITIONS: { key: string; label: string; services: Service[] }[] = [
  { key: "ice", label: "Ice", services: ["snow"] },
  { key: "heavy_snow", label: "Heavy snow 6\"+", services: ["snow"] },
  { key: "salt", label: "Salt / de-icer", services: ["snow"] },
  { key: "overgrown", label: "Overgrown", services: ["lawn", "yard"] },
  { key: "leaves", label: "Leaf cleanup", services: ["lawn", "yard"] },
  { key: "debris", label: "Debris haul-away", services: ["yard"] },
  { key: "slope", label: "Steep slope", services: ["snow", "lawn", "yard"] },
  { key: "heavy_items", label: "Heavy items", services: ["junk"] },
  { key: "stairs", label: "Stairs / basement", services: ["junk"] },
  { key: "dump_fee", label: "Dump / disposal fee", services: ["junk"] },
  { key: "oil_stains", label: "Oil / rust stains", services: ["pressure_wash"] },
  { key: "moss_algae", label: "Moss / algae", services: ["pressure_wash"] },
  { key: "two_story", label: "2+ story height", services: ["pressure_wash", "gutter"] },
  { key: "heavy_debris", label: "Heavy clog", services: ["gutter"] },
  { key: "gutter_guards", label: "Gutter guards", services: ["gutter"] },
  { key: "multi_dog", label: "2+ dogs", services: ["pet_waste"] },
  { key: "tall_grass", label: "Tall grass", services: ["pet_waste"] },
  { key: "sanitizing", label: "Deodorize / sanitize", services: ["pet_waste"] },
];
const DUMPING_ITEMS: { key: string; label: string; fee: number; services: Service[] }[] = [
  { key: "mattress", label: "Mattress / Box Spring", fee: 25, services: ["junk"] },
  { key: "fridge_freezer", label: "Fridge / Freezer / AC (Freon)", fee: 40, services: ["junk"] },
  { key: "appliance", label: "Large Appliance (Washer/Dryer/Stove)", fee: 20, services: ["junk"] },
  { key: "electronics", label: "Electronics / TV / Monitor", fee: 15, services: ["junk"] },
  { key: "tires", label: "Tires (Car / Truck)", fee: 12, services: ["junk"] },
  { key: "sofa_furniture", label: "Sofa / Couch / Furniture", fee: 20, services: ["junk"] },
  { key: "paint_hazmat", label: "Paint Cans / Propane / Hazmat", fee: 15, services: ["junk"] },
  { key: "construction_debris", label: "Drywall / Shingles / Reno Debris (load)", fee: 45, services: ["junk", "yard"] },
  { key: "green_waste", label: "Yard / Brush / Tree Waste Dumping (load)", fee: 20, services: ["yard", "junk"] },
];
const PRESETS = [500, 1000, 2500, 5000];
const NOTE_CHIPS = [
  "Sidewalk",
  "Driveway",
  "Walkway",
  "Front Steps",
  "Back Yard",
  "Side Gate Unlocked",
  "Dog in Yard",
  "Garage / Alley",
];
const TIME_SLOTS = ["ASAP", "Today 9:00 AM", "Today 1:00 PM", "Today 5:00 PM", "Tomorrow 8:00 AM", "Tomorrow 12:00 PM"];

export default function PostScreen() {
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const router = useRouter();
  const toast = useToast();
  const { user, setUser } = useAuth();
  const [service, setService] = useState<Service>("snow");
  const [sqft, setSqft] = useState("1000");
  const [conds, setConds] = useState<string[]>([]);
  const [dumping, setDumping] = useState<Record<string, number>>({});
  const savedAddrOptions = useMemo(() => {
    const list: { key: string; label: string; address: string }[] = [];
    const u: any = user;
    if (u?.home_address?.address) list.push({ key: "home", label: `Home · ${u.home_address.address}`, address: u.home_address.address });
    for (const a of (u?.saved_addresses || []) as any[]) {
      if (a?.address) list.push({ key: a.id || a.address, label: `${a.label || "Service"} · ${a.address}`, address: a.address });
    }
    return list;
  }, [user]);
  const [address, setAddress] = useState((user as any)?.home_address?.address || "");
  const [when, setWhen] = useState("ASAP");
  const [noteTags, setNoteTags] = useState<string[]>([]);
  const [notes, setNotes] = useState("");
  const [maintFreq, setMaintFreq] = useState<"none" | "weekly" | "biweekly" | "monthly">("none");
  const [maintDay, setMaintDay] = useState<string>("Saturday");
  const [maintTime, setMaintTime] = useState<string>("Morning (8 AM - 12 PM)");
  const [est, setEst] = useState<Estimate | null>(null);
  const [estLoading, setEstLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  const sq = parseInt(sqft, 10) || 0;
  const valid = useMemo(() => conds.filter((c) => CONDITIONS.find((x) => x.key === c)?.services.includes(service)), [conds, service]);
  const validDumping = useMemo(() => {
    const out: Record<string, number> = {};
    for (const item of DUMPING_ITEMS) {
      if (item.services.includes(service) && (dumping[item.key] || 0) > 0) out[item.key] = dumping[item.key];
    }
    return out;
  }, [dumping, service]);

  useEffect(() => {
    if (sq < 50) return setEst(null);
    setEstLoading(true);
    const t = setTimeout(async () => {
      try {
        setEst(await api<Estimate>("/estimate", { body: { service, sqft: sq, conditions: valid, dumping_items: validDumping } }));
      } catch {
        setEst(null);
      } finally {
        setEstLoading(false);
      }
    }, 300);
    return () => clearTimeout(t);
  }, [service, sq, valid, validDumping]);

  const toggle = (k: string) => setConds((c) => (c.includes(k) ? c.filter((x) => x !== k) : [...c, k]));
  const toggleNoteTag = (tag: string) => setNoteTags((prev) => (prev.includes(tag) ? prev.filter((x) => x !== tag) : [...prev, tag]));
  const stepDumping = (k: string, delta: number) =>
    setDumping((prev) => {
      const next = Math.max(0, Math.min(25, (prev[k] || 0) + delta));
      const copy = { ...prev };
      if (next === 0) delete copy[k];
      else copy[k] = next;
      return copy;
    });

  const submit = async () => {
    if (address.trim().length < 3) return toast("Add the job address", "error");
    if (sq < 50) return toast("Area must be at least 50 sq ft", "error");
    const fullNotes = noteTags.length ? (notes.trim() ? `${noteTags.join(", ")} — ${notes.trim()}` : noteTags.join(", ")) : notes.trim();
    setSaving(true);
    try {
      const payload: Record<string, any> = {
        service,
        sqft: sq,
        conditions: valid,
        dumping_items: validDumping,
        address,
        notes: fullNotes,
        scheduled_for: when,
      };
      if (service === "lawn" && maintFreq !== "none") {
        payload.maintenance_frequency = maintFreq;
        payload.maintenance_day = maintDay;
        payload.maintenance_time = maintTime;
      }
      const job = await api<Job>("/jobs", { body: payload });
      toast(
        service === "lawn" && maintFreq !== "none"
          ? "First mow posted & recurring lawn schedule activated!"
          : "Job posted! Contractors can see it now.",
        "success"
      );
      setAddress((user as any)?.home_address?.address || ""); setNotes(""); setNoteTags([]); setWhen("ASAP"); setConds([]); setDumping({}); setMaintFreq("none");
      router.push(`/job/${job.id}`);
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setSaving(false);
    }
  };

  const addCard = async () => {
    if (!user) return;
    setSaving(true);
    try {
      const u = await setupCard(user);
      setUser(u);
      if (u.has_card) toast("Card saved", "success");
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setSaving(false);
    }
  };

  const bottomChrome = usesNativeTabs ? insets.bottom : 0;

  return (
    <View style={styles.root} testID="post-screen">
      <Header title="Post a job" subtitle="Instant estimate, before & after proof" />
      <KeyboardAwareScrollView bottomOffset={130} contentContainerStyle={{ padding: space.lg, gap: space.xl, paddingBottom: space.xl }}>
        {user?.posting_paused ? (
          <View style={[styles.breakdown, { borderColor: colors.error }]} testID="posting-paused-banner">
            <Text style={styles.label}>Your account is paused</Text>
            <Text style={styles.hint}>The office is reviewing your account, so you can&apos;t post new jobs right now. Jobs already under way carry on as normal. Please contact the office.</Text>
          </View>
        ) : null}
        <View style={styles.section}>
          <Text style={styles.label}>Service</Text>
          <View style={styles.serviceRow}>
            {SERVICES.map((s) => {
              const sel = s.key === service;
              return (
                <Pressable
                  key={s.key}
                  testID={`service-option-${s.key}`}
                  onPress={() => setService(s.key)}
                  style={[styles.service, sel && { backgroundColor: colors.brandPrimary, borderColor: colors.brandPrimary }]}
                >
                  <Ionicons name={s.icon as any} size={18} color={sel ? colors.onBrandPrimary : colors.brandPrimary} />
                  <Text numberOfLines={1} style={[styles.serviceText, { color: sel ? colors.onBrandPrimary : colors.onSurface }]}>
                    {s.label}
                  </Text>
                </Pressable>
              );
            })}
          </View>
        </View>

        <View style={styles.section}>
          <Text style={styles.label}>Area size (sq ft)</Text>
          <View style={styles.inputRow}>
            <Ionicons name="resize-outline" size={20} color={colors.muted} />
            <TextInput testID="sqft-input" value={sqft} onChangeText={(t) => setSqft(t.replace(/[^0-9]/g, "").slice(0, 6))} keyboardType="number-pad" style={styles.input} placeholder="1000" placeholderTextColor={colors.muted} />
            <Text style={styles.unit}>sq ft</Text>
          </View>
          <View style={styles.presetRow}>
            {PRESETS.map((p) => (
              <Pressable key={p} testID={`sqft-preset-${p}`} onPress={() => setSqft(String(p))} style={[styles.preset, sq === p && { borderColor: colors.brandPrimary, backgroundColor: colors.brandTertiary }]}>
                <Text style={styles.presetText}>{p.toLocaleString()}</Text>
              </Pressable>
            ))}
          </View>
          <Text style={styles.hint}>
            {service === "junk"
              ? "Tip: a small pile is ~100 sq ft, a 1-car garage cleanout is ~250–400 sq ft. Only truck-equipped contractors can accept Junk Removal."
              : "Tip: a 2-car driveway is about 600 sq ft, an average front lawn ~2,500."}
          </Text>
        </View>

        <View style={styles.section}>
          <Text style={styles.label}>Conditions</Text>
          <View style={styles.condWrap}>
            {CONDITIONS.filter((c) => c.services.includes(service)).map((c) => {
              const sel = conds.includes(c.key);
              return (
                <Pressable key={c.key} testID={`condition-${c.key}`} onPress={() => toggle(c.key)} style={[styles.cond, sel && { backgroundColor: colors.brandSecondary, borderColor: colors.brandPrimary }]}>
                  <Ionicons name={sel ? "checkmark-circle" : "add-circle-outline"} size={16} color={colors.brandPrimary} />
                  <Text style={styles.condText}>{c.label}</Text>
                </Pressable>
              );
            })}
          </View>
        </View>

        {service === "lawn" ? (
          <View style={[styles.breakdown, { borderColor: maintFreq !== "none" ? colors.brandPrimary : colors.border }]}>
            <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
              <Ionicons name="calendar" size={18} color={colors.brandPrimary} />
              <Text style={styles.label}>Scheduled Lawn Maintenance (Lawn Only)</Text>
            </View>
            <Text style={styles.hint}>
              Keep your lawn cut on autopilot. Choose a recurring schedule or keep it as a one-time mow. Pause or cancel anytime in My Jobs.
            </Text>
            <View style={styles.condWrap}>
              {([
                { key: "none", label: "One-Time Mow" },
                { key: "weekly", label: "Weekly" },
                { key: "biweekly", label: "Every 2 Weeks" },
                { key: "monthly", label: "Monthly" },
              ] as const).map((opt) => {
                const active = maintFreq === opt.key;
                return (
                  <Pressable
                    key={opt.key}
                    onPress={() => setMaintFreq(opt.key)}
                    style={[styles.cond, active && { backgroundColor: colors.brandPrimary, borderColor: colors.brandPrimary }]}
                  >
                    <Text style={[styles.condText, active && { color: colors.onBrandPrimary }]}>{opt.label}</Text>
                  </Pressable>
                );
              })}
            </View>
            {maintFreq !== "none" ? (
              <View style={{ gap: space.sm, marginTop: 4 }}>
                <Text style={[styles.hint, { fontWeight: "700", color: colors.onSurface }]}>Preferred Day</Text>
                <View style={styles.condWrap}>
                  {["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].map((d) => {
                    const active = maintDay === d;
                    return (
                      <Pressable
                        key={d}
                        onPress={() => setMaintDay(d)}
                        style={[styles.cond, { height: 32, paddingHorizontal: 10 }, active && { backgroundColor: colors.brandSecondary, borderColor: colors.brandPrimary }]}
                      >
                        <Text style={styles.condText}>{d.slice(0, 3)}</Text>
                      </Pressable>
                    );
                  })}
                </View>
                <Text style={[styles.hint, { fontWeight: "700", color: colors.onSurface }]}>Preferred Time Window</Text>
                <View style={styles.condWrap}>
                  {["Morning (8 AM - 12 PM)", "Afternoon (12 PM - 5 PM)", "Evening (5 PM - 8 PM)"].map((tw) => {
                    const active = maintTime === tw;
                    return (
                      <Pressable
                        key={tw}
                        onPress={() => setMaintTime(tw)}
                        style={[styles.cond, active && { backgroundColor: colors.brandSecondary, borderColor: colors.brandPrimary }]}
                      >
                        <Text style={styles.condText}>{tw}</Text>
                      </Pressable>
                    );
                  })}
                </View>
                <Text style={[styles.hint, { color: colors.brandPrimary }]}>
                  First visit posts now; next {maintFreq === "weekly" ? "weekly" : maintFreq === "biweekly" ? "bi-weekly" : "monthly"} mow schedules automatically on {maintDay}s ({maintTime}).
                </Text>
              </View>
            ) : null}
          </View>
        ) : null}

        {DUMPING_ITEMS.some((d) => d.services.includes(service)) ? (
          <View style={styles.section}>
            <Text style={styles.label}>Canadian Dumping &amp; Disposal Fees (optional)</Text>
            <Text style={styles.hint}>Select any items requiring municipal landfill or recycling transfer-station disposal fees (CAD).</Text>
            <View style={{ gap: space.sm }}>
              {DUMPING_ITEMS.filter((d) => d.services.includes(service)).map((d) => {
                const qty = dumping[d.key] || 0;
                return (
                  <View
                    key={d.key}
                    style={{
                      flexDirection: "row",
                      alignItems: "center",
                      justifyContent: "space-between",
                      padding: space.md,
                      borderRadius: radius.md,
                      borderWidth: 1,
                      borderColor: qty > 0 ? colors.brandPrimary : colors.border,
                      backgroundColor: qty > 0 ? colors.brandTertiary : colors.surfaceCard,
                    }}
                  >
                    <View style={{ flex: 1, paddingRight: space.sm }}>
                      <Text style={[styles.condText, { fontWeight: "700" }]}>{d.label}</Text>
                      <Text style={styles.hint}>+${d.fee} CAD each</Text>
                    </View>
                    <View style={{ flexDirection: "row", alignItems: "center", gap: space.sm }}>
                      <Pressable
                        onPress={() => stepDumping(d.key, -1)}
                        style={{ width: 32, height: 32, borderRadius: 16, borderWidth: 1, borderColor: colors.border, alignItems: "center", justifyContent: "center", backgroundColor: colors.surfaceCard }}
                      >
                        <Text style={{ fontSize: 18, fontWeight: "700", color: colors.onSurface }}>−</Text>
                      </Pressable>
                      <Text style={{ minWidth: 22, textAlign: "center", fontWeight: "800", color: colors.onSurface }}>{qty}</Text>
                      <Pressable
                        onPress={() => stepDumping(d.key, 1)}
                        style={{ width: 32, height: 32, borderRadius: 16, backgroundColor: colors.brandPrimary, alignItems: "center", justifyContent: "center" }}
                      >
                        <Text style={{ fontSize: 18, fontWeight: "700", color: colors.onBrandPrimary }}>+</Text>
                      </Pressable>
                    </View>
                  </View>
                );
              })}
            </View>
          </View>
        ) : null}

        <View style={styles.section}>
          <Text style={styles.label}>Service Address</Text>
          {savedAddrOptions.length > 0 ? (
            <View style={{ gap: 6, marginBottom: 6 }}>
              {savedAddrOptions.map((opt) => {
                const active = address === opt.address;
                return (
                  <Pressable
                    key={opt.key}
                    onPress={() => setAddress(opt.address)}
                    style={[styles.cond, { justifyContent: "space-between", width: "100%" }, active && { backgroundColor: colors.brandSecondary, borderColor: colors.brandPrimary }]}
                  >
                    <Text style={[styles.condText, { flex: 1 }]} numberOfLines={1}>{opt.label}</Text>
                    <Ionicons name={active ? "checkmark-circle" : "ellipse-outline"} size={16} color={colors.brandPrimary} />
                  </Pressable>
                );
              })}
            </View>
          ) : null}
          <TextInput testID="address-input" value={address} onChangeText={setAddress} placeholder="123 Maple St, Edmonton, AB" placeholderTextColor={colors.muted} style={styles.field} />

          <Text style={styles.label}>Preferred Date &amp; Time</Text>
          <View style={styles.condWrap}>
            {TIME_SLOTS.map((slot) => {
              const sel = when === slot;
              return (
                <Pressable key={slot} onPress={() => setWhen(slot)} style={[styles.cond, sel && { backgroundColor: colors.brandSecondary, borderColor: colors.brandPrimary }]}>
                  <Text style={styles.condText}>{slot}</Text>
                </Pressable>
              );
            })}
          </View>
          <TextInput testID="when-input" value={when} onChangeText={setWhen} placeholder="Or type custom date & time…" placeholderTextColor={colors.muted} style={styles.field} />

          <Text style={styles.label}>Areas &amp; Notes (Tap to add)</Text>
          <View style={styles.condWrap}>
            {NOTE_CHIPS.map((tag) => {
              const sel = noteTags.includes(tag);
              return (
                <Pressable key={tag} onPress={() => toggleNoteTag(tag)} style={[styles.cond, sel && { backgroundColor: colors.brandSecondary, borderColor: colors.brandPrimary }]}>
                  <Ionicons name={sel ? "checkmark-circle" : "add-circle-outline"} size={15} color={colors.brandPrimary} />
                  <Text style={styles.condText}>{tag}</Text>
                </Pressable>
              );
            })}
          </View>
          <TextInput testID="notes-input" value={notes} onChangeText={setNotes} placeholder="Gate code, where to pile snow, extra details…" placeholderTextColor={colors.muted} style={[styles.field, { height: 88, textAlignVertical: "top", paddingTop: space.md }]} multiline />
        </View>

        {est ? (
          <View style={styles.breakdown} testID="estimate-breakdown">
            {est.lines.map((l) => (
              <View key={l.label} style={styles.lineRow}>
                <Text style={styles.lineLabel}>{l.label}</Text>
                <Text style={styles.lineAmt}>{money(l.amount)}</Text>
              </View>
            ))}
            {est.loyalty ? (
              <Text style={[styles.hint, { color: colors.brandPrimary }]} testID="loyalty-note">
                {est.discount_kind === "welcome" ? "Welcome! Your neighbour's invite gives you a discount on your first job." : est.discount_kind === "referral" ? "Thanks for inviting a neighbour: a discount is applied to this job." : est.loyalty.ready ? "Thank you for booking with us: loyalty discount applied to this job." : `${est.loyalty.jobs_to_go} more finished job${est.loyalty.jobs_to_go === 1 ? "" : "s"} until a loyalty discount on your next one.`}
              </Text>
            ) : null}
            {est.surge ? <Text style={[styles.hint, { color: colors.onSurface }]} testID="surge-notice">Storm surge is on: snow jobs cost ×{est.surge} right now because of heavy snow. It ends automatically.</Text> : null}
            <Text style={styles.hint}>
              A temporary authorization hold is placed on your card when you post and is captured once a contractor accepts. Cancelling before acceptance is free; cancelling after acceptance incurs a cancellation fee.
            </Text>
          </View>
        ) : null}
      </KeyboardAwareScrollView>

      <View style={[styles.footer, { paddingBottom: bottomChrome + space.md }]}>
        <View style={{ flex: 1 }}>
          <Text style={styles.estLabel}>Estimate</Text>
          {estLoading && !est ? <ActivityIndicator color={colors.brandPrimary} /> : <Text style={styles.estValue} testID="estimate-total">{est ? money(est.total) : "—"}</Text>}
        </View>
        {user?.has_card ? (
          <Button testID="post-job-submit-button" title="Request job" onPress={submit} loading={saving} disabled={!est || !!user?.posting_paused} style={{ paddingHorizontal: space.xl }} />
        ) : (
          <Button testID="post-add-card-button" title="Add card to post" icon="card" onPress={addCard} loading={saving} />
        )}
      </View>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  root: { flex: 1, backgroundColor: c.surface },
  section: { gap: space.sm },
  label: { fontFamily: font.bold, fontSize: 14, color: c.onSurface },
  serviceRow: { flexDirection: "row", flexWrap: "wrap", gap: space.sm },
  service: { flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 8, height: 44, paddingHorizontal: 14, borderRadius: radius.md, borderWidth: 1, borderColor: c.border, backgroundColor: c.surfaceSecondary },
  serviceText: { fontFamily: font.bold, fontSize: 13.5 },
  inputRow: { flexDirection: "row", alignItems: "center", gap: space.sm, backgroundColor: c.surfaceSecondary, borderRadius: radius.md, borderWidth: 1, borderColor: c.border, paddingHorizontal: space.lg, height: 56 },
  input: { flex: 1, fontFamily: font.bold, fontSize: 20, color: c.onSurface, height: "100%" },
  unit: { fontFamily: font.medium, color: c.muted },
  presetRow: { flexDirection: "row", gap: space.sm },
  preset: { flex: 1, height: 36, borderRadius: radius.pill, borderWidth: 1, borderColor: c.border, alignItems: "center", justifyContent: "center", backgroundColor: c.surfaceSecondary },
  presetText: { fontFamily: font.semibold, fontSize: 13, color: c.onSurface },
  hint: { fontFamily: font.regular, fontSize: 12, color: c.muted, lineHeight: 17 },
  condWrap: { flexDirection: "row", flexWrap: "wrap", gap: space.sm },
  cond: { flexDirection: "row", alignItems: "center", gap: 6, height: 36, paddingHorizontal: space.md, borderRadius: radius.pill, borderWidth: 1, borderColor: c.border, backgroundColor: c.surfaceSecondary },
  condText: { fontFamily: font.semibold, fontSize: 13, color: c.onSurface },
  field: { backgroundColor: c.surfaceSecondary, borderRadius: radius.md, borderWidth: 1, borderColor: c.border, paddingHorizontal: space.lg, height: 52, fontFamily: font.regular, fontSize: 15, color: c.onSurface },
  breakdown: { backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, padding: space.lg, gap: space.sm, borderWidth: 1, borderColor: c.border },
  lineRow: { flexDirection: "row", justifyContent: "space-between", gap: space.md },
  lineLabel: { fontFamily: font.medium, fontSize: 14, color: c.onSurface, flex: 1 },
  lineAmt: { fontFamily: font.semibold, fontSize: 14, color: c.onSurface },
  divider: { height: 1, backgroundColor: c.divider },
  footer: { flexDirection: "row", alignItems: "center", gap: space.lg, paddingHorizontal: space.lg, paddingTop: space.md, backgroundColor: c.surfaceSecondary, borderTopWidth: 1, borderTopColor: c.border },
  estLabel: { fontFamily: font.medium, fontSize: 12, color: c.muted },
  estValue: { fontFamily: font.extrabold, fontSize: 26, color: c.onSurface },
}));
