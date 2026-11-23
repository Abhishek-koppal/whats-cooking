// The invite code, kept on THIS phone. It is sent with every request so the server knows who is asking
// (see js/api.js). People get it in a link (https://.../?invite=CODE) or type it on the first screen.

const KEY = "wc.invite.v1";

export function getInvite() {
  try {
    return localStorage.getItem(KEY) || "";
  } catch {
    return ""; // storage blocked: the code is asked for again next time
  }
}

export function setInvite(code) {
  try {
    localStorage.setItem(KEY, code);
  } catch {
    // Private browsing can block storage. The app still works for this visit.
  }
}

export function clearInvite() {
  try {
    localStorage.removeItem(KEY);
  } catch {
    // nothing to clear
  }
}

// An invite link carries the code as ?invite=CODE. Returns it and removes it from the address bar,
// so it is not shown on screen, bookmarked or shared along by accident.
export function takeInviteFromLink() {
  try {
    const params = new URLSearchParams(location.search);
    const code = (params.get("invite") ?? "").trim().slice(0, 60);
    if (!params.has("invite")) return null;
    params.delete("invite");
    const rest = params.toString();
    history.replaceState(null, "", location.pathname + (rest ? "?" + rest : "") + location.hash);
    return code || null;
  } catch {
    return null;
  }
}
