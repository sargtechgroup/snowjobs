import Ionicons from "@react-native-vector-icons/ionicons";
import { Image } from "expo-image";
import React, { useState } from "react";
import { Pressable, Text, View } from "react-native";

import { fileUrl, Job } from "@/src/api";
import { font, radius, space } from "@/src/fonts";
import { makeStyles, useTheme } from "@/src/theme";

type PhotoRef = { path: string; at?: string } | null | undefined;

export function BeforeAfter({ job, before, after }: { job?: Job; before?: PhotoRef; after?: PhotoRef }) {
  const styles = useStyles();
  const { colors } = useTheme();
  const beforePhoto = before !== undefined ? before : job?.before_photo ?? null;
  const afterPhoto = after !== undefined ? after : job?.after_photo ?? null;
  const [side, setSide] = useState<"before" | "after">(afterPhoto ? "after" : "before");
  const photo = side === "before" ? beforePhoto : afterPhoto;
  return (
    <View style={styles.wrap} testID="before-after-viewer">
      <View style={styles.frame}>
        {photo ? (
          <Image
            testID={`${side}-photo-image`}
            source={{ uri: fileUrl(photo.path), cacheKey: photo.path }}
            style={{ width: "100%", height: "100%" }}
            contentFit="cover"
            transition={200}
          />
        ) : (
          <View style={styles.placeholder}>
            <Ionicons name="image-outline" size={36} color={colors.muted} />
            <Text style={styles.phText}>No {side} photo yet</Text>
          </View>
        )}
        <View style={styles.badge}>
          <Text style={styles.badgeText}>{side.toUpperCase()}</Text>
        </View>
      </View>
      <View style={styles.toggle}>
        {(["before", "after"] as const).map((s) => (
          <Pressable
            key={s}
            testID={`toggle-${s}-photo`}
            onPress={() => setSide(s)}
            style={[styles.seg, side === s && { backgroundColor: colors.surfaceSecondary }]}
          >
            <Text style={[styles.segText, { color: side === s ? colors.onSurface : colors.muted }]}>
              {s === "before" ? "Before" : "After"}
            </Text>
          </Pressable>
        ))}
      </View>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  wrap: { gap: space.md },
  frame: { width: "100%", aspectRatio: 4 / 3, borderRadius: radius.lg, overflow: "hidden", backgroundColor: c.surfaceTertiary },
  placeholder: { flex: 1, alignItems: "center", justifyContent: "center", gap: space.sm },
  phText: { fontFamily: font.medium, color: c.muted, fontSize: 14 },
  badge: { position: "absolute", top: space.md, left: space.md, backgroundColor: c.surfaceInverse, borderRadius: radius.pill, paddingHorizontal: space.md, paddingVertical: 4 },
  badgeText: { color: c.onSurfaceInverse, fontFamily: font.bold, fontSize: 11, letterSpacing: 1 },
  toggle: { flexDirection: "row", backgroundColor: c.surfaceTertiary, borderRadius: radius.md, padding: 4 },
  seg: { flex: 1, height: 40, borderRadius: 9, alignItems: "center", justifyContent: "center" },
  segText: { fontFamily: font.semibold, fontSize: 14 },
}));
