// static/js/features/forms.js
/* Каскадные поля, проверка AI-предложений и редактор порядка маршрута без inline handlers. */
(() => {
  const form = document.querySelector("[data-vacancy-form]");
  if (form) {
    const unit = form.querySelector('[name="unit_id"]');
    const position = form.querySelector("[data-position-select]");
    function updatePosition() {
      /* Предлагает только должности выбранного подразделения; backend повторяет проверку. */
      [...position.options].forEach(option => {
        if (!option.value) return;
        option.hidden = option.dataset.unit !== unit.value;
        option.disabled = option.hidden;
      });
      if (position.selectedOptions[0]?.disabled) position.value = "";
      form.querySelector('[name="title"]').required = !position.value;
      form.querySelectorAll("[data-preview]").forEach(row => {
        row.textContent = position.selectedOptions[0]?.dataset[row.dataset.preview] || "Не заполнено";
      });
    }
    unit.addEventListener("change", updatePosition);
    position.addEventListener("change", updatePosition);
    form.querySelector("[data-customer-select]").addEventListener("change", event => {
      /* Показывает должность выбранного заказчика из того же локального справочника. */
      const id = event.target.selectedOptions[0]?.dataset.position;
      const option = [...position.options].find(item => item.value === id);
      form.querySelector("[data-customer-position]").textContent = option ? `Должность заказчика: ${option.textContent}` : "Должность не указана";
    });
    updatePosition();
    form.querySelector("[data-customer-select]").dispatchEvent(new Event("change"));
  }
  document.querySelectorAll("[data-route-editor]").forEach(editor => {
    editor.addEventListener("click", event => {
      /* Переставляет реальные form controls; идентификаторы исполнителей не меняются. */
      const button = event.target.closest("button");
      if (!button) return;
      const rows = editor.querySelector("[data-route-rows]");
      if (button.hasAttribute("data-route-add")) rows.append(editor.querySelector("template").content.cloneNode(true));
      const row = button.closest("[data-route-row]");
      if (!row) return;
      if (button.hasAttribute("data-route-remove")) row.remove();
      if (button.hasAttribute("data-route-up") && row.previousElementSibling) rows.insertBefore(row, row.previousElementSibling);
      if (button.hasAttribute("data-route-down") && row.nextElementSibling) rows.insertBefore(row.nextElementSibling, row);
    });
  });
  document.querySelectorAll("[data-ai-target]").forEach(button => {
    button.addEventListener("click", () => {
      /* Принятие заполняет форму; сохранение и подтверждение выполняет HR отдельным действием. */
      const input = document.getElementById(button.dataset.aiTarget);
      if (input) { input.value = button.dataset.aiValue; input.focus(); }
    });
  });
  const salaryRows = [...document.querySelectorAll("[data-salary-row]")];
  if (salaryRows.length) {
    const category = document.querySelector('[name="category"]');
    const mode = document.querySelector('[name="work_mode"]');
    function fillSalary() {
      /* Подставляет строковые Decimal-значения матрицы при явном выборе категории или формата. */
      const row = salaryRows.find(item => item.dataset.category === category.value);
      if (!row) return;
      const prefix = mode.value === "remote" ? "remote" : "onsite";
      document.querySelector('[name="salary_probation"]').value = row.dataset[prefix + "Probation"] || "";
      document.querySelector('[name="salary_after"]').value = row.dataset[prefix + "After"] || "";
    }
    category?.addEventListener("change", fillSalary);
    mode?.addEventListener("change", fillSalary);
  }
  document.querySelectorAll("[data-item-group]").forEach(group => {
    group.addEventListener("click", event => {
      if (event.target.closest("[data-add-item]")) {
        const item = group.querySelector("template").content.cloneNode(true);
        const input = item.querySelector("input");
        group.insertBefore(item, group.querySelector("template"));
        input.focus();
      }
      event.target.closest("[data-remove-item]")?.parentElement.remove();
    });
  });
  document.querySelectorAll(".dropzone").forEach(zone => {
    const input = zone.querySelector('input[type="file"]');
    zone.addEventListener("dragover", event => event.preventDefault());
    zone.addEventListener("drop", event => {
      event.preventDefault();
      if (event.dataTransfer.files.length === 1) {
        input.files = event.dataTransfer.files;
        input.dispatchEvent(new Event("change"));
      }
    });
    input.addEventListener("change", () => {
      const invalid = input.hasAttribute("data-recording") && input.files.length &&
        !/\.(mp3|wav|m4a|mp4|webm|ogg)$/i.test(input.files[0].name);
      const message = invalid ? "Для этой формы выберите аудио или видео." : "";
      input.setCustomValidity(message);
      const error = zone.querySelector("[data-file-error]");
      if (error) error.textContent = message;
    });
  });
  const toggle = document.querySelector("[data-toggle-hints]");
  if (toggle) {
    function showHints(enabled) {
      toggle.setAttribute("aria-pressed", String(enabled));
      toggle.textContent = enabled ? "ⓘ Подсказки вкл" : "ⓘ Подсказки выкл";
      document.querySelectorAll("[data-hint]").forEach(hint => { hint.hidden = !enabled; });
    }
    let enabled = true;
    try { enabled = localStorage.getItem("ats-hints") !== "off"; } catch { /* Настройка действует до перехода. */ }
    showHints(enabled);
    toggle.addEventListener("click", () => {
      enabled = !enabled;
      showHints(enabled);
      try { localStorage.setItem("ats-hints", enabled ? "on" : "off"); } catch { /* Доступ к storage ограничен браузером. */ }
    });
  }
})();
