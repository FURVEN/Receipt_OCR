document.addEventListener("submit", (event) => {
  const form = event.target;
  if (
    !(form instanceof HTMLFormElement) ||
    !form.matches("[data-processing-form], [data-protected-action]")
  ) {
    return;
  }
  if (!form.checkValidity()) {
    return;
  }
  if (form.getAttribute("aria-busy") === "true") {
    event.preventDefault();
    return;
  }
  form.setAttribute("aria-busy", "true");
  const button = form.querySelector('button[type="submit"]');
  const status = form.querySelector(".processing-status");
  if (button instanceof HTMLButtonElement) {
    button.dataset.originalText = button.textContent || "";
    button.disabled = true;
    button.textContent = form.matches("[data-processing-form]") ? "분석 중…" : "처리 중…";
  }
  if (status) {
    status.textContent = form.matches("[data-processing-form]")
      ? "문서를 분석하고 있습니다. 창을 닫지 마세요."
      : "요청을 안전하게 처리하고 있습니다.";
  }
});

window.addEventListener("pageshow", () => {
  document
    .querySelectorAll("[data-processing-form], [data-protected-action]")
    .forEach((form) => {
      if (form.getAttribute("aria-busy") !== "true") {
        return;
      }
      form.removeAttribute("aria-busy");
      const button = form.querySelector('button[type="submit"]');
      const status = form.querySelector(".processing-status");
      if (
        button instanceof HTMLButtonElement &&
        Object.prototype.hasOwnProperty.call(button.dataset, "originalText")
      ) {
        button.disabled = false;
        button.textContent = button.dataset.originalText;
        delete button.dataset.originalText;
      }
      if (status) {
        status.textContent = "";
      }
    });
});
