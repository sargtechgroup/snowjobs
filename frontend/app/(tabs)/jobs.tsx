import { useFocusEffect, useRouter } from "expo-router";
import React, { useCallback, useState } from "react";
import { ActivityIndicator, FlatList, RefreshControl, Text, View } from "react-native";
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

  const load = useCallback(async () => {
    try {
      setJobs(await api<Job[]>("/jobs/mine"));
      setError(null);
    } catch (e: any) {
      setError(e.message);
    }
  }, []);

  useFocusEffect(useCallback(() => { load(); }, [load]));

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
