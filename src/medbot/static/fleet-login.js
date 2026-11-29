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
    byId("login-title").textContent = verifying ? "Enter the code" : "Medic sign in";
    byId("login-hint").textContent = verifying ? "Six digits, sent by SMS to the enrolled phone." : "";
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
    if (!ready) message("Sign-in is not set up on this station: the medic account or the SMS provider is missing.", true);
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
    message(verifying ? "Checking the code…" : "Sending the code…");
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
          message("Signed in.");
          window.location.replace("/");
          return;
        }
        stage = "code";
        message("");
      } else if (res.status === 429) {
        message("Too many attempts. Wait, then try again.", true);
      } else if (res.status === 409 && !verifying) {
        await status();
        message("A code is already out. Use the browser that asked for it, or wait until it expires.", true);
      } else if ([400, 401, 403, 422].includes(res.status)) {
        if (verifying) await status();
        message(verifying
          ? (stage === "code" ? "Wrong code. Try again." : "The code expired. Sign in again.")
          : "Wrong username or password.", true);
      } else if (res.status === 503) {
        const problem = await res.json().catch(() => ({}));
        message(typeof problem.detail === "string" ? problem.detail : "The SMS service does not answer. Try again.", true);
      } else {
        message("The server refused. Try again in a moment.", true);
      }
    } catch {
      message("No answer from the server. Check the connection and try again.", true);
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
    message("No answer from the server. Check the connection and reload the page.", true);
  });
})();
