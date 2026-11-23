// Feature: your profile (first visit, and when "Edit profile" is tapped).
// One screen instead of a row of questions: who you are for the kitchen, the regional food style you like
// (a state, and the part of it when the state has one: north, south, coastal ...), vegetarian or not, and
// optionally likes, dislikes, allergies and health needs. Everything stays on this phone.
//
// The profile is saved as the main member of My family (familyStore.js, `main`), so recipes, plans and shopping
// lists are cooked for the person's food needs. The food style, diet and number of people are also handed back
// to main.js as the "answers" the rest of the app is built on (prefs.js).

import { STATES, OTHER_STATE, DIETS, subRegionsOf } from "../data/regions.js";
import { DEFAULT_PEOPLE, MIN_PEOPLE, MAX_PEOPLE, isValidPeople, cleanPrefs, savePrefs } from "../prefs.js";
import { loadFamily, loadMain, saveMember } from "../familyStore.js";
import { el, field, textInput, check } from "../ui.js";
import { t, tOr } from "../i18n.js";

// A phone that has no profile yet, for an account that does: the answers and the main profile card come from the account.
// Returns the answers, or null when the saved profile is not usable.
export function restoreProfile(profile) {
  const prefs = cleanPrefs(profile);
  if (!prefs) return null;
  savePrefs(prefs);
  if (!loadMain()) saveMember({ relation: "me", main: true, name: String(profile.name ?? ""), diet: prefs.diet });
  return prefs;
}

// initial: the saved answers ({state, region, diet, people}) or null. showPeople: ask how many people (only while
// the family has no other members, because after that the number of people is the number of profiles).
export function startProfile({ container, initial = null, showPeople = true, onDone, onCancel }) {
  const saved = loadMain() ?? loadFamily().find((m) => m.relation === "me") ?? null; // an old "Myself" card becomes the profile
  const answers = {
    state: initial?.state ?? null,
    region: initial?.region ?? null,
    diet: initial?.diet || saved?.diet || null,
    people: initial?.people ?? DEFAULT_PEOPLE,
    name: saved?.name ?? "",
    likes: saved?.likes ?? "", favourites: saved?.favourites ?? "", dislikes: saved?.dislikes ?? "", allergies: saved?.allergies ?? "",
    lowSalt: saved?.lowSalt === true, lowSugar: saved?.lowSugar === true,
  };
  const editing = Boolean(initial);
  let button;
  let regionBox;

  const needsRegion = () => subRegionsOf(answers.state).length > 0;
  const isComplete = () =>
    Boolean(answers.state) && (!needsRegion() || Boolean(answers.region)) && Boolean(answers.diet) && (!showPeople || isValidPeople(answers.people));
  const refresh = () => { if (button) button.disabled = !isComplete(); };

  function choices(items, current, onPick) {
    const group = el("div", { className: "choices", attrs: { role: "group" } });
    for (const item of items) {
      const choice = el(
        "button",
        { className: "choice", attrs: { type: "button", "aria-pressed": String(item.id === current) } },
        el("strong", { text: item.label }),
        el("span", { text: item.hint ?? "" })
      );
      choice.addEventListener("click", () => {
        onPick(item.id);
        for (const other of group.querySelectorAll(".choice")) other.setAttribute("aria-pressed", String(other === choice));
        refresh();
      });
      group.append(choice);
    }
    return group;
  }

  function stylePicker() {
    const select = el(
      "select",
      { attrs: { "aria-label": t("profile.style") } },
      el("option", { text: t("profile.stylePick"), attrs: { value: "" } }),
      ...STATES.map((s) => el("option", { text: s, attrs: { value: s } })),
      el("option", { text: t("other.state"), attrs: { value: OTHER_STATE } })
    );
    select.value = answers.state ?? "";
    select.addEventListener("change", () => {
      if (select.value !== answers.state) answers.region = null; // a different state: the old "part" no longer applies
      answers.state = select.value || null;
      drawRegion();
      refresh();
    });
    return select;
  }

  // The "which part?" choice appears only for states that have parts.
  function drawRegion() {
    const parts = subRegionsOf(answers.state);
    regionBox.replaceChildren(
      ...(parts.length
        ? [field(
            t("q.region.title", { state: answers.state }),
            choices(parts.map((r) => ({ id: r.id, label: tOr(`region.${r.id}`, r.label) })), answers.region, (id) => (answers.region = id)),
            t("q.region.sub")
          )]
        : [])
    );
  }

  function peopleStepper() {
    const input = el("input", { attrs: { type: "number", min: String(MIN_PEOPLE), max: String(MAX_PEOPLE), inputmode: "numeric", "aria-label": t("q.people.aria") } });
    input.value = String(answers.people);
    const set = (n) => {
      answers.people = Math.min(MAX_PEOPLE, Math.max(MIN_PEOPLE, n));
      input.value = String(answers.people);
      refresh();
    };
    input.addEventListener("input", () => {
      const n = Number(input.value);
      answers.people = input.value !== "" && isValidPeople(n) ? n : null; // anything else disables the button
      refresh();
    });
    return el(
      "div",
      { className: "stepper" },
      el("button", { text: "−", attrs: { type: "button", "aria-label": t("q.people.less") }, on: { click: () => set((answers.people ?? DEFAULT_PEOPLE) - 1) } }),
      input,
      el("button", { text: "+", attrs: { type: "button", "aria-label": t("q.people.more") }, on: { click: () => set((answers.people ?? DEFAULT_PEOPLE) + 1) } })
    );
  }

  function save() {
    if (!isComplete()) return;
    saveMember({
      id: saved?.id, relation: "me", main: true, name: answers.name, diet: answers.diet,
      likes: answers.likes, favourites: answers.favourites, dislikes: answers.dislikes, allergies: answers.allergies,
      lowSalt: answers.lowSalt, lowSugar: answers.lowSugar,
    });
    onDone({
      state: answers.state,
      region: needsRegion() ? answers.region : null,
      diet: answers.diet,
      people: isValidPeople(answers.people) ? answers.people : DEFAULT_PEOPLE,
    });
  }

  function render() {
    const bind = (key, input) => { input.addEventListener("input", () => { answers[key] = input.value; }); return input; };
    const name = bind("name", textInput(answers.name, "", 40));
    const likes = bind("likes", textInput(answers.likes, t("family.likes.ph")));
    const favourites = bind("favourites", textInput(answers.favourites, t("family.favourites.ph")));
    const dislikes = bind("dislikes", textInput(answers.dislikes, t("family.dislikes.ph")));
    const allergies = bind("allergies", textInput(answers.allergies, t("family.allergies.ph")));
    const bp = check(t("family.bp"), answers.lowSalt);
    const diabetes = check(t("family.diabetes"), answers.lowSugar);
    bp.box.addEventListener("change", () => { answers.lowSalt = bp.box.checked; });
    diabetes.box.addEventListener("change", () => { answers.lowSugar = diabetes.box.checked; });

    regionBox = el("div");
    drawRegion();

    const more = el(
      "details",
      { className: "more" },
      el("summary", { text: t("profile.more") }),
      field(t("family.likes"), likes),
      field(t("family.favourites"), favourites),
      field(t("family.dislikes"), dislikes),
      field(t("family.allergies"), allergies, t("family.allergiesHint")),
      el("fieldset", { className: "health" }, el("legend", { text: t("family.health") }), bp.row, diabetes.row, el("p", { className: "hint", text: t("family.healthNote") }))
    );
    more.open = Boolean(answers.likes || answers.favourites || answers.dislikes || answers.allergies || answers.lowSalt || answers.lowSugar);

    button = el("button", { className: "primary", text: editing ? t("family.save") : t("q.start"), attrs: { type: "submit" } });
    const nav = el("div", { className: "nav" });
    if (onCancel) nav.append(el("button", { className: "secondary", text: t("q.cancel"), attrs: { type: "button" }, on: { click: onCancel } }));
    nav.append(button);

    const form = el(
      "form",
      { className: "family-form profile-form", on: { submit: (event) => { event.preventDefault(); save(); } } },
      field(t("profile.name"), name, t("family.nameHint")),
      field(t("profile.style"), stylePicker(), t("profile.styleHint")),
      regionBox,
      field(t("profile.diet"), choices(DIETS.map((d) => ({ id: d.id, label: tOr(`diet.${d.id}`, d.label), hint: tOr(`diet.${d.id}.hint`, d.hint) })), answers.diet, (id) => (answers.diet = id))),
      showPeople ? field(t("q.people.title"), peopleStepper(), t("profile.peopleHint")) : "",
      more,
      nav
    );
    refresh();

    container.replaceChildren(
      el("h2", { text: editing ? t("profile.titleEdit") : t("profile.title") }),
      el("p", { className: "lead", text: t("profile.lead") }),
      form,
      el("p", { className: "privacy", text: t("family.privacy") })
    );
  }

  render();
  return { rerender: render }; // main.js calls this when the language is switched
}
