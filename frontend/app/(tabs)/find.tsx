import Ionicons from "@react-native-vector-icons/ionicons";
import * as Location from "expo-location";
import { useFocusEffect, useRouter } from "expo-router";
import React, { useCallback, useMemo, useRef, useState } from "react";
import {
  ActivityIndicator,
  Animated,
  Dimensions,
  FlatList,
  PanResponder,
  Platform,
  Pressable,
  RefreshControl,
  Text,
  View,
} from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api, Job, money } from "@/src/api";
import { useAuth } from "@/src/auth";
import { ChipRow } from "@/src/components/Chips";
import { Header } from "@/src/components/Header";
import { JobCard } from "@/src/components/JobCard";
import { JobsMap } from "@/src/components/JobsMap";
import { SurgeZone } from "@/src/components/mapHtml";
import { Coords, milesBetween, NearbyToggle } from "@/src/components/Nearby";
import { Button, Centered, EmptyState, useToast } from "@/src/components/ui";
import { VettingForm } from "@/src/components/VettingForm";
import { font, radius, space } from "@/src/fonts";
import { usesNativeTabs } from "@/src/navigation";
import { useSubscription } from "@/src/revenuecat";
import { useTheme } from "@/src/theme";

const EARLY_MS = 30 * 60 * 1000;

type F = "" | "snow" | "lawn" | "yard" | "junk" | "pressure_wash" | "gutter" | "pet_waste";
type Snap = "peek" | "half" | "full";
type RadiusKm = 10 | 30 | 100;
const RADII: RadiusKm[] = [10, 30, 100];

function kmBetween(a: Coords, b: Coords): number {
  const rad = (d: number) => (d * Math.PI) / 180;
  const dLat = rad(b.lat - a.lat);
  const dLng = rad(b.lng - a.lng);
  const s =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(rad(a.lat)) * Math.cos(rad(b.lat)) * Math.sin(dLng / 2) ** 2;
  return 6371 * 2 * Math.atan2(Math.sqrt(s), Math.sqrt(1 - s));
}

async function fetchCurrentCoords(): Promise<Coords | null> {
  if (Platform.OS === "web") {
    if (typeof navigator === "undefined" || !navigator.geolocation) return null;
    return await new Promise<Coords | null>((resolve) => {
      navigator.geolocation.getCurrentPosition(
        (pos) => resolve({ lat: pos.coords.latitude, lng: pos.coords.longitude }),
        () => resolve(null),
        { enableHighAccuracy: false, timeout: 7000 },
      );
    });
  }
  try {
    const { status } = await Location.requestForegroundPermissionsAsync();
    if (status !== "granted") return null;
    const pos = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced });
    return { lat: pos.coords.latitude, lng: pos.coords.longitude };
  } catch {
    return null;
  }
}

export default function FindScreen() {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const router = useRouter();
  const { user, setUser, refresh } = useAuth();
  const approved = user?.vetting_status === "approved";
  const { isSubscribed } = useSubscription();
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<F>("");
  const [refreshing, setRefreshing] = useState(false);
  const [cutoff, setCutoff] = useState("");
  const [surge, setSurge] = useState<{ multiplier: number; until: string } | null>(null);
  const [surgeZones, setSurgeZones] = useState<SurgeZone[]>([]);
  const [accepting, setAccepting] = useState<string | null>(null);
  const [isOnline, setIsOnline] = useState<boolean>(Boolean((user as any)?.is_online));
  const [togglingOnline, setTogglingOnline] = useState(false);
  const [radiusKm, setRadiusKm] = useState<RadiusKm>(
    ((user as any)?.work_radius_km === 10 || (user as any)?.work_radius_km === 100 ? (user as any).work_radius_km : 30) as RadiusKm,
  );
  const [coords, setCoords] = useState<Coords | null>(
    (user as any)?.last_lat != null && (user as any)?.last_lng != null
      ? { lat: Number((user as any).last_lat), lng: Number((user as any).last_lng) }
      : null,
  );

  const winH = Dimensions.get("window").height;
  const snaps = useMemo(
    () => ({
      peek: Math.max(150, Math.round(winH * 0.22)),
      half: Math.round(winH * 0.48),
      full: Math.round(winH * 0.80),
    }),
    [winH],
  );
  const [snap, setSnap] = useState<Snap>("half");
  const sheetH = useRef(new Animated.Value(snaps.half)).current;
  const dragStartH = useRef(snaps.half);

  const animateTo = useCallback(
    (next: Snap) => {
      setSnap(next);
      Animated.spring(sheetH, { toValue: snaps[next], useNativeDriver: false, bounciness: 4 }).start();
    },
    [sheetH, snaps],
  );

  const pan = useMemo(
    () =>
      PanResponder.create({
        onMoveShouldSetPanResponder: (_, g) => Math.abs(g.dy) > 8,
        onPanResponderGrant: () => {
          sheetH.stopAnimation((val) => {
            dragStartH.current = val;
          });
        },
        onPanResponderMove: (_, g) => {
          const next = Math.max(snaps.peek, Math.min(snaps.full, dragStartH.current - g.dy));
          sheetH.setValue(next);
        },
        onPanResponderRelease: (_, g) => {
          const cur = dragStartH.current - g.dy;
          if (g.vy < -0.5) return animateTo(cur > snaps.half ? "full" : "half");
          if (g.vy > 0.5) return animateTo(cur < snaps.half ? "peek" : "half");
          const dPeek = Math.abs(cur - snaps.peek);
          const dHalf = Math.abs(cur - snaps.half);
          const dFull = Math.abs(cur - snaps.full);
          if (dFull <= dHalf && dFull <= dPeek) animateTo("full");
          else if (dPeek <= dHalf) animateTo("peek");
          else animateTo("half");
        },
      }),
    [animateTo, sheetH, snaps],
  );

  const cycleSnap = () => animateTo(snap === "peek" ? "half" : snap === "half" ? "full" : "peek");

  const load = useCallback(
    async (f: F, overrideCoords?: Coords | null, overrideRadius?: RadiusKm) => {
      try {
        const useC = overrideCoords !== undefined ? overrideCoords : coords;
        const useR = overrideRadius ?? radiusKm;
        const qs = new URLSearchParams();
        if (f) qs.set("service", f);
        if (useC) {
          qs.set("lat", String(useC.lat));
          qs.set("lng", String(useC.lng));
          qs.set("radius_km", String(useR));
        }
        const suffix = qs.toString() ? `?${qs.toString()}` : "";
        setJobs(await api<Job[]>(`/jobs/open${suffix}`));
        api<{ surge: typeof surge }>("/pricing").then((p) => setSurge(p.surge)).catch(() => {});
        api<SurgeZone[]>("/surge-zones").then(setSurgeZones).catch(() => {});
        setCutoff(new Date(Date.now() - EARLY_MS).toISOString());
        setError(null);
      } catch (e: any) {
        setError(e.message);
      }
    },
    [coords, radiusKm],
  );

  const toggleOnline = async (nextOnline: boolean, nextRadius: RadiusKm = radiusKm) => {
    setTogglingOnline(true);
    try {
      let c = coords;
      if (nextOnline) {
        const live = await fetchCurrentCoords();
        if (live) {
          c = live;
          setCoords(live);
        } else if (!c) {
          toast("Location unavailable — showing jobs near Toronto. Enable GPS for exact radius.", "info");
          c = { lat: 43.6532, lng: -79.3832 };
          setCoords(c);
        }
      }
      const updated = await api<any>("/contractor/availability", {
        method: "POST",
        body: {
          is_online: nextOnline,
          work_radius_km: nextRadius,
          lat: c?.lat ?? null,
          lng: c?.lng ?? null,
        },
      });
      setUser(updated);
      setIsOnline(nextOnline);
      setRadiusKm(nextRadius);
      if (nextOnline) {
        await load(filter, c, nextRadius);
        toast(`You're online — showing jobs within ${nextRadius} km`, "success");
      } else {
        toast("You're now offline", "info");
      }
    } catch (e: any) {
      toast(e?.message || "Could not update online status", "error");
    } finally {
      setTogglingOnline(false);
    }
  };

  const changeRadius = async (r: RadiusKm) => {
    setRadiusKm(r);
    if (!isOnline) return;
    try {
      await api("/contractor/availability", {
        method: "POST",
        body: { is_online: true, work_radius_km: r, lat: coords?.lat ?? null, lng: coords?.lng ?? null },
      });
    } catch {}
    await load(filter, coords, r);
  };

  useFocusEffect(
    useCallback(() => {
      if (approved && isOnline) {
        (async () => {
          const live = await fetchCurrentCoords();
          const useC = live || coords;
          if (live) setCoords(live);
          await load(filter, useC, radiusKm);
        })();
      } else if (!approved) {
        refresh();
      }
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [load, filter, approved, isOnline, radiusKm]),
  );

  const openJob = useCallback((id: string) => router.push(`/job/${id}`), [router]);

  const accept = async (id: string) => {
    setAccepting(id);
    try {
      await api(`/jobs/${id}/accept`, { method: "POST" });
      toast("Gig accepted! Set arrival schedule in Jobs.", "success");
      load(filter);
    } catch (e: any) {
      toast(e.message, "error");
      load(filter);
    } finally {
      setAccepting(null);
    }
  };

  const dist = (j: Job) => (coords && j.lat != null && j.lng != null ? milesBetween(coords, { lat: j.lat, lng: j.lng }) : undefined);
  const distKm = (j: Job) => (coords && j.lat != null && j.lng != null ? kmBetween(coords, { lat: j.lat, lng: j.lng }) : undefined);
  const myRating = user?.rating ?? 5.0;
  const hasPriority = isSubscribed || Boolean(user?.is_premium) || myRating >= 4.75;
  // Rating-based priority queue for best lots: 4.75+ or GroundWorkr Plus = instant access;
  // 4.5–4.74 = 10 min delay; 4.0–4.49 = 20 min delay; < 4.0 = 30 min delay. Paying for Plus bypasses rating delays!
  const delayMin = hasPriority ? 0 : myRating >= 4.5 ? 10 : myRating >= 4.0 ? 20 : 30;
  const tierCutoff = delayMin > 0 ? new Date(Date.now() - delayMin * 60 * 1000).toISOString() : "";
  const early = hasPriority ? [] : (jobs ?? []).filter((j) => !!tierCutoff && j.created_at > tierCutoff && !j.offered_to?.includes(user?.user_id ?? ""));
  const withinRadius = (jobs ?? []).filter((j) => {
    if (!coords) return false;
    const dk = distKm(j);
    return dk != null && dk <= radiusKm;
  });
  const nearbySurgeZones = coords
    ? surgeZones.filter((z) => kmBetween(coords, { lat: z.lat, lng: z.lng }) <= Math.max(radiusKm * 2, 150))
    : [];
  const visible = withinRadius.filter((j) => !early.includes(j));
  const sorted = coords ? [...visible].sort((a, b) => (distKm(a) ?? Infinity) - (distKm(b) ?? Infinity)) : visible;

  const pins = visible
    .filter((j) => j.lat != null && j.lng != null)
    .map((j: any) => ({
      id: j.id,
      lat: j.lat as number,
      lng: j.lng as number,
      label: `${j.service_label} · ${money(j.contractor_share)} payout${j.surge_multiplier > 1 ? ` ⚡ ×${Number(j.surge_multiplier).toFixed(2)}` : ""}`,
    }));
  const mapPins = pins.length
    ? pins
    : coords
      ? [{ id: "", lat: coords.lat, lng: coords.lng, label: "Your location" }]
      : [{ id: "", lat: 43.6532, lng: -79.3832, label: "Open gigs map" }];

  const bottomChrome = usesNativeTabs ? insets.bottom : 0;

  if (user?.vetting_status !== "approved") {
    return (
      <View style={{ flex: 1, backgroundColor: colors.surface }} testID="find-screen">
        <Header title="Find gigs" subtitle="Contractor check" />
        <VettingForm />
      </View>
    );
  }

  if (user?.contractor_paused) {
    return (
      <View style={{ flex: 1, backgroundColor: colors.surface }} testID="contractor-paused-screen">
        <Header title="Account paused" subtitle="Pending admin review" />
        <EmptyState
          icon="pause-circle-outline"
          title="Contractor account paused"
          body={user.contractor_pause_reason || "Your account is paused pending an admin review of your cumulative star rating or open dispute."}
          action={<Button title="Refresh status" variant="ghost" onPress={refresh} />}
        />
      </View>
    );
  }

  const workRadiusOverlay = isOnline && coords ? { lat: coords.lat, lng: coords.lng, radiusKm } : null;

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="find-screen">
      {/* Full-screen background map */}
      <View style={{ position: "absolute", top: 0, left: 0, right: 0, bottom: 0 }}>
        <JobsMap pins={isOnline ? mapPins : []} zones={isOnline ? nearbySurgeZones : []} workRadius={workRadiusOverlay} onSelect={(id) => id && openJob(id)} fullScreen />
      </View>

      {/* Floating top overlay: Go Online + Radius (10km/30km/100km) + Service filters */}
      <View
        style={{
          position: "absolute",
          top: 0,
          left: 0,
          right: 0,
          paddingTop: insets.top + space.sm,
          paddingHorizontal: space.md,
          paddingBottom: space.sm,
          backgroundColor: "rgba(247, 247, 245, 0.95)",
          borderBottomWidth: 1,
          borderBottomColor: colors.border,
          gap: space.xs,
          zIndex: 10,
        }}
      >
        <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: space.sm }}>
          <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
            <Pressable
              testID="go-online-toggle"
              onPress={() => toggleOnline(!isOnline)}
              disabled={togglingOnline}
              style={{
                flexDirection: "row",
                alignItems: "center",
                gap: 6,
                paddingHorizontal: 12,
                paddingVertical: 7,
                borderRadius: 99,
                backgroundColor: isOnline ? colors.brandPrimary : colors.surfaceCard,
                borderWidth: 1,
                borderColor: isOnline ? colors.brandPrimary : colors.border,
              }}
            >
              <View style={{ width: 8, height: 8, borderRadius: 4, backgroundColor: isOnline ? "#7CF29C" : colors.muted }} />
              <Text style={{ fontFamily: font.extrabold, fontSize: 13, color: isOnline ? "#fff" : colors.onSurface }}>
                {togglingOnline ? "..." : isOnline ? "Online" : "Offline"}
              </Text>
            </Pressable>
            <Text style={{ fontFamily: font.bold, fontSize: 14, color: colors.onSurface }}>
              {isOnline ? `${sorted.length} job${sorted.length === 1 ? "" : "s"} · ${radiusKm} km` : "Go online for jobs"}
            </Text>
          </View>
          {isOnline ? (
            <Pressable
              onPress={() => load(filter)}
              style={{ paddingHorizontal: 10, paddingVertical: 6, borderRadius: 99, backgroundColor: colors.brandTertiary }}
            >
              <Ionicons name="refresh" size={16} color={colors.brandPrimary} />
            </Pressable>
          ) : null}
        </View>

        {/* Work Radius Selector: 10 km / 30 km / 100 km */}
        <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
          <Text style={{ fontFamily: font.semibold, fontSize: 12, color: colors.muted, marginRight: 2 }}>Radius:</Text>
          {RADII.map((r) => {
            const active = radiusKm === r;
            return (
              <Pressable
                key={r}
                testID={`radius-${r}km`}
                onPress={() => changeRadius(r)}
                style={{
                  paddingHorizontal: 12,
                  paddingVertical: 5,
                  borderRadius: 99,
                  backgroundColor: active ? colors.brandPrimary : colors.surfaceCard,
                  borderWidth: 1,
                  borderColor: active ? colors.brandPrimary : colors.border,
                }}
              >
                <Text style={{ fontFamily: font.bold, fontSize: 12, color: active ? "#fff" : colors.onSurface }}>{r} km</Text>
              </Pressable>
            );
          })}
        </View>

        {isOnline ? (
          <ChipRow
            testPrefix="find-filter"
            value={filter}
            onChange={setFilter}
            items={[
              { key: "", label: "All" },
              { key: "snow", label: "Snow" },
              { key: "lawn", label: "Lawn" },
              { key: "yard", label: "Yard" },
              { key: "junk", label: "Junk" },
              { key: "pressure_wash", label: "Pressure Wash" },
              { key: "gutter", label: "Gutters" },
              { key: "pet_waste", label: "Dog Poop" },
            ]}
          />
        ) : null}
      </View>

      {/* Offline Gate Card OR Online Draggable Slide-Up Jobs Sheet */}
      {!isOnline ? (
        <View
          testID="offline-go-online-card"
          style={{
            position: "absolute",
            left: space.lg,
            right: space.lg,
            bottom: bottomChrome + space.xl,
            backgroundColor: colors.surfaceCard,
            borderRadius: 22,
            padding: space.xl,
            borderWidth: 1,
            borderColor: colors.border,
            shadowColor: "#000",
            shadowOpacity: 0.18,
            shadowRadius: 16,
            shadowOffset: { width: 0, height: 6 },
            elevation: 12,
            gap: space.md,
            zIndex: 20,
          }}
        >
          <View style={{ flexDirection: "row", alignItems: "center", gap: space.sm }}>
            <Ionicons name="radio-outline" size={24} color={colors.brandPrimary} />
            <Text style={{ fontFamily: font.extrabold, fontSize: 18, color: colors.onSurface }}>
              You&apos;re Offline
            </Text>
          </View>
          <Text style={{ fontFamily: font.regular, fontSize: 14, color: colors.muted, lineHeight: 20 }}>
            Choose your work radius and go online to view and accept open GroundWorkr jobs near your live location.
          </Text>
          <View style={{ flexDirection: "row", gap: space.sm }}>
            {RADII.map((r) => {
              const active = radiusKm === r;
              return (
                <Pressable
                  key={r}
                  onPress={() => setRadiusKm(r)}
                  style={{
                    flex: 1,
                    paddingVertical: 11,
                    borderRadius: radius.md,
                    alignItems: "center",
                    backgroundColor: active ? colors.brandSecondary : colors.surface,
                    borderWidth: 1.5,
                    borderColor: active ? colors.brandPrimary : colors.border,
                  }}
                >
                  <Text style={{ fontFamily: font.extrabold, fontSize: 14, color: active ? colors.brandPrimary : colors.onSurface }}>{r} km</Text>
                </Pressable>
              );
            })}
          </View>
          <Button
            testID="go-online-button"
            title={`Go Online (${radiusKm} km radius)`}
            icon="power-outline"
            loading={togglingOnline}
            onPress={() => toggleOnline(true, radiusKm)}
          />
        </View>
      ) : (
      <Animated.View
        testID="jobs-slide-sheet"
        style={{
          position: "absolute",
          left: 0,
          right: 0,
          bottom: 0,
          height: sheetH,
          backgroundColor: colors.surface,
          borderTopLeftRadius: 22,
          borderTopRightRadius: 22,
          borderTopWidth: 1,
          borderColor: colors.border,
          shadowColor: "#000",
          shadowOpacity: 0.16,
          shadowRadius: 12,
          shadowOffset: { width: 0, height: -4 },
          elevation: 12,
          zIndex: 20,
        }}
      >
        {/* Drag handle bar */}
        <View {...pan.panHandlers} style={{ alignItems: "center", paddingTop: 10, paddingBottom: 8 }}>
          <Pressable onPress={cycleSnap} style={{ alignItems: "center", gap: 6, width: "100%" }} testID="sheet-handle">
            <View style={{ width: 42, height: 5, borderRadius: 99, backgroundColor: colors.border }} />
            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", width: "100%", paddingHorizontal: space.lg }}>
              <Text style={{ fontFamily: font.bold, fontSize: 15, color: colors.onSurface }}>
                {sorted.length} Open Job{sorted.length === 1 ? "" : "s"} Nearby
              </Text>
              <Text style={{ fontFamily: font.semibold, fontSize: 12, color: colors.brandPrimary }}>
                {snap === "full" ? "Show map" : snap === "half" ? "Expand" : "Slide up"}
              </Text>
            </View>
          </Pressable>
        </View>

        {jobs === null && !error ? (
          <Centered><ActivityIndicator color={colors.brandPrimary} /></Centered>
        ) : error ? (
          <Centered testID="find-error">
            <Text style={{ fontFamily: font.medium, color: colors.onSurface }}>{error}</Text>
            <Button testID="find-retry-button" title="Retry" onPress={() => load(filter)} />
          </Centered>
        ) : (
          <FlatList
            data={sorted}
            keyExtractor={(j) => j.id}
            contentContainerStyle={{ paddingHorizontal: space.lg, paddingTop: space.xs, gap: space.md, paddingBottom: bottomChrome + space.xl, flexGrow: 1 }}
            refreshControl={
              <RefreshControl
                refreshing={refreshing}
                onRefresh={async () => {
                  setRefreshing(true);
                  await load(filter);
                  setRefreshing(false);
                }}
                tintColor={colors.brandPrimary}
              />
            }
            renderItem={({ item, index }) => (
              <JobCard
                job={item}
                index={index}
                showPayout
                distance={dist(item)}
                footer={
                  item.service === "junk" && !user?.owns_truck ? (
                    <Button title="Truck required (Profile)" icon="car-outline" variant="ghost" onPress={() => router.push("/profile")} />
                  ) : (
                    <Button testID={`accept-job-${item.id}`} title="Accept gig" icon="checkmark" loading={accepting === item.id} onPress={() => accept(item.id)} />
                  )
                }
              />
            )}
            ListHeaderComponent={
              <View style={{ gap: space.sm }}>
                {surge ? (
                  <View testID="surge-banner" style={{ flexDirection: "row", alignItems: "center", gap: space.sm, padding: space.md, borderRadius: radius.md, backgroundColor: colors.warning }}>
                    <Ionicons name="thunderstorm" size={18} color={colors.onWarning} />
                    <Text style={{ flex: 1, fontFamily: font.bold, fontSize: 12, lineHeight: 17, color: colors.onWarning }}>
                      Storm surge ×{surge.multiplier} active until {new Date(surge.until).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" })}.
                    </Text>
                  </View>
                ) : null}
                {user?.admin_review_required ? (
                  <View style={{ flexDirection: "row", alignItems: "center", gap: space.sm, padding: space.md, borderRadius: radius.md, backgroundColor: "rgba(230, 119, 0, 0.12)" }}>
                    <Ionicons name="shield-half-outline" size={18} color={colors.warning} />
                    <Text style={{ flex: 1, fontFamily: font.semibold, fontSize: 12, color: colors.onSurface }}>
                      Account under admin review (★ {myRating.toFixed(2)}). You can continue accepting gigs unless suspended.
                    </Text>
                  </View>
                ) : null}
                {early.length ? (
                  <Pressable testID="early-access-banner" onPress={() => router.push("/paywall")} style={{ flexDirection: "row", alignItems: "center", gap: space.sm, padding: space.md, borderRadius: radius.md, backgroundColor: colors.brandSecondary }}>
                    <Text style={{ flex: 1, fontFamily: font.semibold, fontSize: 12, color: colors.onBrandSecondary }}>
                      {early.length} top gig{early.length > 1 ? "s" : ""} reserved for 5★ pros &amp; GroundWorkr Plus ({delayMin} min wait at ★ {myRating.toFixed(1)}). Upgrade to bypass!
                    </Text>
                    <Text style={{ fontFamily: font.bold, fontSize: 12, color: colors.brandPrimary }}>Get Plus</Text>
                  </Pressable>
                ) : null}
                <NearbyToggle coords={coords} onCoords={setCoords} />
              </View>
            }
            ListEmptyComponent={
              <EmptyState testID="find-empty" icon="hammer-outline" title={`No open gigs within ${radiusKm} km`} body="Try switching to a wider radius (30 km or 100 km) or pull down to refresh." />
            }
          />
        )}
      </Animated.View>
      )}
    </View>
  );
}
