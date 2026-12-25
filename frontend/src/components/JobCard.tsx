import Ionicons from "@react-native-vector-icons/ionicons";
import { useRouter } from "expo-router";
import React from "react";
import { Pressable, Text, View } from "react-native";
import Animated, { FadeInDown } from "react-native-reanimated";

import { Job, money } from "@/src/api";
import { ServiceIcon, StatusChip } from "@/src/components/ui";
import { font, radius, space } from "@/src/fonts";
import { makeStyles, useTheme } from "@/src/theme";

export function JobCard({ job, index, showPayout, footer, distance }: { job: Job; index: number; showPayout?: boolean; footer?: React.ReactNode; distance?: number }) {
  const styles = useStyles();
  const { colors } = useTheme();
  const router = useRouter();
  return (
    <Animated.View entering={FadeInDown.delay(Math.min(index, 6) * 60)}>
      <Pressable
        testID={`job-card-${job.id}`}
        onPress={() => router.push(`/job/${job.id}`)}
        style={({ pressed }) => [styles.card, pressed && { opacity: 0.9 }]}
      >
        <View style={styles.row}>
          <ServiceIcon service={job.service} />
          <View style={{ flex: 1, gap: 2 }}>
            <Text style={styles.title} numberOfLines={1}>{job.service_label}</Text>
            <Text style={styles.sub} numberOfLines={1}>{job.address}</Text>
          </View>
          <View style={{ alignItems: "flex-end" }}>
            <Text style={styles.price}>{money(showPayout ? job.contractor_share : job.price)}</Text>
            {showPayout ? <Text style={styles.caption}>your payout</Text> : null}
          </View>
        </View>
        <View style={styles.metaRow}>
          <StatusChip status={job.status} />
          {distance !== undefined ? (
            <View style={styles.meta} testID={`job-distance-${job.id}`}>
              <Ionicons name="navigate-outline" size={14} color={colors.brandPrimary} />
              <Text style={[styles.caption, { color: colors.brandPrimary }]}>{distance < 10 ? distance.toFixed(1) : Math.round(distance)} mi</Text>
            </View>
          ) : null}
          {job.unread ? (
            <View style={[styles.meta, styles.unread]} testID={`job-unread-${job.id}`}>
              <Ionicons name="chatbubble" size={12} color={colors.onError} />
              <Text style={[styles.caption, { color: colors.onError }]}>{job.unread} new</Text>
            </View>
          ) : null}
          {job.repeat ? (
            <View style={styles.meta}>
              <Ionicons name="repeat" size={14} color={colors.brandPrimary} />
              <Text style={[styles.caption, { color: colors.brandPrimary }]}>{job.repeat === "weekly" ? "Weekly" : "After snowfall"}</Text>
            </View>
          ) : null}
          {job.status === "open" && showPayout && (job.offered_to?.length || job.preferred_contractor_id) && (job.reserved_until ?? "") > new Date().toISOString() ? (
            <View style={styles.meta} testID={`job-requested-${job.id}`}>
              <Ionicons name="heart" size={14} color={colors.error} />
              <Text style={[styles.caption, { color: colors.onSurface }]}>Asked for you</Text>
            </View>
          ) : null}
          <View style={styles.meta}>
            <Ionicons name="resize-outline" size={14} color={colors.muted} />
            <Text style={styles.caption}>{job.sqft.toLocaleString()} sq ft</Text>
          </View>
          {job.conditions.length ? (
            <View style={styles.meta}>
              <Ionicons name="warning-outline" size={14} color={colors.muted} />
              <Text style={styles.caption}>{job.conditions.length} condition{job.conditions.length > 1 ? "s" : ""}</Text>
            </View>
          ) : null}
        </View>
        {footer}
      </Pressable>
    </Animated.View>
  );
}

const useStyles = makeStyles((c) => ({
  card: {
    backgroundColor: c.surfaceSecondary,
    borderRadius: radius.lg,
    padding: space.lg,
    gap: space.md,
    borderWidth: 1,
    borderColor: c.border,
    shadowColor: c.onSurface,
    shadowOpacity: 0.05,
    shadowRadius: 8,
    shadowOffset: { width: 0, height: 2 },
    elevation: 1,
  },
  row: { flexDirection: "row", alignItems: "center", gap: space.md },
  title: { fontFamily: font.bold, fontSize: 16, color: c.onSurface },
  sub: { fontFamily: font.regular, fontSize: 13, color: c.muted },
  price: { fontFamily: font.extrabold, fontSize: 18, color: c.onSurface },
  caption: { fontFamily: font.medium, fontSize: 12, color: c.muted },
  metaRow: { flexDirection: "row", alignItems: "center", gap: space.md, flexWrap: "wrap" },
  meta: { flexDirection: "row", alignItems: "center", gap: 4 },
  unread: { backgroundColor: c.error, borderRadius: radius.pill, paddingHorizontal: 8, height: 22 },
}));
