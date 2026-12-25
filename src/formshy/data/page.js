"use strict";
const ui = (id) => document.getElementById(id);
const view = document.querySelector("main"), app = "app" in view.dataset;

function choose() {
  ui("file").onchange = async () => {
    const files = [...ui("file").files];
    if (!files.length) return;
    ui("wrong").textContent = await give(files, ui("file").dataset.hint);
    if (!ui("wrong").textContent) view.className = "view-done";
  };
}

// Hand over a file, or photos as one form. Says what went wrong, if anything
async function give(files, hint, more = {}) {
  const headers = { "X-File-Name": encodeURIComponent(files[0].name), ...more };
  let body = files[0];
  if (files.every((file) => file.type.startsWith("image/"))) {
    const photos = await Promise.all(files.map(jpeg));
    if (photos.some((photo) => !photo)) return "This picture can't be opened here. Save it as a JPEG and try again.";
    headers["X-Photos"] = photos.map((photo) => photo.size).join(",");
    body = new Blob(photos);
  } else if (files.length > 1) return "Choose one PDF, or only photos.";
  const answer = await fetch("/", { method: "POST", headers, body }).catch(() => null);
  return answer && answer.ok ? "" : "That file didn't work. " + hint;
}

async function jpeg(file) {
  const photo = await createImageBitmap(file).catch(() => null);
  if (!photo) return null;
  const scale = Math.min(1, 2400 / Math.max(photo.width, photo.height)), canvas = document.createElement("canvas");
  canvas.width = Math.round(photo.width * scale); canvas.height = Math.round(photo.height * scale);
  const pen = canvas.getContext("2d");
  pen.fillStyle = "#fff"; pen.fillRect(0, 0, canvas.width, canvas.height);
  pen.drawImage(photo, 0, 0, canvas.width, canvas.height);
  return new Promise((done) => canvas.toBlob(done, "image/jpeg", 0.9));
}

async function send(what) {
  const answer = await fetch("/", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(what),
  }).catch(() => null);
  return answer && answer.ok ? answer.json() : null;
}
const gone = app
  ? "Not saved. Something went wrong, so close Formshy and open it again."
  : "Not saved. This page has closed, so ask your assistant to open your forms again.";
const click = (id, what) => { ui(id).onclick = async () => { if (await send(what)) location.reload(); }; };

function home() {
  const drop = ui("drop"), wrong = ui("failed");
  const settings = () => send({ do: "settings", values: { language: ui("language").value, tool: ui("tool").value } });
  const take = async (files) => {
    const sheets = files.filter((file) => /\.xlsx$/i.test(file.name)), form = files.filter((file) => !sheets.includes(file));
    wrong.textContent = "";
    if (!form.length || sheets.length > 1) {
      wrong.textContent = sheets.length > 1 ? "Choose one Excel sheet." : "Choose the form too, together with the Excel sheet.";
      return;
    }
    await settings();
    wrong.textContent = await give(form, "Choose a PDF or photos, up to 50 MB.", sheets.length ? { "X-More": "yes" } : {});
    if (!wrong.textContent && sheets.length) wrong.textContent = await give(sheets, "Choose an .xlsx file up to 50 MB.");
    if (!wrong.textContent) location.reload();
  };
  ui("pdf").onchange = () => { if (ui("pdf").files.length) take([...ui("pdf").files]); };
  // Anywhere in the window, or a miss would open the PDF instead of the app
  window.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  window.ondragleave = (e) => { if (!e.relatedTarget) drop.classList.remove("over"); };
  window.ondrop = (e) => {
    e.preventDefault();
    drop.classList.remove("over");
    if (ui("tool").value) take([...e.dataTransfer.files]);
  };
  ui("language").onchange = settings;
  ui("tool").onchange = async () => { await settings(); location.reload(); };
  click("retry", { do: "again" });
  click("look", { do: "check" });
  click("mine", { do: "details" });
}

function busy() {
  const look = async () => {
    const answer = await send({ do: "status" });
    if (answer && answer.view !== "busy") { location.reload(); return; }
    if (answer) ui("time").textContent = Math.floor(answer.seconds / 60) + ":" + String(answer.seconds % 60).padStart(2, "0");
    setTimeout(look, 1000);
  };
  click("stop", { do: "stop" });
  look();
}

function history() {
  document.querySelectorAll("article button").forEach((button) => {
    button.onclick = async () => {
      const row = button.closest("article"), what = button.dataset.do;
      if (what === "delete" && !button.dataset.sure) {
        button.dataset.sure = "yes";
        button.textContent = "Really delete?";
        setTimeout(() => { delete button.dataset.sure; button.textContent = "Delete"; }, 4000);
        return;
      }
      const answer = await send({ do: what, id: row.dataset.id });
      if (!answer || answer.wrong) ui("oops").textContent = answer ? answer.wrong : gone;
      else if (what === "delete") row.remove();
      else location.reload();
    };
  });
}

function fill() {
  const work = JSON.parse(ui("fill").dataset.work), values = work.values, steps = [], problems = {};
  let now = 0, page = 0, changed = {}, timer = null, saving = Promise.resolve(true), anyway = false;
  let own = work.own || [], unclear = work.unclear || {};
  for (const field of work.fields) {
    if (field.heading || !steps.length) steps.push({ title: field.heading || "Start", fields: [] });
    steps.at(-1).fields.push(field);
  }
  const make = (tag, more = {}, ...inside) => {
    const made = Object.assign(document.createElement(tag), more);
    made.append(...inside);
    return made;
  };

  function save() {
    clearTimeout(timer);
    saving = saving.then(async () => {
      const sent = changed;
      if (!Object.keys(sent).length) return true;
      changed = {};
      const ok = await send({ do: "save", values: sent });
      if (!ok) changed = { ...sent, ...changed };
      else added(ok);
      ui("saved").textContent = ok ? "Saved" : gone;
      return !!ok;
    });
    return saving;
  }
  function set(id, value) {
    values[id] = changed[id] = value;
    delete problems[id];
    anyway = false;
    ui("saved").textContent = "Saving";
    clearTimeout(timer);
    timer = setTimeout(save, 500);
    paper();
  }

  // Totals come back from this computer after each answer
  function added({ totals = {}, unclear: why = {} }) {
    unclear = why;
    for (const [id, value] of Object.entries(totals)) if (!(id in changed)) {
      values[id] = value;
      const input = document.querySelector(`[data-total="${id}"]`);
      if (input) input.value = value;
    }
    document.querySelectorAll("[id^=sum-]").forEach((note) => note.tell());
    paper();
  }
  function sum(field, id) {
    const note = make("p", { className: "sum" }), again = make("button", { type: "button", className: "link", textContent: "Add it up for me" });
    again.onclick = async () => {
      if (!(await save())) return;
      const answer = await send({ do: "total", id });
      if (!answer) { ui("saved").textContent = gone; return; }
      own = own.filter((one) => one !== id);
      delete problems[id];
      added(answer);
    };
    note.tell = () => {
      note.className = unclear[id] && !own.includes(id) ? "bad" : "sum";
      if (own.includes(id)) note.replaceChildren("You typed this one yourself. ", again);
      else note.textContent = unclear[id] ? unclear[id][0].toUpperCase() + unclear[id].slice(1) + "." : "Added up for you: " + field.total;
    };
    note.tell();
    return note;
  }

  // The real form next to the questions
  function paper(box) {
    if (box) page = box.page;
    const [w, h] = work.pages[page - 1], sheet = ui("sheet");
    if (sheet.getAttribute("src") !== "/" + page) { sheet.src = "/" + page; sheet.width = w; sheet.height = h; }
    const before = document.querySelector(".spot.now"), id = box ? box.id : before && before.dataset.id;
    document.querySelectorAll(".spot").forEach((spot) => spot.remove());
    for (const field of work.fields) for (const { id: key, page: on, place: [x0, y0, x1, y1] } of field.boxes) {
      if (on !== page || !(values[key] || key === id)) continue;
      const tick = field.kind === "tick" || field.kind === "pick", tall = field.kind === "lines" ? 10 : Math.min(11, (y1 - y0) * 0.8);
      const spot = make("div", { className: key === id ? "spot now" : "spot", textContent: tick ? (values[key] ? "✕" : "") : values[key] || "" });
      spot.dataset.id = key;
      Object.assign(spot.style, { left: (100 * x0) / w + "%", top: (100 * y0) / h + "%", width: (100 * (x1 - x0)) / w + "%", height: (100 * (y1 - y0)) / h + "%", fontSize: (100 * tall) / w + "cqw" });
      ui("paper").append(spot);
    }
    const spot = box && document.querySelector(".spot.now"), side = document.querySelector("aside");
    if (spot && side.scrollHeight > side.clientHeight) side.scrollTo({ top: spot.offsetTop - side.clientHeight / 2 });
  }

  function question(field) {
    const box = field.boxes[0], show = () => paper(box);
    const bad = field.boxes.map((b) => problems[b.id]).find(Boolean), after = bad ? [make("p", { className: "bad", textContent: bad[0].toUpperCase() + bad.slice(1) + "." })] : [];
    if (field.kind === "tick" || field.kind === "pick") {
      const ticks = field.boxes.map((b) => {
        const input = make("input", { type: "checkbox", checked: !!values[b.id], onfocus: () => paper(b) });
        input.onchange = () => {
          for (const other of field.boxes) if (other !== b && values[other.id]) set(other.id, "");
          set(b.id, input.checked ? "yes" : "");
          if (field.kind === "pick") input.closest("fieldset").querySelectorAll("input").forEach((x) => { x.checked = x === input && input.checked; });
        };
        return make("label", { className: "tick" }, input, field.kind === "tick" ? field.ask : b.label);
      });
      return field.kind === "tick" ? make("div", {}, ...ticks, ...after) : make("fieldset", {}, make("legend", { textContent: field.ask }), ...ticks, ...after);
    }
    let input;
    if (field.kind === "choice") {
      input = make("select", {}, ...["", ...field.options.filter((x) => x.trim())].map((x) => make("option", { textContent: x })));
    } else input = make(field.kind === "lines" ? "textarea" : "input", { rows: 2, autocomplete: "off", spellcheck: false });
    input.value = values[box.id] || "";
    if (field.kind === "text" && work.mine.length) input.setAttribute("list", "mine");
    input.onfocus = show;
    input.oninput = () => set(box.id, input.value);
    if (!field.total) return make("div", {}, make("label", {}, field.ask, input), ...after);
    const note = sum(field, box.id);
    note.id = "sum-" + box.id;
    input.dataset.total = box.id;
    input.setAttribute("aria-describedby", note.id);
    input.oninput = () => { set(box.id, input.value); if (!own.includes(box.id)) own.push(box.id); note.tell(); };
    return make("div", {}, make("label", {}, field.ask, input), note, ...(unclear[box.id] ? [] : after));
  }

  function step(to) {
    now = to;
    const { title, fields } = steps[now];
    ui("step").textContent = title;
    ui("asks").replaceChildren(...fields.map(question));
    ui("steps").replaceChildren(...steps.map((one, index) => {
      const button = make("button", { type: "button", textContent: one.title, onclick: () => { save(); step(index); } });
      if (index === now) button.setAttribute("aria-current", "step");
      return make("li", {}, button);
    }));
    ui("before").hidden = now === 0;
    ui("next").textContent = now < steps.length - 1 ? "Next" : anyway ? "Continue anyway" : "Check and sign";
    paper(fields[0].boxes[0]);
  }
  const turn = (to) => { step(to); ui("step").focus({ preventScroll: true }); ui("steps").scrollIntoView({ block: "start" }); };

  ui("fill").append(make("datalist", { id: "mine" }, ...work.mine.map(([value, label]) => make("option", { value, label }))));
  ui("before").onclick = () => { save(); turn(now - 1); };
  ui("next").onclick = async () => {
    ui("trouble").textContent = "";
    if (now < steps.length - 1) { save(); turn(now + 1); return; }
    ui("next").disabled = true;
    const answer = (await save()) && (await send({ do: "finish", anyway }));
    ui("next").disabled = false;
    if (!answer) ui("trouble").textContent = gone;
    else if (answer.wrong) ui("trouble").textContent = answer.wrong;
    else if (answer.problems) {
      Object.assign(problems, answer.problems);
      anyway = true;
      const first = steps.findIndex((one) => one.fields.some((f) => f.boxes.some((b) => problems[b.id])));
      turn(Math.max(first, 0));
      document.querySelector(".bad")?.scrollIntoView({ block: "center" });
      ui("trouble").textContent = "Some answers need a look. They're marked with !";
    } else location.reload();
  };
  ui("all").onclick = async () => { if ((await save()) && (await send({ do: "history" }))) location.reload(); };
  window.addEventListener("pagehide", save);
  step(0);
}

function sign() {
  const pad = ui("pad"), pen = pad.getContext("2d", { willReadFrequently: true });
  const sheets = [...document.querySelectorAll("figure")];
  let ink = JSON.parse(ui("sign").dataset.ink), look = "", marks = [];

  // Drawing
  let last = null;
  const at = (e) => {
    const box = pad.getBoundingClientRect();
    return [((e.clientX - box.left) * pad.width) / box.width, ((e.clientY - box.top) * pad.height) / box.height];
  };
  const line = (from, to) => {
    pen.lineWidth = 5; pen.lineCap = pen.lineJoin = "round";
    pen.beginPath(); pen.moveTo(...from); pen.lineTo(...to); pen.stroke();
    ui("keep").disabled = false;
  };
  pad.onpointerdown = (e) => { pad.setPointerCapture(e.pointerId); last = at(e); line(last, last); };
  pad.onpointermove = (e) => {
    if (!last) return;
    const all = e.getCoalescedEvents ? e.getCoalescedEvents() : [];
    for (const step of all.length ? all : [e]) { const next = at(step); line(last, next); last = next; }
  };
  pad.onpointerup = pad.onpointercancel = () => { last = null; };
  const clear = () => { pen.clearRect(0, 0, pad.width, pad.height); ui("keep").disabled = true; ui("photo").value = ""; };
  ui("clear").onclick = clear;

  ui("photo").onchange = async () => {
    const file = ui("photo").files[0];
    const photo = file && (await createImageBitmap(file).catch(() => null));
    clear();
    if (!photo) return;
    const fit = Math.min(pad.width / photo.width, pad.height / photo.height);
    const [w, h] = [photo.width * fit, photo.height * fit];
    pen.drawImage(photo, (pad.width - w) / 2, (pad.height - h) / 2, w, h);
    // Paper is most of the photo, so whatever is much darker than most of it is ink.
    const image = pen.getImageData(0, 0, pad.width, pad.height), dots = image.data, light = [];
    for (let i = 0; i < dots.length; i += 4) if (dots[i + 3]) light.push((dots[i] + dots[i + 1] + dots[i + 2]) / 3);
    const paper = light.sort((a, b) => a - b)[Math.floor(light.length * 0.7)];
    for (let i = 0; i < dots.length; i += 4) {
      const dark = (0.72 * paper - (dots[i] + dots[i + 1] + dots[i + 2]) / 3) / (0.3 * paper);
      dots[i + 3] = dots[i + 3] ? 255 * Math.min(1, Math.max(0, dark)) : 0;
      dots[i] = dots[i + 1] = dots[i + 2] = 0;
    }
    pen.putImageData(image, 0, 0);
    ui("keep").disabled = false;
  };

  function cut() {
    const { data, width, height } = pen.getImageData(0, 0, pad.width, pad.height);
    let [x0, y0, x1, y1] = [width, height, -1, -1];
    for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) if (data[(y * width + x) * 4 + 3] > 40) {
      x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y);
    }
    if (x1 < 0) return null;
    let dots = "";
    for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) dots += String.fromCharCode(data[(y * width + x) * 4 + 3]);
    return { width: x1 - x0 + 1, height: y1 - y0 + 1, dots: btoa(dots) };
  }
  ui("keep").onclick = () => { ink = cut(); if (ink) place(); };
  ui("again").onclick = () => { ink = null; clear(); step(); };

  // Placing
  const step = () => { ui("draw").hidden = !!ink; ui("place").hidden = !ink; };
  const size = () => Number(ui("size").value);
  const wide = (width, height) => Math.min(width, (height * ink.width) / ink.height);

  function place() {
    const small = document.createElement("canvas");
    small.width = ink.width; small.height = ink.height;
    const image = new ImageData(ink.width, ink.height), dots = atob(ink.dots);
    for (let i = 0; i < dots.length; i++) image.data[i * 4 + 3] = dots.charCodeAt(i);
    small.getContext("2d").putImageData(image, 0, 0);
    look = small.toDataURL();
    if (!marks.length)
      marks = JSON.parse(ui("sign").dataset.places).map((p) => ({ page: p.page, x: p.x, y: p.y, width: wide(p.width, p.height), text: "" }));
    step(); draw();
    const first = sheets[Number(ui("sign").dataset.first) - 1], here = first.querySelector(".mark");
    (here || first).scrollIntoView({ block: here ? "center" : "start" });
  }

  function draw() {
    document.querySelectorAll(".mark").forEach((mark) => mark.remove());
    marks.forEach((mark, index) => {
      const sheet = sheets[mark.page - 1], w = Number(sheet.dataset.width), h = Number(sheet.dataset.height);
      const shown = document.createElement("button");
      shown.type = "button"; shown.className = "mark";
      shown.title = "Take this off"; shown.ariaLabel = "Take off the " + (mark.text ? "date" : "signature");
      shown.style.left = (100 * mark.x) / w + "%";
      shown.style.bottom = 100 - (100 * mark.y) / h + "%";
      if (mark.text) { shown.textContent = mark.text; shown.style.fontSize = 1100 / w + "cqw"; }
      else {
        shown.style.width = (100 * mark.width * size()) / w + "%";
        const image = document.createElement("img"); image.src = look; image.alt = ""; shown.append(image);
      }
      shown.onclick = (e) => { e.stopPropagation(); marks.splice(index, 1); draw(); };
      sheet.append(shown);
    });
    ui("yes").disabled = !marks.some((mark) => !mark.text);
  }

  sheets.forEach((sheet, index) => {
    sheet.onclick = (e) => {
      const box = sheet.getBoundingClientRect(), w = Number(sheet.dataset.width);
      const x = ((e.clientX - box.left) / box.width) * w, y = ((e.clientY - box.top) / box.height) * Number(sheet.dataset.height);
      const text = ui("date").checked ? ui("today").value.trim() : "";
      if (ui("date").checked && !text) return;
      const width = text ? 0 : wide(170, 36), tall = text ? 8 : (width * size() * ink.height) / ink.width;
      marks.push({ page: index + 1, x: text ? x : x - (width * size()) / 2, y: y + tall / 2, width, text });
      draw();
    };
  });
  ui("size").oninput = draw;
  ui("today").value = new Date().toLocaleDateString();
  ui("today").onfocus = () => { ui("date").checked = true; };
  ui("tools").onsubmit = () => {
    ui("ink").value = JSON.stringify(ink);
    ui("marks").value = JSON.stringify(marks.map((mark) => ({ ...mark, width: mark.width * size() })));
  };
  if (ink) place(); else step();
}

function everything() {
  const say = (text) => { ui("packs").textContent = text; }, wait = "This takes a few seconds.";
  ui("pack").onclick = async () => {
    say(wait);
    const answer = await send({ do: "backup", values: { password: ui("lock").value } });
    if (answer && answer.made) ui("lock").value = "";
    say(answer ? answer.wrong || answer.made : gone);
  };
  ui("unpack").onclick = async () => {
    const file = ui("packed").files[0];
    if (!file || !ui("key").value) { say("Choose the backup and type its password."); return; }
    say(wait);
    const headers = { "X-Password": encodeURIComponent(ui("key").value) };
    const sent = await fetch("/", { method: "POST", headers, body: file }).catch(() => null);
    const answer = sent && sent.ok ? await sent.json() : { wrong: gone };
    // The page still has the old details, and saving those would undo it
    if (answer.wrong) say(answer.wrong); else location.reload();
  };
}

click("back", { do: "history" });
click("newer", { do: "newer" });
// Safari and the Mac app show today in a date that nobody has filled in
document.querySelectorAll("input[type=date]").forEach((input) => {
  const tell = () => input.classList.toggle("empty", !input.value);
  input.addEventListener("input", tell);
  tell();
});
if (view.className === "view-home") { home(); history(); }
if (view.className === "view-form") everything();
if (view.className === "view-busy") busy();
if (view.className === "view-pick") choose();
if (view.className === "view-sign") sign();
if (view.className === "view-fill") fill();
if (view.className === "view-history") history();
