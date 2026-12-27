import Constants from "expo-constants";
import * as Linking from "expo-linking";
import * as WebBrowser from "expo-web-browser";
import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { Platform } from "react-native";
import Purchases from "react-native-purchases";

import { api, BACKEND, Role, setToken, setUnauthorizedHandler, TOKEN_KEY, User } from "@/src/api";
import { queryClient } from "@/src/query-client";
import { rcEnabled } from "@/src/revenuecat";
import { storage } from "@/src/utils/storage";

WebBrowser.maybeCompleteAuthSession();

type Ctx = {
  user: User | null | undefined; // undefined = loading
  signIn: (role: Role) => Promise<void>;
  signInWithEmail: (email: string, password: string, role: Role) => Promise<void>;
  registerWithEmail: (name: string, email: string, password: string, role: Role) => Promise<void>;
  requestPasswordReset: (email: string) => Promise<string | null>;
  confirmPasswordReset: (email: string, code: string, newPassword: string, role: Role) => Promise<boolean>;
  clearError: () => void;
  wantRole: Role | null; // role picked on the login screen that still needs the role screen
  setWantRole: (r: Role | null) => void;
  signOut: () => Promise<void>;
  refresh: () => Promise<void>;
  setUser: (u: User) => void;
  error: string | null;
  purchaseIdentityError: string | null;
  busy: boolean;
};

const AuthContext = createContext<Ctx>(null as any);
export const useAuth = () => useContext(AuthContext);

const SIGNIN_WINDOW = "groundworkr_signin";

const extractSessionId = (url?: string | null) => {
  if (!url) return null;
  const m = url.match(/[?#&]session_id=([^&#]+)/);
  return m ? decodeURIComponent(m[1]) : null;
};

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUserState] = useState<User | null | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [wantRole, setWantRole] = useState<Role | null>(null);
  const sent = useRef(new Set<string>());

  const clear = useCallback(() => {
    setToken(null);
    setUserState(null);
  }, []);

  useEffect(() => setUnauthorizedHandler(clear), [clear]);

  // Bind store purchases to the signed-in account (and unbind on sign-out).
  const rcIdentityRef = useRef<string | null>(null);
  const [purchaseIdentityError, setPurchaseIdentityError] = useState<string | null>(null);
  const userId = user?.user_id;
  useEffect(() => {
    if (!rcEnabled) return;
    (async () => {
      try {
        if (userId && rcIdentityRef.current !== userId) {
          const { customerInfo } = await Purchases.logIn(userId);
          rcIdentityRef.current = userId;
          queryClient.setQueryData(["revenuecat", "app-user-id"], await Purchases.getAppUserID());
          queryClient.setQueryData(["revenuecat", "customer-info"], customerInfo);
          setPurchaseIdentityError(null);
        } else if (!userId && rcIdentityRef.current) {
          await Purchases.logOut();
          rcIdentityRef.current = null;
          queryClient.invalidateQueries({ queryKey: ["revenuecat"] });
        }
      } catch (e) {
        setPurchaseIdentityError(String(e));
      }
    })();
  }, [userId]);

  const exchange = useCallback(async (sessionId: string) => {
    if (sent.current.has(sessionId)) return true;
    sent.current.add(sessionId);
    setBusy(true);
    try {
      const res = await fetch(`${BACKEND}/api/auth/session`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: sessionId }),
      });
      if (!res.ok) throw new Error("Sign-in failed");
      const data = await res.json();
      await storage.secureSet(TOKEN_KEY, data.session_token);
      setToken(data.session_token);
      let u: User = data.user;
      // Apply the "Client" / "Contractor" choice made on the login screen.
      const want = (await storage.getItem("pending_role", null)) as Role | null;
      await storage.removeItem("pending_role");
      if (want && want !== u.role) {
        if (want === "customer" || u.contractor_ack) {
          u = await api<User>("/users/role", { body: { role: want } });
        } else {
          setWantRole("contractor"); // needs the independent contractor confirmation first
        }
      }
      setUserState(u);
      setError(null);
      if (Platform.OS === "web") {
        const url = new URL(window.location.href);
        url.hash = url.hash.replace(/session_id=[^&]+&?/, "").replace(/^#$/, "");
        url.searchParams.delete("session_id");
        window.history.replaceState(window.history.state, "", url.toString());
      }
      return true;
    } catch {
      setError("We couldn't sign you in. Please try again.");
      setUserState(null);
      return false;
    } finally {
      setBusy(false);
    }
  }, []);

  const loadExisting = useCallback(async () => {
    const t = await storage.secureGet(TOKEN_KEY, null);
    if (!t) return setUserState(null);
    setToken(t as string);
    try {
      setUserState(await api<User>("/auth/me"));
    } catch {
      setUserState((u) => (u === undefined ? null : u));
    }
  }, []);

  useEffect(() => {
    (async () => {
      const initial = Platform.OS === "web" ? window.location.href : await Linking.getInitialURL();
      const sid = extractSessionId(initial);
      if (sid && Platform.OS === "web" && window.name === SIGNIN_WINDOW && window.opener) {
        // This is the small sign-in window: hand the result back to the app that opened it.
        window.opener.postMessage({ type: SIGNIN_WINDOW, sid }, window.location.origin);
        window.close();
        return;
      }
      if (sid && (await exchange(sid))) return;
      await loadExisting();
    })();
    if (Platform.OS === "web") {
      const onMessage = (e: MessageEvent) => {
        if (e.origin === window.location.origin && e.data?.type === SIGNIN_WINDOW && typeof e.data.sid === "string") exchange(e.data.sid);
      };
      window.addEventListener("message", onMessage);
      return () => window.removeEventListener("message", onMessage);
    }
    const sub = Linking.addEventListener("url", ({ url }) => {
      const sid = extractSessionId(url);
      if (sid) exchange(sid);
    });
    return () => sub.remove();
  }, [exchange, loadExisting]);

  // Invite links (…?invite=CODE, opened in the browser or straight into the phone app):
  // remember the code, then add it to the account once signed in.
  useEffect(() => {
    const take = async (url: string | null) => {
      try {
        const invite = url ? Linking.parse(url).queryParams?.invite : null;
        if (typeof invite === "string" && invite) await storage.setItem("pending_invite", invite.toUpperCase());
        if (!userId) return;
        const code = (await storage.getItem("pending_invite", null)) as string | null;
        if (!code) return;
        await storage.removeItem("pending_invite");
        await api("/referral/redeem", { body: { code } });
      } catch {
        // already used a code, not a new client, or an invalid code: nothing to do
      }
    };
    Linking.getInitialURL().then(take).catch(() => {});
    const sub = Linking.addEventListener("url", (e) => take(e.url)); // app already open when the link is tapped
    return () => sub.remove();
  }, [userId]);

  const signIn = async (role: Role) => {
    setError(null);
    await storage.setItem("pending_role", role);
    const hostUri =
      Constants.expoConfig?.hostUri ||
      (Constants as any).manifest2?.extra?.expoClient?.hostUri ||
      (Constants as any).manifest?.debuggerHost;
    const isExpoGo =
      (Constants as any).executionEnvironment === "storeClient" ||
      Constants.appOwnership === "expo" ||
      Boolean(__DEV__ && hostUri);
    let redirectUrl = Platform.OS === "web" ? window.location.origin + "/" : Linking.createURL("auth-callback");
    if (Platform.OS !== "web" && isExpoGo && hostUri && !redirectUrl.startsWith("exp://") && !redirectUrl.startsWith("exps://")) {
      redirectUrl = `exp://${hostUri}/--/auth-callback`;
    }
    const pollId = Platform.OS === "web" ? "" : `m_${Date.now()}_${Math.random().toString(36).slice(2, 12)}`;
    const authUrl = `${BACKEND}/api/auth/google/start?return_uri=${encodeURIComponent(redirectUrl)}${pollId ? `&poll_id=${encodeURIComponent(pollId)}` : ""}`;
    if (Platform.OS === "web") {
      if (window.self === window.top) {
        window.location.href = authUrl;
      } else if (!window.open(authUrl, SIGNIN_WINDOW, "width=480,height=720")) {
        // Google refuses to show its sign-in inside a frame, so a framed app signs in through a small window.
        setError("Please allow pop-ups for this page, then try again.");
      }
      return;
    }
    let captured: string | null = null;
    let polledSid: string | null = null;
    let exchangedInBg = false;
    const sub = Linking.addEventListener("url", ({ url }) => {
      captured = url;
    });
    // Poll in background while the mobile browser is open so sign-in finishes immediately after Google Allow
    const timer = setInterval(async () => {
      if (!pollId || polledSid || captured) return;
      try {
        const r = await fetch(`${BACKEND}/api/auth/google/poll/${encodeURIComponent(pollId)}`);
        if (r.ok) {
          const j = await r.json();
          if (j?.ready && j?.session_id) {
            polledSid = j.session_id;
            clearInterval(timer);
            exchangedInBg = true;
            exchange(polledSid!).catch(() => {});
            if (Platform.OS === "ios") WebBrowser.dismissBrowser();
          }
        }
      } catch {}
    }, 1000);
    try {
      const result = await WebBrowser.openAuthSessionAsync(authUrl, redirectUrl, {
        preferEphemeralSession: true,
      });
      if (exchangedInBg) return;
      const url = (result.type === "success" ? result.url : null) || captured;
      let sid = extractSessionId(url) || polledSid;
      if (!sid && pollId) {
        try {
          const r = await fetch(`${BACKEND}/api/auth/google/poll/${encodeURIComponent(pollId)}`);
          if (r.ok) {
            const j = await r.json();
            if (j?.ready && j?.session_id) sid = j.session_id;
          }
        } catch {}
      }
      if (sid) {
        await exchange(sid);
      } else if (result.type === "dismiss" || result.type === "cancel") {
        // User closed the browser before finishing
      } else {
        setError("Google sign-in didn't return a session. Please try again.");
      }
    } catch (e: any) {
      setError(e?.message || "Could not open Google sign-in.");
    } finally {
      clearInterval(timer);
      sub.remove();
    }
  };

  const completeAuth = useCallback(async (sessionToken: string, initialUser: User, want: Role | null) => {
    await storage.secureSet(TOKEN_KEY, sessionToken);
    setToken(sessionToken);
    let u: User = initialUser;
    if (want && want !== u.role) {
      if (want === "customer" || u.contractor_ack) {
        u = await api<User>("/users/role", { body: { role: want } });
      } else {
        setWantRole("contractor");
      }
    }
    setUserState(u);
    setError(null);
  }, []);

  const signInWithEmail = async (email: string, password: string, role: Role) => {
    setError(null);
    setBusy(true);
    try {
      const res = await fetch(`${BACKEND}/api/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.trim(), password }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Invalid email or password");
      await completeAuth(data.session_token, data.user, role);
    } catch (e: any) {
      setError(e?.message || "We couldn't sign you in. Please try again.");
    } finally {
      setBusy(false);
    }
  };

  const registerWithEmail = async (name: string, email: string, password: string, role: Role) => {
    setError(null);
    setBusy(true);
    try {
      const res = await fetch(`${BACKEND}/api/auth/register`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: name.trim(),
          email: email.trim(),
          password,
          role,
          terms_accepted: true,
          age_confirmed: true,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Could not create account");
      await completeAuth(data.session_token, data.user, role);
    } catch (e: any) {
      setError(e?.message || "Could not create account. Please try again.");
    } finally {
      setBusy(false);
    }
  };

  const requestPasswordReset = async (email: string): Promise<string | null> => {
    setError(null);
    setBusy(true);
    try {
      const res = await fetch(`${BACKEND}/api/auth/forgot-password`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.trim() }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Could not send reset code");
      return data.message || "If an account exists for that email, a 6-digit reset code has been sent.";
    } catch (e: any) {
      setError(e?.message || "Could not send reset code. Please try again.");
      return null;
    } finally {
      setBusy(false);
    }
  };

  const confirmPasswordReset = async (email: string, code: string, newPassword: string, role: Role): Promise<boolean> => {
    setError(null);
    setBusy(true);
    try {
      const res = await fetch(`${BACKEND}/api/auth/reset-password`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.trim(), code: code.trim(), new_password: newPassword }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Could not reset password");
      await completeAuth(data.session_token, data.user, role);
      return true;
    } catch (e: any) {
      setError(e?.message || "Could not reset password. Please try again.");
      return false;
    } finally {
      setBusy(false);
    }
  };

  const clearError = () => setError(null);

  const signOut = async () => {
    try {
      await api("/auth/logout", { method: "POST" });
    } catch {}
    await storage.secureRemove(TOKEN_KEY);
    clear();
  };

  const refresh = async () => {
    try {
      setUserState(await api<User>("/auth/me"));
    } catch {}
  };

  return (
    <AuthContext.Provider value={{ user, signIn, signInWithEmail, registerWithEmail, requestPasswordReset, confirmPasswordReset, clearError, signOut, refresh, setUser: setUserState, error, purchaseIdentityError, busy, wantRole, setWantRole }}>
      {children}
    </AuthContext.Provider>
  );
}
