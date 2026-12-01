// Browser sign-in shared by every PhaseEval page (api/user_session.py). The HttpOnly session
// cookie authenticates; this script never sees or sends a bearer token.
//
// PhaseEvalSession.boot({ mode, mount, onSignedIn, onSignedOut }):
//   mode "owner" (default) is the admin owner; "review" sends X-PhaseEval-Mode: review, which the
//   server maps to the configured owner-rater for blind review. The server decides both identities.
//   mount is an element that shows "<name> · Sign out", or the sign-in instructions.
//   onSignedOut(reason) must drop the page's loaded data; it runs on sign out in any tab, on
//   expiry, and when the server reports a different user than this page loaded with.
// PhaseEvalSession.fetch(url, init) is fetch with the cookie and the mode header. A 401 checks the
// session, and a signed-out answer runs onSignedOut, so no write continues after sign out.
"use strict";
(function () {
  const LEGACY_KEYS = ["axa.dashboard.token", "axa.owner_token", "axa.giwaxs_owner_token"];
  const NEXT_KEY = "phaseeval.signin.next";
  const SESSION = "/api/launcher/user-session";
  const LOGOUT = "/api/launcher/logout";
  const REVIEWER_SIGN_IN = "/api/launcher/reviewer-sign-in";
  let reviewerSignIn = false; // a reviewer-only launcher offers its reviewer an explicit Sign in after sign out
  let options = { mode: "owner", mount: null, onSignedIn: null, onSignedOut: null };
  let user = null; // the identity this page loaded with; a restart restores only this one
  let signedOut = false;
  let channel = null;
  try { channel = new BroadcastChannel("phaseeval.user-session"); } catch (e) {}

  function clearLegacy() {
    for (const key of LEGACY_KEYS) { try { sessionStorage.removeItem(key); } catch (e) {} }
  }
  function headersOf(init) {
    const headers = new Headers((init && init.headers) || {});
    headers.delete("Authorization"); // a stale bearer must never stand in for the cookie
    if (options.mode === "review") headers.set("X-PhaseEval-Mode", "review");
    return headers;
  }
  async function current() {
    const response = await window.fetch(SESSION, { cache: "no-store", credentials: "same-origin" });
    if (response.status === 401) {
      let body = null;
      try { body = await response.json(); } catch (e) {}
      return { user: null, reviewer: Boolean(body && body.sign_in === "reviewer") };
    }
    if (response.status === 404) return { user: null, unavailable: true }; // no launcher sign-in on this server
    if (!response.ok) throw new Error("Sign-in check failed: HTTP " + response.status);
    return response.json();
  }
  function render(reason) {
    const mount = options.mount;
    if (!mount) return;
    mount.textContent = "";
    if (user && !signedOut) {
      const name = document.createElement("span");
      name.className = "session-user";
      name.textContent = user.display_name;
      name.title = "Signed in as " + user.id;
      const out = document.createElement("button");
      out.type = "button"; out.className = "qbtn"; out.textContent = "Sign out";
      out.addEventListener("click", () => signOut());
      mount.append(name, " ", out);
      return;
    }
    const note = document.createElement("span");
    note.className = "session-note";
    note.textContent = reason === "unavailable"
      ? "This server has no browser sign-in. Open PhaseEval from its launcher on this computer."
      : reason === "other-user"
        ? "A different user signed in. Reload this page to continue as that user."
        : "Signed out. Open the PhaseEval launcher to sign in. This page will reopen.";
    mount.append(note);
    if (reviewerSignIn && reason !== "unavailable" && reason !== "other-user") {
      note.textContent = "Signed out.";
      const button = document.createElement("button");
      button.type = "button"; button.className = "qbtn"; button.textContent = "Sign in";
      button.addEventListener("click", () => reviewerSignInNow());
      mount.append(" ", button);
      return;
    }
    if (reason !== "unavailable" && reason !== "other-user") {
      rememberPage();
    }
  }
  // The launcher's sign-in tab lands here afterwards. user_session.safe_next refuses anything
  // but a local PhaseEval page, so only the path and query are kept.
  function rememberPage() {
    try { localStorage.setItem(NEXT_KEY, JSON.stringify({ path: location.pathname + location.search, at: Date.now() })); } catch (e) {}
  }
  function endSession(reason) {
    if (signedOut) return;
    signedOut = true;
    clearLegacy();
    render(reason);
    if (options.onSignedOut) options.onSignedOut(reason);
  }
  // The reviewer's own click only: a same-origin POST the server answers on a reviewer-only launcher.
  async function reviewerSignInNow() {
    let response;
    try { response = await window.fetch(REVIEWER_SIGN_IN, { method: "POST", cache: "no-store", credentials: "same-origin" }); } catch (e) { response = null; }
    if (!response || !response.ok) { if (options.mount) options.mount.append(" Sign in failed. Try again."); return false; }
    const body = await response.json();
    if (channel) channel.postMessage({ type: "login", user: body.user.id });
    location.reload();
    return true;
  }
  async function verify() {
    let answer;
    try { answer = await current(); } catch (e) { return true; } // a server restart in progress is not a sign out
    reviewerSignIn = Boolean(answer.reviewer);
    if (!answer.user) { endSession(answer.unavailable ? "unavailable" : "signed-out"); return false; }
    if (user && answer.user.id !== user.id) { endSession("other-user"); return false; }
    return true;
  }
  const signedOutError = () => Object.assign(new Error("Signed out. Sign in from the PhaseEval launcher."), { status: 401 });
  async function sessionFetch(input, init = {}) {
    if (signedOut) throw signedOutError();
    const response = await window.fetch(input, { ...init, headers: headersOf(init), credentials: "same-origin" });
    // A response that arrives after sign out is dropped, so the page never shows it.
    if (signedOut || (response.status === 401 && !(await verify()))) throw signedOutError();
    return response;
  }
  async function signOut() {
    try {
      const response = await window.fetch(LOGOUT, { method: "POST", cache: "no-store", credentials: "same-origin" });
      if (!response.ok) throw new Error("Sign out failed");
    } catch (e) {
      render();
      if (options.mount) options.mount.append(" Sign out failed. Try again.");
      return false;
    }
    if (channel) channel.postMessage({ type: "logout" });
    endSession("signed-out");
    offerSignIn();
    return true;
  }
  // After a sign out, ask the server which sign-in it offers, so a reviewer-only launcher shows Sign in.
  async function offerSignIn() {
    try { reviewerSignIn = Boolean((await current()).reviewer); } catch (e) { return; }
    if (reviewerSignIn && signedOut) render("signed-out");
  }
  async function boot(given = {}) {
    options = { ...options, ...given };
    clearLegacy();
    let answer;
    try { answer = await current(); } catch (e) { render("signed-out"); throw e; }
    reviewerSignIn = Boolean(answer.reviewer);
    if (!answer.user) { signedOut = true; render(answer.unavailable ? "unavailable" : "signed-out"); return null; }
    user = answer.user; signedOut = false;
    render();
    if (options.onSignedIn) options.onSignedIn(user);
    return user;
  }
  if (channel) {
    channel.onmessage = (event) => {
      const message = event.data || {};
      if (message.type === "logout") { endSession("signed-out"); offerSignIn(); }
      if (message.type !== "login") return;
      // A tab waiting for sign-in reloads into the new session; a signed-in tab of the same user
      // keeps its state, since the browser now sends the new cookie; another user ends this page.
      if (user && message.user !== user.id) endSession("other-user");
      else if (signedOut) location.reload();
    };
  }
  // Coming back to a tab re-checks the session, so a sign out or expiry shows before the next write.
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && user && !signedOut) verify(); });
  window.PhaseEvalSession = { boot, fetch: sessionFetch, signOut, verify, get user() { return signedOut ? null : user; } };
})();
