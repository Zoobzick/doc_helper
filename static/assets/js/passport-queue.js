function initPassportQueue(form, parseFilename, drop) {
  const byId = id => document.getElementById("queue-" + id);
  const start = byId("start");
  const stop = byId("stop"), retry = byId("retry"), clear = byId("clear");
  const pane = document.getElementById("passport-queue");
  const items = [];
  let active = null;
  let running = false;

  function size(bytes) {
    if (bytes < 1024) return bytes + " Б";
    const unit = bytes >= 1048576 ? "МБ" : "КБ";
    return (bytes / (unit === "МБ" ? 1048576 : 1024)).toLocaleString("ru", {maximumFractionDigits: 1}) + " " + unit;
  }

  function updateProgress(total) {
    const progress = byId("progress");
    const sent = items.reduce((sum, i) => sum + i.sent, 0);
    progress.max = total || 1;
    progress.value = sent;
    byId("bytes").textContent = "Передано " + size(sent) + " из " + size(total);
  }

  function summary() {
    const count = state => items.filter(i => i.state === state).length;
    const waiting = count("waiting"), errors = count("error"), invalid = count("invalid");
    const total = items.reduce((sum, i) => sum + (i.state === "invalid" ? 0 : i.file.size), 0);
    updateProgress(total);
    const stats = ["Обработано файлов " + (count("saved") + count("review")) + " из " + (items.length - invalid)];
    if (count("review")) stats.push("На проверку " + count("review"));
    if (errors) stats.push("Ошибок " + errors);
    if (invalid) stats.push("Пропущено " + invalid);
    if (count("cancelled")) stats.push("Отменено " + count("cancelled"));
    byId("stats").textContent = stats.join(" · ");
    byId("content").hidden = !items.length;
    start.hidden = !!active || !waiting;
    start.textContent = "Загрузить (" + waiting + ")";
    stop.hidden = !active || !running;
    retry.hidden = !!active || !errors;
    clear.disabled = drop.disabled = !!active;
  }

  function status(item, state, text) {
    item.state = state;
    const label = item.row.querySelector(":scope > span");
    label.textContent = text;
    const colors = {saved: "success", review: "warning-emphasis", error: "danger", invalid: "danger"};
    label.className = "small text-" + (colors[state] || "secondary");
    item.bar.hidden = state !== "sending";
    item.button.hidden = ["saved", "review", "processing"].includes(state);
    item.button.textContent = ({sending: "Отменить", error: "Повторить", cancelled: "Вернуть"})[state] || "Убрать";
    item.button.setAttribute("aria-label", item.button.textContent + " — " + item.file.name);
  }

  function enqueue(files) {
    if (active) return;
    for (const file of files) {
      const row = byId("row").content.firstElementChild.cloneNode(true);
      const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
      const item = {file, row, id, sent: 0, button: row.querySelector("button"), bar: row.querySelector("progress")};
      row.querySelector("strong").textContent = file.name;
      item.bar.setAttribute("aria-label", file.name);
      const parsed = parseFilename(file.name);
      const hint = /\.zip$/i.test(file.name) ? "Архив" : parsed && !parsed.needsReview ? "Имя разобрано" : "Проверьте реквизиты после загрузки";
      row.querySelector(".text-muted").textContent = size(file.size) + " · " + hint;
      if (!/\.(pdf|psd|xlsx|docx|zip)$/i.test(file.name)) status(item, "invalid", "Формат не поддерживается");
      else if (!file.size) status(item, "invalid", "Пустой файл");
      else if (items.some(i => i.file.name === file.name && i.file.size === file.size &&
            i.file.lastModified === file.lastModified)) status(item, "invalid", "Уже в списке");
      else status(item, "waiting", "В очереди");
      item.button.onclick = () => {
        if (item.state === "sending") return item.xhr.abort();
        if (item.state === "cancelled" || item.state === "error") {
          const repeat = item.state === "error";
          status(item, "waiting", "В очереди");
          if (repeat && !active) return send(item);
        } else {
          items.splice(items.indexOf(item), 1);
          row.remove();
        }
        summary();
      };
      items.push(item);
      byId("rows").append(row);
    }
    summary();
  }

  function next() {
    const item = items.find(i => i.state === "waiting" && (running !== "retry" || i.retry));
    if (running && item) return send(item);
    running = false;
    summary();
  }

  function archiveReport(item, result) {
    const stats = result.archive;
    const report = document.createElement("details");
    const title = document.createElement("summary");
    title.textContent = "Добавлено " + (stats.imported + stats.needs_review) +
      " · На проверку " + stats.needs_review + " · Пропущено " + stats.skipped + " · Ошибок " + stats.errors;
    report.append(title);
    report.className = "w-100 small text-break";
    const labels = {imported: "Сохранено", needs_review: "На проверку", skipped: "Пропущено", error: "Ошибка"};
    for (const entry of result.items) {
      const line = document.createElement("div");
      const name = document.createElement(entry.url ? "a" : "span");
      name.textContent = entry.name;
      if (entry.url) {
        name.href = entry.url;
        name.target = "_blank";
        name.rel = "noopener";
      }
      line.append(name, " — " + labels[entry.status]);
      report.append(line);
    }
    item.row.querySelector("details")?.remove();
    item.row.append(report);
    if (stats.errors) status(item, "error", "Ошибки импорта");
    else if (!stats.imported && !stats.needs_review) status(item, "invalid", "Нет подходящих документов");
    else if (stats.needs_review) status(item, "review", "Требует проверки");
    else status(item, "saved", "Архив обработан");
  }

  function send(item) {
    item.retry = false;
    active = item;
    item.bar.value = 0;
    status(item, "sending", "Отправка…");
    summary();
    const data = new FormData();
    data.append("file", item.file);
    data.append("upload_id", item.id);
    data.append("csrfmiddlewaretoken", form.elements.csrfmiddlewaretoken.value);
    const xhr = item.xhr = new XMLHttpRequest();
    xhr.open("POST", pane.dataset.url);
    xhr.responseType = "json";
    xhr.timeout = 300000;
    xhr.upload.onprogress = e => {
      if (!e.lengthComputable || item.state !== "sending") return;
      item.sent = Math.round(item.file.size * e.loaded / e.total);
      item.bar.value = Math.floor(100 * e.loaded / e.total);
      status(item, "sending", item.bar.value + "%");
      updateProgress(byId("progress").max);
    };
    xhr.upload.onload = () => {
      item.sent = item.file.size;
      status(item, "processing", "Сохранение…");
      summary();
    };
    xhr.onload = () => {
      const result = xhr.response;
      if (xhr.status === 200 && result?.archive) {
        archiveReport(item, result);
      } else if (xhr.status === 200 && result?.id) {
        item.sent = item.file.size;
        status(item, result.review ? "review" : "saved", result.review ? "Требует проверки" : "Сохранено");
        if (result.url) {
          const link = item.row.querySelector("a");
          link.href = result.url;
          link.hidden = false;
        }
      } else {
        const reason = {403: "Проверьте права доступа", 413: "Файл превышает лимит сервера"};
        status(item, "error", result?.error || reason[xhr.status] || "Сохранение не подтверждено");
      }
    };
    xhr.onerror = xhr.ontimeout = () => status(item, "error", "Нет ответа сервера");
    xhr.onabort = () => status(item, "cancelled", "Передача отменена");
    xhr.onloadend = () => {
      if (!["saved", "review"].includes(item.state)) item.sent = 0;
      item.xhr = active = null;
      next();
    };
    xhr.send(data);
  }

  start.onclick = () => { running = "all"; next(); };
  stop.onclick = () => {
    running = false;
    if (active?.state === "sending") active.xhr.abort();
    else summary();
  };
  retry.onclick = () => {
    for (const item of items) {
      item.retry = item.state === "error";
      if (item.retry) status(item, "waiting", "В очереди");
    }
    running = "retry";
    next();
  };
  clear.onclick = () => {
    items.length = 0;
    byId("rows").replaceChildren();
    summary();
  };
  window.addEventListener("beforeunload", e => {
    if (active) { e.preventDefault(); e.returnValue = ""; }
  });
  return {
    enqueue,
    clear: clear.onclick,
    hasPending: () => items.some(item => ["waiting", "error", "cancelled"].includes(item.state)),
  };
}
