import { API_URL } from "./config";

type Credentials = { token: string; protocol: number; instance: string; managed: boolean };

export async function desktopToken() {
  const invoke = typeof window === "undefined" ? undefined : window.__TAURI_INTERNALS__?.invoke;
  if (!invoke) return null;
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(API_URL)) throw new Error("桌面服务仅支持本机地址");
  const session = await invoke<Credentials>("server_credentials");
  const response = await fetch(API_URL + "/desktop/identity", { cache: "no-store", redirect: "error" });
  const identity = await response.json() as Credentials;
  if (!response.ok || session.protocol !== 1 || identity.protocol !== 1 ||
      identity.instance !== session.instance) {
    throw new Error("本地端口已被占用或服务版本不匹配");
  }
  return session.token;
}
