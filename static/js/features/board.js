// static/js/features/board.js
/* Живой поиск по доступным карточкам и фактические счётчики видимых вакансий. */
(() => {
  const search = document.querySelector("[data-board-search]");
  function filterCards() {
    /* Фильтрует текст карточек без сетевого доступа к чужим вакансиям. */
    const query = search.value.trim().toLocaleLowerCase("ru");
    let total = 0;
    document.querySelectorAll("[data-column]").forEach(column => {
      let count = 0;
      column.querySelectorAll("[data-vacancy-card]").forEach(card => {
        card.hidden = !card.dataset.search.toLocaleLowerCase("ru").includes(query);
        if (!card.hidden) count += 1;
      });
      column.querySelector("[data-column-count]").textContent = count;
      total += count;
    });
    const result = document.querySelector("[data-search-result]");
    if (result) result.textContent = query ? `${total} ${{ one: "вакансия", few: "вакансии", many: "вакансий", other: "вакансий" }[new Intl.PluralRules("ru").select(total)]}` : "";
  }
  if (search) {
    search.addEventListener("input", filterCards);
    filterCards();
  }
})();
