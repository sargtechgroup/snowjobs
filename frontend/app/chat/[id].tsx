import Ionicons from "@react-native-vector-icons/ionicons";
import { useLocalSearchParams, useRouter } from "expo-router";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { ActivityIndicator, FlatList, Pressable, Text, TextInput, View } from "react-native";
import { KeyboardAvoidingView } from "react-native-keyboard-controller";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { Centered, useToast } from "@/src/components/ui";
import { font, radius, space } from "@/src/fonts";
import { makeStyles, useTheme } from "@/src/theme";

type Message = { id: string; sender_id: string; sender_name: string; text: string; created_at: string };

export default function JobChat() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const router = useRouter();
  const toast = useToast();
  const { user } = useAuth();
  const [messages, setMessages] = useState<Message[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const list = useRef<FlatList<Message>>(null);

  const load = useCallback(async () => {
    try {
      setMessages(await api<Message[]>(`/jobs/${id}/messages`));
      setError(null);
    } catch (e: any) {
      setError(e.message);
    }
  }, [id]);

  useEffect(() => {
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [load]);

  const send = async () => {
    const body = text.trim();
    if (!body || sending) return;
    setSending(true);
    try {
      const m = await api<Message>(`/jobs/${id}/messages`, { body: { text: body } });
      setMessages((prev) => [...(prev ?? []), m]);
      setText("");
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setSending(false);
    }
  };

  return (
    <KeyboardAvoidingView behavior="padding" style={[styles.root, { paddingTop: insets.top }]} testID="chat-screen">
      <View style={styles.topBar}>
        <Pressable testID="chat-back-button" onPress={() => (router.canGoBack() ? router.back() : router.replace(`/job/${id}`))} style={styles.back} hitSlop={8}>
          <Ionicons name="chevron-back" size={24} color={colors.onSurface} />
        </Pressable>
        <Text style={styles.topTitle}>Job chat</Text>
        <View style={{ width: 44 }} />
      </View>
      {messages === null ? (
        <Centered testID={error ? "chat-error" : undefined}>
          {error ? <Text style={styles.hint}>{error}</Text> : <ActivityIndicator color={colors.brandPrimary} />}
        </Centered>
      ) : (
        <FlatList
          ref={list}
          data={messages}
          keyExtractor={(m) => m.id}
          contentContainerStyle={{ padding: space.lg, gap: space.sm, flexGrow: 1 }}
          onContentSizeChange={() => list.current?.scrollToEnd({ animated: false })}
          keyboardShouldPersistTaps="handled"
          ListEmptyComponent={<Centered testID="chat-empty"><Text style={styles.hint}>No messages yet. Say hello — your phone number stays private.</Text></Centered>}
          renderItem={({ item }) => {
            const mine = item.sender_id === user?.user_id;
            return (
              <View testID={`chat-message-${item.id}`} style={[styles.bubble, mine ? styles.mine : styles.theirs]}>
                {!mine ? <Text style={styles.sender}>{item.sender_name}</Text> : null}
                <Text style={[styles.text, { color: mine ? colors.onBrandPrimary : colors.onSurface }]}>{item.text}</Text>
                <Text style={[styles.time, { color: mine ? colors.onBrandPrimary : colors.muted }]}>
                  {new Date(item.created_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}
                </Text>
              </View>
            );
          }}
        />
      )}
      <View style={[styles.inputBar, { paddingBottom: insets.bottom + space.sm }]}>
        <TextInput testID="chat-input" value={text} onChangeText={setText} placeholder="Message" placeholderTextColor={colors.muted} style={styles.input} multiline maxLength={1000} />
        <Pressable testID="chat-send-button" onPress={send} disabled={!text.trim() || sending} style={[styles.send, { opacity: text.trim() && !sending ? 1 : 0.45 }]}>
          {sending ? <ActivityIndicator color={colors.onBrandPrimary} /> : <Ionicons name="send" size={20} color={colors.onBrandPrimary} />}
        </Pressable>
      </View>
    </KeyboardAvoidingView>
  );
}

const useStyles = makeStyles((c) => ({
  root: { flex: 1, backgroundColor: c.surface },
  topBar: { flexDirection: "row", alignItems: "center", paddingHorizontal: space.sm, height: 52, borderBottomWidth: 1, borderBottomColor: c.border },
  back: { width: 44, height: 44, alignItems: "center", justifyContent: "center" },
  topTitle: { flex: 1, textAlign: "center", fontFamily: font.bold, fontSize: 17, color: c.onSurface },
  hint: { fontFamily: font.regular, fontSize: 14, color: c.muted, textAlign: "center" },
  bubble: { maxWidth: "80%", paddingHorizontal: space.md, paddingVertical: space.sm, borderRadius: radius.lg, gap: 2 },
  mine: { alignSelf: "flex-end", backgroundColor: c.brandPrimary },
  theirs: { alignSelf: "flex-start", backgroundColor: c.surfaceSecondary, borderWidth: 1, borderColor: c.border },
  sender: { fontFamily: font.bold, fontSize: 12, color: c.brandPrimary },
  text: { fontFamily: font.regular, fontSize: 15, lineHeight: 21 },
  time: { fontFamily: font.medium, fontSize: 10, opacity: 0.8, alignSelf: "flex-end" },
  inputBar: { flexDirection: "row", alignItems: "flex-end", gap: space.sm, paddingHorizontal: space.lg, paddingTop: space.sm, backgroundColor: c.surfaceSecondary, borderTopWidth: 1, borderTopColor: c.border },
  input: { flex: 1, minHeight: 44, maxHeight: 120, backgroundColor: c.surface, borderRadius: radius.lg, borderWidth: 1, borderColor: c.border, paddingHorizontal: space.lg, paddingVertical: space.md, fontFamily: font.regular, fontSize: 15, color: c.onSurface },
  send: { width: 44, height: 44, borderRadius: 22, backgroundColor: c.brandPrimary, alignItems: "center", justifyContent: "center" },
}));
