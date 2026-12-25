import Ionicons from "@react-native-vector-icons/ionicons";
import { Tabs } from "expo-router";
import { NativeTabs } from "expo-router/native-tabs";
import React, { useEffect, useState } from "react";
import { Platform } from "react-native";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { font } from "@/src/fonts";
import { usesNativeTabs } from "@/src/navigation";
import { useTheme } from "@/src/theme";

export default function TabsLayout() {
  const { user } = useAuth();
  const { colors } = useTheme();
  const isPro = user?.role === "contractor";
  const [unread, setUnread] = useState(0);

  // Chat alert: red badge on the Jobs tab, refreshed every 15 seconds.
  useEffect(() => {
    if (!user?.role) return;
    const check = () => api<{ count: number }>("/chat/unread").then((r) => setUnread(r.count)).catch(() => {});
    check();
    const t = setInterval(check, 15000);
    return () => clearInterval(t);
  }, [user?.role, user?.user_id]);

  if (usesNativeTabs) {
    return (
      <NativeTabs tintColor={colors.brandPrimary}>
        <NativeTabs.Trigger name="find" hidden={!isPro}>
          <NativeTabs.Trigger.Icon sf="magnifyingglass" />
          <NativeTabs.Trigger.Label>Find</NativeTabs.Trigger.Label>
        </NativeTabs.Trigger>
        <NativeTabs.Trigger name="post" hidden={isPro}>
          <NativeTabs.Trigger.Icon sf="plus.circle.fill" />
          <NativeTabs.Trigger.Label>Post</NativeTabs.Trigger.Label>
        </NativeTabs.Trigger>
        <NativeTabs.Trigger name="jobs">
          <NativeTabs.Trigger.Icon sf="list.bullet.rectangle" />
          <NativeTabs.Trigger.Label>Jobs</NativeTabs.Trigger.Label>
          {unread ? <NativeTabs.Trigger.Badge>{String(unread)}</NativeTabs.Trigger.Badge> : null}
        </NativeTabs.Trigger>
        <NativeTabs.Trigger name="earnings" hidden={!isPro}>
          <NativeTabs.Trigger.Icon sf="dollarsign.circle.fill" />
          <NativeTabs.Trigger.Label>Earnings</NativeTabs.Trigger.Label>
        </NativeTabs.Trigger>
        <NativeTabs.Trigger name="profile">
          <NativeTabs.Trigger.Icon sf="person.crop.circle" />
          <NativeTabs.Trigger.Label>Profile</NativeTabs.Trigger.Label>
        </NativeTabs.Trigger>
      </NativeTabs>
    );
  }

  const icon = (name: string) => {
    const TabIcon = ({ color, focused }: { color: string; focused: boolean }) => (
      <Ionicons name={(focused ? name : `${name}-outline`) as any} size={24} color={color} />
    );
    return TabIcon;
  };

  return (
    <Tabs
      screenOptions={{
        headerShown: false,
        tabBarActiveTintColor: colors.brandPrimary,
        tabBarInactiveTintColor: colors.muted,
        tabBarStyle: {
          backgroundColor: colors.surfaceSecondary,
          borderTopColor: colors.border,
          ...(Platform.OS === "web" ? { height: 64 } : {}),
        },
        tabBarItemStyle: { alignSelf: "center" },
        tabBarLabelStyle: { fontFamily: font.semibold, fontSize: 11 },
      }}
    >
      <Tabs.Screen name="find" options={{ title: "Find", href: isPro ? undefined : null, tabBarIcon: icon("search"), tabBarButtonTestID: "tab-find" } as any} />
      <Tabs.Screen name="post" options={{ title: "Post", href: isPro ? null : undefined, tabBarIcon: icon("add-circle"), tabBarButtonTestID: "tab-post" } as any} />
      <Tabs.Screen name="jobs" options={{ title: "Jobs", tabBarIcon: icon("list"), tabBarButtonTestID: "tab-jobs", tabBarBadge: unread || undefined, tabBarBadgeStyle: { backgroundColor: colors.error, color: colors.onError } } as any} />
      <Tabs.Screen name="earnings" options={{ title: "Earnings", href: isPro ? undefined : null, tabBarIcon: icon("wallet"), tabBarButtonTestID: "tab-earnings" } as any} />
      <Tabs.Screen name="profile" options={{ title: "Profile", tabBarIcon: icon("person-circle"), tabBarButtonTestID: "tab-profile" } as any} />
    </Tabs>
  );
}
