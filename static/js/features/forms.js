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
      form.querySelector("[data-profile-preview]").textContent = position.selectedOptions[0]?.dataset.profile || "Для новой должности HR заполнит профиль вакансии.";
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
})();
