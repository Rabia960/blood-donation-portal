import { useState } from "react";
import { getToken } from "firebase/messaging";
import { getLifeFlowMessaging, LIFEFlow_VAPID_KEY } from "../firebase";
import { registerPushToken } from "../api";

export default function PushNotifications() {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  const enable = async () => {
    setBusy(true);
    setMessage("");
    try {
      if (!("Notification" in window) || !("serviceWorker" in navigator)) throw new Error("This browser does not support web push.");
      const permission = await Notification.requestPermission();
      if (permission !== "granted") throw new Error("Allow notifications in your browser to enable push alerts.");
      const registration = await navigator.serviceWorker.register("/firebase-messaging-sw.js");
      const messaging = await getLifeFlowMessaging();
      const token = await getToken(messaging, { vapidKey: LIFEFlow_VAPID_KEY, serviceWorkerRegistration: registration });
      if (!token) throw new Error("Could not create a device token. Please try again.");
      await registerPushToken(token);
      setMessage("Push alerts enabled on this device.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not enable push alerts.");
    } finally {
      setBusy(false);
    }
  };

  return <div className="flex flex-col items-end gap-1"><button type="button" onClick={enable} disabled={busy} title="Enable browser push notifications" className="rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-2 text-xs font-bold text-emerald-800 disabled:opacity-60">{busy ? "Enabling…" : "Enable alerts"}</button>{message && <span className="max-w-48 text-right text-[10px] leading-tight text-stone-600">{message}</span>}</div>;
}
