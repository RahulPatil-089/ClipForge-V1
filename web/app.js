"use strict";
const $ = (id) => document.getElementById(id);
const api = "/api/projects";
const state = {source: "local", file: null, active: null, submitting: false, cards: new Map()};
const fonts = ["Arial", "Impact", "Segoe UI", "Verdana", "Tahoma"];
const defaults = {mode:"auto", model:"tiny", length:30, count:3, resolution:720,
  reframe:true, captions:true, font:"Arial", position:"bottom", color:"#FFFFFF", accent:"#C5FF51"};

function node(tag, text, cls) {
  const element = document.createElement(tag);
  if (text != null) element.textContent = text;
  if (cls) element.className = cls;
  return element;
}
function button(text, callback) {
  const control = node("button", text);
  control.type = "button";
  control.addEventListener("click", callback);
  return control;
}
function configFields(parent, values, edit = false) {
  function field(where, title, key, choices, type = "number", min, max) {
    const label = node("label", title, type === "checkbox" ? "check" : "");
    const control = node(choices ? "select" : "input");
    control.name = key;
    if (choices) {
      for (const [value, text] of choices) {
        const option = node("option", text);
        option.value = value;
        control.append(option);
      }
      control.value = values[key];
    } else {
      control.type = type;
      if (type === "checkbox") {
        control.checked = values[key];
        label.prepend(control);
        where.append(label);
        return;
      }
      control.value = values[key];
      if (type === "number") {
        control.min = min;
        control.max = max;
        control.required = true;
      }
    }
    label.append(control);
    where.append(label);
  }
  parent.replaceChildren();
  if (!edit) {
    field(parent, "Detection", "mode", [["auto","Automatic"],["speech","Transcript"],["audio","Audio energy"]]);
    field(parent, "Clip length (sec)", "length", null, "number", 5, 120);
    field(parent, "Max clips", "count", null, "number", 1, 12);
  }
  field(parent, "Export resolution", "resolution", [480,720,1080].map((v) => [v, v + "p"]));
  const details = node("details");
  details.append(node("summary", edit ? "Framing and subtitle style" : "Model, framing, and subtitles"));
  const advanced = node("div", null, "settings");
  details.append(advanced);
  parent.append(details);
  if (!edit) field(advanced, "Whisper model", "model", [["tiny","Tiny · faster"],["base","Base · more accurate"]]);
  field(advanced, "Font", "font", fonts.map((v) => [v,v]));
  field(advanced, "Position", "position", [["bottom","Bottom"],["middle","Middle"],["top","Top"]]);
  field(advanced, "Text color", "color", null, "color");
  field(advanced, "Active word", "accent", null, "color");
  field(advanced, "Animate subtitles", "captions", null, "checkbox");
  field(advanced, "Track faces", "reframe", null, "checkbox");
}
function readSettings(container) {
  return Object.fromEntries([...container.querySelectorAll("input,select")].map((item) => [
    item.name, item.type === "checkbox" ? item.checked :
      ["count","length","resolution"].includes(item.name) ? Number(item.value) : item.value
  ]));
}
async function request(path, method = "GET", body) {
  const options = {method, headers: {"X-ClipForge": "1"}};
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}
function notice(text, error = false) {
  $("notice").textContent = text;
  $("notice").classList.toggle("error", error);
}
function formatSize(size) {
  if (size < 1024) return size + " B";
  const units = ["KB","MB","GB","TB"];
  let index = 0;
  size /= 1024;
  while (size >= 1024 && index < units.length - 1) { size /= 1024; index++; }
  return size.toFixed(size >= 10 ? 0 : 1) + " " + units[index];
}
function showStorage(s) {
  $("storage-used").textContent = formatSize(s.uploads + s.outputs + s.temp) + " used";
  $("storage-details").textContent = "Sources " + formatSize(s.uploads) + " · Clips " + formatSize(s.outputs) + " · Temp " + formatSize(s.temp);
  $("space-free").textContent = formatSize(s.free) + " free on E:";
}
function updateControls() {
  $("generate").disabled = state.submitting || Boolean(state.active);
  $("clean").disabled = Boolean(state.active) || state.submitting;
}
function selectFile(file) {
  state.file = file || null;
  $("file-label").textContent = state.file?.name || "Drop a video here";
}
function upload(file, config) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/upload");
    xhr.responseType = "json";
    xhr.setRequestHeader("X-ClipForge", "1");
    xhr.setRequestHeader("X-ClipForge-Filename", encodeURIComponent(file.name));
    xhr.setRequestHeader("X-ClipForge-Settings", encodeURIComponent(JSON.stringify(config)));
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) $("import-note").textContent = "Uploading " + Math.floor(100 * event.loaded/event.total) + "%";
    };
    xhr.onload = () => xhr.status === 202 ? resolve(xhr.response) : reject(new Error(xhr.response?.error || "Upload failed."));
    xhr.onerror = () => reject(new Error("The upload connection closed."));
    xhr.send(file);
  });
}
async function action(path, method, message) {
  try { await request(path, method); notice(message); await refresh(); }
  catch (error) { notice(error.message, true); }
}
async function copy(text, label) {
  try { await navigator.clipboard.writeText(text); notice(label + " copied."); }
  catch (error) { notice("Clipboard access failed. Select and copy the text directly.", true); }
}
function openTrim(job, clip) {
  state.editPath = api + "/" + job.id + "/clips/" + clip.id + "/trim";
  const form = $("trim-form");
  const start = form.elements.namedItem("start");
  const end = form.elements.namedItem("end");
  start.value = clip.start;
  end.value = clip.end;
  start.max = end.max = job.duration;
  $("trim-info").textContent = "Source duration " + job.duration.toFixed(2) + " seconds";
  $("trim-error").textContent = "";
  configFields($("trim-settings"), clip.settings, true);
  $("trim-dialog").showModal();
}
function clipCard(job, clip) {
  const path = api + "/" + job.id + "/clips/" + clip.id;
  const card = node("article", null, "clip");
  const player = node("video");
  player.src = path + "/media?v=" + clip.revision;
  player.controls = true;
  player.preload = "metadata";
  player.playsInline = true;
  player.setAttribute("aria-label", clip.title);
  const body = node("div", null, "clip-body");
  body.append(node("h4", clip.title), node("small", clip.start + "–" + clip.end + " s · " + clip.settings.resolution + "p"),
    node("small", "Engagement estimate " + clip.score + "/100 · heuristic", "score"),
    node("p", clip.description));
  if (clip.hashtags) body.append(node("p", clip.hashtags));
  const copies = node("div", null, "copy-row");
  copies.append(button("Copy title", () => copy(clip.title, "Title")),
    button("Copy description", () => copy(clip.description, "Description")));
  if (clip.hashtags) copies.append(button("Copy hashtags", () => copy(clip.hashtags, "Hashtags")));
  const actions = node("div", null, "clip-actions");
  const download = node("a", "Download MP4", "button");
  download.href = path + "/download";
  download.download = "";
  const trim = button("Trim", () => openTrim(job, clip));
  trim.disabled = !job.source;
  const remove = button("Delete clip", () => {
    if (confirm("Delete this exported clip?")) action(path, "DELETE", "Clip deleted.");
  });
  actions.append(download, trim, remove);
  body.append(copies, actions);
  card.append(player, body);
  return {card, trim, remove, revision: clip.revision};
}
function updateProject(job, busy) {
  let view = state.cards.get(job.id);
  const path = api + "/" + job.id;
  if (!view) {
    const project = node("article", null, "project");
    const head = node("div", null, "project-head");
    const label = node("div");
    const status = node("p", null, "project-info");
    label.append(node("h3", job.name), status);
    const buttons = node("div", null, "project-actions");
    const cancel = button("Cancel", () => action(path + "/cancel", "POST", "Cancelling project."));
    const removeSource = button("Delete source", () => {
      if (confirm("Delete the imported video? Existing clips will remain available.")) action(path + "/source", "DELETE", "Source deleted.");
    });
    const remove = button("Delete project", () => {
      if (confirm("Delete this project, the source video, and its clips?")) action(path, "DELETE", "Project deleted.");
    });
    buttons.append(cancel, removeSource, remove);
    head.append(label, buttons);
    const progress = node("progress");
    progress.max = 100;
    progress.setAttribute("aria-label", "Processing progress");
    const error = node("p", null, "error");
    const grid = node("div", null, "clip-grid");
    project.append(head, progress, error, grid);
    view = {project, label: label.firstElementChild, status, cancel, removeSource, remove, progress, error, grid, clips:new Map()};
    state.cards.set(job.id, view);
  }
  view.label.textContent = job.name;
  const active = busy === job.id;
  view.cancel.hidden = !active || ["done","failed","cancelled"].includes(job.state);
  view.cancel.disabled = job.state === "cancelling";
  view.removeSource.hidden = !job.source;
  view.removeSource.disabled = view.remove.disabled = active;
  view.progress.hidden = !active;
  view.progress.value = job.progress;
  let label = job.stage + (active && job.progress ? " · " + job.progress + "%" : "");
  if (!active && job.clips.length) label += " · " + job.clips.length + (job.clips.length === 1 ? " clip" : " clips");
  label += " · " + new Date(job.created*1000).toLocaleDateString();
  view.status.textContent = label;
  view.error.textContent = job.error || "";
  view.error.hidden = !job.error;
  view.grid.hidden = !job.clips.length;
  const known = new Set(job.clips.map((clip) => clip.id));
  for (const [id, current] of view.clips) {
    if (!known.has(id)) { current.card.remove(); view.clips.delete(id); }
  }
  for (const clip of job.clips) {
    let current = view.clips.get(clip.id);
    if (!current || current.revision !== clip.revision) {
      const updated = clipCard(job, clip);
      if (current) current.card.replaceWith(updated.card);
      else view.grid.append(updated.card);
      current = updated;
      view.clips.set(clip.id, current);
    }
    current.trim.disabled = Boolean(busy) || !job.source;
    current.remove.disabled = active;
  }
  return view.project;
}
let refreshing = false;
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    const data = await request(api);
    state.active = data.active;
    $("connection").textContent = data.active ? "Processing" : "Ready";
    $("project-count").textContent = data.projects.length;
    const list = $("project-list");
    const known = new Set(data.projects.map((job) => job.id));
    for (const [id, current] of state.cards) {
      if (!known.has(id)) { current.project.remove(); state.cards.delete(id); }
    }
    const empty = list.querySelector(".empty");
    if (!data.projects.length && !empty) list.append(node("div", "No projects yet. Import a video to create your first clips.", "empty"));
    if (data.projects.length && empty) empty.remove();
    for (const [index, job] of data.projects.entries()) {
      const project = updateProject(job, data.active);
      if (list.children[index] !== project) list.insertBefore(project, list.children[index] || null);
    }
    showStorage(data.storage);
  } catch (error) {
    $("connection").textContent = "Offline";
  } finally {
    refreshing = false;
    updateControls();
  }
}
configFields($("import-settings"), defaults);
for (const tab of document.querySelectorAll("[data-source]")) {
  tab.addEventListener("click", () => {
    state.source = tab.dataset.source;
    for (const item of document.querySelectorAll("[data-source]")) item.setAttribute("aria-pressed", String(item === tab));
    $("local-input").hidden = state.source !== "local";
    $("youtube-input").hidden = state.source !== "youtube";
    $("youtube-url").required = $("authorization").required = state.source === "youtube";
  });
}
for (const link of document.querySelectorAll("nav a")) {
  link.addEventListener("click", () => {
    for (const item of document.querySelectorAll("nav a")) item.removeAttribute("aria-current");
    link.setAttribute("aria-current", "page");
  });
}
$("video-file").addEventListener("change", (event) => selectFile(event.target.files[0]));
const drop = $("drop");
drop.addEventListener("dragover", (event) => { event.preventDefault(); drop.classList.add("drag"); });
drop.addEventListener("dragleave", () => drop.classList.remove("drag"));
drop.addEventListener("drop", (event) => {
  event.preventDefault();
  drop.classList.remove("drag");
  selectFile(event.dataTransfer.files[0]);
});
$("import-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (state.active || state.submitting) return;
  if (state.source === "local" && !state.file) { notice("Choose a local video first.", true); return; }
  state.submitting = true;
  updateControls();
  notice("");
  try {
    const settings = readSettings($("import-settings"));
    if (state.source === "local") {
      await upload(state.file, settings);
      $("video-file").value = "";
      selectFile(null);
    } else {
      await request("/api/youtube", "POST", {url:$("youtube-url").value.trim(), authorized:$("authorization").checked, settings});
      $("youtube-url").value = "";
      $("authorization").checked = false;
    }
    notice("Video submitted.");
  } catch (error) {
    notice(error.message, true);
  } finally {
    state.submitting = false;
    $("import-note").textContent = "One video at a time · MP4 export";
    await refresh();
    updateControls();
  }
});
$("clean").addEventListener("click", () => action("/api/clean", "POST", "Temporary files cleared."));
for (const id of ["close-trim", "cancel-trim"]) $(id).addEventListener("click", () => $("trim-dialog").close());
$("trim-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector('button[type="submit"]');
  submit.disabled = true;
  try {
    await request(state.editPath, "POST", {start:Number(form.elements.namedItem("start").value),
      end:Number(form.elements.namedItem("end").value), settings:readSettings($("trim-settings"))});
    $("trim-dialog").close();
    notice("Rendering edit.");
    await refresh();
  } catch (error) { $("trim-error").textContent = error.message; }
  finally { submit.disabled = false; }
});
refresh();
setInterval(refresh, 1800);
