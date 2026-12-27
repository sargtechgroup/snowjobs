import Ionicons from "@react-native-vector-icons/ionicons";
import type { ImagePickerAsset } from "expo-image-picker";
import { useRouter } from "expo-router";
import React, { useState } from "react";
import { Image, Pressable, Text, TextInput, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";

import { api, authHeaders, BACKEND, EQUIPMENT_OPTIONS, handle, User } from "@/src/api";
import { useAuth } from "@/src/auth";
import { PhotoSheet } from "@/src/components/PhotoSheet";
import { Button, EmptyState, useToast } from "@/src/components/ui";
import { font, radius, space } from "@/src/fonts";
import { makeStyles, useTheme } from "@/src/theme";
import { uploadForm } from "@/src/utils/upload";

// Shown instead of the gig list until the owner has approved the contractor.
export function VettingForm() {
  const styles = useStyles();
  const { colors } = useTheme();
  const toast = useToast();
  const router = useRouter();
  const { user, setUser, refresh } = useAuth();
  const [phone, setPhone] = useState(user?.vetting_phone ?? "");
  const [experience, setExperience] = useState(user?.vetting_experience ?? "");
  const [equipment, setEquipment] = useState<string[]>(user?.equipment ?? []);
  const [insuranceExpiry, setInsuranceExpiry] = useState("");
  const [idPhoto, setIdPhoto] = useState<ImagePickerAsset | null>(null);
  const [coiPhoto, setCoiPhoto] = useState<ImagePickerAsset | null>(null);
  const [sheet, setSheet] = useState<"id" | "coi" | null>(null);
  const [confirmAgeWork, setConfirmAgeWork] = useState(false);
  const [confirmIndependent, setConfirmIndependent] = useState(false);
  const [confirmInsurance, setConfirmInsurance] = useState(false);
  const [confirmPrivacyNosub, setConfirmPrivacyNosub] = useState(false);
  const [saving, setSaving] = useState(false);
  const [checking, setChecking] = useState(false);

  const checkStatus = async () => {
    setChecking(true);
    try {
      const latest = await api<User>("/auth/me");
      setUser(latest);
      if (latest.vetting_status === "approved") {
        toast("You're approved! Loading open gigs…", "success");
      } else if ((latest as any).vetting_status === "needs_info") {
        toast("More information requested — please update the flagged items.", "error");
      } else if (latest.vetting_status === "rejected") {
        toast("Application needs updates — please check the reason.", "error");
      } else {
        toast("Still under review — we'll unlock gigs as soon as an admin approves you.", "info");
      }
    } catch (e: any) {
      toast(e?.message || "Could not check status. Please try again.", "error");
    } finally {
      setChecking(false);
    }
  };

  if (user?.vetting_status === "pending") {
    return (
      <EmptyState
        testID="vetting-pending"
        icon="shield-checkmark-outline"
        title="Application under review"
        body="We check every contractor before they can take jobs. You'll see open gigs here as soon as you're approved."
        action={<Button testID="vetting-refresh-button" title={checking ? "Checking…" : "Check status"} variant="ghost" loading={checking} onPress={checkStatus} />}
      />
    );
  }

  const toggleEquip = (key: string) =>
    setEquipment((prev) => (prev.includes(key) ? prev.filter((x) => x !== key) : [...prev, key]));

  const allLegalChecked = confirmAgeWork && confirmIndependent && confirmInsurance && confirmPrivacyNosub;

  const infoReq = (user as any)?.vetting_info_request as
    | { items?: string[]; item_comments?: Record<string, string>; comment?: string; requested_at?: string }
    | null
    | undefined;
  const isNeedsInfo = (user as any)?.vetting_status === "needs_info";
  const flaggedItems = infoReq?.items || [];
  const hasExistingId = Boolean((user as any)?.vetting_has_id_photo);
  const idMustReupload = !hasExistingId || flaggedItems.includes("id_photo");

  const RULE_LABELS: Record<string, string> = {
    id_photo: "Government Photo ID",
    coi_photo: "Certificate of Insurance (COI)",
    phone_experience: "Contact Phone & Experience",
    equipment: "Declared Equipment & Truck",
    legal_age_work: "Legal Rule 1: 18+ & Eligible to Work",
    legal_independent: "Legal Rule 2: CRA Independent Contractor",
    legal_insurance: "Legal Rule 3: Liability & WCB/WSIB",
    legal_privacy_nosub: "Legal Rule 4: PIPEDA Privacy & No Subcontracting",
  };

  const submit = async () => {
    if (phone.trim().length < 7) return toast("Add your phone number", "error");
    if (experience.trim().length < 10) return toast("Tell us a bit about your experience", "error");
    if (idMustReupload && !idPhoto) return toast("Please upload a clear photo of your government ID", "error");
    if (!allLegalChecked) return toast("Please confirm all required legal agreements", "error");
    setSaving(true);
    try {
      const files: Record<string, { uri: string; name: string; mimeType: string }> = {};
      const fields: Record<string, string> = {
        phone,
        experience,
        equipment: equipment.join(","),
        insurance_expiry: insuranceExpiry.trim(),
        confirm_age_work: "true",
        confirm_independent: "true",
        confirm_insurance: "true",
        confirm_privacy_nosub: "true",
      };
      if (idPhoto) {
        if (idPhoto.base64) {
          fields.id_photo_b64 = idPhoto.base64;
          fields.id_photo_mime = idPhoto.mimeType || "image/jpeg";
        } else {
          files.file = { uri: idPhoto.uri, name: idPhoto.fileName || "id.jpg", mimeType: idPhoto.mimeType || "image/jpeg" };
        }
      }
      if (coiPhoto) {
        if (coiPhoto.base64) {
          fields.coi_photo_b64 = coiPhoto.base64;
          fields.coi_photo_mime = coiPhoto.mimeType || "image/jpeg";
        } else {
          files.coi_file = { uri: coiPhoto.uri, name: coiPhoto.fileName || "coi.jpg", mimeType: coiPhoto.mimeType || "image/jpeg" };
        }
      }
      const res = await uploadForm(`${BACKEND}/api/contractor/apply`, {
        fields,
        files,
        headers: authHeaders(),
      });
      setUser(await handle<User>(res));
      toast(isNeedsInfo ? "Updated application sent for review!" : "Application sent", "success");
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setSaving(false);
    }
  };

  const checks: { key: string; checked: boolean; toggle: () => void; text: string }[] = [
    {
      key: "age",
      checked: confirmAgeWork,
      toggle: () => setConfirmAgeWork((v) => !v),
      text: "I confirm I am at least 18 years old and legally eligible to work.",
    },
    {
      key: "independent",
      checked: confirmIndependent,
      toggle: () => setConfirmIndependent((v) => !v),
      text: "I am an independent contractor (not an employee) responsible for my own tools, safe equipment, local business licenses, and taxes.",
    },
    {
      key: "insurance",
      checked: confirmInsurance,
      toggle: () => setConfirmInsurance((v) => !v),
      text: "I accept liability for my work, carry any required insurance (CGL, commercial auto, and WCB/workers' comp where applicable), and agree to indemnify and hold GroundWorkr harmless.",
    },
    {
      key: "privacy",
      checked: confirmPrivacyNosub,
      toggle: () => setConfirmPrivacyNosub((v) => !v),
      text: "I will personally perform accepted jobs (no unauthorized subcontracting), keep client addresses/info strictly private, and not solicit clients off-platform.",
    },
  ];

  return (
    <KeyboardAwareScrollView bottomOffset={24} contentContainerStyle={{ padding: space.lg, gap: space.md }} testID="vetting-form">
      <Text style={styles.title}>
        {isNeedsInfo ? "More information requested" : user?.vetting_status === "rejected" ? "Application not approved" : "Get approved to take jobs"}
      </Text>
      <Text style={styles.body}>
        {isNeedsInfo
          ? "An admin reviewed your application and needs a few updates below. Re-upload or fix the flagged items and resubmit."
          : user?.vetting_status === "rejected"
            ? "Review the office note below, fix the issue, and submit your updated application."
            : "Every contractor is vetted before accepting gigs. Submit your details, photo ID, and legal confirmations below."}
      </Text>

      {isNeedsInfo && infoReq ? (
        <View style={[styles.rejectCard, { borderColor: "#D97706", backgroundColor: "#FFFBEB" }]} testID="vetting-info-request">
          <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
            <Ionicons name="information-circle" size={18} color="#B45309" />
            <Text style={[styles.legalTitle, { color: "#92400E" }]}>Action Required — Items to Update</Text>
          </View>
          {infoReq.comment ? <Text style={[styles.checkText, { fontFamily: font.semibold, color: "#78350F" }]}>{infoReq.comment}</Text> : null}
          {flaggedItems.map((key) => (
            <View key={key} style={{ paddingTop: 4 }}>
              <Text style={[styles.checkText, { fontFamily: font.bold, color: "#92400E" }]}>
                • {RULE_LABELS[key] || key}
              </Text>
              {infoReq.item_comments?.[key] ? (
                <Text style={[styles.checkText, { color: "#78350F", paddingLeft: 12 }]}>{infoReq.item_comments[key]}</Text>
              ) : null}
            </View>
          ))}
        </View>
      ) : null}

      {user?.vetting_status === "rejected" && user?.vetting_rejection_reason ? (
        <View style={styles.rejectCard} testID="vetting-rejection-reason">
          <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
            <Ionicons name="alert-circle" size={18} color={colors.error} />
            <Text style={[styles.legalTitle, { color: colors.error }]}>Office feedback — what to fix</Text>
          </View>
          <Text style={[styles.checkText, { fontFamily: font.semibold }]}>{user.vetting_rejection_reason}</Text>
        </View>
      ) : null}

      <Text style={styles.label}>Phone number</Text>
      <TextInput testID="vetting-phone-input" value={phone} onChangeText={setPhone} keyboardType="phone-pad" placeholder="(555) 123-4567" placeholderTextColor={colors.muted} style={styles.field} />

      <Text style={styles.label}>Experience &amp; equipment notes</Text>
      <TextInput testID="vetting-experience-input" value={experience} onChangeText={setExperience} multiline placeholder="e.g. 2 winters of snow removal, own a snow blower and mower" placeholderTextColor={colors.muted} style={[styles.field, { height: 96, paddingTop: space.md, textAlignVertical: "top" }]} />

      <Text style={styles.label}>Equipment you own</Text>
      <Text style={styles.body}>Select everything you own. A Pickup Truck / Van is required to accept Junk Removal jobs.</Text>
      <View style={styles.equipGrid}>
        {EQUIPMENT_OPTIONS.map((item) => {
          const on = equipment.includes(item.key);
          return (
            <Pressable
              key={item.key}
              testID={`vetting-equip-${item.key}`}
              onPress={() => toggleEquip(item.key)}
              style={[styles.equipChip, on && styles.equipChipOn]}
            >
              <Ionicons name={item.icon as any} size={16} color={on ? colors.onBrandPrimary : colors.brandPrimary} />
              <Text style={[styles.equipText, on && styles.equipTextOn]}>{item.label}</Text>
            </Pressable>
          );
        })}
      </View>

      <Text style={styles.label}>
        Government Photo ID {idMustReupload ? "(required — please upload clear photo)" : "(on file — tap to replace if needed)"}
      </Text>
      <Pressable
        testID="vetting-id-button"
        onPress={() => setSheet("id")}
        style={[styles.idRow, flaggedItems.includes("id_photo") && { borderColor: "#D97706", borderWidth: 2 }]}
      >
        <Ionicons name={idPhoto || !idMustReupload ? "checkmark-circle" : "id-card-outline"} size={22} color={flaggedItems.includes("id_photo") && !idPhoto ? "#D97706" : colors.brandPrimary} />
        <Text style={styles.idText}>
          {idPhoto
            ? "New Photo ID selected — tap to change"
            : !idMustReupload
              ? "Existing Photo ID on file — tap to replace"
              : "Add a clear photo of your driver's license or ID"}
        </Text>
      </Pressable>
      {idPhoto?.uri ? (
        <Image source={{ uri: idPhoto.uri }} style={{ width: "100%", height: 160, borderRadius: 12, backgroundColor: colors.surfaceSecondary }} resizeMode="contain" />
      ) : null}

      <Text style={styles.label}>Certificate of Insurance / COI (optional)</Text>
      <Pressable
        testID="vetting-coi-button"
        onPress={() => setSheet("coi")}
        style={[styles.idRow, flaggedItems.includes("coi_photo") && { borderColor: "#D97706", borderWidth: 2 }]}
      >
        <Ionicons name={coiPhoto ? "checkmark-circle" : "shield-outline"} size={22} color={flaggedItems.includes("coi_photo") && !coiPhoto ? "#D97706" : colors.brandPrimary} />
        <Text style={styles.idText}>{coiPhoto ? "Insurance certificate added — tap to change" : "Upload CGL / Liability Insurance certificate"}</Text>
      </Pressable>
      {coiPhoto?.uri ? (
        <Image source={{ uri: coiPhoto.uri }} style={{ width: "100%", height: 140, borderRadius: 12, backgroundColor: colors.surfaceSecondary }} resizeMode="contain" />
      ) : null}
      <TextInput
        testID="vetting-insurance-expiry"
        value={insuranceExpiry}
        onChangeText={setInsuranceExpiry}
        placeholder="Insurance expiry date (optional, e.g. 2027-06-30)"
        placeholderTextColor={colors.muted}
        style={styles.field}
      />

      <View style={styles.legalCard}>
        <Text style={styles.legalTitle}>Required Contractor Legal Agreements</Text>
        {checks.map((c) => (
          <Pressable key={c.key} testID={`vetting-check-${c.key}`} onPress={c.toggle} style={styles.checkRow}>
            <Ionicons name={c.checked ? "checkbox" : "square-outline"} size={22} color={c.checked ? colors.brandPrimary : colors.muted} />
            <Text style={styles.checkText}>{c.text}</Text>
          </Pressable>
        ))}
        <Pressable onPress={() => router.push("/terms")} style={{ alignSelf: "flex-start", paddingTop: 4 }}>
          <Text style={styles.linkText}>Read full Terms &amp; Conditions →</Text>
        </Pressable>
      </View>

      <Button
        testID="vetting-submit-button"
        title="Agree & Send Application"
        onPress={submit}
        loading={saving}
        disabled={!allLegalChecked}
      />

      <PhotoSheet
        visible={sheet === "id"}
        title="Photo ID"
        body="A driver's license or other government ID. Only the app owner can see it."
        onClose={() => setSheet(null)}
        onPicked={setIdPhoto}
      />
      <PhotoSheet
        visible={sheet === "coi"}
        title="Certificate of Insurance"
        body="Upload your Commercial General Liability (CGL) or commercial auto insurance certificate."
        onClose={() => setSheet(null)}
        onPicked={setCoiPhoto}
      />
    </KeyboardAwareScrollView>
  );
}

const useStyles = makeStyles((c) => ({
  title: { fontFamily: font.extrabold, fontSize: 22, color: c.onSurface },
  body: { fontFamily: font.regular, fontSize: 14, lineHeight: 20, color: c.muted },
  label: { fontFamily: font.bold, fontSize: 14, color: c.onSurface, marginTop: space.sm },
  field: { backgroundColor: c.surfaceSecondary, borderRadius: radius.md, borderWidth: 1, borderColor: c.border, paddingHorizontal: space.lg, height: 52, fontFamily: font.regular, fontSize: 15, color: c.onSurface },
  idRow: { flexDirection: "row", alignItems: "center", gap: space.md, padding: space.lg, minHeight: 56, borderRadius: radius.md, borderWidth: 1, borderColor: c.border, backgroundColor: c.brandTertiary },
  idText: { flex: 1, fontFamily: font.semibold, fontSize: 14, color: c.onSurface },
  legalCard: { backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, borderWidth: 1, borderColor: c.border, padding: space.lg, gap: space.md, marginTop: space.sm },
  rejectCard: { backgroundColor: "rgba(198, 40, 40, 0.08)", borderRadius: radius.lg, borderWidth: 1, borderColor: c.error, padding: space.lg, gap: space.xs },
  legalTitle: { fontFamily: font.bold, fontSize: 15, color: c.onSurface },
  checkRow: { flexDirection: "row", alignItems: "flex-start", gap: 10 },
  checkText: { flex: 1, fontFamily: font.regular, fontSize: 13, lineHeight: 19, color: c.onSurface },
  linkText: { fontFamily: font.semibold, fontSize: 13, color: c.brandPrimary },
  equipGrid: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  equipChip: { flexDirection: "row", alignItems: "center", gap: 6, paddingHorizontal: 12, paddingVertical: 8, borderRadius: 99, borderWidth: 1, borderColor: c.border, backgroundColor: c.surfaceSecondary },
  equipChipOn: { backgroundColor: c.brandPrimary, borderColor: c.brandPrimary },
  equipText: { fontFamily: font.semibold, fontSize: 13, color: c.onSurface },
  equipTextOn: { color: c.onBrandPrimary },
}));
