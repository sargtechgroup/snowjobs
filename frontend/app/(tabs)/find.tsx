import Ionicons from "@react-native-vector-icons/ionicons";
import { useFocusEffect, useRouter } from "expo-router";
import React, { useCallback, useState } from "react";
import { ActivityIndicator, FlatList, Pressable, RefreshControl, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api, Job, money } from "@/src/api";
import { useAuth } from "@/src/auth";
import { JobsMap } from "@/src/components/JobsMap";
import { Coords, milesBetween, NearbyToggle } from "@/src/components/Nearby";
import { VettingForm } from "@/src/components/VettingForm";
import { ChipRow } from "@/src/components/Chips";
import { Header } from "@/src/components/Header";
import { JobCard } from "@/src/components/JobCard";
import { Button, Centered, EmptyState, useToast } from "@/src/components/ui";
import { font, space } from "@/src/fonts";
import { usesNativeTabs } from "@/src/navigation";
import { useSubscription } from "@/src/revenuecat";
import { useTheme } from "@/src/theme";

const EARLY_MS = 30 * 60 * 1000;

type F = "" | "snow" | "lawn" | "yard" | "junk";

export default function FindScreen() {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const router = useRouter();
  const { user, refresh } = useAuth();
  const approved = user?.vetting_status === "approved";
  const { isSubscribed } = useSubscription();
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<F>("");
  const [refreshing, setRefreshing] = useState(false);
  const [cutoff, setCutoff] = useState("");
  const [surge, setSurge] = useState<{ multiplier: number; until: string } | null>(null);
  const [accepting, setAccepting] = useState<string | null>(null);

  const load = useCallback(async (f: F) => {
    try {
      setJobs(await api<Job[]>(`/jobs/open${f ? `?service=${f}` : ""}`));
      api<{ surge: typeof surge }>("/pricing").then((p) => setSurge(p.surge)).catch(() => {});
      setCutoff(new Date(Date.now() - EARLY_MS).toISOString());
      setError(null);
    } catch (e: any) {
      setError(e.message);
    }
  }, []);

  useFocusEffect(useCallback(() => {
    if (approved) load(filter);
    else refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load, filter, approved]));

  const openJob = useCallback((id: string) => router.push(`/job/${id}`), [router]);

  const accept = async (id: string) => {
    setAccepting(id);
    try {
      await api(`/jobs/${id}/accept`, { method: "POST" });
      toast("Gig accepted! Find it in Jobs.", "success");
      load(filter);
    } catch (e: any) {
      toast(e.message, "error");
      load(filter);
    } finally {
      setAccepting(null);
    }
  };

  const [coords, setCoords] = useState<Coords | null>(null);
  const dist = (j: Job) => (coords && j.lat != null && j.lng != null ? milesBetween(coords, { lat: j.lat, lng: j.lng }) : undefined);
  // YardHero Plus: members see gigs as soon as they're posted; everyone else 30 minutes later.
  const early = isSubscribed ? [] : (jobs ?? []).filter((j) => !!cutoff && j.created_at > cutoff && !j.offered_to?.includes(user?.user_id ?? ""));
  const visible = (jobs ?? []).filter((j) => !early.includes(j));
  const sorted = coords ? [...visible].sort((a, b) => (dist(a) ?? Infinity) - (dist(b) ?? Infinity)) : visible;

  const pins = visible.filter((j) => j.lat != null && j.lng != null).map((j) => ({ id: j.id, lat: j.lat as number, lng: j.lng as number, label: `${j.service_label} · ${money(j.contractor_share)} payout` }));
  const bottomChrome = usesNativeTabs ? insets.bottom : 0;

  if (user?.vetting_status !== "approved") {
    return (
      <View style={{ flex: 1, backgroundColor: colors.surface }} testID="find-screen">
        <Header title="Find gigs" subtitle="Contractor check" />
        <VettingForm />
      </View>
    );
  }

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="find-screen">
      <Header title="Find gigs" subtitle="Open jobs near you">
        <ChipRow
          testPrefix="find-filter"
          value={filter}
          onChange={setFilter}
          items={[{ key: "", label: "All" }, { key: "snow", label: "Snow" }, { key: "lawn", label: "Lawn" }, { key: "yard", label: "Yard" }, { key: "junk", label: "Junk" }]}
        />
      </Header>
      {jobs === null && !error ? (
        <Centered><ActivityIndicator color={colors.brandPrimary} /></Centered>
      ) : error ? (
        <Centered testID="find-error">
          <Text style={{ fontFamily: font.medium, color: colors.onSurface }}>{error}</Text>
          <Button testID="find-retry-button" title="Retry" onPress={() => load(filter)} />
        </Centered>
      ) : (
        <FlatList
          data={sorted}
          keyExtractor={(j) => j.id}
          contentContainerStyle={{ padding: space.lg, gap: space.md, paddingBottom: bottomChrome + space.xl, flexGrow: 1 }}
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={async () => { setRefreshing(true); await load(filter); setRefreshing(false); }} tintColor={colors.brandPrimary} />}
          renderItem={({ item, index }) => (
            <JobCard
              job={item}
              index={index}
              showPayout
              distance={dist(item)}
              footer={
                <Button testID={`accept-job-${item.id}`} title="Accept gig" icon="checkmark" loading={accepting === item.id} onPress={() => accept(item.id)} />
              }
            />
          )}
          ListHeaderComponent={
            <View style={{ gap: space.md }}>
              {pins.length ? <JobsMap pins={pins} onSelect={openJob} /> : null}
              {surge ? (
                <View testID="surge-banner" style={{ flexDirection: "row", alignItems: "center", gap: space.sm, minHeight: 48, padding: space.md, borderRadius: 12, backgroundColor: colors.warning }}>
                  <Ionicons name="thunderstorm" size={20} color={colors.onWarning} />
                  <Text style={{ flex: 1, fontFamily: font.bold, fontSize: 13, lineHeight: 18, color: colors.onWarning }}>
                    Storm surge ×{surge.multiplier} is on until {new Date(surge.until).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" })}. New snow gigs pay more right now.
                  </Text>
                </View>
              ) : null}
              {early.length ? (
                <Pressable testID="early-access-banner" onPress={() => router.push("/paywall")} style={{ flexDirection: "row", alignItems: "center", gap: space.sm, minHeight: 48, padding: space.md, borderRadius: 12, backgroundColor: colors.brandSecondary }}>
                  <Text style={{ flex: 1, fontFamily: font.semibold, fontSize: 13, color: colors.onBrandSecondary }}>{early.length} new gig{early.length > 1 ? "s" : ""} just posted. Plus members see them now; you&apos;ll see them within 30 minutes.</Text>
                  <Text style={{ fontFamily: font.bold, fontSize: 13, color: colors.brandPrimary }}>Get Plus</Text>
                </Pressable>
              ) : null}
              {jobs?.length ? <NearbyToggle coords={coords} onCoords={setCoords} /> : null}
            </View>
          }
          ListEmptyComponent={<EmptyState testID="find-empty" icon="hammer-outline" title="No open gigs right now" body="Pull down to refresh. New jobs show up as customers post them." />}
        />
      )}
    </View>
  );
}
