import { useFocusEffect, useRouter } from "expo-router";
import React, { useCallback, useState } from "react";
import Ionicons from "@react-native-vector-icons/ionicons";
import { ActivityIndicator, FlatList, Pressable, RefreshControl, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api, Job } from "@/src/api";
import { useAuth } from "@/src/auth";
import { ChipRow } from "@/src/components/Chips";
import { Header } from "@/src/components/Header";
import { JobCard } from "@/src/components/JobCard";
import { Button, Centered, EmptyState } from "@/src/components/ui";
import { font, space } from "@/src/fonts";
import { usesNativeTabs } from "@/src/navigation";
import { useTheme } from "@/src/theme";

type Filter = "active" | "past";
const ACTIVE = ["open", "accepted", "in_progress"];

export default function JobsScreen() {
  const { user } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const router = useRouter();
  const isPro = user?.role === "contractor";
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [filter, setFilter] = useState<Filter>("active");
  const [snow, setSnow] = useState<{ date: string; inches: number; address: string } | null>(null);

  const load = useCallback(async () => {
    try {
      setJobs(await api<Job[]>("/jobs/mine"));
      setError(null);
    } catch (e: any) {
      setError(e.message);
    }
  }, []);

  useFocusEffect(useCallback(() => {
    load();
    if (!isPro) api<{ alert: typeof snow }>("/snow-forecast").then((r) => setSnow(r.alert)).catch(() => {});
  }, [load, isPro]));

  const list = (jobs ?? []).filter((j) => (filter === "active" ? ACTIVE.includes(j.status) : !ACTIVE.includes(j.status)));
  const bottomChrome = usesNativeTabs ? insets.bottom : 0;

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="jobs-screen">
      <Header title={isPro ? "My gigs" : "My jobs"} subtitle={isPro ? "Jobs you've accepted" : "Track every request"}>
        <ChipRow
          testPrefix="jobs-filter"
          value={filter}
          onChange={setFilter}
          items={[{ key: "active", label: "Active" }, { key: "past", label: "Past" }]}
        />
      </Header>
      {!isPro && snow ? (
        <Pressable testID="snow-alert-banner" onPress={() => router.push("/post")} style={{ flexDirection: "row", alignItems: "center", gap: space.sm, marginHorizontal: space.lg, marginTop: space.md, padding: space.md, minHeight: 48, borderRadius: 12, backgroundColor: colors.brandSecondary }}>
          <Ionicons name="snow" size={20} color={colors.brandPrimary} />
          <Text style={{ flex: 1, fontFamily: font.semibold, fontSize: 13, lineHeight: 18, color: colors.onBrandSecondary }}>
            About {snow.inches}&quot; of snow is forecast for {new Date(`${snow.date}T12:00:00`).toLocaleDateString([], { weekday: "long" })} at {snow.address}. Book now to get ahead of the rush.
          </Text>
          <Text style={{ fontFamily: font.bold, fontSize: 13, color: colors.brandPrimary }}>Book</Text>
        </Pressable>
      ) : null}
      {jobs === null && !error ? (
        <Centered><ActivityIndicator color={colors.brandPrimary} /></Centered>
      ) : error ? (
        <Centered testID="jobs-error">
          <Text style={{ fontFamily: font.medium, color: colors.onSurface }}>{error}</Text>
          <Button testID="jobs-retry-button" title="Retry" onPress={load} />
        </Centered>
      ) : (
        <FlatList
          data={list}
          keyExtractor={(j) => j.id}
          contentContainerStyle={{ padding: space.lg, gap: space.md, paddingBottom: bottomChrome + space.xl, flexGrow: 1 }}
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={async () => { setRefreshing(true); await load(); setRefreshing(false); }} tintColor={colors.brandPrimary} />}
          renderItem={({ item, index }) => <JobCard job={item} index={index} showPayout={isPro} />}
          ListEmptyComponent={
            <EmptyState
              testID="jobs-empty"
              icon={isPro ? "construct-outline" : "leaf-outline"}
              title={filter === "active" ? "No active jobs" : "Nothing here yet"}
              body={isPro ? "Accept a gig from Find to see it here." : "Post a job and get a price instantly."}
              action={
                filter === "active" ? (
                  <Button testID="jobs-empty-cta" title={isPro ? "Find gigs" : "Post a job"} onPress={() => router.push(isPro ? "/find" : "/post")} />
                ) : undefined
              }
            />
          }
        />
      )}
    </View>
  );
}
