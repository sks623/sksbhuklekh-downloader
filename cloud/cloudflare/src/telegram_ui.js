function escapeHtml(text) {
  return text.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
}

export function formatCard(text) {
  const [title, ...lines] = text.split('\n');
  const heading = `<b>${escapeHtml(title)}</b>`;
  return lines.length ? `${heading}\n\n${escapeHtml(lines.join('\n').replace(/^\n+/, ''))}` : heading;
}

export function jobButton(action, label, id, generation) {
  const styles = {
    stop: 'danger', force: 'danger', resume: 'success', files: 'success',
    restart: 'primary', retry: 'primary', new: 'primary',
  };
  const token = action === 'force' ? `${id}:${generation}` : id;
  return { text: label, callback_data: `job:${action}:${token}`, style: styles[action] };
}
