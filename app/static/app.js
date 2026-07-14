document.addEventListener("submit", (event) => {
  const form = event.target;
  if (!(form instanceof HTMLFormElement) || !form.matches("[data-processing-form]")) {
    return;
  }
  if (!form.checkValidity()) {
    return;
  }
  form.setAttribute("aria-busy", "true");
  const button = form.querySelector('button[type="submit"]');
  const status = form.querySelector(".processing-status");
  if (button instanceof HTMLButtonElement) {
    button.disabled = true;
    button.textContent = "분석 중…";
  }
  if (status) {
    status.textContent = "문서를 분석하고 있습니다. 창을 닫지 마세요.";
  }
});
