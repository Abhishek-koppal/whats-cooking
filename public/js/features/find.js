// Feature: find a recipe by name. The person types a dish ("gobi manchurian") and gets its ingredients, a shopping
// list they can tick off and copy, and the method. It lives on the Recipes screen, next to "cook with what I have".

import { findRecipe } from "../api.js";
import { el } from "../ui.js";
import { icon } from "../icons.js";
import { copyText } from "../clipboard.js";
import { favButton } from "../recipeView.js";
import { t, tOr } from "../i18n.js";

const SUGGESTIONS = ["Gobi Manchurian", "Paneer Butter Masala", "Masala Dosa", "Veg Biryani", "Egg Curry"];
const MAX_LENGTH = 60;

// The same free check the server makes: a dish name, not a sentence or symbols. (Whether it really is a dish, the AI judges.)
export function isDishName(text) {
  const value = text.replace(/\s+/g, " ").trim();
  if (value.length < 2 || value.length > MAX_LENGTH || value.split(" ").length > 8) return false;
  if (!/^[\p{L}\p{M}\p{Nd} ,.'’()&-]+$/u.test(value)) return false;
  if (/\p{L}\.\p{L}/u.test(value)) return false; // evil.com
  return /[\p{L}\p{M}]{2}/u.test(value);
}

const line = (item) => [item.quantity, item.name].filter(Boolean).join(" ");

// The two tabs on the Recipes screen. onChange() is called when the person switches (the line under the title depends on it).
let tab = "find";
export const activeCookTab = () => tab;
export function initCookTabs({ onChange }) {
  const panes = { find: document.getElementById("find-pane"), have: document.getElementById("have-pane") };
  const buttons = { find: document.getElementById("tab-find"), have: document.getElementById("tab-have") };
  const show = (name) => {
    tab = name;
    for (const key of Object.keys(panes)) {
      panes[key].hidden = key !== name;
      buttons[key].setAttribute("aria-selected", String(key === name));
      buttons[key].tabIndex = key === name ? 0 : -1;
    }
    onChange?.();
  };
  for (const key of Object.keys(buttons)) buttons[key].addEventListener("click", () => show(key));
  show(tab);
}

// container is the pane. getPrefs() gives the saved answers at the moment of each request.
export function initFind({ container, getPrefs }) {
  let chosen = false; // once the person picks a number of servings, it is left alone
  let servings = 4;
  let busy = false;

  const input = el("input", {
    attrs: { type: "text", id: "find-dish", maxlength: String(MAX_LENGTH), autocomplete: "off", enterkeyhint: "search", "aria-describedby": "find-error", "aria-label": t("find.label") },
  });
  const problem = el("p", { className: "error", attrs: { id: "find-error", role: "alert" } });
  problem.hidden = true;
  const status = el("p", { attrs: { role: "status", "aria-live": "polite" } });
  const result = el("section", { className: "find-result" });
  result.hidden = true;
  const servingsInput = el("input", { attrs: { id: "find-servings", type: "number", min: "1", max: "12", inputmode: "numeric", required: "" } });
  const go = el("button", { className: "primary", attrs: { type: "submit" } });
  const heading = el("h2");
  const lead = el("p", { className: "lead" });
  const label = el("label", { attrs: { for: "find-dish" } });
  const servingsLabel = el("label", { attrs: { for: "find-servings" } });
  const tryLabel = el("p", { className: "try-label" });
  const chips = el("div", { className: "chips" });
  const minus = el("button", { text: "−", attrs: { type: "button" } });
  const plus = el("button", { text: "+", attrs: { type: "button" } });

  const setServings = (n) => { servings = Math.min(12, Math.max(1, n)); servingsInput.value = String(servings); };
  minus.addEventListener("click", () => { chosen = true; setServings(Number(servingsInput.value) - 1); });
  plus.addEventListener("click", () => { chosen = true; setServings(Number(servingsInput.value) + 1); });
  servingsInput.addEventListener("input", () => { chosen = true; });
  input.addEventListener("input", () => showProblem(""));

  function showProblem(message) {
    problem.hidden = !message;
    problem.textContent = message;
    if (message) input.setAttribute("aria-invalid", "true");
    else input.removeAttribute("aria-invalid");
  }

  const errorText = (err) =>
    ({ bad_dish: "find.invalid", not_dish: "find.notDish", off_topic: "cook.offTopic", allergy: "find.allergy" })[err.code]
      ? t(({ bad_dish: "find.invalid", not_dish: "find.notDish", off_topic: "cook.offTopic", allergy: "find.allergy" })[err.code])
      : err.message;

  async function search(dish) {
    if (busy) return;
    const prefs = getPrefs();
    if (!prefs) return (status.textContent = t("cook.answerFirst"));
    if (!isDishName(dish)) {
      showProblem(t("find.invalid"));
      input.focus();
      return;
    }
    showProblem("");
    busy = true;
    go.disabled = true;
    go.textContent = t("cook.busy");
    status.textContent = t("find.thinking");
    status.className = "";
    result.hidden = true;
    try {
      const recipe = await findRecipe({
        dish, servings: Number(servingsInput.value) || servings, state: prefs.state, region: prefs.region, diet: prefs.diet,
      });
      status.textContent = "";
      showRecipe(recipe);
    } catch (err) {
      status.textContent = "";
      if (["bad_dish", "not_dish", "off_topic", "allergy"].includes(err.code)) {
        showProblem(errorText(err));
        input.focus();
      } else {
        status.textContent = err.message;
        status.className = "error";
      }
    } finally {
      busy = false;
      go.disabled = false;
      go.textContent = t("find.go");
    }
  }

  function showRecipe(recipe) {
    const meta = [t(recipe.servings === 1 ? "servings.one" : "servings.other", { n: recipe.servings })];
    if (recipe.cuisine) meta.push(recipe.cuisine);
    if (recipe.timeMinutes) meta.push(t("minAbout", { n: recipe.timeMinutes }));

    // Ingredients, in the dish's own parts (batter, sauce ...) when it has more than one.
    const groups = [];
    for (const item of recipe.ingredients) {
      const name = item.group || "";
      let group = groups.find((g) => g.name === name);
      if (!group) groups.push((group = { name, items: [] }));
      group.items.push(item);
    }
    const ingredients = groups.flatMap((g) => [
      groups.length > 1 && g.name ? el("h4", { className: "group", text: g.name }) : "",
      el("ul", {}, ...g.items.map((i) => el("li", { text: line(i) }))),
    ]);

    result.replaceChildren(
      el("h2", { text: recipe.recipeName }),
      el("p", { className: "meta", text: meta.join(" · ") }),
      favButton({
        name: recipe.recipeName, art: "plate", timeMinutes: recipe.timeMinutes, servings: recipe.servings,
        ingredients: recipe.ingredients.map(({ name, quantity }) => ({ name, quantity })), steps: recipe.steps, tip: recipe.tip, familyNote: recipe.familyNote,
      }),
      recipe.familyNote ? el("p", { className: "family-note", text: t("recipe.familyNote", { x: recipe.familyNote }) }) : "",
      el("h3", { text: t("find.ingredients") }),
      ...ingredients,
      shoppingCard(recipe),
      el("h3", { text: t("recipe.how") }),
      el("ol", { className: "steps" }, ...recipe.steps.map((step) => el("li", { text: step }))),
      recipe.tip ? el("p", { className: "tip", text: t("recipe.tip", { x: recipe.tip }) }) : ""
    );
    result.hidden = false;
    result.scrollIntoView?.({ behavior: "smooth", block: "start" });
  }

  // The shopping list: what to buy, with ticks. Salt, water and cooking oil are left off (every kitchen has them).
  function shoppingCard(recipe) {
    const items = recipe.shopping ?? recipe.ingredients.filter((i) => !i.staple);
    const staples = recipe.ingredients.filter((i) => i.staple).map((i) => i.name);
    const ticked = new Set();
    const pill = el("span", { className: "shop-pill", attrs: { "aria-live": "polite" } });
    const fill = el("span");
    const bar = el("div", { className: "shop-bar", attrs: { role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(items.length) } }, fill);
    const refresh = () => {
      pill.textContent = t("shop.count", { done: ticked.size, total: items.length });
      fill.style.width = `${items.length ? Math.round((ticked.size / items.length) * 100) : 0}%`;
      bar.setAttribute("aria-valuenow", String(ticked.size));
    };

    const rows = items.map((item, index) => {
      const box = el("input", { attrs: { type: "checkbox" } });
      box.addEventListener("change", () => { box.checked ? ticked.add(index) : ticked.delete(index); refresh(); });
      return el("li", { className: "shop-row" }, el("label", { className: "shop-item" }, box, el("span", { className: "shop-box", attrs: { "aria-hidden": "true" } }, icon("check")), el("span", { className: "shop-text", text: line(item) })));
    });

    const copy = el("button", { className: "shop-copy", attrs: { type: "button" } }, icon("copy"), el("span", { text: t("shop.copy") }));
    copy.addEventListener("click", async () => {
      const left = items.filter((_, i) => !ticked.has(i));
      const text = [t("recipe.listTitle", { x: recipe.recipeName }), ...(left.length ? left : items).map((i) => "• " + line(i))].join("\n");
      const ok = await copyText(text);
      copy.querySelector("span").textContent = ok ? t("shop.copied") : t("err.generic");
      setTimeout(() => (copy.querySelector("span").textContent = t("shop.copy")), 2000);
    });

    refresh();
    return el(
      "section",
      { className: "shop-card find-list" },
      el("div", { className: "shop-head" }, el("h3", { text: t("find.list") }), pill),
      bar,
      items.length ? el("ul", { className: "shop-list" }, ...rows) : el("p", { className: "all-set", text: t("recipe.haveAll") }),
      staples.length ? el("p", { className: "hint", text: t("find.staples", { x: staples.join(", ") }) }) : "",
      items.length ? copy : ""
    );
  }

  const form = el(
    "form",
    { className: "find-form", attrs: { novalidate: "" } },
    label, input, problem, chips,
    servingsLabel, el("div", { className: "stepper" }, minus, servingsInput, plus),
    go
  );
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    search(input.value);
  });

  // The words that depend on the language are filled in here, and again when the language changes.
  function words() {
    heading.textContent = t("find.title");
    lead.textContent = t("find.lead");
    label.textContent = t("find.label");
    input.placeholder = t("find.placeholder");
    input.setAttribute("aria-label", t("find.label"));
    servingsLabel.textContent = t("cook.servings");
    minus.setAttribute("aria-label", t("cook.less"));
    plus.setAttribute("aria-label", t("cook.more"));
    tryLabel.textContent = t("find.try");
    if (!busy) go.textContent = t("find.go");
    chips.replaceChildren(
      tryLabel,
      ...SUGGESTIONS.map((name) => el("button", { className: "chip", text: name, attrs: { type: "button" }, on: { click: () => { input.value = name; search(name); } } }))
    );
  }
  setServings(servings);
  words();
  container.replaceChildren(heading, lead, form, status, result);

  return {
    useHouseholdSize: (people) => { if (!chosen) setServings(people); },
    rerender: words,
  };
}
