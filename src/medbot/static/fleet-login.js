(() => {
  "use strict";
  const byId = (id) => document.getElementById(id);
  const passwordForm = byId("password-form");
  const codeForm = byId("code-form");
  const notice = byId("login-state");
  let stage = "password";
  let ready = false;
  let busy = false;

  function message(text, error = false) {
    notice.dataset.error = String(error);
    notice.textContent = text;
  }

  function render() {
    const verifying = stage === "code";
    passwordForm.hidden = verifying;
    codeForm.hidden = !verifying;
    passwordForm.elements[0].disabled = !ready || busy || verifying;
    codeForm.elements[0].disabled = !ready || busy || !verifying;
    (verifying ? codeForm : passwordForm).setAttribute("aria-busy", String(busy));
    byId("step-password").removeAttribute("aria-current");
    byId("step-code").removeAttribute("aria-current");
    byId(verifying ? "step-code" : "step-password").setAttribute("aria-current", "step");
    byId("login-title").textContent = verifying ? "Verify your sign-in" : "Medic sign in";
    byId("login-hint").textContent = verifying
      ? "Use the six-digit code for this sign-in."
      : "Use your enrolled medic account to access the fleet.";
  }

  async function status() {
    const res = await fetch("/api/auth/status", { cache: "no-store", credentials: "same-origin" });
    if (!res.ok) throw new Error("Unavailable");
    const data = await res.json();
    if (data.authenticated) {
      window.location.replace("/");
      return;
    }
    ready = data.configured;
    stage = data.login_pending ? "code" : "password";
    render();
    if (!ready) message("Sign-in is unavailable. Ask the fleet administrator to configure the medic account and SMS provider.", true);
  }

  async function submit(event) {
    event.preventDefault();
    if (busy || !ready) return;
    const verifying = stage === "code";
    const field = byId(verifying ? "code" : "password");
    const payload = verifying
      ? { code: field.value }
      : { username: byId("username").value, password: field.value };
    busy = true;
    render();
    message(verifying ? "Verifying the code…" : "Requesting your verification code…");
    try {
      const res = await fetch(verifying ? "/api/auth/login/verify" : "/api/auth/login", {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      field.value = "";
      if (res.ok) {
        if (verifying) {
          message("Signed in. Opening the fleet console…");
          window.location.replace("/");
          return;
        }
        stage = "code";
        message("");
      } else if (res.status === 429) {
        message("Too many attempts. Wait before trying again.", true);
      } else if (res.status === 409 && !verifying) {
        await status();
        message("A verification is already in progress. Use the browser that requested the code or wait for it to expire.", true);
      } else if ([400, 401, 403, 422].includes(res.status)) {
        if (verifying) await status();
        message(verifying
          ? (stage === "code" ? "Code incorrect. Check the code and try again." : "Verification ended. Sign in again.")
          : "Unable to sign in. Check your username and password.", true);
      } else if (res.status === 503) {
        const problem = await res.json().catch(() => ({}));
        message(typeof problem.detail === "string" ? problem.detail : "Verification service unavailable.", true);
      } else {
        message("Verification is unavailable. Try again in a moment.", true);
      }
    } catch {
      message("The console could not be reached. Check your connection and try again.", true);
    } finally {
      busy = false;
      render();
      if (ready) byId(stage === "code" ? "code" : "password").focus();
    }
  }

  passwordForm.addEventListener("submit", submit);
  codeForm.addEventListener("submit", submit);
  status().catch(() => {
    ready = false;
    render();
    message("Sign-in status is unavailable. Check your connection and reload the page.", true);
  });
})();
