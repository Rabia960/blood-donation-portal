import { initializeApp } from "firebase/app";
import { getMessaging, isSupported } from "firebase/messaging";

const firebaseConfig = {
  apiKey: "AIzaSyBA1X6TygWGcWHl9sVYD1Y3ishi-DLc1VQ",
  authDomain: "lifeflow-b5378.firebaseapp.com",
  projectId: "lifeflow-b5378",
  storageBucket: "lifeflow-b5378.firebasestorage.app",
  messagingSenderId: "316464439355",
  appId: "1:316464439355:web:902352a463b96d96a13c1e",
};

const app = initializeApp(firebaseConfig);
export const getLifeFlowMessaging = async () => {
  if (!(await isSupported())) throw new Error("Push notifications are not supported in this browser.");
  return getMessaging(app);
};
export const LIFEFlow_VAPID_KEY = "BB8FUjlupMXgebNP9TkHhnFGd-SqBJBmh3yyHEUcUef9dZ9rM1NEqkXPSk2gtDfPhsSEWLtZ8WykwvPmxqirSxI";
