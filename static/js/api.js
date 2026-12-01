// static/js/api.js
/* Общий клиент защищённого same-origin API; тексты ошибок не вставляются как HTML. */
window.atsAPI = async function atsAPI(path) {
  /* Получает авторизованный DTO и ограничивает запрос собственной origin. */
  if (!path.startsWith("/api/")) throw new Error("Недопустимый адрес API");
  const response = await fetch(path, { credentials: "same-origin", headers: { Accept: "application/json" } });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error?.message || "Не удалось получить данные");
  return result.data;
};
