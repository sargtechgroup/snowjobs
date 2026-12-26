import Ionicons from "@react-native-vector-icons/ionicons";
import { useRouter } from "expo-router";
import React, { useRef } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { Header } from "@/src/components/Header";
import { font, radius, space } from "@/src/fonts";
import { TERMS_LAST_UPDATED, TERMS_OPERATOR, TERMS_SECTIONS } from "@/src/termsContent";
import { makeStyles, useTheme } from "@/src/theme";

export default function TermsScreen() {
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const router = useRouter();
  const scrollRef = useRef<ScrollView>(null);
  const offsets = useRef<Record<string, number>>({});

  return (
    <View style={styles.root} testID="terms-screen">
      <Header
        title="Terms & Conditions"
        subtitle={`Last updated ${TERMS_LAST_UPDATED}`}
        back={() => (router.canGoBack() ? router.back() : router.replace("/login"))}
      />
      <ScrollView
        ref={scrollRef}
        contentContainerStyle={{ padding: space.lg, gap: space.lg, paddingBottom: insets.bottom + space.xl }}
      >
        <View style={styles.introCard}>
          <View style={styles.introTop}>
            <Ionicons name="document-text-outline" size={20} color={colors.brandPrimary} />
            <Text style={styles.introTitle}>{TERMS_OPERATOR}</Text>
          </View>
          <Text style={styles.body}>
            By creating an account, posting a job, or accepting gigs on GroundWorkr, you agree to these Terms &amp; Conditions. Please read each section carefully.
          </Text>
          <View style={styles.chips}>
            {TERMS_SECTIONS.map((s) => (
              <Pressable
                key={s.id}
                style={styles.chip}
                onPress={() => {
                  const y = offsets.current[s.id];
                  if (typeof y === "number") scrollRef.current?.scrollTo({ y, animated: true });
                }}
              >
                <Text style={styles.chipText}>{s.title.replace(/^\d+\.\s*/, "")}</Text>
              </Pressable>
            ))}
          </View>
        </View>

        {TERMS_SECTIONS.map((sec) => (
          <View
            key={sec.id}
            style={styles.card}
            onLayout={(e) => {
              offsets.current[sec.id] = e.nativeEvent.layout.y;
            }}
          >
            <Text style={styles.sectionTitle}>{sec.title}</Text>
            {sec.items.map((item, idx) => {
              const splitIdx = item.indexOf(":");
              const lead = splitIdx > 0 ? item.slice(0, splitIdx + 1) : "";
              const rest = splitIdx > 0 ? item.slice(splitIdx + 1) : item;
              return (
                <View key={idx} style={styles.bulletRow}>
                  <Text style={styles.bullet}>•</Text>
                  <Text style={styles.body}>
                    {lead ? <Text style={styles.lead}>{lead}</Text> : null}
                    {rest}
                  </Text>
                </View>
              );
            })}
          </View>
        ))}

        <Text style={styles.footer}>
          We may update these Terms from time to time. Continued use of GroundWorkr after updates constitutes acceptance of the revised Terms.
        </Text>
      </ScrollView>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  root: { flex: 1, backgroundColor: c.surface },
  introCard: {
    backgroundColor: c.surfaceSecondary,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: c.border,
    padding: space.lg,
    gap: space.md,
  },
  introTop: { flexDirection: "row", alignItems: "center", gap: space.sm },
  introTitle: { fontFamily: font.bold, fontSize: 15, color: c.onSurface },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  chip: {
    paddingHorizontal: 10,
    paddingVertical: 6,
    borderRadius: 99,
    backgroundColor: "rgba(47, 82, 51, 0.1)",
  },
  chipText: { fontFamily: font.semibold, fontSize: 12, color: c.brandPrimary },
  card: {
    backgroundColor: c.surfaceSecondary,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: c.border,
    padding: space.lg,
    gap: space.md,
  },
  sectionTitle: { fontFamily: font.extrabold, fontSize: 17, color: c.brandPrimary },
  bulletRow: { flexDirection: "row", gap: 8, alignItems: "flex-start" },
  bullet: { fontFamily: font.bold, fontSize: 14, color: c.brandPrimary, lineHeight: 20 },
  lead: { fontFamily: font.bold, color: c.onSurface },
  body: { flex: 1, fontFamily: font.regular, fontSize: 14, lineHeight: 20, color: c.onSurface },
  footer: { fontFamily: font.medium, fontSize: 12, color: c.muted, textAlign: "center", paddingHorizontal: space.md },
}));
