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
import { Button, Centered, EmptyState, useToast } from "@/src/components/ui";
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
  const [snow, setSnow] = useState<{ date: string; inches: number; address: string; book_job_id: string | null; already_booked_job_id: string | null; contractor_name: string | null } | null>(null);
  const [booking, setBooking] = useState(false);
  const toast = useToast();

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
  const snowTap = async () => {
    if (!snow) return;
    if (snow.already_booked_job_id) return router.push(`/job/${snow.already_booked_job_id}`);
    if (!snow.book_job_id) return router.push("/post");
    setBooking(true);
    try {
      const next = await api<Job>(`/jobs/${snow.book_job_id}/rebook`, { body: {} });
      toast(`Booked — offered to ${snow.contractor_name ?? "your contractor"} first`, "success");
      setSnow(null);
      router.push(`/job/${next.id}`);
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBooking(false);
    }
  };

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
        <Pressable testID="snow-alert-banner" disabled={booking} onPress={snowTap} style={{ flexDirection: "row", alignItems: "center", gap: space.sm, marginHorizontal: space.lg, marginTop: space.md, padding: space.md, minHeight: 48, borderRadius: 12, backgroundColor: colors.brandSecondary }}>
          <Ionicons name="snow" size={20} color={colors.brandPrimary} />
          <Text style={{ flex: 1, fontFamily: font.semibold, fontSize: 13, lineHeight: 18, color: colors.onBrandSecondary }}>
            About {snow.inches}&quot; of snow is forecast for {new Date(`${snow.date}T12:00:00`).toLocaleDateString([], { weekday: "long" })} at {snow.address}.{" "}
            {snow.already_booked_job_id ? "Your snow job is already booked." : snow.book_job_id ? `One tap books ${snow.contractor_name ?? "your usual contractor"} again at today's price. Your card is charged when they accept.` : "Book now to get ahead of the rush."}
          </Text>
          {booking ? <ActivityIndicator color={colors.brandPrimary} /> : (
            <Text testID="snow-alert-action" style={{ fontFamily: font.bold, fontSize: 13, color: colors.brandPrimary }}>{snow.already_booked_job_id ? "View" : snow.book_job_id ? `Book ${(snow.contractor_name ?? "again").split(" ")[0]}` : "Book"}</Text>
          )}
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
