// The one place that talks to our backend.

import { t, getLang } from "./i18n.js";
import { forRequest } from "./familyStore.js";
import { getToken, clearSession } from "./session.js";

// What to show for a failed request. The words come from the language files, so they are shown in the
// person's language (the server's own messages are English).
function problemText(status, serverMessage, data = {}) {
  if (status === 400 && data.code === "bad_ingredients") return t("cook.invalid");
  if (status === 400 && data.code === "off_topic") return t("cook.offTopic");
  if (status === 400 && data.code === "not_food" && Array.isArray(data.items)) return t("cook.notFood", { x: data.items.join(", ") });
  if (data.code === "code_limit") return t("limit.code"); // this invite code has used its requests for today
  if (data.code === "global_cap") return t("limit.global"); // everybody together has reached today's free limit
  if (data.code === "counter_unavailable") return t("err.counter");
  if (data.code === "not_configured") return t("auth.closed");
  if (data.code === "code_revoked") return t("auth.revoked"); // the invite this account joined with was switched off
  if (status === 401) return t("auth.expired"); // the login ran out (or was signed with something else)
  if (status === 429) return t("err.busy");
  if (status === 504) return t("err.slow");
  if (status === 502 || status === 503) return t("err.service");
  if (status === 400 && serverMessage) return serverMessage; // e.g. "Please choose between 1 and 12 servings."
  return t("err.generic");
}

async function postJson(url, payload) {
  let response;
  try {
    response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeader() },
      body: JSON.stringify({ ...payload, lang: getLang(), family: forRequest() }), // lang: the AI writes in this language; family: food needs only, no names
    });
  } catch {
    // fetch only throws when the phone could not reach the server at all
    throw new Error(t("err.network"));
  }

  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401 || data.code === "code_revoked") clearSession(); // the next visit asks to log in again
    const failure = new Error(problemText(response.status, data.error, data));
    failure.code = data.code; // lets the screen show an ingredients problem next to the ingredients
    throw failure;
  }
  return data;
}

const authHeader = () => (getToken() ? { Authorization: "Bearer " + getToken() } : {});

// Asked once at start-up, with the saved login (if any).
//   "ok": the login is good (or this server needs none); `email` and the saved `profile` come with it.
//   "login": a login is needed. "closed": the app is not set up yet. "offline": the server could not be reached.
export async function fetchMe() {
  try {
    const response = await fetch("/api/me", { headers: authHeader(), cache: "no-store" });
    const data = await response.json().catch(() => ({}));
    if (response.ok) return { state: "ok", gate: data.gate !== false, email: data.email ?? "", profile: data.profile ?? null };
    if (data.code === "not_configured") return { state: "closed" };
    if (response.status === 401 || response.status === 403) return { state: "login", code: data.code };
  } catch {
    // no connection
  }
  return { state: "offline" };
}

// Does an account need an invite code? (read from /api/health, which is open)
export async function inviteRequired() {
  try {
    const data = await (await fetch("/api/health", { cache: "no-store" })).json();
    return data?.access?.invite_required !== false;
  } catch {
    return true; // unknown: show the box
  }
}

// signup, login and recover. Resolves { ok: true, data } or { ok: false, code } (the code names the message to show).
export async function authCall(kind, payload) {
  try {
    const response = await fetch("/api/" + kind, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    const data = await response.json().catch(() => ({}));
    return response.ok ? { ok: true, data } : { ok: false, code: data.code ?? "network" };
  } catch {
    return { ok: false, code: "network" };
  }
}

// The profile basics (name, food style, diet, people) are kept with the account, so a new phone does not ask again.
// Best effort: the app works from the phone's own copy if this fails.
export async function saveProfileRemote(profile) {
  try {
    await fetch("/api/profile", { method: "PUT", headers: { "Content-Type": "application/json", ...authHeader() }, body: JSON.stringify(profile) });
  } catch {
    // offline: it is sent the next time the profile is saved
  }
}

export const getRecipe = (payload) => postJson("/api/recipe", payload);
export const findRecipe = (payload) => postJson("/api/find", payload);
export const getPlan = (payload) => postJson("/api/plan", payload);
export const getWeek = (payload) => postJson("/api/week", payload);
export const getShopping = (payload) => postJson("/api/shopping", payload);
export const getSwap = (payload) => postJson("/api/swap", payload);
