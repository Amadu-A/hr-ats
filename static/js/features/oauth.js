// static/js/features/oauth.js
/* Отправляем форму внутри ATS, затем отдельно открываем страницу провайдера. */
(() => {
  for (const form of document.querySelectorAll("form[data-oauth-endpoint]")) {
    const button = form.querySelector("button");
    const notice = form.querySelector('[role="alert"]');
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (button.disabled) return;
      button.disabled = true;
      notice.hidden = true;
      try {
        const response = await fetch(form.action, {
          method: "POST",
          mode: "same-origin",
          credentials: "same-origin",
          redirect: "error",
          headers: { Accept: "application/json" },
          body: new FormData(form),
        });
        const result = await response.json();
        if (!response.ok) {
          notice.textContent = result.error?.message || "Проверьте настройки интеграции.";
          notice.hidden = false;
          return;
        }
        const target = new URL(result.data.authorization_url);
        if (target.origin + target.pathname !== form.dataset.oauthEndpoint ||
            target.username || target.password || target.hash || !target.searchParams.get("state")) {
          notice.textContent = "Недопустимый адрес авторизации. Обновите страницу.";
          notice.hidden = false;
          return;
        }
        window.location.assign(target.href);
      } catch {
        notice.textContent = "Не удалось начать авторизацию. Обновите страницу и повторите попытку.";
        notice.hidden = false;
      } finally {
        button.disabled = false;
      }
    });
  }
})();
