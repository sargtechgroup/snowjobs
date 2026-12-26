import Ionicons from "@react-native-vector-icons/ionicons";
import React, { useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import Animated, { FadeInDown } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api, Role, User } from "@/src/api";
import { useAuth } from "@/src/auth";
import { Button, useToast } from "@/src/components/ui";
import { font, radius, space } from "@/src/fonts";
import { makeStyles, useTheme } from "@/src/theme";

const OPTIONS: { role: Role; icon: string; title: string; body: string }[] = [
  { role: "customer", icon: "home", title: "I need work done", body: "Post snow, lawn or yard jobs, get an instant estimate and pay in the app." },
  { role: "contractor", icon: "construct", title: "I want to earn", body: "Pick up nearby gigs as an independent contractor and get paid for every job." },
];

export default function RoleScreen() {
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const { user, setUser, signOut, wantRole, setWantRole } = useAuth();
  const toast = useToast();
  const [role, setRole] = useState<Role | null>(wantRole);
  const [ack, setAck] = useState(!!user?.contractor_ack);
  const [saving, setSaving] = useState(false);

  const save = async () => {
    if (!role) return;
    setSaving(true);
    try {
      setUser(await api<User>("/users/role", { body: { role, independent_contractor_ack: ack } }));
      setWantRole(null);
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setSaving(false);
    }
  };

  return (
    <View style={styles.root} testID="role-screen">
      <ScrollView contentContainerStyle={{ padding: space.xl, paddingTop: insets.top + space.xl, gap: space.lg }}>
        <Text style={styles.h1}>How will you use GroundWorkr?</Text>
        <Text style={styles.sub}>You can switch between Client and Contractor anytime in Profile.</Text>
        {OPTIONS.map((o, i) => {
          const sel = role === o.role;
          return (
            <Animated.View key={o.role} entering={FadeInDown.delay(i * 80)}>
              <Pressable
                testID={`role-option-${o.role}`}
                onPress={() => setRole(o.role)}
                style={[styles.card, { borderColor: sel ? colors.brandPrimary : colors.border, borderWidth: sel ? 2 : 1 }]}
              >
                <View style={styles.iconWrap}>
                  <Ionicons name={o.icon as any} size={26} color={colors.brandPrimary} />
                </View>
                <View style={{ flex: 1, gap: 4 }}>
                  <Text style={styles.title}>{o.title}</Text>
                  <Text style={styles.body}>{o.body}</Text>
                </View>
                <Ionicons name={sel ? "radio-button-on" : "radio-button-off"} size={22} color={sel ? colors.brandPrimary : colors.borderStrong} />
              </Pressable>
            </Animated.View>
          );
        })}
        {role === "contractor" ? (
          <Pressable testID="independent-contractor-ack-checkbox" onPress={() => setAck(!ack)} style={styles.ack}>
            <Ionicons name={ack ? "checkbox" : "square-outline"} size={24} color={colors.brandPrimary} />
            <Text style={styles.ackText}>
              I work as an independent contractor (gig work), not an employee. I set my own hours, use my own tools, and am
              responsible for my own taxes and insurance.
            </Text>
          </Pressable>
        ) : null}
      </ScrollView>
      <View style={[styles.footer, { paddingBottom: insets.bottom + space.lg }]}>
        <Button testID="role-continue-button" title="Continue" onPress={save} loading={saving} disabled={!role || (role === "contractor" && !ack)} />
        <Button testID="role-sign-out-button" title="Use a different account" variant="ghost" onPress={signOut} />
      </View>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  root: { flex: 1, backgroundColor: c.surface },
  h1: { fontFamily: font.extrabold, fontSize: 28, color: c.onSurface },
  sub: { fontFamily: font.regular, fontSize: 14, color: c.muted, marginTop: -space.sm },
  card: { flexDirection: "row", alignItems: "center", gap: space.lg, padding: space.lg, borderRadius: radius.lg, backgroundColor: c.surfaceSecondary },
  iconWrap: { width: 52, height: 52, borderRadius: radius.md, backgroundColor: c.brandTertiary, alignItems: "center", justifyContent: "center" },
  title: { fontFamily: font.bold, fontSize: 17, color: c.onSurface },
  body: { fontFamily: font.regular, fontSize: 13, lineHeight: 19, color: c.muted },
  ack: { flexDirection: "row", gap: space.md, padding: space.lg, borderRadius: radius.md, backgroundColor: c.brandTertiary },
  ackText: { flex: 1, fontFamily: font.medium, fontSize: 13, lineHeight: 19, color: c.onSurface },
  footer: { padding: space.lg, gap: space.sm, backgroundColor: c.surfaceSecondary, borderTopWidth: 1, borderTopColor: c.border },
}));
