import Ionicons from "@react-native-vector-icons/ionicons";
import { useRouter } from "expo-router";
import React, { useRef, useState } from "react";
import { NativeScrollEvent, NativeSyntheticEvent, Pressable, ScrollView, Text, useWindowDimensions, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { Button } from "@/src/components/ui";
import { COMPANY_NAME, WELCOME_SEEN_KEY } from "@/src/company";
import { font, radius, space } from "@/src/fonts";
import { makeStyles, useTheme } from "@/src/theme";
import { storage } from "@/src/utils/storage";

const STEPS = [
  { icon: "create-outline", title: "Post a job in a minute", text: "Pick snow, lawn or yard work, enter the size and conditions, and see your price right away." },
  { icon: "camera-outline", title: "See the proof", text: "An independent contractor takes the job and adds before and after photos, so you know it was done." },
  { icon: "card-outline", title: "Pay in the app", text: "Your card is charged only once a contractor accepts. A receipt with the photos lands in your email." },
] as const;

export default function Welcome() {
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const router = useRouter();
  const { width } = useWindowDimensions();
  const scroller = useRef<React.ComponentRef<typeof ScrollView>>(null);
  const [step, setStep] = useState(0);
  const last = step === STEPS.length - 1;

  const finish = async () => {
    await storage.setItem(WELCOME_SEEN_KEY, true);
    router.replace("/login");
  };
  const next = () => (last ? finish() : scroller.current?.scrollTo({ x: width * (step + 1), animated: true }));
  const onScroll = (e: NativeSyntheticEvent<NativeScrollEvent>) => setStep(Math.round(e.nativeEvent.contentOffset.x / width));

  return (
    <View style={[styles.root, { paddingTop: insets.top + space.lg, paddingBottom: insets.bottom + space.xl }]} testID="welcome-screen">
      <View style={styles.top}>
        <View>
          <Text style={styles.brand}>GroundWorkr</Text>
          <Text style={styles.company} testID="welcome-company-name">by {COMPANY_NAME}</Text>
        </View>
        <Pressable onPress={finish} hitSlop={12} style={styles.skip} testID="welcome-skip-button">
          <Text style={styles.skipText}>Skip</Text>
        </Pressable>
      </View>

      <ScrollView ref={scroller} horizontal pagingEnabled showsHorizontalScrollIndicator={false} onScroll={onScroll} scrollEventThrottle={16} style={styles.pages}>
        {STEPS.map((s, i) => (
          <View key={s.title} style={[styles.page, { width }]} testID={`welcome-step-${i + 1}`}>
            <View style={styles.iconWrap}>
              <Ionicons name={s.icon} size={56} color={colors.brandPrimary} />
            </View>
            <Text style={styles.count}>Step {i + 1} of {STEPS.length}</Text>
            <Text style={styles.title}>{s.title}</Text>
            <Text style={styles.text}>{s.text}</Text>
          </View>
        ))}
      </ScrollView>

      <View style={styles.dots}>
        {STEPS.map((s, i) => (
          <View key={s.title} style={[styles.dot, i === step && styles.dotOn]} />
        ))}
      </View>
      <View style={styles.footer}>
        <Button testID="welcome-next-button" title={last ? "Get started" : "Next"} icon={last ? "checkmark" : "arrow-forward"} onPress={next} />
      </View>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  root: { flex: 1, backgroundColor: c.surface },
  top: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingHorizontal: space.xl },
  brand: { fontFamily: font.extrabold, fontSize: 22, color: c.onSurface },
  company: { fontFamily: font.medium, fontSize: 13, color: c.muted },
  skip: { minHeight: 44, minWidth: 44, alignItems: "flex-end", justifyContent: "center" },
  skipText: { fontFamily: font.semibold, fontSize: 15, color: c.brandPrimary },
  pages: { flex: 1 },
  page: { flex: 1, alignItems: "center", justifyContent: "center", paddingHorizontal: space.xl, gap: space.md },
  iconWrap: { width: 128, height: 128, borderRadius: 64, backgroundColor: c.brandSecondary, alignItems: "center", justifyContent: "center", marginBottom: space.lg },
  count: { fontFamily: font.semibold, fontSize: 13, color: c.muted },
  title: { fontFamily: font.extrabold, fontSize: 28, lineHeight: 34, color: c.onSurface, textAlign: "center" },
  text: { fontFamily: font.regular, fontSize: 16, lineHeight: 24, color: c.muted, textAlign: "center" },
  dots: { flexDirection: "row", justifyContent: "center", gap: space.sm, marginBottom: space.lg },
  dot: { width: 8, height: 8, borderRadius: radius.md, backgroundColor: c.borderStrong },
  dotOn: { width: 24, backgroundColor: c.brandPrimary },
  footer: { paddingHorizontal: space.xl },
}));
