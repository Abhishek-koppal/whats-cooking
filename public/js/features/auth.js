// Feature: the account. The first thing a person sees on a new phone: create an account (email, password and, if
// the server asks for one, the invite code), or log in. Then the profile screen (js/features/profile.js).
//
// The app asks /api/me once at start-up. A good saved login (or a server that needs none): the app opens. Otherwise
// this screen. Phone offline with a saved login: the app opens anyway, so saved menus and recipes still work.
//
// Forgot the password: sign-up gives a recovery code to write down. With the email and that code the person sets a
// new password (and gets a new recovery code). There is no email sending, so the email address is not verified.

import { fetchMe, inviteRequired, authCall } from "../api.js";
import { getSession, setSession, clearSession, adoptDevice } from "../session.js";
import { copyText } from "../clipboard.js";
import { el, field } from "../ui.js";
import { t, onLangChange } from "../i18n.js";

// Resolves { profile, known }: the profile saved with the account (null when none yet), and whether the server
// could be asked at all (known is false when offline).
export async function ensureLogin({ container }) {
  const me = await fetchMe();
  if (me.state === "ok") {
    if (me.gate && me.email) adoptDevice(me.email);
    return { profile: me.profile, known: true };
  }
  if (me.state === "offline") return { profile: null, known: false };

  if (me.state === "login" && getSession()) clearSession(); // the saved login no longer works
  const first = me.state === "closed" ? "auth.closed" : me.code === "code_revoked" ? "auth.revoked" : null;
  const needInvite = await inviteRequired();
  return new Promise((resolve) => showAuth({ container, resolve, needInvite, first }));
}

function showAuth({ container, resolve, needInvite, first }) {
  let screen = "signup"; // signup | login | recover | code
  let message = first; // the key of the error or notice shown on the screen
  let busy = false;
  let finished = false;
  const typed = { email: "", invite: "" }; // kept when the screen is redrawn (language switch, a wrong try)
  let issued = null; // { data, code } after sign-up or recovery: the recovery code is shown before going on

  const input = (id, type, value, extra = {}) => {
    const box = el("input", { attrs: { id, type, value: "", spellcheck: "false", ...extra } });
    box.value = value;
    return box;
  };

  function go(next, key = null) {
    screen = next;
    message = key;
    render();
  }

  function done(data) {
    finished = true;
    setSession(data.token, data.email);
    adoptDevice(data.email);
    container.replaceChildren();
    container.hidden = true;
    resolve({ profile: data.profile ?? null, known: true });
  }

  function form({ title, lead, fields, submit, links, onSubmit }) {
    const error = el("p", { className: "error", attrs: { id: "auth-error", role: "alert" } });
    error.textContent = message ? t(message) : "";
    error.hidden = !message;
    const button = el("button", { className: "primary", text: busy ? t("auth.checking") : t(submit), attrs: { type: "submit" } });
    button.disabled = busy;
    const node = el("form", { className: "family-form auth-form", attrs: { novalidate: "" } }, ...fields, error, button, el("div", { className: "form-links" }, ...links));
    node.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (busy) return;
      busy = true;
      message = null;
      button.disabled = true;
      button.textContent = t("auth.checking");
      const failure = await onSubmit();
      busy = false;
      if (failure) {
        message = failure;
        render();
        container.querySelector("input")?.focus();
      }
    });
    container.hidden = false;
    container.replaceChildren(el("h2", { text: t(title) }), el("p", { className: "lead", text: t(lead) }), node);
  }

  const link = (key, next) => el("button", { className: "link", text: t(key), attrs: { type: "button" }, on: { click: () => go(next) } });
  const failureKey = (code) =>
    ({
      bad_email: "auth.badEmail", weak_password: "auth.weak", invalid_invite: "auth.badInvite", email_taken: "auth.taken",
      invalid_login: "auth.badLogin", bad_recovery: "auth.badRecovery", too_many_tries: "auth.tooMany", signups_full: "auth.full",
      code_revoked: "auth.revoked", not_configured: "auth.closed", counter_unavailable: "err.counter",
    })[code] ?? "err.network";

  function render() {
    if (screen === "code") return renderCode();
    const email = input("auth-email", "email", typed.email, { autocomplete: "email", inputmode: "email", autocapitalize: "none", maxlength: "254" });
    email.addEventListener("input", () => { typed.email = email.value; });
    const secret = (id, autocomplete) => input(id, "password", "", { autocomplete, maxlength: "128" });

    if (screen === "login") {
      const password = secret("auth-password", "current-password");
      return form({
        title: "auth.login.title", lead: "auth.login.lead", submit: "auth.login.go",
        fields: [field(t("auth.email"), email), field(t("auth.password"), password)],
        links: [link("auth.forgot", "recover"), link("auth.toSignup", "signup")],
        onSubmit: async () => {
          const result = await authCall("login", { email: email.value, password: password.value });
          if (!result.ok) return failureKey(result.code);
          done(result.data);
        },
      });
    }

    if (screen === "recover") {
      const recovery = input("auth-recovery", "text", "", { autocomplete: "off", autocapitalize: "characters", maxlength: "40" });
      const password = secret("auth-password", "new-password");
      return form({
        title: "auth.recover.title", lead: "auth.recover.lead", submit: "auth.recover.go",
        fields: [field(t("auth.email"), email), field(t("auth.recoveryCode"), recovery), field(t("auth.newPassword"), password, t("auth.passwordHint"))],
        links: [link("auth.toLogin", "login")],
        onSubmit: async () => {
          const result = await authCall("recover", { email: email.value, recovery: recovery.value, password: password.value });
          if (!result.ok) return failureKey(result.code);
          issued = result.data;
          go("code");
        },
      });
    }

    const password = secret("auth-password", "new-password");
    const invite = input("auth-invite", "text", typed.invite, { autocomplete: "off", autocapitalize: "characters", maxlength: "60" });
    invite.addEventListener("input", () => { typed.invite = invite.value; });
    form({
      title: "auth.signup.title", lead: "auth.signup.lead", submit: "auth.signup.go",
      fields: [
        field(t("auth.email"), email),
        field(t("auth.password"), password, t("auth.passwordHint")),
        needInvite ? field(t("auth.invite"), invite, t("auth.inviteHint")) : "",
      ],
      links: [link("auth.toLogin", "login")],
      onSubmit: async () => {
        const result = await authCall("signup", { email: email.value, password: password.value, invite: invite.value });
        if (!result.ok) return failureKey(result.code);
        issued = result.data;
        go("code");
      },
    });
  }

  // The recovery code is shown once. The person must say they saved it before going on.
  function renderCode() {
    const saved = el("input", { attrs: { type: "checkbox", id: "auth-saved" } });
    const next = el("button", { className: "primary", text: t("auth.code.go"), attrs: { type: "button" } });
    next.disabled = true;
    saved.addEventListener("change", () => { next.disabled = !saved.checked; });
    next.addEventListener("click", () => done(issued));
    const copy = el("button", { className: "link", text: t("auth.code.copy"), attrs: { type: "button" } });
    copy.addEventListener("click", async () => {
      copy.textContent = (await copyText(issued.recovery)) ? t("auth.code.copied") : t("auth.code.copy");
    });
    container.hidden = false;
    container.replaceChildren(
      el("h2", { text: t("auth.code.title") }),
      el("p", { className: "lead", text: t("auth.code.lead") }),
      el("p", { className: "recovery-code", text: issued.recovery }),
      copy,
      el("label", { className: "check" }, saved, el("span", { text: t("auth.code.saved") })),
      next
    );
  }

  onLangChange(() => { if (!finished && !busy) render(); }); // the language picker works on this screen too
  render();
}
