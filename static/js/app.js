// static/js/app.js
/* Ограниченный опрос фоновых задач; формы пользователя не сбрасываются автоматической перезагрузкой. */
(() => {
  const states = { queued: "В очереди", running: "Выполняется", succeeded: "Завершено", failed: "Ошибка", cancelled: "Отменено" };
  const rows = [...document.querySelectorAll("[data-job-id]")].filter(row => ["queued", "running"].includes(row.dataset.jobStatus));
  let attempts = 0;
  async function pollJobs() {
    /* Обновляет только фактическое состояние авторизованных заданий. */
    attempts += 1;
    await Promise.all(rows.map(async row => {
      if (!["queued", "running"].includes(row.dataset.jobStatus)) return;
      try {
        const job = await window.atsAPI(`/api/v1/jobs/${row.dataset.jobId}/`);
        row.dataset.jobStatus = job.status;
        const state = row.querySelector("[data-job-state]");
        const error = row.querySelector("[data-job-error]");
        if (state) state.textContent = states[job.status] || job.status;
        if (error) error.textContent = job.error_code || "";
        if (!["queued", "running"].includes(job.status)) {
          const link = document.createElement("a");
          link.href = window.location.pathname + window.location.search;
          link.textContent = " Обновить карточку";
          (error || state || row).after(link);
        }
      } catch (error) {
        const target = row.querySelector("[data-job-error]");
        if (target) target.textContent = error.message;
      }
    }));
    if (attempts < 120 && rows.some(row => ["queued", "running"].includes(row.dataset.jobStatus))) window.setTimeout(pollJobs, 3000);
  }
  if (rows.length) window.setTimeout(pollJobs, 2000);
})();
