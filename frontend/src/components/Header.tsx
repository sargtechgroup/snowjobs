import React from "react";
import { Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { font, space } from "@/src/fonts";
import { makeStyles } from "@/src/theme";

export function Header({ title, subtitle, right, children }: { title: string; subtitle?: string; right?: React.ReactNode; children?: React.ReactNode }) {
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  return (
    <View style={[styles.wrap, { paddingTop: insets.top + space.md }]}>
      <View style={styles.row}>
        <View style={{ flex: 1 }}>
          <Text style={styles.title} testID="screen-title">{title}</Text>
          {subtitle ? <Text style={styles.sub}>{subtitle}</Text> : null}
        </View>
        {right}
      </View>
      {children}
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  wrap: { backgroundColor: c.surface, paddingHorizontal: space.lg, paddingBottom: space.md, gap: space.md, borderBottomWidth: 1, borderBottomColor: c.border },
  row: { flexDirection: "row", alignItems: "center" },
  title: { fontFamily: font.extrabold, fontSize: 28, color: c.onSurface },
  sub: { fontFamily: font.regular, fontSize: 14, color: c.muted, marginTop: 2 },
}));
