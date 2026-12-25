import Ionicons from "@react-native-vector-icons/ionicons";
import type { ImagePickerAsset } from "expo-image-picker";
import React, { useState } from "react";
import { Pressable, Text, TextInput } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";

import { authHeaders, BACKEND, handle, User } from "@/src/api";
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
  const { user, setUser, refresh } = useAuth();
  const [phone, setPhone] = useState("");
  const [experience, setExperience] = useState("");
  const [idPhoto, setIdPhoto] = useState<ImagePickerAsset | null>(null);
  const [sheet, setSheet] = useState(false);
  const [saving, setSaving] = useState(false);

  if (user?.vetting_status === "pending") {
    return (
      <EmptyState
        testID="vetting-pending"
        icon="shield-checkmark-outline"
        title="Application under review"
        body="We check every contractor before they can take jobs. You'll see open gigs here as soon as you're approved."
        action={<Button testID="vetting-refresh-button" title="Check status" variant="ghost" onPress={refresh} />}
      />
    );
  }

  const submit = async () => {
    if (phone.trim().length < 7) return toast("Add your phone number", "error");
    if (experience.trim().length < 10) return toast("Tell us a bit about your experience", "error");
    if (!idPhoto) return toast("Add a photo of your ID", "error");
    setSaving(true);
    try {
      const res = await uploadForm(`${BACKEND}/api/contractor/apply`, {
        fields: { phone, experience },
        files: { file: { uri: idPhoto.uri, name: idPhoto.fileName || "id.jpg", mimeType: idPhoto.mimeType || "image/jpeg" } },
        headers: authHeaders(),
      });
      setUser(await handle<User>(res));
      toast("Application sent", "success");
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setSaving(false);
    }
  };

  return (
    <KeyboardAwareScrollView bottomOffset={24} contentContainerStyle={{ padding: space.lg, gap: space.md }} testID="vetting-form">
      <Text style={styles.title}>{user?.vetting_status === "rejected" ? "Application not approved" : "Get approved to take jobs"}</Text>
      <Text style={styles.body}>
        {user?.vetting_status === "rejected"
          ? "You can update your details and apply again."
          : "Every contractor is checked before taking jobs. Send us your details and a photo ID."}
      </Text>
      <Text style={styles.label}>Phone number</Text>
      <TextInput testID="vetting-phone-input" value={phone} onChangeText={setPhone} keyboardType="phone-pad" placeholder="(555) 123-4567" placeholderTextColor={colors.muted} style={styles.field} />
      <Text style={styles.label}>Experience & equipment</Text>
      <TextInput testID="vetting-experience-input" value={experience} onChangeText={setExperience} multiline placeholder="e.g. 2 winters of snow removal, own a snow blower and mower" placeholderTextColor={colors.muted} style={[styles.field, { height: 96, paddingTop: space.md, textAlignVertical: "top" }]} />
      <Pressable testID="vetting-id-button" onPress={() => setSheet(true)} style={styles.idRow}>
        <Ionicons name={idPhoto ? "checkmark-circle" : "id-card-outline"} size={22} color={colors.brandPrimary} />
        <Text style={styles.idText}>{idPhoto ? "Photo ID added — tap to change" : "Add a photo of your ID"}</Text>
      </Pressable>
      <Button testID="vetting-submit-button" title="Send application" onPress={submit} loading={saving} />
      <PhotoSheet
        visible={sheet}
        title="Photo ID"
        body="A driver's license or other government ID. Only the app owner can see it."
        onClose={() => setSheet(false)}
        onPicked={setIdPhoto}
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
}));
