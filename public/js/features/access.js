// Feature: the invite code (first visit, or when the saved code stops working).
// The server decides: the app asks /api/access once at start-up. Good code (or no code needed): the app opens.
// Missing or wrong code: this screen. Phone offline: the app opens anyway, so saved menus and recipes still work.

import { checkAccess } from "../api.js";
import { getInvite, setInvite, clearInvite, takeInviteFromLink } from "../invite.js";
import { el } from "../ui.js";
import { t, onLangChange } from "../i18n.js";

export async function ensureAccess({ container }) {
  const fromLink = takeInviteFromLink();
  const code = fromLink ?? getInvite();

  const result = await checkAccess(code);
  if (result.state === "ok") {
    if (code && result.gate) setInvite(code);
    return;
  }
  if (result.state === "offline") return;

  const rejected = result.state === "wrong" && Boolean(code); // a saved or linked code that does not work
  if (rejected) clearInvite();
  return new Promise((resolve) => showGate({ container, resolve, problem: rejected ? "access.invalid" : result.state === "closed" ? "access.closed" : null }));
}

function showGate({ container, resolve, problem }) {
  let finished = false;
  let typed = "";

  function render() {
    const input = el("input", {
      attrs: {
        type: "text", id: "invite", autocomplete: "off", autocapitalize: "characters", spellcheck: "false",
        enterkeyhint: "go", maxlength: "60", "aria-describedby": "invite-error",
      },
    });
    input.value = typed;
    const error = el("p", { className: "error", attrs: { id: "invite-error", role: "alert" } });
    const button = el("button", { className: "primary", text: t("access.go"), attrs: { type: "submit" } });
    const show = (key) => {
      error.textContent = key ? t(key) : "";
      error.hidden = !key;
      input.setAttribute("aria-invalid", String(Boolean(key)));
    };
    show(problem);

    const form = el(
      "form",
      { className: "invite-form" },
      el("label", { text: t("access.label"), attrs: { for: "invite" } }),
      input,
      error,
      button
    );
    form.addEventListener("input", () => { typed = input.value; });
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const code = input.value.trim();
      if (!code) return show("access.invalid");
      button.disabled = true;
      button.textContent = t("access.checking");
      const result = await checkAccess(code);
      button.disabled = false;
      button.textContent = t("access.go");
      if (result.state === "ok") {
        setInvite(code);
        finished = true;
        container.replaceChildren();
        container.hidden = true;
        return resolve();
      }
      problem = result.state === "wrong" ? "access.invalid" : result.state === "closed" ? "access.closed" : "err.network";
      show(problem);
      input.focus();
    });

    container.hidden = false;
    container.replaceChildren(
      el("h2", { text: t("access.title") }),
      el("p", { className: "lead", text: t("access.lead") }),
      form
    );
  }

  onLangChange(() => { if (!finished) render(); }); // the language picker works on this screen too
  render();
}
