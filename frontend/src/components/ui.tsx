import Ionicons from "@react-native-vector-icons/ionicons";
import * as Haptics from "expo-haptics";
import React, { createContext, useCallback, useContext, useRef, useState } from "react";
import { ActivityIndicator, Platform, Pressable, StyleSheet, Text, View, ViewStyle } from "react-native";
import Animated, { FadeInDown, FadeOutDown } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import type { JobStatus } from "@/src/api";
import { font, radius, space } from "@/src/fonts";
import { makeStyles, useTheme } from "@/src/theme";

type BtnProps = {
  title: string;
  onPress: () => void;
  variant?: "primary" | "secondary" | "ghost" | "danger";
  loading?: boolean;
  disabled?: boolean;
  icon?: string;
  testID: string;
  style?: ViewStyle;
};

export function Button({ title, onPress, variant = "primary", loading, disabled, icon, testID, style }: BtnProps) {
  const { colors } = useTheme();
  const bg = { primary: colors.brandPrimary, secondary: colors.brandSecondary, ghost: "transparent", danger: colors.error }[variant];
  const fg = { primary: colors.onBrandPrimary, secondary: colors.onBrandSecondary, ghost: colors.brandPrimary, danger: colors.onError }[variant];
  return (
    <Pressable
      testID={testID}
      disabled={disabled || loading}
      onPress={() => {
        if (Platform.OS !== "web") Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light);
        onPress();
      }}
      style={({ pressed }) => [
        btn.base,
        { backgroundColor: bg, opacity: disabled ? 0.45 : pressed ? 0.85 : 1, transform: [{ scale: pressed ? 0.98 : 1 }] },
        variant === "ghost" && { borderWidth: 1, borderColor: colors.borderStrong },
        style,
      ]}
    >
      {loading ? (
        <ActivityIndicator color={fg} />
      ) : (
        <>
          {icon ? <Ionicons name={icon as any} size={18} color={fg} /> : null}
          <Text style={[btn.text, { color: fg }]}>{title}</Text>
        </>
      )}
    </Pressable>
  );
}

const btn = StyleSheet.create({
  base: {
    minHeight: 52,
    borderRadius: radius.md,
    paddingHorizontal: space.lg,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: space.sm,
  },
  text: { fontFamily: font.bold, fontSize: 16 },
});

const STATUS: Record<JobStatus, { label: string; key: "info" | "warning" | "success" | "brandPrimary" | "muted" | "error" }> = {
  open: { label: "Open", key: "info" },
  accepted: { label: "Accepted · paid", key: "brandPrimary" },
  in_progress: { label: "In progress", key: "warning" },
  completed: { label: "Completed", key: "success" },
  paid: { label: "Completed", key: "success" },
  cancelled: { label: "Cancelled", key: "muted" },
};

export function Stars({ value, onChange, size = 18, testID }: { value: number; onChange?: (n: number) => void; size?: number; testID?: string }) {
  const { colors } = useTheme();
  return (
    <View style={{ flexDirection: "row", gap: onChange ? 8 : 2 }} testID={testID}>
      {[1, 2, 3, 4, 5].map((n) => {
        const name = value >= n ? "star" : value >= n - 0.5 ? "star-half" : "star-outline";
        const star = <Ionicons key={n} name={name} size={size} color={colors.warning} />;
        return onChange ? (
          <Pressable key={n} testID={`${testID}-${n}`} onPress={() => onChange(n)} hitSlop={6}>{star}</Pressable>
        ) : star;
      })}
    </View>
  );
}

export function StatusChip({ status, testID }: { status: JobStatus; testID?: string }) {
  const { colors } = useTheme();
  const s = STATUS[status];
  const c = colors[s.key];
  return (
    <View testID={testID} style={[chip.base, { borderColor: c, backgroundColor: colors.surfaceSecondary }]}>
      <View style={[chip.dot, { backgroundColor: c }]} />
      <Text style={[chip.text, { color: colors.onSurface }]}>{s.label}</Text>
    </View>
  );
}

const chip = StyleSheet.create({
  base: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    borderWidth: 1,
    borderRadius: radius.pill,
    paddingHorizontal: 10,
    height: 26,
    alignSelf: "flex-start",
  },
  dot: { width: 7, height: 7, borderRadius: 4 },
  text: { fontFamily: font.semibold, fontSize: 12 },
});

export const SERVICE_ICON: Record<string, string> = {
  snow: "snow",
  lawn: "leaf",
  yard: "flower",
  junk: "trash",
  pressure_wash: "water",
  gutter: "rainy",
  pet_waste: "paw",
};

export function ServiceIcon({ service, size = 44 }: { service: string; size?: number }) {
  const { colors } = useTheme();
  return (
    <View style={{ width: size, height: size, borderRadius: radius.md, backgroundColor: service === "snow" ? colors.surfaceTertiary : colors.brandTertiary, alignItems: "center", justifyContent: "center" }}>
      <Ionicons name={SERVICE_ICON[service] as any} size={size * 0.5} color={service === "snow" ? colors.info : colors.brandPrimary} />
    </View>
  );
}

export function Centered({ children, testID }: { children: React.ReactNode; testID?: string }) {
  return (
    <View testID={testID} style={{ flex: 1, alignItems: "center", justifyContent: "center", padding: space.xl, gap: space.md }}>
      {children}
    </View>
  );
}

export function EmptyState({ icon, title, body, action, testID }: { icon: string; title: string; body: string; action?: React.ReactNode; testID: string }) {
  const styles = useEmpty();
  const { colors } = useTheme();
  return (
    <Centered testID={testID}>
      <View style={styles.iconWrap}>
        <Ionicons name={icon as any} size={36} color={colors.brandPrimary} />
      </View>
      <Text style={styles.title}>{title}</Text>
      <Text style={styles.body}>{body}</Text>
      {action}
    </Centered>
  );
}

const useEmpty = makeStyles((c) => ({
  iconWrap: { width: 80, height: 80, borderRadius: 40, backgroundColor: c.brandTertiary, alignItems: "center", justifyContent: "center" },
  title: { fontFamily: font.bold, fontSize: 20, color: c.onSurface, textAlign: "center" },
  body: { fontFamily: font.regular, fontSize: 14, color: c.muted, textAlign: "center", maxWidth: 280 },
}));

// ---------- Toast
type ToastT = { msg: string; kind: "success" | "error" | "info" };
const ToastCtx = createContext<(msg: string, kind?: ToastT["kind"]) => void>(() => {});
export const useToast = () => useContext(ToastCtx);

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toast, setToast] = useState<ToastT | null>(null);
  const timer = useRef<any>(null);
  const insets = useSafeAreaInsets();
  const { colors } = useTheme();
  const show = useCallback((msg: string, kind: ToastT["kind"] = "info") => {
    clearTimeout(timer.current);
    setToast({ msg, kind });
    timer.current = setTimeout(() => setToast(null), 3200);
  }, []);
  const bg = toast?.kind === "error" ? colors.error : toast?.kind === "success" ? colors.brandPrimary : colors.surfaceInverse;
  return (
    <ToastCtx.Provider value={show}>
      {children}
      {toast ? (
        <Animated.View
          entering={FadeInDown}
          exiting={FadeOutDown}
          pointerEvents="none"
          testID="toast-message"
          style={{ position: "absolute", left: space.lg, right: space.lg, top: insets.top + space.sm, backgroundColor: bg, borderRadius: radius.md, padding: space.lg, flexDirection: "row", gap: space.sm, alignItems: "center" }}
        >
          <Ionicons name={toast.kind === "error" ? "alert-circle" : "checkmark-circle"} size={20} color={colors.onSurfaceInverse} />
          <Text style={{ color: colors.onSurfaceInverse, fontFamily: font.semibold, fontSize: 14, flex: 1 }}>{toast.msg}</Text>
        </Animated.View>
      ) : null}
    </ToastCtx.Provider>
  );
}
