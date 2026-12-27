import Ionicons from "@react-native-vector-icons/ionicons";
import type { ImagePickerAsset } from "expo-image-picker";
import * as Location from "expo-location";
import { useFocusEffect, useLocalSearchParams, useRouter } from "expo-router";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { ActivityIndicator, Linking, Platform, Pressable, RefreshControl, Text, TextInput, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api, authHeaders, BACKEND, handle, Job, money } from "@/src/api";
import { useAuth } from "@/src/auth";
import { BeforeAfter } from "@/src/components/BeforeAfter";
import { JobsMap } from "@/src/components/JobsMap";
import { PhotoSheet } from "@/src/components/PhotoSheet";
import { Button, Centered, ServiceIcon, Stars, StatusChip, useToast } from "@/src/components/ui";
import { font, radius, space } from "@/src/fonts";
import { useSubscription } from "@/src/revenuecat";
import { makeStyles, useTheme } from "@/src/theme";
import { uploadForm } from "@/src/utils/upload";

const DISPUTE: Record<string, string> = {
  open: "Dispute sent — the office is reviewing it.",
  upheld: "Dispute accepted — this rating no longer counts toward your score.",
  rejected: "Dispute reviewed — the rating stays.",
};

export default function JobDetail() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const router = useRouter();
  const toast = useToast();
  const { user } = useAuth();
  const { isSubscribed } = useSubscription();
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [sheet, setSheet] = useState<"before" | "after" | null>(null);
  const sheetKindRef = useRef<"before" | "after">("before");
  const openPhotoSheet = (kind: "before" | "after") => {
    sheetKindRef.current = kind;
    setSheet(kind);
  };
  const [newPrice, setNewPrice] = useState("");
  const [priceNote, setPriceNote] = useState("");
  const [tipInput, setTipInput] = useState("");
  const [scheduleInput, setScheduleInput] = useState("");
  const [mileageInput, setMileageInput] = useState("");
  const [mileageUnit, setMileageUnit] = useState<"km" | "mi">("km");
  const [showIssueForm, setShowIssueForm] = useState(false);
  const [issueTitle, setIssueTitle] = useState("");
  const [issueDesc, setIssueDesc] = useState("");
  const [issueSeverity, setIssueSeverity] = useState<"low" | "medium" | "high">("medium");
  const [issueReply, setIssueReply] = useState<Record<string, string>>({});
  const [showLog, setShowLog] = useState(false);
  const [stars, setStars] = useState(5);
  const [comment, setComment] = useState("");
  const [reason, setReason] = useState("");
  const [clientStars, setClientStars] = useState(5);
  const [clientComment, setClientComment] = useState("");

  const [favs, setFavs] = useState<string[]>([]);
  const isFav = !!job?.contractor_id && favs.includes(job.contractor_id);
  const toggleFav = async () => {
    setBusy("fav");
    try {
      const list = await api<{ user_id: string }[]>("/favorites", { body: { contractor_id: job?.contractor_id, favorite: !isFav } });
      setFavs(list.map((f) => f.user_id));
      toast(isFav ? "Removed from favourites" : "Added — your new jobs go to favourites first", "success");
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(null);
    }
  };

  const rebook = async (repeat: "weekly" | null) => {
    setBusy(repeat ? "rebook-weekly" : "rebook");
    try {
      const next = await api<Job>(`/jobs/${id}/rebook`, { body: { repeat } });
      toast(repeat ? "Weekly visits booked" : "Booked again", "success");
      router.push(`/job/${next.id}`);
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(null);
    }
  };

  const load = useCallback(async () => {
    try {
      setJob(await api<Job>(`/jobs/${id}`));
      setError(null);
      api<{ user_id: string }[]>("/favorites").then((l) => setFavs(l.map((f) => f.user_id))).catch(() => {});
    } catch (e: any) {
      setError(e.message);
    }
  }, [id]);
  useFocusEffect(useCallback(() => { load(); }, [load]));

  // Auto-refresh live contractor location, ETA, and unread messages every 10s while job is active
  useEffect(() => {
    if (!job || !["accepted", "in_progress"].includes(job.status)) return;
    const t = setInterval(() => {
      load();
    }, 10000);
    return () => clearInterval(t);
  }, [job?.status, load]);

  const run = async (key: string, fn: () => Promise<Job>, ok?: string) => {
    setBusy(key);
    try {
      const j = await fn();
      // Action responses don't carry the per-viewer extras, so keep the ones already loaded.
      setJob((p) => ({ ...j, unread: j.unread ?? p?.unread, contractor_top_month: j.contractor_top_month ?? p?.contractor_top_month, client_rated: j.client_rated ?? p?.client_rated }));
      if (ok) toast(ok, "success");
    } catch (e: any) {
      toast(e.message, "error");
      load();
    } finally {
      setBusy(null);
    }
  };
  const post = (path: string, body?: any) => () => api<Job>(`/jobs/${id}/${path}`, { method: "POST", body });

  const upload = (kind: "before" | "after", asset: ImagePickerAsset) =>
    run(`photo-${kind}`, async () => {
      const fields: Record<string, string> = { kind };
      const files: Record<string, { uri: string; name: string; mimeType: string }> = {};
      if (asset.base64) {
        fields.photo_b64 = asset.base64;
        fields.photo_mime = asset.mimeType || "image/jpeg";
      } else {
        files.file = { uri: asset.uri, name: asset.fileName || `${kind}.jpg`, mimeType: asset.mimeType || "image/jpeg" };
      }
      const res = await uploadForm(`${BACKEND}/api/jobs/${id}/photo`, {
        fields,
        files,
        headers: authHeaders(),
      });
      return handle<Job>(res);
    }, `${kind === "before" ? "Before" : "After"} photo saved`);

  const submitIssue = async () => {
    if (issueTitle.trim().length < 3) return toast("Enter a short issue title", "error");
    if (issueDesc.trim().length < 5) return toast("Describe the issue", "error");
    await run("issue-new", post("issues", { title: issueTitle.trim(), description: issueDesc.trim(), severity: issueSeverity, category: "job" }), "Issue logged");
    setIssueTitle("");
    setIssueDesc("");
    setShowIssueForm(false);
  };

  const replyIssue = async (issueId: string, status?: "resolved") => {
    const txt = (issueReply[issueId] || "").trim() || (status === "resolved" ? "Marked resolved." : "");
    if (!txt) return toast("Enter a comment first", "error");
    await run(`issue-${issueId}`, post(`issues/${issueId}/reply`, { text: txt, ...(status ? { status } : {}) }), status === "resolved" ? "Issue marked resolved" : "Comment added");
    setIssueReply((prev) => ({ ...prev, [issueId]: "" }));
  };

  const openDirections = async (provider: "apple" | "google") => {
    if (!job) return;
    const targetLat = job.client_location?.lat ?? job.lat;
    const targetLng = job.client_location?.lng ?? job.lng;
    const dest = targetLat != null && targetLng != null ? `${targetLat},${targetLng}` : encodeURIComponent(job.address);
    const url =
      provider === "apple"
        ? `https://maps.apple.com/?daddr=${dest}&dirflg=d`
        : `https://www.google.com/maps/dir/?api=1&destination=${dest}&travelmode=driving`;
    try {
      if (Platform.OS === "web") {
        window.open(url, "_blank", "noopener,noreferrer");
      } else {
        await Linking.openURL(url);
      }
    } catch {
      toast("Could not open maps app", "error");
    }
  };

  const shareLiveLocation = async () => {
    setBusy("live-loc");
    try {
      const { status } = await Location.requestForegroundPermissionsAsync();
      if (status !== "granted") return toast("Location permission needed to share live location & ETA", "error");
      const loc = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced });
      await run("live-loc", post("location", { lat: loc.coords.latitude, lng: loc.coords.longitude }), "Live location & ETA updated");
    } catch {
      toast("Could not read GPS location", "error");
    } finally {
      setBusy(null);
    }
  };

  const saveSchedule = async () => {
    if (scheduleInput.trim().length < 2) return toast("Enter a scheduled arrival time (e.g. Today 3:30 PM)", "error");
    await run("schedule", post("schedule", { scheduled_arrival: scheduleInput.trim() }), "Arrival schedule updated");
    setScheduleInput("");
  };

  const saveMileage = async (dist: number, unit: "km" | "mi", source: "gps" | "manual") => {
    if (!(dist > 0 && dist <= 5000)) return toast("Enter a valid distance", "error");
    await run("mileage", post("mileage", { distance: Math.round(dist * 100) / 100, unit, source }), `Saved ${dist.toFixed(1)} ${unit}`);
    setMileageInput("");
  };

  const measureGpsDistance = async () => {
    if (job?.lat == null || job?.lng == null) return toast("Job coordinates unavailable — enter distance manually", "error");
    setBusy("mileage-gps");
    try {
      const { status } = await Location.requestForegroundPermissionsAsync();
      if (status !== "granted") return toast("Location permission needed to measure distance", "error");
      const loc = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced });
      const toRad = (d: number) => (d * Math.PI) / 180;
      const dLat = toRad(job.lat - loc.coords.latitude);
      const dLng = toRad(job.lng - loc.coords.longitude);
      const a = Math.sin(dLat / 2) ** 2 + Math.cos(toRad(loc.coords.latitude)) * Math.cos(toRad(job.lat)) * Math.sin(dLng / 2) ** 2;
      const km = Math.max(0.1, 6371 * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a)));
      const val = mileageUnit === "km" ? km : km * 0.621371;
      setMileageInput(val.toFixed(1));
      toast(`Measured ${val.toFixed(1)} ${mileageUnit} — tap Save to record`, "success");
    } catch {
      toast("Could not read GPS location — enter distance manually", "error");
    } finally {
      setBusy(null);
    }
  };

  const sendTip = async (amt: number) => {
    if (!(amt >= 1 && amt <= 500)) return toast("Enter a tip between $1 and $500", "error");
    await run("tip", post("tip", { amount: Math.round(amt * 100) / 100 }), `Tipped ${money(amt)} — 100% goes to your contractor`);
    setTipInput("");
  };

  const proposePrice = () => {
    const p = parseFloat(newPrice);
    if (!p || p <= 0) return toast("Enter a valid price", "error");
    run("adjust", post("adjust-price", { price: p, note: priceNote }), "Sent to the client for approval").then(() => {
      setNewPrice("");
      setPriceNote("");
    });
  };

  const back = (
    <Pressable testID="job-back-button" onPress={() => (router.canGoBack() ? router.back() : router.replace("/jobs"))} style={styles.back} hitSlop={8}>
      <Ionicons name="chevron-back" size={24} color={colors.onSurface} />
    </Pressable>
  );

  if (!job) {
    return (
      <View style={[styles.root, { paddingTop: insets.top }]} testID="job-screen">
        <View style={styles.topBar}>{back}</View>
        <Centered testID={error ? "job-error" : undefined}>
          {error ? (
            <>
              <Text style={styles.body}>{error}</Text>
              <Button testID="job-retry-button" title="Retry" onPress={load} />
            </>
          ) : (
            <ActivityIndicator color={colors.brandPrimary} />
          )}
        </Centered>
      </View>
    );
  }

  const isCustomer = job.customer_id === user?.user_id;
  const isAssigned = job.contractor_id === user?.user_id;
  const canAccept = user?.role === "contractor" && job.status === "open" && !isCustomer;
  const canAdjust = isAssigned && ["accepted", "in_progress"].includes(job.status);
  const done = ["completed", "paid"].includes(job.status);
  const discountPct = job.estimate.discount_kind || job.estimate.loyalty_discount ? job.estimate.loyalty?.pct ?? 0 : 0;
  const newPay = Math.round((job.proposed_price ?? 0) * (100 - discountPct)) / 100;
  const charged = !["open", "cancelled"].includes(job.status);

  return (
    <View style={[styles.root, { paddingTop: insets.top }]} testID="job-screen">
      <View style={styles.topBar}>
        {back}
        <Text style={styles.topTitle} numberOfLines={1}>Job details</Text>
        <View style={{ width: 44 }} />
      </View>
      <KeyboardAwareScrollView
        bottomOffset={24}
        contentContainerStyle={{ padding: space.lg, gap: space.lg, paddingBottom: insets.bottom + space.xl }}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={async () => { setRefreshing(true); await load(); setRefreshing(false); }} tintColor={colors.brandPrimary} />}
      >
        <View style={styles.card}>
          <View style={styles.row}>
            <ServiceIcon service={job.service} size={52} />
            <View style={{ flex: 1, gap: 2 }}>
              <Text style={styles.title}>{job.service_label}</Text>
              <Text style={styles.body}>{job.address}</Text>
            </View>
          </View>
          <View style={styles.row}>
            <StatusChip status={job.status} testID="job-status" />
            {job.is_demo ? <Text style={styles.sample} testID="job-sample-badge">SAMPLE</Text> : null}
          </View>
          <Info icon="resize-outline" text={`${job.sqft.toLocaleString()} sq ft`} />
          {job.scheduled_for ? <Info icon="time-outline" text={job.scheduled_for} /> : null}
          {job.notes ? <Info icon="document-text-outline" text={job.notes} /> : null}
          <Info icon="person-outline" text={isCustomer ? (job.contractor_name ? `Contractor: ${job.contractor_name} · ★ ${(job.contractor_rating ?? 5).toFixed(1)}` : "Waiting for a vetted contractor") : `Client: ${job.customer_name} · ★ ${(job.customer_rating ?? 5).toFixed(1)}`} />
          {job.contractor_top_month ? (
            <View style={styles.row} testID="top-contractor-badge">
              <Ionicons name="trophy" size={16} color={colors.warning} />
              <Text style={[styles.lineAmt, { flex: 1 }]}>Top contractor of {job.contractor_top_month}</Text>
            </View>
          ) : null}
          {job.scheduled_arrival ? <Info icon="calendar-outline" text={`Confirmed arrival: ${job.scheduled_arrival}`} /> : null}
          {job.eta_minutes ? (
            <Info
              icon="navigate-circle-outline"
              text={`Live ETA: ~${job.eta_minutes} min (${(job.eta_distance_km ?? 0).toFixed(1)} km / ${(job.eta_distance_mi ?? 0).toFixed(1)} mi away)`}
            />
          ) : null}
          {job.hold_status === "authorized" && job.status === "open" ? (
            <Info icon="card-outline" text="Authorization hold placed on client card (captured when accepted)." />
          ) : null}
          {job.cancellation_fee ? (
            <Info icon="alert-circle-outline" text={`Cancellation fee applied: ${money(job.cancellation_fee)}`} />
          ) : null}
          {job.refund_status ? <Info icon="return-down-back-outline" text={job.refund_status === "refunded" ? "Payment refunded to the client's card." : job.refund_status === "partial_refund" ? "Partial refund issued after cancellation fee." : job.refund_status === "released" ? "Authorization hold released." : "Refund needs attention — the office has been notified."} /> : null}
          {!isCustomer && job.status !== "cancelled" ? (
            <View style={{ gap: space.xs, marginTop: space.xs, paddingTop: space.sm, borderTopWidth: 1, borderTopColor: colors.border }} testID="gps-directions-bar">
              <Text style={{ fontFamily: font.bold, fontSize: 13, color: colors.onSurface }}>GPS Driving Directions</Text>
              <View style={{ flexDirection: "row", gap: space.sm }}>
                <Button
                  testID="directions-apple-button"
                  title="Apple Maps"
                  icon="map-outline"
                  variant="secondary"
                  style={{ flex: 1, minHeight: 42 }}
                  onPress={() => openDirections("apple")}
                />
                <Button
                  testID="directions-google-button"
                  title="Google Maps"
                  icon="navigate-outline"
                  variant="secondary"
                  style={{ flex: 1, minHeight: 42 }}
                  onPress={() => openDirections("google")}
                />
              </View>
            </View>
          ) : null}
        </View>

        <BeforeAfter job={job} />

        {job.contractor_id && (isCustomer || isAssigned) && job.status !== "cancelled" ? (
          <Button testID="job-chat-button" title={`${isCustomer ? "Message contractor" : "Message client"}${job.unread ? ` (${job.unread} new)` : ""}`} icon="chatbubbles-outline" variant={job.unread ? "primary" : "secondary"} onPress={() => { setJob({ ...job, unread: 0 }); router.push(`/chat/${job.id}`); }} />
        ) : null}

        {isCustomer && job.status === "open" && job.preferred_contractor_name && job.reserved_until && job.reserved_until > new Date().toISOString() ? (
          <Text style={styles.body} testID="job-reserved-note">Offered to {job.preferred_contractor_name} first. If they don&apos;t take it within 24 hours, it opens to all contractors.</Text>
        ) : null}

        {isCustomer && job.repeat && !done && job.status !== "cancelled" ? (
          <View style={styles.card} testID="repeat-card">
            <Text style={styles.title}>{job.repeat === "weekly" ? "Repeats weekly" : "Repeats after every snowfall"}</Text>
            <Text style={styles.body}>
              {job.repeat === "weekly"
                ? "When this visit is finished, next week's visit is booked automatically at the current price and charged when it's accepted."
                : "After this visit, the next one is booked automatically the next time it snows about an inch or more."}
            </Text>
            <Button testID="repeat-stop-button" title="Stop repeating" variant="ghost" loading={busy === "repeat"} onPress={() => run("repeat", post("repeat", { repeat: null }), "Repeat stopped")} />
          </View>
        ) : null}

        {isCustomer && job.contractor_id && job.status !== "cancelled" ? (
          <Button
            testID="favorite-toggle-button"
            title={isFav ? `${job.contractor_name ?? "Contractor"} is a favourite` : `Add ${job.contractor_name ?? "contractor"} to favourites`}
            icon={isFav ? "heart" : "heart-outline"}
            variant="ghost"
            loading={busy === "fav"}
            onPress={toggleFav}
          />
        ) : null}

        {isCustomer && done ? (
          <View style={styles.card} testID="rebook-card">
            <Text style={styles.title}>{job.rebooked_to ? "Booked again" : job.repeat === "snowfall" ? "Auto-booking after snowfall is on" : `Book ${job.contractor_name ?? "them"} again`}</Text>
            {job.rebooked_to ? (
              <Button testID="rebook-view-button" title="View next booking" variant="secondary" onPress={() => router.push(`/job/${job.rebooked_to}`)} />
            ) : job.repeat === "snowfall" ? (
              <>
                <Text style={styles.body} testID="snowfall-armed-note">We check the weather at this address every few hours. The next time it snows about an inch or more in a day, this job is booked again at the current price and offered to {job.contractor_name ?? "your contractor"} first.</Text>
                <Button testID="snowfall-stop-button" title="Turn off" variant="ghost" loading={busy === "repeat"} onPress={() => run("repeat", post("repeat", { repeat: null }), "Snowfall booking turned off")} />
              </>
            ) : (
              <>
                <Text style={styles.body}>Same place, same work, today&apos;s price. {job.contractor_name ?? "Your contractor"} gets first pick for 24 hours.{isSubscribed ? "" : " Automatic weekly and after-snowfall booking are part of GroundWorkr Plus."}</Text>
                <Button testID="rebook-once-button" title="Book again" icon="refresh" loading={busy === "rebook"} onPress={() => rebook(null)} />
                <Button testID="rebook-weekly-button" title="Repeat every week" icon="repeat" variant="secondary" loading={busy === "rebook-weekly"} onPress={() => (isSubscribed ? rebook("weekly") : router.push("/paywall"))} />
                {job.service === "snow" && job.lat != null ? (
                  <Button testID="rebook-snowfall-button" title="Book after every snowfall" icon="snow" variant="secondary" loading={busy === "repeat"} onPress={() => (isSubscribed ? run("repeat", post("repeat", { repeat: "snowfall" }), "We'll book this after the next snowfall") : router.push("/paywall"))} />
                ) : null}
              </>
            )}
          </View>
        ) : null}

        {isAssigned && done ? (
          <View style={styles.card} testID="rate-client-card">
            <Text style={styles.title}>{job.client_rated ? "Your rating of the client" : "Rate the client"}</Text>
            {job.client_rated ? (
              <Stars value={job.client_rated.stars} size={24} testID="client-rated-stars" />
            ) : (
              <>
                <Text style={styles.body}>Only the office sees this. It helps them spot problem customers.</Text>
                <Stars value={clientStars} onChange={setClientStars} size={34} testID="client-star" />
                <TextInput testID="client-comment-input" value={clientComment} onChangeText={setClientComment} multiline placeholder="Anything the office should know? (optional)" placeholderTextColor={colors.muted} style={[styles.field, styles.multi]} maxLength={500} />
                <Button testID="client-rate-submit" title="Submit" variant="secondary" loading={busy === "rate-client"} onPress={() => run("rate-client", post("rate-client", { stars: clientStars, comment: clientComment }), "Thanks — sent to the office")} />
              </>
            )}
          </View>
        ) : null}

        <View style={styles.card} testID="job-price-card">
          {isCustomer ? (
            <>
              {job.estimate.lines.map((l) => (
                <View key={l.label} style={styles.line}>
                  <Text style={[styles.body, { flex: 1 }]}>{l.label}</Text>
                  <Text style={styles.lineAmt}>{money(l.amount)}</Text>
                </View>
              ))}
              <View style={styles.divider} />
              <View style={styles.line}>
                <Text style={styles.title}>{job.price !== job.estimate.total ? "Agreed price" : "Total"}</Text>
                <Text style={styles.total} testID="job-price">{money(job.price)}</Text>
              </View>
            </>
          ) : (
            <View style={[styles.line, { alignItems: "center", gap: space.sm }]}>
              <Text style={[styles.title, { flex: 1, flexShrink: 1 }]}>Your payout{job.tip_amount ? ` (includes ${money(job.tip_amount)} tip)` : ""}</Text>
              <Text style={[styles.total, { color: colors.brandPrimary, flexShrink: 0 }]} testID="job-payout">{money(job.contractor_share)}</Text>
            </View>
          )}
          {isCustomer ? (
            <Text style={styles.body} testID="job-payment-note">
              {charged
                ? "Your card was charged when the contractor accepted."
                : "Your card is charged when a contractor accepts."}
            </Text>
          ) : null}
        </View>

        {job.proposed_price !== null ? (
          <View style={[styles.card, { borderColor: colors.warning }]} testID="price-change-card">
            <Text style={styles.title}>Price change: {money(job.proposed_price)}</Text>
            {job.price_note ? <Text style={styles.body}>“{job.price_note}”</Text> : null}
            {isCustomer ? (
              <>
                <Text style={styles.body}>
                  {discountPct ? `Your discount still applies, so you would pay ${money(newPay)}. ` : ""}
                  {newPay > job.price
                    ? `Approving charges your card ${money(newPay - job.price)} more.`
                    : `Approving refunds ${money(job.price - newPay)} to your card.`}
                </Text>
                <View style={{ flexDirection: "row", gap: space.sm }}>
                  <Button testID="price-decline-button" title="Decline" variant="ghost" style={{ flex: 1 }} loading={busy === "decline"} onPress={() => run("decline", post("price-decision", { approve: false }))} />
                  <Button testID="price-approve-button" title="Approve" style={{ flex: 1 }} loading={busy === "approve"} onPress={() => run("approve", post("price-decision", { approve: true }), "New price approved")} />
                </View>
              </>
            ) : (
              <Text style={styles.body}>Waiting for the client to approve.</Text>
            )}
          </View>
        ) : null}

        {canAccept ? (
          job.service === "junk" && !user?.owns_truck ? (
            <View style={[styles.card, { borderColor: colors.warning }]} testID="truck-required-card">
              <Text style={styles.title}>Truck required for Junk Removal</Text>
              <Text style={styles.body}>
                Only contractors who own a pickup truck or cargo van can accept Junk Removal jobs. Update your equipment in your Profile if you have a truck.
              </Text>
              <Button title="Update my equipment" icon="car-outline" variant="secondary" onPress={() => router.push("/profile")} />
            </View>
          ) : (
            <View style={styles.card} testID="accept-schedule-card">
              <Text style={styles.title}>Accept &amp; set arrival time</Text>
              <TextInput
                testID="accept-schedule-input"
                value={scheduleInput}
                onChangeText={setScheduleInput}
                placeholder="Arrival time (e.g. Today 3:30 PM, Tomorrow 9:00 AM)"
                placeholderTextColor={colors.muted}
                style={styles.field}
              />
              <Button
                testID="job-accept-button"
                title="Accept gig"
                icon="checkmark"
                loading={busy === "accept"}
                onPress={() => run("accept", post("accept", { scheduled_arrival: scheduleInput.trim() || null }), "Gig accepted — tap Apple Maps or Google Maps for directions")}
              />
              <View style={{ flexDirection: "row", gap: space.sm }}>
                <Button
                  testID="accept-apple-maps-button"
                  title="Accept & Apple Maps"
                  icon="map-outline"
                  variant="secondary"
                  style={{ flex: 1, minHeight: 44 }}
                  loading={busy === "accept"}
                  onPress={async () => {
                    await run("accept", post("accept", { scheduled_arrival: scheduleInput.trim() || null }), "Gig accepted — opening Apple Maps");
                    openDirections("apple");
                  }}
                />
                <Button
                  testID="accept-google-maps-button"
                  title="Accept & Google Maps"
                  icon="navigate-outline"
                  variant="secondary"
                  style={{ flex: 1, minHeight: 44 }}
                  loading={busy === "accept"}
                  onPress={async () => {
                    await run("accept", post("accept", { scheduled_arrival: scheduleInput.trim() || null }), "Gig accepted — opening Google Maps");
                    openDirections("google");
                  }}
                />
              </View>
            </View>
          )
        ) : null}

        {(isAssigned || isCustomer) && ["accepted", "in_progress"].includes(job.status) ? (
          <View style={styles.card} testID="live-eta-card">
            <Text style={styles.title}>Live location &amp; ETA</Text>
            {job.eta_minutes ? (
              <Text style={[styles.body, { color: colors.brandPrimary, fontFamily: font.bold }]}>
                ETA ~{job.eta_minutes} min · {(job.eta_distance_km ?? 0).toFixed(1)} km ({(job.eta_distance_mi ?? 0).toFixed(1)} mi) away
              </Text>
            ) : (
              <Text style={styles.body}>
                {isAssigned
                  ? "Share your live location so the client can see your real-time ETA."
                  : "Waiting for contractor to share live GPS — refreshes automatically every 10s."}
              </Text>
            )}
            {(() => {
              const livePins: { id: string; lat: number; lng: number; label: string }[] = [];
              const propLoc = (job as any).client_location || (job.lat != null && job.lng != null ? { lat: job.lat, lng: job.lng } : null);
              if (propLoc && propLoc.lat != null && propLoc.lng != null) {
                livePins.push({ id: "prop", lat: Number(propLoc.lat), lng: Number(propLoc.lng), label: `Property · ${job.address}` });
              }
              const proLoc = (job as any).contractor_location;
              if (proLoc && proLoc.lat != null && proLoc.lng != null) {
                livePins.push({
                  id: "pro",
                  lat: Number(proLoc.lat),
                  lng: Number(proLoc.lng),
                  label: `Contractor · ${job.contractor_name || "Pro"}${job.eta_minutes ? ` (ETA ~${job.eta_minutes} min)` : ""}`,
                });
              }
              return livePins.length > 0 ? <JobsMap pins={livePins} onSelect={() => {}} height={200} /> : null;
            })()}
            <Button
              testID="share-location-button"
              title={isAssigned ? "Share my live location & ETA" : "Share my location pin"}
              icon="locate-outline"
              variant="secondary"
              loading={busy === "live-loc"}
              onPress={shareLiveLocation}
            />
            {isAssigned ? (
              <View style={{ gap: space.sm, marginTop: space.xs }}>
                <TextInput
                  testID="update-schedule-input"
                  value={scheduleInput}
                  onChangeText={setScheduleInput}
                  placeholder={job.scheduled_arrival ? `Current: ${job.scheduled_arrival} — update…` : "Set scheduled arrival time (e.g. Today 4:00 PM)"}
                  placeholderTextColor={colors.muted}
                  style={styles.field}
                />
                <Button
                  testID="update-schedule-button"
                  title="Update arrival schedule"
                  icon="time-outline"
                  variant="ghost"
                  loading={busy === "schedule"}
                  disabled={scheduleInput.trim().length < 2}
                  onPress={saveSchedule}
                />
              </View>
            ) : null}
          </View>
        ) : null}

        {isAssigned && job.status === "accepted" ? (
          <>
            <Button testID="before-photo-button" title={job.before_photo ? "Retake before photo" : "Take before photo"} icon="camera" variant={job.before_photo ? "ghost" : "primary"} loading={busy === "photo-before"} onPress={() => openPhotoSheet("before")} />
            <Button testID="start-job-button" title="Start job" icon="play" disabled={!job.before_photo} loading={busy === "start"} onPress={() => run("start", post("start"), "Job started — now take the after photo when finished")} />
            <Button testID="after-photo-locked-button" title="Take after photo (start job first)" icon="camera-outline" variant="ghost" disabled />
          </>
        ) : null}

        {isAssigned && job.status === "in_progress" ? (
          <>
            <Button testID="after-photo-button" title={job.after_photo ? "Retake after photo" : "Take after photo"} icon="camera" variant={job.after_photo ? "ghost" : "primary"} loading={busy === "photo-after"} onPress={() => openPhotoSheet("after")} />
            <Button testID="complete-job-button" title="Mark complete" icon="checkmark-done" disabled={!job.after_photo} loading={busy === "complete"} onPress={() => run("complete", post("complete"), "Done! Your payout is on hold until it unlocks.")} />
            <Button testID="before-photo-retake-button" title="Retake before photo" icon="camera-outline" variant="ghost" loading={busy === "photo-before"} onPress={() => openPhotoSheet("before")} />
          </>
        ) : null}

        {isAssigned && ["accepted", "in_progress", "completed", "paid"].includes(job.status) ? (
          <View style={styles.card} testID="mileage-card">
            <Text style={styles.title}>Mileage log (km / mi)</Text>
            {job.mileage ? (
              <Text style={[styles.body, { color: colors.brandPrimary, fontFamily: font.semibold }]}>
                Recorded: {job.mileage.distance_km.toFixed(1)} km ({job.mileage.distance_mi.toFixed(1)} mi)
              </Text>
            ) : (
              <Text style={styles.body}>Record your travel distance after accepting this job for tax &amp; expense logs.</Text>
            )}
            <View style={{ flexDirection: "row", gap: space.sm }}>
              {(["km", "mi"] as const).map((u) => (
                <Pressable
                  key={u}
                  testID={`mileage-unit-${u}`}
                  onPress={() => setMileageUnit(u)}
                  style={{
                    flex: 1,
                    alignItems: "center",
                    paddingVertical: 9,
                    borderRadius: radius.md,
                    borderWidth: 1,
                    borderColor: mileageUnit === u ? colors.brandPrimary : colors.border,
                    backgroundColor: mileageUnit === u ? colors.brandPrimary : colors.surface,
                  }}
                >
                  <Text style={{ fontFamily: font.bold, fontSize: 13, color: mileageUnit === u ? colors.onBrandPrimary : colors.onSurface }}>
                    {u === "km" ? "Kilometres (km)" : "Miles (mi)"}
                  </Text>
                </Pressable>
              ))}
            </View>
            <TextInput
              testID="mileage-input"
              value={mileageInput}
              onChangeText={(t) => setMileageInput(t.replace(/[^0-9.]/g, ""))}
              keyboardType="decimal-pad"
              placeholder={`Distance driven (${mileageUnit})`}
              placeholderTextColor={colors.muted}
              style={styles.field}
            />
            <View style={{ flexDirection: "row", gap: space.sm }}>
              {job.lat != null && job.lng != null ? (
                <Button
                  testID="mileage-gps-button"
                  title="Use GPS"
                  icon="navigate-outline"
                  variant="ghost"
                  style={{ flex: 1 }}
                  loading={busy === "mileage-gps"}
                  onPress={measureGpsDistance}
                />
              ) : null}
              <Button
                testID="mileage-save-button"
                title={job.mileage ? "Update" : "Save"}
                icon="speedometer-outline"
                variant="secondary"
                style={{ flex: 1 }}
                loading={busy === "mileage"}
                disabled={!(parseFloat(mileageInput) > 0)}
                onPress={() => saveMileage(parseFloat(mileageInput), mileageUnit, "manual")}
              />
            </View>
          </View>
        ) : null}

        {canAdjust && job.proposed_price === null ? (
          <View style={styles.card} testID="adjust-price-card">
            <Text style={styles.title}>Adjust the price</Text>
            <Text style={styles.body}>Site different from the estimate? Suggest a new price — the client approves it and the difference is charged or refunded.</Text>
            <TextInput testID="adjust-price-input" value={newPrice} onChangeText={(t) => setNewPrice(t.replace(/[^0-9.]/g, ""))} keyboardType="decimal-pad" placeholder={job.price.toFixed(2)} placeholderTextColor={colors.muted} style={styles.field} />
            <TextInput testID="adjust-note-input" value={priceNote} onChangeText={setPriceNote} placeholder="Reason (e.g. thick ice under snow)" placeholderTextColor={colors.muted} style={styles.field} maxLength={300} />
            <Button testID="adjust-price-submit" title="Send new price" variant="secondary" loading={busy === "adjust"} onPress={proposePrice} />
          </View>
        ) : null}

        {done && job.rating ? (
          <View style={styles.card} testID="job-rating-card">
            <Text style={styles.title}>{isCustomer ? "Your rating" : "Client rating"}</Text>
            <Stars value={job.rating.stars} size={24} testID="job-rating-stars" />
            {job.rating.comment ? <Text style={styles.body}>“{job.rating.comment}”</Text> : null}
            {job.dispute ? (
              <Text style={styles.body} testID="dispute-status">{DISPUTE[job.dispute.status]}</Text>
            ) : isAssigned || isCustomer ? (
              <>
                <Text style={styles.body}>
                  {isCustomer
                    ? "Had an issue with the completed work? Open a job dispute for the office to review."
                    : "Think this rating is unfair? Tell the office why and they'll review it."}
                </Text>
                <TextInput testID="dispute-reason-input" value={reason} onChangeText={setReason} multiline placeholder="What happened?" placeholderTextColor={colors.muted} style={[styles.field, styles.multi]} maxLength={1000} />
                <Button testID="dispute-submit-button" title={isCustomer ? "Dispute this job" : "Dispute this rating"} variant="ghost" loading={busy === "dispute"} disabled={reason.trim().length < 10} onPress={() => run("dispute", post("dispute", { reason }), "Dispute sent to the office")} />
              </>
            ) : null}
          </View>
        ) : null}

        {done && !job.rating && isCustomer ? (
          <View style={styles.card} testID="rate-job-card">
            <Text style={styles.title}>Rate the work</Text>
            <Text style={styles.body}>Compare the before and after photos, assign a star rating with a comment, or open a dispute if there was an issue.</Text>
            <Stars value={stars} onChange={setStars} size={34} testID="rate-star" />
            <TextInput testID="rate-comment-input" value={comment} onChangeText={setComment} multiline placeholder="Leave a comment about the work… (optional)" placeholderTextColor={colors.muted} style={[styles.field, styles.multi]} maxLength={500} />
            <Button testID="rate-submit-button" title="Submit rating" loading={busy === "rate"} onPress={() => run("rate", post("rate", { stars, comment }), "Thanks for rating!")} />
            {job.dispute ? (
              <Text style={[styles.body, { color: colors.error, fontFamily: font.semibold }]} testID="dispute-status">{DISPUTE[job.dispute.status]}</Text>
            ) : (
              <View style={{ gap: space.sm, marginTop: space.sm, paddingTop: space.sm, borderTopWidth: 1, borderTopColor: colors.border }}>
                <Text style={styles.body}>Not satisfied with the job? Open a dispute:</Text>
                <TextInput testID="client-dispute-input" value={reason} onChangeText={setReason} multiline placeholder="Describe the problem (at least 10 characters)…" placeholderTextColor={colors.muted} style={[styles.field, styles.multi]} maxLength={1000} />
                <Button testID="client-dispute-button" title="Dispute job" icon="alert-circle-outline" variant="ghost" loading={busy === "dispute"} disabled={reason.trim().length < 10} onPress={() => run("dispute", post("dispute", { reason }), "Dispute sent to the office")} />
              </View>
            )}
          </View>
        ) : null}

        {done && isCustomer ? (
          <View style={styles.card} testID="tip-card">
            <Text style={styles.title}>{job.tip_amount ? "Tip sent" : "Add a tip"}</Text>
            {job.tip_amount ? (
              <View style={{ flexDirection: "row", alignItems: "center", gap: space.sm }}>
                <Ionicons name="heart" size={18} color={colors.brandPrimary} />
                <Text style={styles.body}>
                  You tipped {money(job.tip_amount)} (charged separately — 100% goes to {job.contractor_name ?? "your contractor"}).
                </Text>
              </View>
            ) : (
              <>
                <Text style={styles.body}>
                  Optional gratuity charged separately after job completion. {job.contractor_name ?? "Your contractor"} receives 100% of your tip.
                </Text>
                <View style={{ flexDirection: "row", gap: space.sm }}>
                  {[5, 10, 15, 20].map((v) => (
                    <Pressable
                      key={v}
                      testID={`tip-preset-${v}`}
                      onPress={() => setTipInput(String(v))}
                      style={{
                        flex: 1,
                        alignItems: "center",
                        paddingVertical: 10,
                        borderRadius: radius.md,
                        borderWidth: 1,
                        borderColor: tipInput === String(v) ? colors.brandPrimary : colors.border,
                        backgroundColor: tipInput === String(v) ? colors.brandPrimary : colors.surface,
                      }}
                    >
                      <Text style={{ fontFamily: font.bold, fontSize: 14, color: tipInput === String(v) ? colors.onBrandPrimary : colors.onSurface }}>
                        ${v}
                      </Text>
                    </Pressable>
                  ))}
                </View>
                <TextInput
                  testID="tip-custom-input"
                  value={tipInput}
                  onChangeText={(t) => setTipInput(t.replace(/[^0-9.]/g, ""))}
                  keyboardType="decimal-pad"
                  placeholder="Custom tip amount ($)"
                  placeholderTextColor={colors.muted}
                  style={styles.field}
                />
                <Button
                  testID="tip-submit-button"
                  title={tipInput ? `Send ${money(parseFloat(tipInput) || 0)} tip` : "Send tip"}
                  icon="heart-outline"
                  loading={busy === "tip"}
                  disabled={!(parseFloat(tipInput) >= 1)}
                  onPress={() => sendTip(parseFloat(tipInput))}
                />
              </>
            )}
          </View>
        ) : null}

        {isCustomer || isAssigned ? (
          <View style={styles.card} testID="job-issues-card">
            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
              <Text style={styles.title}>Issues ({(job.issues ?? []).length})</Text>
              <Pressable onPress={() => setShowIssueForm((v) => !v)} testID="toggle-issue-form">
                <Text style={{ fontFamily: font.bold, fontSize: 13, color: colors.brandPrimary }}>
                  {showIssueForm ? "Cancel" : "+ Report issue"}
                </Text>
              </Pressable>
            </View>
            {showIssueForm ? (
              <View style={{ gap: space.sm }}>
                <TextInput
                  testID="issue-title-input"
                  value={issueTitle}
                  onChangeText={setIssueTitle}
                  placeholder="Issue title (e.g. Missed walkway, ice patch, gate)"
                  placeholderTextColor={colors.muted}
                  style={styles.field}
                />
                <TextInput
                  testID="issue-desc-input"
                  value={issueDesc}
                  onChangeText={setIssueDesc}
                  multiline
                  placeholder="Describe what needs attention…"
                  placeholderTextColor={colors.muted}
                  style={[styles.field, styles.multi]}
                />
                <View style={{ flexDirection: "row", gap: space.sm }}>
                  {(["low", "medium", "high"] as const).map((sev) => (
                    <Pressable
                      key={sev}
                      onPress={() => setIssueSeverity(sev)}
                      style={{
                        flex: 1,
                        alignItems: "center",
                        paddingVertical: 8,
                        borderRadius: radius.md,
                        borderWidth: 1,
                        borderColor: issueSeverity === sev ? colors.brandPrimary : colors.border,
                        backgroundColor: issueSeverity === sev ? colors.brandPrimary : colors.surface,
                      }}
                    >
                      <Text style={{ fontFamily: font.bold, fontSize: 12, color: issueSeverity === sev ? colors.onBrandPrimary : colors.onSurface }}>
                        {sev.toUpperCase()}
                      </Text>
                    </Pressable>
                  ))}
                </View>
                <Button testID="issue-submit-button" title="Submit issue" icon="alert-circle-outline" loading={busy === "issue-new"} onPress={submitIssue} />
              </View>
            ) : null}
            {(job.issues ?? []).length === 0 ? (
              <Text style={styles.body}>No issues reported on this job. You can log multiple issues if needed.</Text>
            ) : (
              (job.issues ?? []).map((iss) => (
                <View key={iss.id} style={{ padding: space.md, borderRadius: radius.md, borderWidth: 1, borderColor: iss.status === "resolved" ? colors.success : colors.border, backgroundColor: colors.surface, gap: 6 }}>
                  <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
                    <Text style={{ fontFamily: font.bold, fontSize: 14, color: colors.onSurface, flex: 1 }}>{iss.title}</Text>
                    <Text style={{ fontFamily: font.bold, fontSize: 11, color: iss.status === "resolved" ? colors.success : colors.error }}>
                      {iss.status.toUpperCase()} · {iss.severity.toUpperCase()}
                    </Text>
                  </View>
                  <Text style={styles.body}>{iss.description}</Text>
                  <Text style={{ fontFamily: font.medium, fontSize: 11, color: colors.muted }}>
                    By {iss.opened_by_name} ({iss.opened_by_role})
                  </Text>
                  {(iss.comments ?? []).map((c) => (
                    <View key={c.id} style={{ padding: 8, borderRadius: radius.sm, backgroundColor: colors.surfaceSecondary }}>
                      <Text style={{ fontFamily: font.semibold, fontSize: 12, color: colors.onSurface }}>
                        {c.author_name} ({c.author_role}): <Text style={{ fontFamily: font.regular }}>{c.text}</Text>
                      </Text>
                    </View>
                  ))}
                  {iss.status !== "resolved" ? (
                    <View style={{ gap: 6, marginTop: 4 }}>
                      <TextInput
                        value={issueReply[iss.id] ?? ""}
                        onChangeText={(t) => setIssueReply((p) => ({ ...p, [iss.id]: t }))}
                        placeholder="Add a comment on this issue…"
                        placeholderTextColor={colors.muted}
                        style={[styles.field, { height: 42 }]}
                      />
                      <View style={{ flexDirection: "row", gap: space.sm }}>
                        <Button title="Reply" variant="ghost" style={{ flex: 1, minHeight: 40 }} loading={busy === `issue-${iss.id}`} onPress={() => replyIssue(iss.id)} />
                        <Button title="Mark resolved" variant="secondary" style={{ flex: 1, minHeight: 40 }} loading={busy === `issue-${iss.id}`} onPress={() => replyIssue(iss.id, "resolved")} />
                      </View>
                    </View>
                  ) : null}
                </View>
              ))
            )}
          </View>
        ) : null}

        {(job.activity_log ?? []).length > 0 ? (
          <View style={styles.card} testID="job-log-card">
            <Pressable onPress={() => setShowLog((v) => !v)} style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
              <Text style={styles.title}>Job activity log ({(job.activity_log ?? []).length})</Text>
              <Ionicons name={showLog ? "chevron-up" : "chevron-down"} size={18} color={colors.muted} />
            </Pressable>
            {showLog ? (
              <View style={{ gap: 8 }}>
                {[...(job.activity_log ?? [])].reverse().map((l) => (
                  <View key={l.id} style={{ borderLeftWidth: 2, borderLeftColor: colors.brandPrimary, paddingLeft: 10 }}>
                    <Text style={{ fontFamily: font.semibold, fontSize: 12, color: colors.onSurface }}>{l.detail || l.action}</Text>
                    <Text style={{ fontFamily: font.regular, fontSize: 11, color: colors.muted }}>
                      {l.actor_name} ({l.actor_role}) · {new Date(l.at).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}
                    </Text>
                  </View>
                ))}
              </View>
            ) : null}
          </View>
        ) : null}

        {charged ? (
          <Button testID="view-receipt-button" title="View receipt" icon="receipt-outline" variant="secondary" onPress={() => router.push(`/receipt/${job.id}`)} />
        ) : null}

        {isCustomer && ["open", "accepted"].includes(job.status) ? (() => {
          const minsSince = (Date.now() - new Date(job.created_at).getTime()) / 60000;
          const freeCancel = job.status === "open" || minsSince <= 30;
          const minsLeft = Math.max(0, Math.ceil(30 - minsSince));
          return (
            <Button
              testID="cancel-job-button"
              title={
                job.status === "open"
                  ? "Cancel callout & release hold (full refund)"
                  : freeCancel
                    ? `Cancel callout — free full refund (${minsLeft} min left)`
                    : "Cancel callout (cancellation fee applies)"
              }
              variant="ghost"
              loading={busy === "cancel"}
              onPress={() => run("cancel", post("cancel"), freeCancel ? "Callout cancelled — full refund issued" : "Callout cancelled — partial refund issued")}
            />
          );
        })() : null}
      </KeyboardAwareScrollView>

      <PhotoSheet visible={sheet !== null} kind={sheet ?? sheetKindRef.current} onClose={() => setSheet(null)} onPicked={(a) => upload(sheetKindRef.current, a)} />
    </View>
  );
}

function Info({ icon, text }: { icon: string; text: string }) {
  const styles = useStyles();
  const { colors } = useTheme();
  return (
    <View style={styles.info}>
      <Ionicons name={icon as any} size={16} color={colors.muted} />
      <Text style={[styles.body, { flex: 1 }]}>{text}</Text>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  root: { flex: 1, backgroundColor: c.surface },
  topBar: { flexDirection: "row", alignItems: "center", paddingHorizontal: space.sm, height: 52, borderBottomWidth: 1, borderBottomColor: c.border },
  back: { width: 44, height: 44, alignItems: "center", justifyContent: "center" },
  topTitle: { flex: 1, textAlign: "center", fontFamily: font.bold, fontSize: 17, color: c.onSurface },
  card: { backgroundColor: c.surfaceSecondary, borderRadius: radius.lg, padding: space.lg, gap: space.md, borderWidth: 1, borderColor: c.border },
  row: { flexDirection: "row", alignItems: "center", gap: space.md },
  title: { fontFamily: font.bold, fontSize: 17, color: c.onSurface },
  body: { fontFamily: font.regular, fontSize: 14, lineHeight: 20, color: c.muted },
  sample: { fontFamily: font.bold, fontSize: 11, letterSpacing: 1, color: c.onBrandSecondary, backgroundColor: c.brandSecondary, paddingHorizontal: space.sm, paddingVertical: 4, borderRadius: radius.sm, overflow: "hidden" },
  info: { flexDirection: "row", alignItems: "flex-start", gap: space.sm },
  line: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: space.md },
  lineAmt: { fontFamily: font.semibold, fontSize: 14, color: c.onSurface },
  divider: { height: 1, backgroundColor: c.divider },
  total: { fontFamily: font.extrabold, fontSize: 24, color: c.onSurface },
  field: { backgroundColor: c.surface, borderRadius: radius.md, borderWidth: 1, borderColor: c.border, paddingHorizontal: space.lg, height: 52, fontFamily: font.regular, fontSize: 15, color: c.onSurface },
  multi: { height: 88, paddingTop: space.md, textAlignVertical: "top" },
}));
