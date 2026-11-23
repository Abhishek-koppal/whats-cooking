// The login, kept on THIS phone: the token the server gave at sign-up or login, and whose data this phone holds.
// The token is sent with every request (js/api.js). The server checks it each time.

const SESSION_KEY = "wc.session.v1";
const OWNER_KEY = "wc.owner.v1";
// What the phone keeps for the person (family, plans, lists, saved recipes). Language and text size belong to the phone, not the person.
const PERSONAL = ["wc.prefs.v1", "wc.family.v1", "wc.week.v1", "wc.shop.v1", "wc.fav.v1", "wc.history.v1", "wc.recipes.v1"];

export function getSession() {
  try {
    const saved = JSON.parse(localStorage.getItem(SESSION_KEY));
    return saved && typeof saved.token === "string" && saved.token ? saved : null;
  } catch {
    return null; // storage blocked or damaged: the person logs in again
  }
}

export const getToken = () => getSession()?.token ?? "";

export function setSession(token, email) {
  try {
    localStorage.setItem(SESSION_KEY, JSON.stringify({ token, email }));
  } catch {
    // Private browsing can block storage. The app still works for this visit.
  }
}

export function clearSession() {
  try {
    localStorage.removeItem(SESSION_KEY);
  } catch {
    // nothing to clear
  }
}

// Called after every sign-up and login. The first person to log in on a phone keeps what the phone already holds
// (so nothing from before accounts is lost). If a DIFFERENT person logs in later, the earlier person's family,
// plans and lists are removed first, so nobody sees someone else's. Returns true when that happened.
export function adoptDevice(email) {
  try {
    const owner = localStorage.getItem(OWNER_KEY);
    let cleared = false;
    if (owner && owner !== email) {
      for (const key of PERSONAL) localStorage.removeItem(key);
      cleared = true;
    }
    localStorage.setItem(OWNER_KEY, email);
    return cleared;
  } catch {
    return false;
  }
}
