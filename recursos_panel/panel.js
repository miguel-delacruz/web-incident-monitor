document.querySelectorAll('form[data-action]').forEach(form => {
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const button = form.querySelector('button');
    const status = form.querySelector('[role="status"]');
    button.disabled = true;
    status.textContent = 'En curso…';
    try {
      const fields = Object.fromEntries(new FormData(form));
      const response = await fetch(form.action, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(fields)
      });
      const result = await response.json();
      if (!response.ok) {
        status.textContent = typeof result.detail === 'string' ? result.detail : 'Revisa los campos del formulario.';
        return;
      }
      if (result.location) window.location.assign(result.location);
      else if (form.hasAttribute('data-stay')) status.textContent = result.message;
      else window.location.reload();
    } catch {
      status.textContent = 'No se pudo completar la acción en el panel local.';
    } finally {
      button.disabled = false;
    }
  });
});

if (document.body.hasAttribute('data-refresh')) {
  setInterval(() => {
    if (!document.hidden && !document.activeElement?.closest('a, button')) window.location.reload();
  }, 30_000);
}
