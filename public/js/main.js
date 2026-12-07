// Starts the app and decides which screen to show.
// Each feature lives in js/features/ and is connected here.
//
// Screens inside the app: "home" (today's menu and the feature grid), "recipes" (today's recipes),
// "cook" (find a recipe by name, or a recipe from the ingredients you have), "mealplan" (the weekly plan), "shopping" (the shopping list), "family" (who is cooked for), "saved" (the favourite recipes) and "soon" (a feature that is not built yet).
// Before those, the invite code screen appears when the server asks for one, then the profile screen on a first visit.

import { loadPrefs, savePrefs } from "./prefs.js";
import { loadRegions, describeRegion, DIETS } from "./data/regions.js";
import { startProfile, restoreProfile } from "./features/profile.js";
import { initRecipeForm } from "./features/recipe.js";
import { initFind, initCookTabs, activeCookTab } from "./features/find.js";
import { initToday } from "./features/today.js";
import { initMealPlan } from "./features/mealplan.js";
import { initShopping } from "./features/shopping.js";
import { initFamily } from "./features/family.js";
import { initSaved } from "./features/saved.js";
import { ensureLogin } from "./features/auth.js";
import { clearSession } from "./session.js";
import { saveProfileRemote } from "./api.js";
import { loadFamily, loadMain } from "./familyStore.js";
import { renderNav, renderSoon } from "./features/nav.js";
import { initTextSize } from "./features/textSize.js";
import { t, tOr, LANGS, getLang, setLang, onLangChange, applyStatic, peopleText } from "./i18n.js";
import { el } from "./ui.js";

const onboardingEl = document.getElementById("onboarding");
const appEl = document.getElementById("app");
const summaryEl = document.getElementById("prefs-summary");
const cuisineEl = document.getElementById("cuisine");
const homeEl = document.getElementById("home");
const recipesEl = document.getElementById("recipes");
const cookEl = document.getElementById("cook");
const soonEl = document.getElementById("soon");
const mealplanEl = document.getElementById("mealplan");
const shoppingEl = document.getElementById("shopping");
const familyEl = document.getElementById("family");
const savedEl = document.getElementById("saved");
const navEl = document.getElementById("nav");

// The line under the title. The home region only applies to Indian food, so on the
// "cook with what I have" screen it is hidden for Continental and Chinese.
function summarize(p, view) {
  const dietEntry = DIETS.find((d) => d.id === p.diet);
  const cooking = view === "cook" && activeCookTab() === "have"; // finding a recipe by name is not about the cuisine box
  const diet = dietEntry && view !== "cook" ? tOr(`diet.${dietEntry.id}`, dietEntry.label) : "";
  const place = !cooking || cuisineEl.value === "Indian" ? describeRegion(p.state, p.region) : "";
  const people = view === "cook" || view === "mealplan" || view === "family" || view === "saved" ? "" : peopleText(p.people); // the weekly plan does not depend on the number of people
  return t("prefs.cookingFor") + " " + [place, diet, people].filter(Boolean).join(" · ");
}

// account: { profile, known } from the login (js/features/auth.js): the profile saved with the account, if any.
function start(account) {
  let prefs = loadPrefs(); // null the first time, so the profile screen is shown
  if (!prefs && account.profile) prefs = restoreProfile(account.profile); // a new phone: the profile comes from the account
  let view = "home";

  // The answers as the rest of the app sees them. Once family members are added, the household is the family:
  // the number of people (which sizes recipes and the shopping list) is the number of profiles. Someone with only
  // their own profile has the number of people they gave on the profile screen.
  const livePrefs = () => {
    if (!prefs) return prefs;
    const members = loadFamily().length;
    const alone = members === 1 && loadMain() !== null;
    return members && !alone ? { ...prefs, people: members } : prefs;
  };

  const today = initToday({ homeEl, recipesEl, getPrefs: livePrefs, go });
  const mealPlan = initMealPlan({ container: mealplanEl, getPrefs: livePrefs, go });
  const shopping = initShopping({ container: shoppingEl, getPrefs: livePrefs, go });
  const family = initFamily({ container: familyEl, go, getPrefs: livePrefs, editProfile: () => showProfile(prefs) });
  const saved = initSaved({ container: savedEl, go });

  function go(next, arg) {
    view = next;
    homeEl.hidden = next !== "home";
    recipesEl.hidden = next !== "recipes";
    cookEl.hidden = next !== "cook";
    soonEl.hidden = next !== "soon";
    mealplanEl.hidden = next !== "mealplan";
    shoppingEl.hidden = next !== "shopping";
    familyEl.hidden = next !== "family";
    savedEl.hidden = next !== "saved";
    navEl.hidden = next !== "home"; // the feature grid belongs to the home screen
    summaryEl.textContent = summarize(livePrefs(), view);
    if (next === "cook") {
      recipeForm.useHouseholdSize(livePrefs().people);
      finder.useHouseholdSize(livePrefs().people);
    }
    if (next === "home") today.showHome();
    if (next === "recipes") today.showRecipes(arg);
    if (next === "mealplan") mealPlan.show();
    if (next === "shopping") shopping.show();
    if (next === "family") family.show();
    if (next === "saved") saved.show();
    if (next === "soon") {
      soonFeature = arg;
      renderSoon(soonEl, arg, { onBack: () => go("home") });
    }
    globalThis.scrollTo?.(0, 0);
  }

  function showApp() {
    onboardingEl.hidden = true;
    appEl.hidden = false;
    go("home");
  }

  let questions = null; // the profile screen, while it is showing

  // The name, food style, diet and household size are kept with the account too (nothing else: allergies,
  // health needs, plans and lists stay on the phone).
  const syncProfile = () => saveProfileRemote({ ...prefs, name: (loadMain() ?? loadFamily().find((m) => m.relation === "me"))?.name ?? "" });

  function showProfile(initial) {
    appEl.hidden = true;
    onboardingEl.hidden = false;
    questions = startProfile({
      container: onboardingEl,
      initial,
      showPeople: loadFamily().filter((m) => !m.main).length === 0, // with other family members, the number of people is theirs
      onDone: (answers) => {
        questions = null;
        prefs = answers;
        savePrefs(prefs);
        syncProfile();
        showApp();
      },
      onCancel: initial ? () => { questions = null; if (account.known && !account.profile) syncProfile(); showApp(); } : undefined, // can only cancel when there is something to go back to
    });
  }

  let soonFeature = null; // which "coming soon" page is showing (to redraw it in a new language)
  const drawNav = () => renderNav(navEl, { onPick: (feature) => go(feature.view, feature) });
  drawNav();

  // The name at the top goes back to the home screen (from anywhere, also from the questions when changing them).
  document.getElementById("logo").addEventListener("click", () => {
    if (!prefs) return; // first visit: the questions have to be answered first
    questions = null;
    showApp();
  });

  // Switching language: redraw the words, then the current screen. The menu is asked from the AI again in
  // the new language (once; it is then saved like any other day's menu).
  onLangChange(() => {
    applyStatic();
    fillLanguages();
    drawNav();
    finder.rerender();
    if (questions) return questions.rerender();
    if (!prefs) return;
    if (view === "recipes") return go("home");
    go(view, view === "soon" ? soonFeature : undefined);
  });
  const recipeForm = initRecipeForm({ getPrefs: livePrefs });
  const finder = initFind({ container: document.getElementById("find-pane"), getPrefs: livePrefs });
  initCookTabs({ onChange: () => { if (prefs && view === "cook") summaryEl.textContent = summarize(livePrefs(), view); } });
  document.getElementById("change-prefs").addEventListener("click", () => showProfile(prefs));
  document.getElementById("back-home").addEventListener("click", () => go("home"));
  document.getElementById("open-saved").addEventListener("click", () => go("saved"));
  cuisineEl.addEventListener("change", () => {
    if (prefs && view === "cook") summaryEl.textContent = summarize(livePrefs(), view);
  });

  document.getElementById("logout").addEventListener("click", () => {
    clearSession(); // the phone keeps its saved data; a different person logging in here starts fresh (session.js)
    location.reload();
  });

  // Right after signing up (the account has no profile yet) the profile screen comes first, filled in from whatever
  // this phone already holds, so nothing from before accounts is lost.
  if (account.known && !account.profile) showProfile(prefs);
  else if (prefs) showApp();
  else showProfile(null);
}

// The language picker shows each language in its own script.
const langEl = document.getElementById("lang");
function fillLanguages() {
  langEl.replaceChildren(...LANGS.map((l) => el("option", { text: l.label, attrs: { value: l.id } })));
  langEl.value = getLang();
}
langEl.addEventListener("change", () => setLang(langEl.value));
fillLanguages();
applyStatic();

initTextSize({
  button: document.getElementById("text-size"),
  panel: document.getElementById("size-panel"),
  range: document.getElementById("size-range"),
  output: document.getElementById("size-value"),
  reset: document.getElementById("size-reset"),
});

// The lists of states and diets come from /data/regions.json, so load them first.
try {
  await loadRegions();
  const account = await ensureLogin({ container: onboardingEl }); // sign up or log in, if the server needs it
  start(account);
} catch {
  onboardingEl.hidden = false;
  onboardingEl.replaceChildren(
    el("p", { className: "lead", text: t("err.load") }),
    el("button", { className: "primary", text: t("today.tryAgain"), attrs: { type: "button" }, on: { click: () => location.reload() } })
  );
}

// Makes the app installable ("Add to Home Screen").
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}
