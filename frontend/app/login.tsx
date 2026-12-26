import Ionicons from "@react-native-vector-icons/ionicons";
import { Image } from "expo-image";
import { LinearGradient } from "expo-linear-gradient";
import { useRouter } from "expo-router";
import React, { useState } from "react";
import { KeyboardAvoidingView, Platform, Pressable, ScrollView, Text, TextInput, View } from "react-native";
import Animated, { FadeInDown } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { Role } from "@/src/api";
import { useAuth } from "@/src/auth";
import { Button } from "@/src/components/ui";
import { font, radius, space } from "@/src/fonts";
import { makeStyles, useTheme } from "@/src/theme";

const HERO = "https://images.unsplash.com/photo-1674049406206-83d38bd15c8a?crop=entropy&cs=srgb&fm=jpg&q=85&w=1200";

export default function Login() {
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const router = useRouter();
  const { signIn, signInWithEmail, registerWithEmail, requestPasswordReset, confirmPasswordReset, clearError, error, busy } = useAuth();

  const [role, setRole] = useState<Role>("customer");
  const [mode, setMode] = useState<"login" | "register" | "forgot">("login");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [resetCode, setResetCode] = useState("");
  const [resetSentMsg, setResetSentMsg] = useState<string | null>(null);
  const [agreedTerms, setAgreedTerms] = useState(false);
  const [showPw, setShowPw] = useState(false);

  const pwChecks = [
    { ok: password.length >= 10, label: "10+ chars" },
    { ok: /[A-Z]/.test(password), label: "Uppercase" },
    { ok: /[a-z]/.test(password), label: "Lowercase" },
    { ok: /\d/.test(password), label: "Number" },
    { ok: /[^A-Za-z0-9]/.test(password), label: "Symbol" },
  ];
  const pwValid = pwChecks.every((c) => c.ok);
  const canSubmit =
    !busy &&
    email.trim().includes("@") &&
    (mode === "login"
      ? password.length > 0
      : mode === "register"
        ? name.trim().length >= 2 && pwValid && agreedTerms
        : resetSentMsg
          ? resetCode.trim().length >= 6 && pwValid
          : true);

  const submit = async () => {
    if (!canSubmit) return;
    if (mode === "register") registerWithEmail(name, email, password, role);
    else if (mode === "login") signInWithEmail(email, password, role);
    else if (!resetSentMsg) {
      const msg = await requestPasswordReset(email);
      if (msg) setResetSentMsg(msg);
    } else {
      await confirmPasswordReset(email, resetCode, password, role);
    }
  };

  return (
    <View style={styles.root} testID="login-screen">
      <Image source={{ uri: HERO }} style={styles.hero} contentFit="cover" transition={300} />
      <LinearGradient colors={["rgba(0,0,0,0.25)", colors.surfaceInverse]} style={styles.scrim} />

      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === "ios" ? "padding" : undefined}>
        <ScrollView
          contentContainerStyle={[
            styles.scroll,
            { paddingTop: insets.top + space.lg, paddingBottom: insets.bottom + space.xl },
          ]}
          keyboardShouldPersistTaps="handled"
        >
          <View style={styles.top}>
            <View style={styles.logo}>
              <Ionicons name="leaf" size={22} color={colors.onBrandPrimary} />
            </View>
            <Text style={styles.brand}>YardHero</Text>
          </View>

          <Animated.View entering={FadeInDown.duration(400)} style={styles.content}>
            <Text style={styles.headline}>Snow, lawn & yard work.{"\n"}Done, proven, paid.</Text>

            <View style={styles.card}>
              {/* Role toggle */}
              <View style={styles.segment}>
                <Pressable
                  testID="role-client-tab"
                  onPress={() => setRole("customer")}
                  style={[styles.segBtn, role === "customer" && styles.segActive]}
                >
                  <Ionicons name="home" size={16} color={role === "customer" ? colors.onBrandPrimary : colors.onSurface} />
                  <Text style={[styles.segText, role === "customer" && styles.segTextActive]}>Client</Text>
                </Pressable>
                <Pressable
                  testID="role-contractor-tab"
                  onPress={() => setRole("contractor")}
                  style={[styles.segBtn, role === "contractor" && styles.segActive]}
                >
                  <Ionicons name="construct" size={16} color={role === "contractor" ? colors.onBrandPrimary : colors.onSurface} />
                  <Text style={[styles.segText, role === "contractor" && styles.segTextActive]}>Contractor</Text>
                </Pressable>
              </View>

              {/* Sign in / Create account toggle */}
              <View style={styles.modeRow}>
                <Pressable
                  testID="mode-login-tab"
                  onPress={() => { setMode("login"); setResetSentMsg(null); setResetCode(""); clearError(); }}
                  style={[styles.modeTab, mode === "login" && styles.modeTabActive]}
                >
                  <Text style={[styles.modeText, mode === "login" && styles.modeTextActive]}>Sign in</Text>
                </Pressable>
                <Pressable
                  testID="mode-register-tab"
                  onPress={() => { setMode("register"); setResetSentMsg(null); setResetCode(""); clearError(); }}
                  style={[styles.modeTab, mode === "register" && styles.modeTabActive]}
                >
                  <Text style={[styles.modeText, mode === "register" && styles.modeTextActive]}>Create account</Text>
                </Pressable>
              </View>

              {error ? (
                <Text style={styles.error} testID="login-error-text">{error}</Text>
              ) : null}

              {mode === "forgot" ? (
                <Text style={styles.infoNote}>
                  {resetSentMsg || "Enter your email and we'll send a 6-digit code to reset your password."}
                </Text>
              ) : null}

              {mode === "register" ? (
                <TextInput
                  testID="register-name-input"
                  style={styles.input}
                  placeholder="Full name"
                  placeholderTextColor={colors.muted}
                  value={name}
                  onChangeText={setName}
                  autoCapitalize="words"
                  textContentType="name"
                />
              ) : null}

              <TextInput
                testID="login-email-input"
                style={styles.input}
                placeholder="Email address"
                placeholderTextColor={colors.muted}
                value={email}
                onChangeText={setEmail}
                keyboardType="email-address"
                autoCapitalize="none"
                autoCorrect={false}
                textContentType="emailAddress"
              />

              {mode === "forgot" && resetSentMsg ? (
                <TextInput
                  testID="reset-code-input"
                  style={styles.input}
                  placeholder="6-digit reset code from email"
                  placeholderTextColor={colors.muted}
                  value={resetCode}
                  onChangeText={setResetCode}
                  keyboardType="number-pad"
                  maxLength={6}
                />
              ) : null}

              {mode !== "forgot" || resetSentMsg ? (
                <View style={styles.pwWrap}>
                  <TextInput
                    testID="login-password-input"
                    style={[styles.input, { flex: 1, borderWidth: 0, paddingRight: 0 }]}
                    placeholder={mode === "login" ? "Password" : "New strong password (10+ chars)"}
                    placeholderTextColor={colors.muted}
                    value={password}
                    onChangeText={setPassword}
                    secureTextEntry={!showPw}
                    autoCapitalize="none"
                    autoCorrect={false}
                    textContentType={mode === "login" ? "password" : "newPassword"}
                    onSubmitEditing={submit}
                  />
                  <Pressable onPress={() => setShowPw((s) => !s)} style={styles.eyeBtn} accessibilityLabel="Toggle password visibility">
                    <Ionicons name={showPw ? "eye-off-outline" : "eye-outline"} size={20} color={colors.muted} />
                  </Pressable>
                </View>
              ) : null}

              {mode === "register" || (mode === "forgot" && resetSentMsg) ? (
                <View style={styles.checks}>
                  {pwChecks.map((c) => (
                    <View key={c.label} style={[styles.checkPill, c.ok && styles.checkPillOk]}>
                      <Ionicons name={c.ok ? "checkmark-circle" : "ellipse-outline"} size={13} color={c.ok ? colors.brandPrimary : colors.muted} />
                      <Text style={[styles.checkText, c.ok && styles.checkTextOk]}>{c.label}</Text>
                    </View>
                  ))}
                </View>
              ) : null}

              {mode === "register" ? (
                <Pressable
                  testID="register-terms-checkbox"
                  onPress={() => setAgreedTerms((v) => !v)}
                  style={styles.agreeRow}
                >
                  <Ionicons
                    name={agreedTerms ? "checkbox" : "square-outline"}
                    size={22}
                    color={agreedTerms ? colors.brandPrimary : colors.muted}
                  />
                  <Text style={styles.agreeText}>
                    I confirm I am <Text style={{ fontFamily: font.bold }}>18+</Text> and agree to the{" "}
                    <Text style={styles.linkText} onPress={() => router.push("/terms")}>Terms &amp; Conditions</Text>
                  </Text>
                </Pressable>
              ) : null}

              <Button
                testID="email-auth-submit"
                title={
                  mode === "register"
                    ? `Create ${role === "contractor" ? "Contractor" : "Client"} Account`
                    : mode === "login"
                      ? `Sign in as ${role === "contractor" ? "Contractor" : "Client"}`
                      : resetSentMsg
                        ? "Reset password & sign in"
                        : "Email reset code"
                }
                icon="lock-closed-outline"
                onPress={submit}
                loading={busy}
                disabled={!canSubmit}
              />

              {mode === "login" ? (
                <Pressable
                  testID="forgot-password-link"
                  onPress={() => { setMode("forgot"); setResetSentMsg(null); setResetCode(""); setPassword(""); clearError(); }}
                  style={{ alignSelf: "center", paddingVertical: 4 }}
                >
                  <Text style={styles.linkText}>Forgot your password?</Text>
                </Pressable>
              ) : mode === "forgot" ? (
                <Pressable
                  onPress={() => { setMode("login"); setResetSentMsg(null); setResetCode(""); clearError(); }}
                  style={{ alignSelf: "center", paddingVertical: 4 }}
                >
                  <Text style={styles.linkText}>Back to Sign in</Text>
                </Pressable>
              ) : null}

              <View style={styles.dividerRow}>
                <View style={styles.dividerLine} />
                <Text style={styles.dividerText}>or</Text>
                <View style={styles.dividerLine} />
              </View>

              <Button
                testID="login-google-button"
                title={`Continue with Google (${role === "contractor" ? "Contractor" : "Client"})`}
                icon="logo-google"
                variant="secondary"
                onPress={() => signIn(role)}
                disabled={busy}
              />

              <View style={styles.secRow}>
                <Ionicons name="shield-checkmark-outline" size={14} color={colors.muted} />
                <Text style={styles.secText}>Passwords encrypted with scrypt · secure keychain sessions</Text>
              </View>

              <Pressable testID="login-terms-link" onPress={() => router.push("/terms")} style={{ alignSelf: "center", paddingVertical: 4 }}>
                <Text style={styles.termsText}>
                  By continuing, you agree to our <Text style={styles.linkText}>Terms &amp; Conditions</Text>
                </Text>
              </Pressable>
            </View>
          </Animated.View>
        </ScrollView>
      </KeyboardAvoidingView>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  root: { flex: 1, backgroundColor: c.surfaceInverse },
  hero: { position: "absolute", top: 0, left: 0, right: 0, bottom: 0 },
  scrim: { position: "absolute", left: 0, right: 0, top: 0, bottom: 0 },
  scroll: { flexGrow: 1, paddingHorizontal: space.lg, justifyContent: "space-between", gap: space.xl },
  top: { flexDirection: "row", alignItems: "center", gap: space.sm },
  logo: { width: 40, height: 40, borderRadius: radius.md, backgroundColor: c.brandPrimary, alignItems: "center", justifyContent: "center" },
  brand: { fontFamily: font.extrabold, fontSize: 22, color: c.onSurfaceInverse },
  content: { gap: space.lg, width: "100%", maxWidth: 460, alignSelf: "center" },
  headline: { fontFamily: font.extrabold, fontSize: 28, lineHeight: 34, color: c.onSurfaceInverse },
  card: {
    backgroundColor: c.surface,
    borderRadius: radius.lg,
    padding: space.lg,
    gap: space.md,
  },
  segment: {
    flexDirection: "row",
    backgroundColor: c.surfaceTertiary,
    borderRadius: radius.md,
    padding: 4,
    gap: 4,
  },
  segBtn: {
    flex: 1,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 6,
    paddingVertical: 10,
    borderRadius: radius.sm,
  },
  segActive: { backgroundColor: c.brandPrimary },
  segText: { fontFamily: font.semibold, fontSize: 14, color: c.onSurface },
  segTextActive: { color: c.onBrandPrimary },
  modeRow: { flexDirection: "row", borderBottomWidth: 1, borderBottomColor: c.border },
  modeTab: { flex: 1, alignItems: "center", paddingVertical: 10, borderBottomWidth: 2, borderBottomColor: "transparent" },
  modeTabActive: { borderBottomColor: c.brandPrimary },
  modeText: { fontFamily: font.semibold, fontSize: 14, color: c.muted },
  modeTextActive: { color: c.brandPrimary },
  input: {
    backgroundColor: c.surfaceSecondary,
    borderWidth: 1,
    borderColor: c.border,
    borderRadius: radius.md,
    paddingHorizontal: space.md,
    height: 48,
    fontFamily: font.medium,
    fontSize: 15,
    color: c.onSurface,
  },
  pwWrap: {
    flexDirection: "row",
    alignItems: "center",
    backgroundColor: c.surfaceSecondary,
    borderWidth: 1,
    borderColor: c.border,
    borderRadius: radius.md,
    overflow: "hidden",
  },
  eyeBtn: { paddingHorizontal: space.md, height: 48, justifyContent: "center" },
  checks: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  checkPill: { flexDirection: "row", alignItems: "center", gap: 4, paddingHorizontal: 8, paddingVertical: 4, borderRadius: 99, backgroundColor: c.surfaceTertiary },
  checkPillOk: { backgroundColor: "rgba(47, 82, 51, 0.12)" },
  checkText: { fontFamily: font.medium, fontSize: 11, color: c.muted },
  checkTextOk: { color: c.brandPrimary },
  dividerRow: { flexDirection: "row", alignItems: "center", gap: space.sm },
  dividerLine: { flex: 1, height: 1, backgroundColor: c.border },
  dividerText: { fontFamily: font.medium, fontSize: 12, color: c.muted },
  secRow: { flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 6, marginTop: 2 },
  secText: { fontFamily: font.medium, fontSize: 11, color: c.muted },
  linkText: { fontFamily: font.semibold, fontSize: 13, color: c.brandPrimary },
  termsText: { fontFamily: font.medium, fontSize: 12, color: c.muted, textAlign: "center" },
  agreeRow: { flexDirection: "row", alignItems: "flex-start", gap: 8, paddingVertical: 4 },
  agreeText: { flex: 1, fontFamily: font.medium, fontSize: 13, lineHeight: 19, color: c.onSurface },
  infoNote: { fontFamily: font.medium, fontSize: 13, color: c.onSurface, backgroundColor: c.surfaceSecondary, padding: space.md, borderRadius: radius.md, borderWidth: 1, borderColor: c.border },
  error: { fontFamily: font.semibold, fontSize: 13, color: c.onError, backgroundColor: c.error, padding: space.md, borderRadius: radius.md, overflow: "hidden" },
}));
