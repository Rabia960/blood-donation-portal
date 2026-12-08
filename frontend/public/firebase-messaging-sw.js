importScripts("https://www.gstatic.com/firebasejs/11.0.2/firebase-app-compat.js");
importScripts("https://www.gstatic.com/firebasejs/11.0.2/firebase-messaging-compat.js");

firebase.initializeApp({
  apiKey: "AIzaSyBA1X6TygWGcWHl9sVYD1Y3ishi-DLc1VQ",
  authDomain: "lifeflow-b5378.firebaseapp.com",
  projectId: "lifeflow-b5378",
  storageBucket: "lifeflow-b5378.firebasestorage.app",
  messagingSenderId: "316464439355",
  appId: "1:316464439355:web:902352a463b96d96a13c1e"
});

const messaging = firebase.messaging();
messaging.onBackgroundMessage((payload) => {
  const title = payload.notification?.title || "LifeFlow notification";
  const options = {
    body: payload.notification?.body || "You have a new update.",
    icon: "/favicon.ico",
    data: { url: "/" }
  };
  self.registration.showNotification(title, options);
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(clients.matchAll({ type: "window", includeUncontrolled: true }).then((windows) => {
    for (const client of windows) if ("focus" in client) return client.focus();
    if (clients.openWindow) return clients.openWindow("/");
  }));
});
