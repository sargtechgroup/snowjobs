import { Redirect } from "expo-router";
import React from "react";

export default function NotFoundFallback() {
  return <Redirect href="/" />;
}
