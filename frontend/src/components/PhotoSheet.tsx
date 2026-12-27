import Ionicons from "@react-native-vector-icons/ionicons";
import * as ImagePicker from "expo-image-picker";
import React, { useState } from "react";
import { Linking, Modal, Platform, Pressable, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { Button } from "@/src/components/ui";
import { font, radius, space } from "@/src/fonts";
import { makeStyles, useTheme } from "@/src/theme";

type Props = {
  visible: boolean;
  kind?: "before" | "after";
  title?: string;
  body?: string;
  onClose: () => void;
  onPicked: (asset: ImagePicker.ImagePickerAsset) => void;
};

export function PhotoSheet({ visible, kind, title, body, onClose, onPicked }: Props) {
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const [blocked, setBlocked] = useState<null | "camera" | "library">(null);

  const finish = (r: ImagePicker.ImagePickerResult) => {
    if (!r.canceled && r.assets?.[0]) {
      onClose();
      onPicked(r.assets[0]);
    }
  };

  const opts: ImagePicker.ImagePickerOptions = { mediaTypes: ["images"], quality: 0.65, exif: false, base64: true };

  const takePhoto = async () => {
    if (Platform.OS !== "web") {
      let p = await ImagePicker.getCameraPermissionsAsync();
      if (!p.granted && p.canAskAgain) p = await ImagePicker.requestCameraPermissionsAsync();
      if (!p.granted) return setBlocked("camera");
    }
    setBlocked(null);
    finish(await ImagePicker.launchCameraAsync(opts));
  };

  const pickLibrary = async () => {
    if (Platform.OS !== "web") {
      let p = await ImagePicker.getMediaLibraryPermissionsAsync();
      if (!p.granted && p.canAskAgain) p = await ImagePicker.requestMediaLibraryPermissionsAsync();
      if (!p.granted) return setBlocked("library");
    }
    setBlocked(null);
    finish(await ImagePicker.launchImageLibraryAsync(opts));
  };

  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose}>
      <Pressable style={styles.backdrop} onPress={onClose} testID="photo-sheet-backdrop" />
      <View style={[styles.sheet, { paddingBottom: insets.bottom + space.lg }]} testID="photo-sheet">
        <View style={styles.handle} />
        <Text style={styles.title}>{title ?? (kind === "before" ? "Before photo" : "After photo")}</Text>
        <Text style={styles.body}>
          {body ?? (kind === "before"
            ? "Snap the area before you start. It protects you and shows the customer the starting condition."
            : "Show the finished work from the same angle so the customer can compare.")}
        </Text>
        {blocked ? (
          <View style={styles.blocked} testID="photo-permission-blocked">
            <Ionicons name="lock-closed" size={18} color={colors.error} />
            <Text style={styles.blockedText}>
              {blocked === "camera" ? "Camera" : "Photo"} access is off. Turn it on in Settings to add photos.
            </Text>
          </View>
        ) : null}
        <View style={{ gap: space.md }}>
          {blocked ? (
            <Button testID="photo-open-settings-button" title="Open Settings" icon="settings-outline" onPress={() => Linking.openSettings()} />
          ) : null}
          <Button testID="photo-take-button" title="Take photo" icon="camera" onPress={takePhoto} variant={blocked ? "secondary" : "primary"} />
          <Button testID="photo-library-button" title="Choose from library" icon="images-outline" variant="ghost" onPress={pickLibrary} />
        </View>
      </View>
    </Modal>
  );
}

const useStyles = makeStyles((c) => ({
  backdrop: { flex: 1, backgroundColor: "rgba(0,0,0,0.35)" },
  sheet: { backgroundColor: c.surfaceSecondary, borderTopLeftRadius: radius.lg, borderTopRightRadius: radius.lg, padding: space.xl, gap: space.lg },
  handle: { alignSelf: "center", width: 40, height: 5, borderRadius: 3, backgroundColor: c.borderStrong },
  title: { fontFamily: font.bold, fontSize: 20, color: c.onSurface },
  body: { fontFamily: font.regular, fontSize: 14, color: c.muted, lineHeight: 20 },
  blocked: { flexDirection: "row", gap: space.sm, alignItems: "center", backgroundColor: c.surfaceTertiary, padding: space.md, borderRadius: radius.md },
  blockedText: { flex: 1, fontFamily: font.medium, fontSize: 13, color: c.onSurface },
}));
