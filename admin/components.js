// Bileşenler penceresi: uygulamaların ortak kullandığı programlar, çalıştırıcılar ve modeller
// (katalogda üst düzey `components`). Liste görünümünde kim kullanıyor, son sürüm ve lisans görünür;
// düzenleme görünümünde kimlik, tür, dil başına ad/açıklama, lisans ve sürümler ayarlanır.
// Sürümler JSON olarak düzenlenir (dosya listesi, SHA-256, açma kuralları); FFmpeg/Deno/yt-dlp
// sürümlerini günlük iş akışı (tools/update_components.py) kendisi ekler.

import {
  COMPONENT_KINDS, COMPONENT_SOURCES, appsRequiring, emptyComponent, resolveText, serializeComponent,
  validateComponent, versionProblems, versionSummary,
} from "./catalog.js";
import { getLang, nativeLanguageName, t } from "./locales.js";
import { defaultLang, state } from "./state.js";
import { $, confirmDialog, emptyState, guardDialog, h, icon, openDialog, segmented, toast } from "./ui.js";

let hooks = { onChange: () => {} };
let edit = null;   // { index, draft, original, lang, errors, json: { index, text, error } | null }

const components = () => state.catalog.components;
const nameOf = (c) => resolveText(c.name, getLang(), defaultLang()).text || c.id || t("components.new_title");
const snapshot = (c) => JSON.stringify(serializeComponent(c, defaultLang()));
const clone = (c) => structuredClone(c);
const KIND_ICONS = { tool: "handyman", runtime: "memory", model: "psychology" };

const VERSION_TEMPLATE = {
  version: "1.0.0",
  date: new Date().toISOString().slice(0, 10),
  platforms: {
    windows: [{
      tools: { "tool": "tool.exe" },
      files: [{ url: "https://github.com/owner/repo/releases/download/v1.0.0/tool-win64.zip",
                sha256: "0".repeat(64), size: 0, unpack: "zip" }],
    }],
  },
};

export function initComponents({ onChange } = {}) {
  hooks = { onChange: onChange || hooks.onChange };
  guardDialog($("components"), beforeClose);
  $("comp-add").addEventListener("click", () => startEdit(-1));
}

export function openComponents() {
  edit = null;
  showList();
  openDialog($("components"));
}

export function refreshComponents() {
  if (!$("components").open) return;
  if (edit) renderEdit(); else renderList();
}

async function beforeClose() {
  if (!edit) return true;
  await leaveEdit();
  return false;
}

const formatSize = (bytes) => {
  if (!bytes) return "—";
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes, unit = 0;
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1; }
  return `${value.toFixed(unit >= 2 ? 1 : 0)} ${units[unit]}`;
};

// ── Liste ────────────────────────────────────────────────────

function showList() {
  $("comp-list-view").hidden = false;
  $("comp-edit-view").hidden = true;
  renderList();
}

function renderList() {
  const list = components();
  const ul = $("comp-list");
  if (!list.length) {
    ul.replaceChildren(h("li", {}, emptyState("extension", t("components.empty"), t("components.empty_text"))));
    return;
  }
  ul.replaceChildren(...list.map((component, index) => componentRow(component, index)));
}

function componentRow(component, index) {
  const users = appsRequiring(state.catalog.apps, component.id);
  const latest = component.versions[0];
  const size = latest ? Math.max(0, ...versionSummary(latest).flatMap((p) => p.builds.map((b) => b.size))) : 0;
  const row = h("li", { class: "coll-item" },
    h("div", { class: "logo xs tinted" }, icon(KIND_ICONS[component.kind] || "extension")),
    h("div", { class: "grow comp-text" },
      h("div", {}, h("b", {}, nameOf(component)), component.update
        && h("span", { class: "chip-mini" }, icon("autorenew"), t("components.auto_updated"))),
      h("div", { class: "hint" }, [h("span", { class: "mono" }, component.id), t(`components.kind.${component.kind}`),
        latest && h("span", { class: "mono" }, latest.version), latest && formatSize(size)]
        .filter(Boolean).flatMap((part, i) => (i ? [" · ", part] : [part]))),
      h("div", { class: "hint" }, [
        component.license.name && `${component.license.name}${component.license.accept || !component.license.commercial
          ? ` (${t("components.personal_only")})` : ""}`,
        users.length ? t("components.used_by", { apps: users.map((a) => a.name || a.id).join(", ") }) : t("components.unused"),
      ].filter(Boolean).join(" · "))),
    h("div", { class: "row-tools" },
      h("button", { type: "button", class: "btn btn-icon sm", title: t("components.edit"), onclick: () => startEdit(index) }, icon("edit")),
      h("button", { type: "button", class: "btn btn-icon sm danger-text", title: t("common.delete"), onclick: () => removeComponent(index) }, icon("delete"))));
  row.style.setProperty("animation-delay", `${Math.min(index, 8) * 35}ms`);
  return row;
}

async function removeComponent(index) {
  const component = components()[index];
  const users = appsRequiring(state.catalog.apps, component.id);
  const ok = await confirmDialog({
    title: t("components.remove_title", { name: nameOf(component) }),
    text: users.length ? t("components.remove_used", { apps: users.map((a) => a.name || a.id).join(", ") })
                       : t("components.remove_text"),
    ok: t("common.delete"),
  });
  if (!ok) return;
  components().splice(index, 1);
  for (const app of users) app.requires = app.requires.filter((r) => r.component !== component.id);
  renderList();
  hooks.onChange();
  toast(t("components.deleted"), "info");
}

// ── Düzenleme ────────────────────────────────────────────────

function startEdit(index) {
  const draft = index >= 0 ? clone(components()[index]) : emptyComponent();
  edit = { index, draft, original: snapshot(draft), lang: defaultLang(), errors: {}, json: null };
  $("comp-list-view").hidden = true;
  $("comp-edit-view").hidden = false;
  renderEdit();
}

async function leaveEdit() {
  if (edit && snapshot(edit.draft) !== edit.original) {
    const ok = await confirmDialog({ title: t("editor.discard_title"), text: t("editor.discard_text"), ok: t("editor.discard") });
    if (!ok) return false;
  }
  edit = null;
  showList();
  return true;
}

const errorText = (error) => t(`error.${error.code}`, { ...error, ...(error.lang ? { lang: nativeLanguageName(error.lang) } : {}) });

function field(key, label, control, hint) {
  const error = edit.errors[key];
  return h("label", { class: `field${error ? " invalid" : ""}`, "data-key": key },
    h("span", { class: "field-label" }, label), control,
    hint && h("small", { class: "hint" }, hint),
    error && h("span", { class: "field-error" }, errorText(error)));
}

const textInput = (value, onValue, props = {}) => h("input", { value, autocomplete: "off", ...props,
  oninput: (e) => onValue(e.target.value) });
const choice = (options, value, onValue) => h("select", { onchange: (e) => onValue(e.target.value) },
  ...options.map(([v, label]) => h("option", { value: v, selected: v === value }, label)));
const check = (label, checked, onValue) => h("label", { class: "check" },
  h("input", { type: "checkbox", checked, onchange: (e) => onValue(e.target.checked) }), h("span", {}, label));

function renderEdit() {
  const view = $("comp-edit-view");
  const { draft } = edit;
  const base = defaultLang();
  const langs = state.catalog.languages;
  if (!langs.includes(edit.lang)) edit.lang = base;
  const existing = edit.index >= 0;

  const seg = h("div", { class: "seg seg-scroll", role: "group" },
    ...langs.map((lang) => h("button", { type: "button", "data-v": lang },
      h("span", { class: `sd ${draft.name[lang]?.trim() ? "full" : "empty"}` }), nativeLanguageName(lang))));
  const setText = (map, value) => { if (value.trim()) map[edit.lang] = value; else delete map[edit.lang]; };
  const desc = h("textarea", { rows: "2", placeholder: edit.lang !== base ? draft.description[base] || "" : "",
    oninput: (e) => setText(draft.description, e.target.value) });
  desc.value = draft.description[edit.lang] || "";

  view.replaceChildren(
    h("div", { class: "coll-head" },
      h("button", { type: "button", class: "btn btn-icon", title: t("common.back"), onclick: () => leaveEdit() }, icon("arrow_back")),
      h("h2", {}, existing ? nameOf(components()[edit.index]) : t("components.new_title"))),
    draft.update && h("p", { class: "hint warn-text" }, icon("autorenew"), t("components.auto_hint", { source: draft.update })),
    h("div", { class: "grid-2" },
      field("id", t("field.id"), textInput(draft.id, (v) => { draft.id = v.trim(); },
        { class: "mono", disabled: existing, spellcheck: "false" }), t("components.id_hint")),
      field("kind", t("components.kind_label"), choice(COMPONENT_KINDS.map((k) => [k, t(`components.kind.${k}`)]), draft.kind,
        (v) => { draft.kind = v; }))),
    h("div", { class: "seg-row" }, seg),
    field("name", t("components.name"), textInput(draft.name[edit.lang] || "", (v) => setText(draft.name, v),
      { placeholder: edit.lang !== base ? draft.name[base] || "" : "" })),
    field("description", t("components.description"), desc),
    h("div", { class: "grid-2" },
      field("homepage", t("components.homepage"), textInput(draft.homepage, (v) => { draft.homepage = v.trim(); },
        { type: "url", placeholder: "https://…" })),
      field("update", t("components.update"), choice(COMPONENT_SOURCES.map((s) => [s, s || t("common.none")]), draft.update,
        (v) => { draft.update = v; renderEdit(); }), t("components.update_hint"))),
    h("div", { class: "grid-2" },
      field("license", t("components.license"), textInput(draft.license.name, (v) => { draft.license.name = v; },
        { placeholder: "MIT, LGPL-2.1-or-later, CC-BY-NC-4.0…" })),
      field("license_url", t("components.license_url"), textInput(draft.license.url, (v) => { draft.license.url = v.trim(); },
        { type: "url", placeholder: "https://…" }))),
    h("div", { class: "chips" },
      check(t("components.commercial"), draft.license.commercial, (v) => { draft.license.commercial = v; }),
      check(t("components.accept"), draft.license.accept, (v) => { draft.license.accept = v; }),
      check(t("components.closed_source"), draft.license.closed_source, (v) => { draft.license.closed_source = v; })),
    h("p", { class: "hint" }, t("components.license_hint")),
    versionsSection(),
    h("p", { class: "form-error", role: "alert" }, Object.keys(edit.errors).length ? t("editor.errors", { count: Object.keys(edit.errors).length }) : ""),
    h("div", { class: "modal-actions" },
      h("button", { type: "button", class: "btn btn-ghost", onclick: () => leaveEdit() }, t("common.cancel")),
      h("button", { type: "button", class: "btn btn-primary", onclick: saveEdit }, icon("check"), t("components.save"))));

  segmented(seg, { value: edit.lang, onChange: (lang) => { edit.lang = lang; renderEdit(); } });
}

function versionsSection() {
  const { draft } = edit;
  const error = edit.errors.versions;
  const cards = draft.versions.map((version, index) => {
    if (edit.json?.index === index) return jsonEditor();
    const summary = versionSummary(version).map(({ platform, builds }) =>
      `${platform}: ${builds.map((b) => `${b.variant === "standard" ? "" : `${b.variant} `}${b.files} × ${formatSize(b.size)}`).join(", ")}`);
    const problems = versionProblems(version);
    return h("li", { class: `coll-app${problems.length ? " missing" : ""}` },
      h("span", { class: "num muted" }, String(index + 1)),
      h("div", { class: "grow comp-text" },
        h("b", { class: "mono" }, version.version || "?"),
        h("div", { class: "hint" }, [version.date, version.series && `${t("components.series")} ${version.series}`]
          .filter(Boolean).join(" · ")),
        h("div", { class: "hint" }, summary.join(" · ") || "—"),
        problems.length > 0 && h("div", { class: "hint warn-text" }, icon("warning"), errorText(problems[0]))),
      h("button", { type: "button", class: "btn btn-icon sm", title: t("components.edit_json"),
        onclick: () => { edit.json = { index, text: JSON.stringify(version, null, 2), error: "" }; renderEdit(); } }, icon("data_object")),
      h("button", { type: "button", class: "btn btn-icon sm danger-text", title: t("common.remove"),
        onclick: () => { draft.versions.splice(index, 1); renderEdit(); } }, icon("close")));
  });
  if (edit.json?.index === -1) cards.unshift(jsonEditor());
  return h("div", { class: `field${error ? " invalid" : ""}`, "data-key": "versions" },
    h("span", { class: "field-label" }, t("components.versions")),
    h("small", { class: "hint" }, t("components.versions_hint")),
    h("ol", { class: "coll-apps" }, ...(cards.length ? cards : [h("li", { class: "hint empty-line" }, t("components.no_versions"))])),
    error && h("span", { class: "field-error" }, errorText(error)),
    !edit.json && h("button", { type: "button", class: "btn btn-ghost sm",
      onclick: () => {
        const template = draft.versions[0] ? { ...structuredClone(draft.versions[0]), version: "" } : VERSION_TEMPLATE;
        edit.json = { index: -1, text: JSON.stringify(template, null, 2), error: "" };
        renderEdit();
      } }, icon("add"), t("components.add_version")));
}

function jsonEditor() {
  const area = h("textarea", { class: "mono json-edit", rows: "14", spellcheck: "false",
    oninput: (e) => { edit.json.text = e.target.value; } });
  area.value = edit.json.text;
  const apply = () => {
    let version;
    try {
      version = JSON.parse(edit.json.text);
    } catch (err) {
      edit.json.error = t("error.component_version_json", { detail: err.message });
      renderEdit();
      return;
    }
    const problems = versionProblems(version);
    if (problems.length) {
      edit.json.error = errorText(problems[0]);
      renderEdit();
      return;
    }
    const versions = edit.draft.versions;
    if (edit.json.index === -1) versions.unshift(version); else versions[edit.json.index] = version;
    edit.json = null;
    delete edit.errors.versions;
    renderEdit();
  };
  return h("li", { class: "json-card" },
    area,
    edit.json.error && h("span", { class: "field-error" }, edit.json.error),
    h("div", { class: "modal-actions" },
      h("button", { type: "button", class: "btn btn-ghost sm", onclick: () => { edit.json = null; renderEdit(); } }, t("common.cancel")),
      h("button", { type: "button", class: "btn btn-primary sm", onclick: apply }, icon("check"), t("components.apply"))));
}

function saveEdit() {
  const { draft, index } = edit;
  if (edit.json) {
    edit.errors = { versions: { code: "component_json_open" } };
    renderEdit();
    return;
  }
  const others = components().filter((_, i) => i !== index);
  edit.errors = validateComponent(draft, others, defaultLang());
  if (Object.keys(edit.errors).length) {
    if (edit.errors.name) edit.lang = defaultLang();
    renderEdit();
    const panel = $("components");
    panel.classList.add("shake");
    setTimeout(() => panel.classList.remove("shake"), 450);
    return;
  }
  if (index >= 0) components()[index] = draft; else components().push(draft);
  edit = null;
  showList();
  hooks.onChange();
  toast(t("components.saved"));
}
