import * as WebBrowser from "expo-web-browser";
import { Platform } from "react-native";

import { api, BACKEND, User } from "@/src/api";

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

// Opens Stripe's secure card page, then waits for the saved card to show up on the account.
export async function setupCard(before: User): Promise<User> {
  const { url } = await api<{ url: string }>("/payments/card-setup", { body: { origin_url: `${BACKEND}/api` } });
  await WebBrowser.openBrowserAsync(url);
  // On web the page opens in a new tab and returns at once, so keep checking for a while.
  const tries = Platform.OS === "web" ? 40 : 4;
  let user = before;
  for (let i = 0; i < tries; i++) {
    user = await api<User>("/payments/card-refresh", { method: "POST" });
    if (user.card && user.card.last4 !== before.card?.last4) break;
    await sleep(3000);
  }
  return user;
}
