import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import React, { createContext, useContext, useEffect } from "react";
import { Platform } from "react-native";
import Purchases, { LOG_LEVEL } from "react-native-purchases";
import type { CustomerInfo, PurchasesPackage } from "react-native-purchases";

const TEST_KEY = process.env.EXPO_PUBLIC_REVENUECAT_TEST_API_KEY;
const IOS_KEY = process.env.EXPO_PUBLIC_REVENUECAT_IOS_API_KEY;
const ANDROID_KEY = process.env.EXPO_PUBLIC_REVENUECAT_ANDROID_API_KEY;

export const REVENUECAT_ENTITLEMENT_IDENTIFIER = "pro"; // entitlement_lookup_key from setup

export const rcEnabled = Platform.OS !== "web" || __DEV__; // web preview uses the Test Store
export const rcSimulated = Platform.OS === "web" || __DEV__; // Test Store: purchases are simulated

function getRevenueCatApiKey() {
  if (!TEST_KEY || !IOS_KEY || !ANDROID_KEY) {
    throw new Error("RevenueCat public API keys not found; run connectors__revenuecat_setup");
  }
  if (Platform.OS === "web" || __DEV__) return TEST_KEY; // Expo Go and web preview: Test Store
  if (Platform.OS === "ios") return IOS_KEY;
  if (Platform.OS === "android") return ANDROID_KEY;
  return TEST_KEY;
}

export function initializeRevenueCat() {
  if (!rcEnabled) return; // no store on production web
  Purchases.setLogLevel(__DEV__ ? LOG_LEVEL.DEBUG : LOG_LEVEL.WARN);
  Purchases.configure({ apiKey: getRevenueCatApiKey() }); // no appUserID: logIn sets identity
}

function useSubscriptionContext() {
  const queryClient = useQueryClient();
  const customerInfoQuery = useQuery({
    queryKey: ["revenuecat", "customer-info"],
    queryFn: () => Purchases.getCustomerInfo(),
    enabled: rcEnabled,
    staleTime: 60 * 1000,
  });
  // The id purchases are booked under. (originalAppUserId is not usable for this: after logIn it can
  // stay the anonymous id the device started with, because RevenueCat aliases it to the account.)
  const appUserIdQuery = useQuery({
    queryKey: ["revenuecat", "app-user-id"],
    queryFn: () => Purchases.getAppUserID(),
    enabled: rcEnabled,
  });
  const offeringsQuery = useQuery({
    queryKey: ["revenuecat", "offerings"],
    queryFn: () => Purchases.getOfferings(),
    enabled: rcEnabled,
    staleTime: 300 * 1000,
  });

  // The SDK pushes fresh CustomerInfo after purchases, restores, renewals and logIn/logOut.
  useEffect(() => {
    if (!rcEnabled) return;
    const listener = (info: CustomerInfo) => queryClient.setQueryData(["revenuecat", "customer-info"], info);
    Purchases.addCustomerInfoUpdateListener(listener);
    return () => {
      Purchases.removeCustomerInfoUpdateListener(listener);
    };
  }, [queryClient]);

  const purchaseMutation = useMutation({
    mutationFn: async (pkg: PurchasesPackage) => {
      const id = await Purchases.getAppUserID();
      if (id.startsWith("$RCAnonymousID:")) throw new Error("identity_not_ready");
      const { customerInfo } = await Purchases.purchasePackage(pkg);
      return customerInfo;
    },
    onSuccess: (info) => queryClient.setQueryData(["revenuecat", "customer-info"], info),
  });
  const restoreMutation = useMutation({
    mutationFn: () => Purchases.restorePurchases(),
    onSuccess: (info) => queryClient.setQueryData(["revenuecat", "customer-info"], info),
  });

  const info = customerInfoQuery.data;
  const isSubscribed = info?.entitlements.active?.[REVENUECAT_ENTITLEMENT_IDENTIFIER] !== undefined;
  const identityReady = !!appUserIdQuery.data && !appUserIdQuery.data.startsWith("$RCAnonymousID:");

  return {
    customerInfo: info,
    offerings: offeringsQuery.data,
    isSubscribed,
    identityReady,
    isLoading: customerInfoQuery.isLoading || offeringsQuery.isLoading,
    purchase: purchaseMutation.mutateAsync,
    restore: restoreMutation.mutateAsync,
    isPurchasing: purchaseMutation.isPending,
    isRestoring: restoreMutation.isPending,
  };
}

type SubscriptionContextValue = ReturnType<typeof useSubscriptionContext>;
const Context = createContext<SubscriptionContextValue | null>(null);

export function SubscriptionProvider({ children }: { children: React.ReactNode }) {
  return <Context.Provider value={useSubscriptionContext()}>{children}</Context.Provider>;
}

export function useSubscription() {
  const ctx = useContext(Context);
  if (!ctx) throw new Error("useSubscription must be used within a SubscriptionProvider");
  return ctx;
}
